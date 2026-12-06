"""Laço Kafka dos eventos de produto: cadastrado/atualizado (cópia local) e excluído.

Requer aiokafka e um broker no ar. Commit manual: o offset só avança depois que o evento foi
aplicado no banco; se o serviço cair antes, a mensagem é reentregue e a idempotência
(processed_events) descarta a repetição.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from .armazenamento import ArmazenamentoMemoria
from .produtos import (TOPICO_PRODUTO_ATUALIZADO, TOPICO_PRODUTO_CADASTRADO, TOPICO_PRODUTO_EXCLUIDO,
                       EventoInvalido, tratar_produto_cadastrado, tratar_produto_excluido)

log = logging.getLogger(__name__)


def tratar_mensagem(arm: ArmazenamentoMemoria, topico: str, valor: bytes) -> None:
    """Despacha uma mensagem pelo tópico. Levanta ValueError/EventoInvalido se malformada."""
    evento = json.loads(valor)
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
                tratar_mensagem(arm, msg.topic, msg.value)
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
