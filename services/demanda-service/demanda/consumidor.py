"""Laço Kafka dos eventos de produto: cadastrado/atualizado (cópia local) e excluído.

Requer aiokafka e um broker no ar. Commit manual: o offset só avança depois que o evento foi
aplicado no banco; se o serviço cair antes, a mensagem é reentregue e a idempotência
(processed_events) descarta a repetição.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from . import telemetria
from .armazenamento import ArmazenamentoMemoria
from .produtos import (TOPICO_PRODUTO_ATUALIZADO, TOPICO_PRODUTO_CADASTRADO, TOPICO_PRODUTO_EXCLUIDO,
                       EventoInvalido, tratar_produto_cadastrado, tratar_produto_excluido)

log = logging.getLogger(__name__)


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
        else:
            raise EventoInvalido(f"tópico {topico} não tratado")


async def consumir_eventos_de_produto(arm: ArmazenamentoMemoria, bootstrap: str,
                                      grupo: str = "demanda-service") -> None:
    from aiokafka import AIOKafkaConsumer  # import tardio: os testes não precisam do aiokafka

    from .kafka_config import opcoes_kafka

    consumidor = AIOKafkaConsumer(
        TOPICO_PRODUTO_CADASTRADO, TOPICO_PRODUTO_ATUALIZADO, TOPICO_PRODUTO_EXCLUIDO,
        bootstrap_servers=bootstrap, group_id=grupo,
        enable_auto_commit=False, auto_offset_reset="earliest", **opcoes_kafka(),
    )
    await consumidor.start()
    try:
        async for msg in consumidor:
            try:
                tratar_mensagem(arm, msg.topic, msg.value, msg.headers)
            except (ValueError, EventoInvalido):
                # Mensagem malformada nunca vai passar: descarta. Vai para o demanda.dlt
                # quando retry/DLT existir (etapa 8 do plano).
                log.exception("mensagem inválida em %s offset %s, descartada", msg.topic, msg.offset)
            # Qualquer outra falha propaga SEM commit: a mensagem é reentregue.
            await consumidor.commit()
    finally:
        await consumidor.stop()


# Nome antigo, mantido para quem já importava.
consumir_produto_excluido = consumir_eventos_de_produto
