"""Consumo dos eventos de produto (Fornecimento e Produtos).

`produto_cadastrado` / `produto_atualizado` (issue #14): mantêm a cópia local
`produto_referencia` (nome, unidade, ativo), usada para validar produto e unidade da demanda
sem ler o banco de outro serviço. Idempotência por eventId e ordem pelo `timestamp` do evento:
um evento mais antigo que o último aplicado é descartado. Produto já excluído não volta a ativo.

`produto_excluido` (issue #8):

Ao receber: (1) marca o produto como excluído, então novas demandas dele são recusadas
(`registrar_demanda` levanta ProdutoIndisponivel); (2) cancela as demandas ativas do produto,
publicando `demanda_cancelada` de cada uma. Tudo numa transação, com idempotência por eventId.

Premissas a confirmar com Fornecimento (contrato v2.6 não está neste repositório):
- o produto vem em `payload.produtoId` (na falta dele, usa `aggregateId`);
- o nome do tópico é o do evento; configurável por TOPICO_PRODUTO_EXCLUIDO.
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timezone

from .armazenamento import ArmazenamentoMemoria
from .demandas import cancelar_demanda

log = logging.getLogger(__name__)

TOPICO_PRODUTO_EXCLUIDO = os.getenv("TOPICO_PRODUTO_EXCLUIDO", "produto_excluido")
TOPICO_PRODUTO_CADASTRADO = os.getenv("TOPICO_PRODUTO_CADASTRADO", "produto_cadastrado")
TOPICO_PRODUTO_ATUALIZADO = os.getenv("TOPICO_PRODUTO_ATUALIZADO", "produto_atualizado")
UNIDADES = ("KG", "TON", "UN", "CX", "L")
MOTIVO_PRODUTO_EXCLUIDO = "PRODUTO_EXCLUIDO"


class EventoInvalido(ValueError):
    pass


def _produto_id(evento: dict, tipos=("produto_excluido",)) -> str:
    if not isinstance(evento, dict) or evento.get("eventType") not in tipos:
        raise EventoInvalido(f"não é um evento {' / '.join(tipos)}")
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
    instante = _instante(evento) if evento.get("timestamp") is not None else None
    with arm.transacao():
        if not arm.marcar_evento_processado(evento["eventId"]):
            log.info("evento %s já processado, ignorado", evento["eventId"])
            return 0
        ultimo = arm.ultimo_evento_do_produto(produto_id)
        if instante is not None and ultimo is not None and instante < ultimo:
            # Issue #8: evento mais antigo que o último aplicado ao produto é descartado.
            log.info("produto_excluido %s mais antigo que o último evento do produto %s, ignorado",
                     evento["eventId"], produto_id)
            return 0
        arm.marcar_produto_excluido(produto_id, agora, evento_em=instante)
        correlation_id = evento.get("correlationId") or evento["eventId"]
        canceladas = 0
        for d in arm.demandas_ativas_do_produto(produto_id):
            if cancelar_demanda(arm, d.demanda_id, agora, correlation_id,
                                motivo=MOTIVO_PRODUTO_EXCLUIDO):
                canceladas += 1
        return canceladas


def _instante(evento: dict) -> datetime:
    texto = evento.get("timestamp")
    if not isinstance(texto, str):
        raise EventoInvalido("timestamp ausente")
    try:
        dt = datetime.fromisoformat(texto.replace("Z", "+00:00"))
    except ValueError as e:
        raise EventoInvalido("timestamp inválido") from e
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _unidade(payload: dict) -> str | None:
    # Nome do campo a confirmar no contrato v2.6: aceita as variantes mais prováveis.
    for campo in ("unidade", "unidadeMedida", "unidadePadrao"):
        valor = payload.get(campo)
        if isinstance(valor, str) and valor.strip():
            valor = valor.strip().upper()
            return valor if valor in UNIDADES else None  # unidade desconhecida: não restringe
    return None


def tratar_produto_cadastrado(arm: ArmazenamentoMemoria, evento: dict) -> bool:
    """Aplica produto_cadastrado/produto_atualizado em produto_referencia.

    Devolve True se a cópia local mudou; False para evento repetido ou mais antigo.
    """
    produto_id = _produto_id(evento, ("produto_cadastrado", "produto_atualizado"))
    instante = _instante(evento)
    payload = evento.get("payload") if isinstance(evento.get("payload"), dict) else {}
    nome = payload.get("nome") if isinstance(payload.get("nome"), str) else None
    with arm.transacao():
        if not arm.marcar_evento_processado(evento["eventId"]):
            log.info("evento %s já processado, ignorado", evento["eventId"])
            return False
        aplicado = arm.salvar_produto_referencia(produto_id, nome, _unidade(payload), instante)
        if not aplicado:
            log.info("evento %s mais antigo que o último aplicado ao produto %s, descartado",
                     evento["eventId"], produto_id)
        return aplicado
