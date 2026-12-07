"""Operações de domínio sobre a demanda (a API REST vai chamar estas funções)."""
from __future__ import annotations

from datetime import datetime

from .armazenamento import ArmazenamentoMemoria
from .dominio import Demanda, Status, Tipo
from .eventos import (ATOR_SISTEMA, TOPICO_DEMANDA_CANCELADA, TOPICO_DEMANDA_CRIADA,
                      demanda_cancelada, demanda_criada)
from .recorrencia import gerar_ocorrencia


class ErroDominio(Exception):
    pass


class DemandaInvalida(ErroDominio):
    pass


class ProdutoIndisponivel(ErroDominio):
    """Produto excluído: não aceita novas demandas."""


class UnidadeIncompativel(DemandaInvalida):
    """A unidade da demanda difere da unidade do produto na cópia local (issue #14)."""


class DemandaNaoEncontrada(ErroDominio):
    pass


def registrar_demanda(arm: ArmazenamentoMemoria, d: Demanda, agora: datetime,
                      correlation_id: str) -> None:
    """Grava a demanda e publica (via outbox) `demanda_criada`.

    Se for recorrente, a 1ª ocorrência sai na mesma transação, logo depois de
    `demanda_criada`; as duas usam a chave `demandaId`, então o Mercado as recebe nessa ordem.
    """
    with arm.transacao():
        if arm.existe_demanda(d.demanda_id):
            raise DemandaInvalida(f"demanda {d.demanda_id} já existe")
        if not arm.produto_disponivel(d.produto_id):
            raise ProdutoIndisponivel(d.produto_id)
        if not arm.comprador_habilitado(d.comprador_id):
            raise DemandaInvalida("comprador não cadastrado como COMPRADOR")
        unidade_produto = arm.unidade_do_produto(d.produto_id)
        if unidade_produto is not None and unidade_produto != d.unidade:
            raise UnidadeIncompativel(
                f"unidade {d.unidade} não confere com a do produto {d.produto_id} ({unidade_produto})")
        tem_frequencia = d.frequencia is not None or d.frequencia_segundos is not None
        if d.tipo is Tipo.RECORRENTE and not tem_frequencia:
            raise DemandaInvalida("demanda recorrente exige frequencia ou frequenciaSegundos")
        if d.tipo is Tipo.RECORRENTE and d.frequencia is not None and d.frequencia_segundos is not None:
            raise DemandaInvalida("informe frequencia OU frequenciaSegundos, não os dois")
        if d.tipo is Tipo.UNICA and tem_frequencia:
            raise DemandaInvalida("demanda única não pode ter frequencia")
        arm.salvar_demanda(d)
        arm.adicionar_outbox(TOPICO_DEMANDA_CRIADA, d.demanda_id,
                             demanda_criada(d, agora, correlation_id))
        if d.tipo is Tipo.RECORRENTE:
            # Âncora da recorrência = criado_em; o slot 0 é a primeira ocorrência.
            gerar_ocorrencia(arm, d, 0, agora, correlation_id)


def cancelar_demanda(arm: ArmazenamentoMemoria, demanda_id: str, agora: datetime,
                     correlation_id: str, cancelado_por: dict | None = None,
                     motivo: str | None = None) -> bool:
    """Cancela e publica `demanda_cancelada`. Idempotente: já cancelada devolve False, sem evento.

    Cancelar um modelo recorrente zera `proximo_slot`: o agendador não gera mais nada.
    """
    with arm.transacao():
        d = arm.obter_demanda(demanda_id, bloquear=True)
        if d is None:
            raise DemandaNaoEncontrada(demanda_id)
        if d.status is Status.CANCELADA:
            return False
        d.status = Status.CANCELADA
        d.cancelada_em = agora
        d.proximo_slot = None
        arm.salvar_demanda(d)
        arm.adicionar_outbox(
            TOPICO_DEMANDA_CANCELADA, d.demanda_id,
            demanda_cancelada(d, motivo, cancelado_por or ATOR_SISTEMA, agora, correlation_id),
        )
        return True
