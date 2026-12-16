"""Publicador da outbox: envia ao Kafka os eventos gravados pela transação da demanda.

Entrega "pelo menos uma vez": se o envio falhar no meio do lote, a transação é desfeita e
as mensagens são reenviadas depois. O consumidor descarta repetidos pelo `eventId`
(tabela processed_events). Só para ArmazenamentoPostgres (a memória não tem outbox real).
"""
from __future__ import annotations

import asyncio
import json
import logging

from . import telemetria

log = logging.getLogger(__name__)


async def publicar_pendentes(arm, producer, limite: int = 50) -> int:
    """Envia até `limite` eventos pendentes. Devolve quantos foram enviados."""
    with arm.transacao():
        saidas = arm.reservar_outbox(limite)
        for s in saidas:
            # Span de publicação filho do trace da requisição (traceparent do envelope);
            # o header Kafka leva o traceparent deste span para o consumidor (RNF-32).
            # O envelope publicado tem só os 8 campos oficiais (CT-E01): o traceparent
            # guardado na outbox sai dele e vai apenas no header Kafka.
            envelope = {k: v for k, v in s.valor.items() if k != "traceparent"}
            with telemetria.span_kafka(f"kafka.publish {s.topico}", s.valor.get("traceparent"),
                                       produtor=True) as headers:
                await producer.send_and_wait(
                    s.topico,
                    key=s.chave.encode("utf-8"),
                    value=json.dumps(envelope, ensure_ascii=False).encode("utf-8"),
                    headers=headers or None,
                )
            arm.marcar_outbox_enviada(s.valor["eventId"])
    return len(saidas)


async def laco_publicador(arm, bootstrap: str, intervalo_s: float = 1.0) -> None:
    from aiokafka import AIOKafkaProducer  # import tardio: os testes não precisam do aiokafka

    from .kafka_config import opcoes_kafka

    producer = AIOKafkaProducer(bootstrap_servers=bootstrap, acks="all", enable_idempotence=True,
                                **opcoes_kafka())
    # Conecta com retry: se o broker ainda não estiver pronto quando o serviço sobe, tenta de
    # novo em vez de deixar a tarefa morrer em silêncio (mesmo padrão do consumidor).
    while True:
        try:
            await producer.start()
            break
        except Exception:
            log.exception("falha ao conectar o publicador no Kafka; nova tentativa em 5 s")
            await asyncio.sleep(5)
    try:
        while True:
            try:
                enviados = await publicar_pendentes(arm, producer)
            except Exception:
                log.exception("falha ao publicar a outbox; nova tentativa em 5 s")
                await asyncio.sleep(5)
                continue
            if enviados == 0:
                await asyncio.sleep(intervalo_s)
    finally:
        await producer.stop()