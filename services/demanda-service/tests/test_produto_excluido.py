import pytest

from demanda.armazenamento import ArmazenamentoMemoria
from demanda.demandas import ProdutoIndisponivel, registrar_demanda
from demanda.dominio import Status
from demanda.produtos import EventoInvalido, tratar_produto_excluido
from demanda.recorrencia import executar_ciclo
from datetime import timedelta
from tests.helpers import T0, demanda, eventos, validar_contrato


def _evento(produto_id="prod-1", event_id="evt-1"):
    return {
        "eventId": event_id, "eventType": "produto_excluido", "eventVersion": "1.0",
        "timestamp": "2026-11-12T10:00:00.000Z", "source": "produto-service",
        "correlationId": "corr-prod", "aggregateId": produto_id,
        "payload": {"produtoId": produto_id},
    }


def _arm_com(*demandas):
    arm = ArmazenamentoMemoria()
    for d in demandas:
        registrar_demanda(arm, d, T0, "c")
    arm.outbox.clear()
    return arm


def test_cancela_demandas_do_produto_e_publica_demanda_cancelada():
    arm = _arm_com(demanda("dem-1"), demanda("dem-2"), demanda("dem-3", produto_id="prod-9"))

    assert tratar_produto_excluido(arm, _evento(), T0) == 2

    cancelados = eventos(arm, "demanda_cancelada")
    assert sorted(e["payload"]["demandaId"] for e in cancelados) == ["dem-1", "dem-2"]
    for e in cancelados:
        validar_contrato(e)
        assert e["payload"]["motivo"] == "PRODUTO_EXCLUIDO"
        assert e["correlationId"] == "corr-prod"
    assert arm.demandas["dem-3"].status is Status.ATIVA


def test_recusa_novas_demandas_do_produto_excluido():
    arm = _arm_com()
    tratar_produto_excluido(arm, _evento(), T0)  # nenhuma demanda existente
    with pytest.raises(ProdutoIndisponivel):
        registrar_demanda(arm, demanda("dem-7"), T0, "c")
    registrar_demanda(arm, demanda("dem-8", produto_id="prod-2"), T0, "c")  # outro produto segue ok


def test_evento_repetido_nao_publica_de_novo():
    arm = _arm_com(demanda("dem-1"))
    assert tratar_produto_excluido(arm, _evento(), T0) == 1
    assert tratar_produto_excluido(arm, _evento(), T0) == 0
    assert len(eventos(arm, "demanda_cancelada")) == 1


def test_demanda_ja_cancelada_nao_gera_evento():
    arm = _arm_com(demanda("dem-1"))
    tratar_produto_excluido(arm, _evento(event_id="evt-1"), T0)
    assert tratar_produto_excluido(arm, _evento(event_id="evt-2"), T0) == 0
    assert len(eventos(arm, "demanda_cancelada")) == 1


def test_recorrente_do_produto_para_de_gerar():
    arm = _arm_com(demanda("dem-1", recorrente=True))
    tratar_produto_excluido(arm, _evento(), T0)
    assert executar_ciclo(arm, T0 + timedelta(days=30)) == 0
    assert eventos(arm, "demanda_recorrente_gerada") == []


def test_usa_aggregate_id_quando_payload_nao_traz_produto():
    arm = _arm_com(demanda("dem-1"))
    evento = _evento()
    evento["payload"] = {}
    assert tratar_produto_excluido(arm, evento, T0) == 1


@pytest.mark.parametrize("quebra", [
    lambda e: e.update(eventType="produto_cadastrado"),  # tipo que este serviço não consome
    lambda e: e.pop("eventId"),
    lambda e: e.update(payload={}, aggregateId=""),
])
def test_evento_invalido_e_recusado_sem_efeito(quebra):
    arm = _arm_com(demanda("dem-1"))
    evento = _evento()
    quebra(evento)
    with pytest.raises(EventoInvalido):
        tratar_produto_excluido(arm, evento, T0)
    assert arm.demandas["dem-1"].status is Status.ATIVA and arm.outbox == []
