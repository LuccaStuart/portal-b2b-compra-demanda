import uuid
from datetime import datetime, timedelta, timezone

import pytest

from demanda.armazenamento import ArmazenamentoMemoria
from demanda.demandas import ProdutoIndisponivel, cancelar_demanda, registrar_demanda
from demanda.dominio import Frequencia, id_ocorrencia, instante_do_slot
from demanda.recorrencia import executar_ciclo
from tests.helpers import T0, demanda, eventos, validar_contrato

SEMANA = timedelta(days=7)


def _criar(arm, **kw):
    d = demanda(recorrente=True, **kw)
    registrar_demanda(arm, d, T0, "corr-1")
    return d


def test_criar_recorrente_publica_primeira_ocorrencia():
    arm = ArmazenamentoMemoria()
    d = _criar(arm)

    assert [s.topico for s in arm.outbox] == ["demanda_criada", "demanda_recorrente_gerada"]
    ocorrencia = eventos(arm, "demanda_recorrente_gerada")[0]
    validar_contrato(ocorrencia)
    assert ocorrencia["aggregateId"] == "dem-1"
    assert ocorrencia["payload"]["ocorrenciaId"] == id_ocorrencia("dem-1", 0)
    assert ocorrencia["payload"]["geradoEm"] == "2026-11-10T15:00:00.000Z"
    assert ocorrencia["payload"]["proximaOcorrenciaEm"] == "2026-11-17T15:00:00.000Z"
    assert d.proximo_slot == 1


def test_criar_unica_nao_gera_ocorrencia():
    arm = ArmazenamentoMemoria()
    registrar_demanda(arm, demanda(), T0, "corr-1")
    assert [s.topico for s in arm.outbox] == ["demanda_criada"]


def test_agendador_gera_na_data_e_cada_ocorrencia_tem_uuid_proprio():
    arm = ArmazenamentoMemoria()
    _criar(arm)

    assert executar_ciclo(arm, T0 + SEMANA - timedelta(seconds=1)) == 0  # ainda não venceu
    assert executar_ciclo(arm, T0 + SEMANA) == 1
    assert executar_ciclo(arm, T0 + 2 * SEMANA) == 1

    gerados = eventos(arm, "demanda_recorrente_gerada")
    assert len(gerados) == 3
    for e in gerados:
        validar_contrato(e)
    ids = [e["payload"]["ocorrenciaId"] for e in gerados]
    assert len(set(ids)) == 3
    assert all(str(uuid.UUID(i)) == i for i in ids)
    assert len({e["eventId"] for e in gerados}) == 3


def test_mesmo_instante_nao_gera_duas_vezes():
    arm = ArmazenamentoMemoria()
    _criar(arm)
    assert executar_ciclo(arm, T0 + SEMANA) == 1
    assert executar_ciclo(arm, T0 + SEMANA) == 0
    assert len(eventos(arm, "demanda_recorrente_gerada")) == 2


def test_ocorrencia_id_e_estavel_para_o_mesmo_slot():
    assert id_ocorrencia("dem-1", 3) == id_ocorrencia("dem-1", 3)
    assert id_ocorrencia("dem-1", 3) != id_ocorrencia("dem-1", 4)
    assert id_ocorrencia("dem-1", 3) != id_ocorrencia("dem-2", 3)


def test_cancelar_modelo_para_o_agendador():
    arm = ArmazenamentoMemoria()
    d = _criar(arm)
    executar_ciclo(arm, T0 + SEMANA)
    antes = len(eventos(arm, "demanda_recorrente_gerada"))

    assert cancelar_demanda(arm, "dem-1", T0 + SEMANA, "corr-2") is True
    assert d.proximo_slot is None
    assert executar_ciclo(arm, T0 + 10 * SEMANA) == 0
    assert len(eventos(arm, "demanda_recorrente_gerada")) == antes

    cancelamentos = eventos(arm, "demanda_cancelada")
    assert len(cancelamentos) == 1
    validar_contrato(cancelamentos[0])


def test_cancelar_duas_vezes_nao_republica():
    arm = ArmazenamentoMemoria()
    _criar(arm)
    assert cancelar_demanda(arm, "dem-1", T0, "c") is True
    assert cancelar_demanda(arm, "dem-1", T0, "c") is False
    assert len(eventos(arm, "demanda_cancelada")) == 1


def test_servico_parado_gera_uma_ocorrencia_e_pula_para_o_futuro():
    arm = ArmazenamentoMemoria()
    d = _criar(arm)
    agora = T0 + 3 * SEMANA + timedelta(days=2)

    assert executar_ciclo(arm, agora) == 1
    assert instante_do_slot(d.criado_em, d.frequencia, d.proximo_slot) == T0 + 4 * SEMANA
    assert executar_ciclo(arm, agora) == 0


def test_mensal_nao_deriva_o_dia():
    inicio = datetime(2026, 1, 31, 12, 0, tzinfo=timezone.utc)
    dias = [instante_do_slot(inicio, Frequencia.MENSAL, k).day for k in range(4)]
    assert dias == [31, 28, 31, 30]


def test_produto_excluido_recusa_e_nao_grava_nada():
    arm = ArmazenamentoMemoria()
    arm.marcar_produto_excluido("prod-1", T0)
    with pytest.raises(ProdutoIndisponivel):
        registrar_demanda(arm, demanda(recorrente=True), T0, "c")
    assert arm.demandas == {} and arm.outbox == [] and arm.ocorrencias == set()


def test_falha_na_transacao_desfaz_demanda_ocorrencia_e_outbox():
    arm = ArmazenamentoMemoria()
    with pytest.raises(RuntimeError):
        with arm.transacao():
            registrar_demanda(arm, demanda(recorrente=True), T0, "c")
            raise RuntimeError("falha depois de gravar")
    assert arm.demandas == {} and arm.outbox == [] and arm.ocorrencias == set()
