"""Montagem do envelope e dos payloads dos eventos publicados (ver comum/contratos/)."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal

from . import telemetria
from .dominio import Demanda, id_ocorrencia, instante_da_ocorrencia

SOURCE = "demanda-service"
TOPICO_DEMANDA_CRIADA = "demanda_criada"
TOPICO_RECORRENTE_GERADA = "demanda_recorrente_gerada"
TOPICO_DEMANDA_CANCELADA = "demanda_cancelada"

# O schema exige canceladoPor.{empresaId,usuarioId} (não aceita null). Em cancelamento
# automático (ex.: produto excluído) não há usuário, então usamos este ator de sistema.
ATOR_SISTEMA = {"empresaId": "demanda-service", "usuarioId": "sistema"}


def iso(dt: datetime) -> str:
    """UTC com milissegundos e 'Z', igual ao exemplo do contrato."""
    dt = dt.astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def _numero(valor: Decimal | None):
    if valor is None:
        return None
    return int(valor) if valor == valor.to_integral_value() else float(valor)


def novo_correlation_id() -> str:
    return uuid.uuid4().hex


def envelope(tipo: str, aggregate_id: str, payload: dict, agora: datetime, correlation_id: str) -> dict:
    evento = {
        "eventId": str(uuid.uuid4()),
        "eventType": tipo,
        "eventVersion": "1.0",
        "timestamp": iso(agora),
        "source": SOURCE,
        "correlationId": correlation_id,
        "aggregateId": aggregate_id,
        "payload": payload,
    }
    # RNF-32: o trace da requisição atravessa a outbox junto com o evento; o publicador o
    # tira do envelope (que sai com os 8 campos oficiais, CT-E01) e o manda no header Kafka
    # `traceparent`. Sem OpenTelemetry ativo, o campo nem é gravado.
    traceparent = telemetria.traceparent_atual()
    if traceparent:
        evento["traceparent"] = traceparent
    return evento


def demanda_criada(d: Demanda, agora: datetime, correlation_id: str) -> dict:
    return envelope("demanda_criada", d.demanda_id, {
        "demandaId": d.demanda_id,
        "compradorId": d.comprador_id,
        "produtoId": d.produto_id,
        "unidade": d.unidade,
        "quantidade": _numero(d.quantidade),
        "precoMaximo": _numero(d.preco_maximo),
        "destino": d.destino,
        "prazoDesejado": iso(d.prazo_desejado) if d.prazo_desejado else None,
        "tipo": d.tipo.value,
        "frequencia": d.frequencia.value if d.frequencia else None,
        "frequenciaSegundos": d.frequencia_segundos,
        "criadoPor": d.criado_por,
        "criadoEm": iso(d.criado_em),
    }, agora, correlation_id)


def demanda_recorrente_gerada(d: Demanda, slot: int, proximo_slot: int, agora: datetime,
                              correlation_id: str) -> dict:
    return envelope("demanda_recorrente_gerada", d.demanda_id, {
        "demandaId": d.demanda_id,
        "ocorrenciaId": id_ocorrencia(d.demanda_id, slot),
        "compradorId": d.comprador_id,
        "produtoId": d.produto_id,
        "unidade": d.unidade,
        "quantidade": _numero(d.quantidade),
        "precoMaximo": _numero(d.preco_maximo),
        "destino": d.destino,
        "prazoDesejado": iso(d.prazo_desejado) if d.prazo_desejado else None,
        "geradoEm": iso(agora),
        "proximaOcorrenciaEm": iso(instante_da_ocorrencia(d, proximo_slot)),
    }, agora, correlation_id)


def demanda_cancelada(d: Demanda, motivo: str | None, cancelado_por: dict, agora: datetime,
                      correlation_id: str) -> dict:
    return envelope("demanda_cancelada", d.demanda_id, {
        "demandaId": d.demanda_id,
        "compradorId": d.comprador_id,
        "motivo": motivo,
        "canceladoEm": iso(agora),
        "canceladoPor": cancelado_por,
    }, agora, correlation_id)
