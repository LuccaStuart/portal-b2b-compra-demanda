"""Ocorrências de demandas recorrentes.

Regras:
- A 1ª ocorrência (slot 0) é gerada na criação, na mesma transação da demanda.
- Cada ocorrência tem ocorrenciaId = UUID derivado de (demandaId, slot): único por
  ocorrência e estável em reenvio. Além disso (demandaId, slot) é único no armazenamento.
- Cancelar o modelo zera `proximo_slot` e o agendador deixa de gerar.
- Se o serviço ficou parado e vários slots venceram, gera UMA ocorrência (a do slot
  pendente) e pula para o próximo slot no futuro. Não enviamos rajada de ocorrências
  atrasadas ao Mercado.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Callable

from .armazenamento import ArmazenamentoMemoria
from .dominio import Demanda, Status, Tipo, instante_do_slot
from .eventos import TOPICO_RECORRENTE_GERADA, demanda_recorrente_gerada, novo_correlation_id

log = logging.getLogger(__name__)


def gerar_ocorrencia(arm: ArmazenamentoMemoria, d: Demanda, slot: int, agora: datetime,
                     correlation_id: str) -> bool:
    """Grava a ocorrência, avança o modelo e põe o evento na outbox. Chame dentro de transação."""
    if d.tipo is not Tipo.RECORRENTE or d.status is not Status.ATIVA:
        return False
    if not arm.registrar_ocorrencia(d.demanda_id, slot):
        return False  # slot já gerado
    proximo = slot + 1
    while instante_do_slot(d.criado_em, d.frequencia, proximo) <= agora:
        proximo += 1
    d.proximo_slot = proximo
    arm.salvar_demanda(d)
    arm.adicionar_outbox(
        TOPICO_RECORRENTE_GERADA, d.demanda_id,
        demanda_recorrente_gerada(d, slot, proximo, agora, correlation_id),
    )
    return True


def executar_ciclo(arm: ArmazenamentoMemoria, agora: datetime) -> int:
    """Um tick do agendador. Devolve quantas ocorrências foram geradas."""
    geradas = 0
    for candidata in arm.recorrentes_vencidas(agora):
        try:
            with arm.transacao():
                d = arm.obter_demanda(candidata.demanda_id, bloquear=True)
                # Relê dentro da transação: pode ter sido cancelada entre a busca e aqui.
                if d.status is not Status.ATIVA or d.proximo_slot is None:
                    continue
                if instante_do_slot(d.criado_em, d.frequencia, d.proximo_slot) > agora:
                    continue
                if gerar_ocorrencia(arm, d, d.proximo_slot, agora, novo_correlation_id()):
                    geradas += 1
        except Exception:  # uma demanda com problema não trava as outras
            log.exception("falha ao gerar ocorrência da demanda %s", candidata.demanda_id)
    return geradas


async def rodar_agendador(arm: ArmazenamentoMemoria, intervalo_s: float = 30,
                          relogio: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> None:
    while True:
        executar_ciclo(arm, relogio())
        await asyncio.sleep(intervalo_s)
