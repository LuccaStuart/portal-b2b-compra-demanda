"""Laço Kafka que alimenta `tratar_produto_excluido`. Requer aiokafka e um broker no ar."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from .armazenamento import ArmazenamentoMemoria
from .produtos import TOPICO_PRODUTO_EXCLUIDO, EventoInvalido, tratar_produto_excluido

log = logging.getLogger(__name__)


async def consumir_produto_excluido(arm: ArmazenamentoMemoria, bootstrap: str,
                                    grupo: str = "demanda-service") -> None:
    from aiokafka import AIOKafkaConsumer  # import tardio: os testes não precisam do aiokafka

    from .kafka_config import opcoes_kafka

    consumidor = AIOKafkaConsumer(
        TOPICO_PRODUTO_EXCLUIDO, bootstrap_servers=bootstrap, group_id=grupo,
        enable_auto_commit=False, auto_offset_reset="earliest", **opcoes_kafka(),
    )
    await consumidor.start()
    try:
        async for msg in consumidor:
            try:
                tratar_produto_excluido(arm, json.loads(msg.value), datetime.now(timezone.utc))
            except (ValueError, EventoInvalido):
                # Mensagem malformada nunca vai passar: descarta. Vai para o demanda.dlt
                # quando retry/DLT existir (etapa 8 do plano).
                log.exception("produto_excluido inválido em offset %s, descartado", msg.offset)
            # Qualquer outra falha propaga SEM commit: a mensagem é reentregue.
            await consumidor.commit()
    finally:
        await consumidor.stop()
