"""Consumo de `empresa_cadastrada` (Autenticação / Identity-Service).

O catálogo oficial (CONTRACTS.md do kit) lista o demanda-service como consumidor. Mantemos uma
cópia local em `demanda.empresa_referencia` (razão social, CNPJ, se é compradora e se está
ativa), sem ler o banco de outro serviço. Idempotência por eventId e ordem pelo `timestamp`:
evento mais antigo que o último aplicado é descartado.

Formato do Identity (Docs/Alinhamento-Respostas-Equipes.md, seção C): envelope canônico com
`payload.tenantId`, `payload.legalName`, `payload.cnpj`, `payload.status`, `payload.scopes`; os
mesmos dados também vêm na raiz em snake_case (`tenant_id`, `legal_name`), aceitos como reserva.
"""
from __future__ import annotations

import logging
import os

from .armazenamento import ArmazenamentoMemoria
from .produtos import EventoInvalido, _instante

log = logging.getLogger(__name__)

TOPICO_EMPRESA_CADASTRADA = os.getenv("TOPICO_EMPRESA_CADASTRADA", "empresa_cadastrada")


def _campo(evento: dict, payload: dict, camel: str, snake: str):
    valor = payload.get(camel)
    return valor if valor is not None else evento.get(snake)


def tratar_empresa_cadastrada(arm: ArmazenamentoMemoria, evento: dict) -> bool:
    """Aplica o evento em empresa_referencia. False para evento repetido ou mais antigo."""
    if not isinstance(evento, dict) or evento.get("eventType") != "empresa_cadastrada":
        raise EventoInvalido("não é um evento empresa_cadastrada")
    event_id = evento.get("eventId")
    if not isinstance(event_id, str) or not event_id:
        raise EventoInvalido("eventId ausente")
    payload = evento.get("payload") if isinstance(evento.get("payload"), dict) else {}
    empresa_id = _campo(evento, payload, "tenantId", "tenant_id") or evento.get("aggregateId")
    if not isinstance(empresa_id, str) or not empresa_id:
        raise EventoInvalido("tenantId ausente")
    instante = _instante(evento)
    razao = _campo(evento, payload, "legalName", "legal_name")
    cnpj = _campo(evento, payload, "cnpj", "cnpj")
    status = _campo(evento, payload, "status", "status")
    escopos = payload.get("scopes") if isinstance(payload.get("scopes"), list) else []
    compradora = any(isinstance(e, str) and e.upper() == "BUYER" for e in escopos)
    ativa = status is None or str(status).upper() == "ACTIVE"

    with arm.transacao():
        if not arm.marcar_evento_processado(event_id):
            log.info("evento %s já processado, ignorado", event_id)
            return False
        aplicado = arm.salvar_empresa_referencia(
            empresa_id, razao if isinstance(razao, str) else None,
            str(cnpj) if cnpj is not None else None, compradora, ativa, instante)
        if not aplicado:
            log.info("empresa_cadastrada %s mais antigo que o último aplicado, descartado", event_id)
        return aplicado
