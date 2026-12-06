"""RF-05.2 (versão reduzida da turma): frequência em segundos.

Critério oficial: dada frequência de 10 s, quando decorridos 30 s, então >= 2 eventos
`demanda_recorrente_gerada`.
"""
import asyncio
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from demanda.armazenamento import ArmazenamentoMemoria
from demanda.demandas import DemandaInvalida, cancelar_demanda, registrar_demanda
from demanda.dominio import Frequencia, Tipo, instante_da_ocorrencia
from demanda.recorrencia import executar_ciclo, rodar_agendador
from tests.helpers import T0, demanda, eventos, validar_contrato


def _por_segundos(segundos=10, criado_em=T0, **kw):
    return replace(demanda(recorrente=True, criado_em=criado_em, **kw),
                   frequencia=None, frequencia_segundos=segundos)


def test_criterio_oficial_10s_em_30s_gera_pelo_menos_2_eventos():
    arm = ArmazenamentoMemoria()
    registrar_demanda(arm, _por_segundos(10), T0, "c")
    # agendador de 1 s durante 30 s
    for s in range(1, 31):
        executar_ciclo(arm, T0 + timedelta(seconds=s))
    geradas = eventos(arm, "demanda_recorrente_gerada")
    assert len(geradas) >= 2
    assert len(geradas) == 4  # slots 0 (criação), 10 s, 20 s e 30 s
    assert len({e["payload"]["ocorrenciaId"] for e in geradas}) == 4
    for e in geradas:
        validar_contrato(e)


def test_proxima_ocorrencia_em_segundos():
    d = _por_segundos(10)
    assert instante_da_ocorrencia(d, 3) == T0 + timedelta(seconds=30)


def test_evento_criado_leva_frequencia_segundos_e_valida_no_contrato():
    arm = ArmazenamentoMemoria()
    registrar_demanda(arm, _por_segundos(15), T0, "c")
    [criada] = eventos(arm, "demanda_criada")
    assert criada["payload"]["frequenciaSegundos"] == 15
    assert criada["payload"]["frequencia"] is None
    validar_contrato(criada)


def test_cancelar_para_as_ocorrencias_em_segundos():
    arm = ArmazenamentoMemoria()
    d = _por_segundos(10)
    registrar_demanda(arm, d, T0, "c")
    cancelar_demanda(arm, d.demanda_id, T0 + timedelta(seconds=5), "c")
    for s in range(1, 31):
        executar_ciclo(arm, T0 + timedelta(seconds=s))
    assert len(eventos(arm, "demanda_recorrente_gerada")) == 1  # só a da criação


def test_frequencia_e_segundos_juntos_recusado():
    d = replace(_por_segundos(10), frequencia=Frequencia.SEMANAL)
    with pytest.raises(DemandaInvalida):
        registrar_demanda(ArmazenamentoMemoria(), d, T0, "c")


def test_unica_com_segundos_recusada():
    d = replace(demanda(), frequencia_segundos=10)
    assert d.tipo is Tipo.UNICA
    with pytest.raises(DemandaInvalida):
        registrar_demanda(ArmazenamentoMemoria(), d, T0, "c")


def test_agendador_real_gera_ocorrencias_em_tempo_de_execucao():
    """O laço do agendador de verdade, com relógio real: frequência de 1 s em ~2,5 s."""
    arm = ArmazenamentoMemoria()
    agora = datetime.now(timezone.utc)
    registrar_demanda(arm, _por_segundos(1, criado_em=agora), agora, "c")

    async def rodar():
        tarefa = asyncio.create_task(rodar_agendador(arm, intervalo_s=0.2))
        await asyncio.sleep(2.5)
        tarefa.cancel()
        await asyncio.gather(tarefa, return_exceptions=True)

    asyncio.run(rodar())
    assert len(eventos(arm, "demanda_recorrente_gerada")) >= 3
