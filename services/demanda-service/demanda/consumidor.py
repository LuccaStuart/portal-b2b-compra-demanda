"""Consumo Kafka: empresa_cadastrada e eventos de produto, com retry e Dead Letter Topic.

- Retry (CT-E05): falha no processamento -> novas tentativas depois de 1 s, 2 s e 4 s.
- DLT (CT-E06): se ainda falhar, a mensagem vai para `demanda.dlt` com cabeçalhos do erro e o
  consumo segue. Mensagem malformada (JSON inválido, evento sem campos obrigatórios) vai direto,
  porque repetir não adianta.
- Commit manual: o offset só avança depois de aplicar o evento ou de mandá-lo ao DLT. Se o
  serviço cair antes, a mensagem é reentregue e a idempotência (processed_events) descarta a
  repetição (CT-E04).
- Se a conexão com o broker cair, o laço se reconecta sozinho.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from datetime import datetime, timezone
from typing import Awaitable, Callable

from . import telemetria
from .armazenamento import ArmazenamentoMemoria
from .empresas import TOPICO_EMPRESA_CADASTRADA, tratar_empresa_cadastrada
from .produtos import (TOPICO_PRODUTO_ATUALIZADO, TOPICO_PRODUTO_CADASTRADO, TOPICO_PRODUTO_EXCLUIDO,
                       EventoInvalido, tratar_produto_cadastrado, tratar_produto_excluido)

log = logging.getLogger(__name__)

TOPICO_DLT = os.getenv("TOPICO_DLT", "demanda.dlt")
ESPERAS_RETRY_S = (1, 2, 4)  # CT-E05
ERROS_NAO_REPETIVEIS = (ValueError, EventoInvalido)  # JSONDecodeError e UnicodeDecodeError incluídos


def topicos_consumidos() -> tuple[str, ...]:
    return (TOPICO_EMPRESA_CADASTRADA, TOPICO_PRODUTO_CADASTRADO, TOPICO_PRODUTO_ATUALIZADO,
            TOPICO_PRODUTO_EXCLUIDO)


def tratar_mensagem(arm: ArmazenamentoMemoria, topico: str, valor: bytes, headers=None) -> None:
    """Despacha uma mensagem pelo tópico. Levanta ValueError/EventoInvalido se malformada.

    O processamento roda num span filho do `traceparent` recebido (header Kafka ou, na falta
    dele, o campo do envelope), ligando o trace do produtor ao nosso no X-Ray (RNF-32).
    """
    evento = json.loads(valor)
    traceparent = telemetria.traceparent_dos_headers(headers) or (
        evento.get("traceparent") if isinstance(evento, dict) else None)
    with telemetria.span_kafka(f"kafka.consume {topico}", traceparent, produtor=False):
        if topico == TOPICO_PRODUTO_EXCLUIDO:
            tratar_produto_excluido(arm, evento, datetime.now(timezone.utc))
        elif topico in (TOPICO_PRODUTO_CADASTRADO, TOPICO_PRODUTO_ATUALIZADO):
            tratar_produto_cadastrado(arm, evento)
        elif topico == TOPICO_EMPRESA_CADASTRADA:
            tratar_empresa_cadastrada(arm, evento)
        else:
            raise EventoInvalido(f"tópico {topico} não tratado")


def cabecalhos_dlt(msg, erro: BaseException, tentativas: int) -> list[tuple[str, bytes]]:
    """Cabeçalhos originais + dados do erro, para quem for analisar o DLT."""
    extras = {
        "dlt.servico": "demanda-service",
        "dlt.topico_origem": msg.topic,
        "dlt.particao": str(msg.partition),
        "dlt.offset": str(msg.offset),
        "dlt.erro_tipo": type(erro).__name__,
        "dlt.erro_mensagem": str(erro)[:500],
        "dlt.tentativas": str(tentativas),
        "dlt.falhou_em": datetime.now(timezone.utc).isoformat(),
    }
    originais = [(k, v) for k, v in (msg.headers or ()) if not k.startswith("dlt.")]
    return originais + [(k, v.encode("utf-8")) for k, v in extras.items()]


EnviarDlt = Callable[[object, BaseException, int], Awaitable[None]]


async def processar_com_retry(arm: ArmazenamentoMemoria, msg, enviar_dlt: EnviarDlt,
                              esperar: Callable[[float], Awaitable[None]] = asyncio.sleep) -> bool:
    """Processa uma mensagem com retry. True se aplicou; False se foi para o DLT.

    Se o envio ao DLT falhar, a exceção sobe e a mensagem NÃO é confirmada (será reentregue).
    """
    tentativas = 0
    erro: BaseException | None = None
    for espera in (*ESPERAS_RETRY_S, None):
        tentativas += 1
        try:
            tratar_mensagem(arm, msg.topic, msg.value, msg.headers)
            return True
        except ERROS_NAO_REPETIVEIS as e:
            erro = e
            log.warning("mensagem inválida em %s offset %s (%s): direto para o DLT",
                        msg.topic, msg.offset, e)
            break
        except Exception as e:
            erro = e
            if espera is None:
                break
            log.warning("falha ao processar %s offset %s (tentativa %d): %s; nova tentativa em %s s",
                        msg.topic, msg.offset, tentativas, e, espera)
            await esperar(espera)
    log.error("mensagem de %s offset %s enviada ao %s depois de %d tentativa(s): %s",
              msg.topic, msg.offset, TOPICO_DLT, tentativas, erro)
    await enviar_dlt(msg, erro, tentativas)
    return False


async def _consumir_uma_vez(arm: ArmazenamentoMemoria, bootstrap: str, grupo: str) -> None:
    from aiokafka import AIOKafkaConsumer, AIOKafkaProducer  # import tardio: testes sem aiokafka

    from .kafka_config import opcoes_kafka

    consumidor = AIOKafkaConsumer(
        *topicos_consumidos(), bootstrap_servers=bootstrap, group_id=grupo,
        enable_auto_commit=False, auto_offset_reset="earliest", **opcoes_kafka(),
    )
    produtor_dlt = AIOKafkaProducer(bootstrap_servers=bootstrap, acks="all",
                                    enable_idempotence=True, **opcoes_kafka())

    async def enviar_dlt(msg, erro, tentativas):
        await produtor_dlt.send_and_wait(TOPICO_DLT, key=msg.key, value=msg.value,
                                         headers=cabecalhos_dlt(msg, erro, tentativas))

    await produtor_dlt.start()
    await consumidor.start()
    try:
        async for msg in consumidor:
            await processar_com_retry(arm, msg, enviar_dlt)
            await consumidor.commit()
    finally:
        await consumidor.stop()
        await produtor_dlt.stop()


async def consumir_eventos(arm: ArmazenamentoMemoria, bootstrap: str,
                           grupo: str = "demanda-service", espera_reconexao_s: float = 5) -> None:
    """Laço supervisionado: se a conexão cair ou o DLT falhar, reconecta e continua."""
    while True:
        try:
            await _consumir_uma_vez(arm, bootstrap, grupo)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("consumidor Kafka parou; reconectando em %s s", espera_reconexao_s)
            await asyncio.sleep(espera_reconexao_s)


# Nomes antigos, mantidos para quem já importava.
consumir_eventos_de_produto = consumir_eventos
consumir_produto_excluido = consumir_eventos
