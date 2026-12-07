"""Consumo de `produto_excluido` (Fornecimento e Produtos).

Ao receber: (1) novas demandas do produto são recusadas (`registrar_demanda` levanta
ProdutoIndisponivel; em Postgres, quem marca é o dono, em public.produto.ativo = false);
(2) cancela as demandas ativas do produto, publicando `demanda_cancelada` de cada uma.
Tudo numa transação, com idempotência por eventId.

Não mantemos cópia local de produto: nome, unidade e situação vêm de public.produto (Banco).

Premissas a confirmar com Fornecimento (contrato v2.6 não está neste repositório):
- o produto vem em `payload.produtoId` (na falta dele, usa `aggregateId`);
- o nome do tópico é o do evento; configurável por TOPICO_PRODUTO_EXCLUIDO.
"""
from __future__ import annotations

import logging
import os
from datetime import datetime

from .armazenamento import ArmazenamentoMemoria
from .demandas import cancelar_demanda

log = logging.getLogger(__name__)

TOPICO_PRODUTO_EXCLUIDO = os.getenv("TOPICO_PRODUTO_EXCLUIDO", "produto_excluido")
MOTIVO_PRODUTO_EXCLUIDO = "PRODUTO_EXCLUIDO"


class EventoInvalido(ValueError):
    pass


def _produto_id(evento: dict) -> str:
    if not isinstance(evento, dict) or evento.get("eventType") != "produto_excluido":
        raise EventoInvalido("não é um evento produto_excluido")
    event_id = evento.get("eventId")
    if not isinstance(event_id, str) or not event_id:
        raise EventoInvalido("eventId ausente")
    payload = evento.get("payload")
    produto_id = (payload.get("produtoId") if isinstance(payload, dict) else None) or evento.get("aggregateId")
    if not isinstance(produto_id, str) or not produto_id:
        raise EventoInvalido("produtoId ausente")
    return produto_id


def tratar_produto_excluido(arm: ArmazenamentoMemoria, evento: dict, agora: datetime) -> int:
    """Devolve quantas demandas foram canceladas (0 para evento repetido)."""
    produto_id = _produto_id(evento)
    with arm.transacao():
        if not arm.marcar_evento_processado(evento["eventId"]):
            log.info("evento %s já processado, ignorado", evento["eventId"])
            return 0
        arm.marcar_produto_excluido(produto_id, agora)
        correlation_id = evento.get("correlationId") or evento["eventId"]
        canceladas = 0
        for d in arm.demandas_ativas_do_produto(produto_id):
            if cancelar_demanda(arm, d.demanda_id, agora, correlation_id,
                                motivo=MOTIVO_PRODUTO_EXCLUIDO):
                canceladas += 1
        return canceladas
