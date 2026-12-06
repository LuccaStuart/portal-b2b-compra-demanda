"""Issue #14: produto_cadastrado / produto_atualizado alimentam produto_referencia."""
import json

import pytest

from demanda.armazenamento import ArmazenamentoMemoria
from demanda.consumidor import tratar_mensagem
from demanda.demandas import ProdutoIndisponivel, UnidadeIncompativel, registrar_demanda
from demanda.produtos import EventoInvalido, tratar_produto_cadastrado, tratar_produto_excluido
from tests.helpers import T0, demanda


def _evento(tipo="produto_cadastrado", produto_id="prod-1", event_id="evt-1",
            timestamp="2026-11-12T10:00:00.000Z", **payload):
    return {
        "eventId": event_id, "eventType": tipo, "eventVersion": "1.0", "timestamp": timestamp,
        "source": "produto-service", "correlationId": "corr-prod", "aggregateId": produto_id,
        "payload": {"produtoId": produto_id, "nome": "Diesel S10", "unidade": "L", **payload},
    }


def test_preenche_produto_referencia():
    arm = ArmazenamentoMemoria()
    assert tratar_produto_cadastrado(arm, _evento()) is True
    ref = arm.produtos_referencia["prod-1"]
    assert (ref.nome, ref.unidade, ref.ativo) == ("Diesel S10", "L", True)


def test_evento_repetido_ignorado():
    arm = ArmazenamentoMemoria()
    tratar_produto_cadastrado(arm, _evento())
    assert tratar_produto_cadastrado(arm, _evento(nome="Outro nome")) is False
    assert arm.produtos_referencia["prod-1"].nome == "Diesel S10"


def test_atualizacao_mais_nova_aplica_e_mais_antiga_descarta():
    arm = ArmazenamentoMemoria()
    tratar_produto_cadastrado(arm, _evento())
    assert tratar_produto_cadastrado(arm, _evento(
        "produto_atualizado", event_id="evt-2", timestamp="2026-11-13T10:00:00Z", unidade="KG")) is True
    assert arm.produtos_referencia["prod-1"].unidade == "KG"
    # Chega atrasado um evento de antes: não pode desfazer a atualização.
    assert tratar_produto_cadastrado(arm, _evento(
        "produto_atualizado", event_id="evt-3", timestamp="2026-11-12T12:00:00Z", unidade="TON")) is False
    assert arm.produtos_referencia["prod-1"].unidade == "KG"


def test_unidade_diferente_da_do_produto_recusa_demanda():
    arm = ArmazenamentoMemoria()
    tratar_produto_cadastrado(arm, _evento(unidade="KG"))
    with pytest.raises(UnidadeIncompativel):
        registrar_demanda(arm, demanda("dem-1"), T0, "c")  # a demanda de teste é em L
    assert arm.demandas == {}


def test_unidade_igual_aceita():
    arm = ArmazenamentoMemoria()
    tratar_produto_cadastrado(arm, _evento(unidade="l"))
    registrar_demanda(arm, demanda("dem-1"), T0, "c")
    assert "dem-1" in arm.demandas


@pytest.mark.parametrize("campo", ["unidadeMedida", "unidadePadrao"])
def test_aceita_variantes_do_nome_do_campo_unidade(campo):
    arm = ArmazenamentoMemoria()
    ev = _evento()
    del ev["payload"]["unidade"]
    ev["payload"][campo] = "KG"
    tratar_produto_cadastrado(arm, ev)
    assert arm.unidade_do_produto("prod-1") == "KG"


def test_sem_unidade_nao_restringe():
    arm = ArmazenamentoMemoria()
    ev = _evento()
    del ev["payload"]["unidade"]
    tratar_produto_cadastrado(arm, ev)
    registrar_demanda(arm, demanda("dem-1"), T0, "c")


def test_produto_excluido_desativa_e_cadastrado_atrasado_nao_reativa():
    arm = ArmazenamentoMemoria()
    tratar_produto_cadastrado(arm, _evento())
    tratar_produto_excluido(arm, {**_evento("produto_excluido", event_id="evt-x"),
                                  "payload": {"produtoId": "prod-1"}}, T0)
    assert arm.produtos_referencia["prod-1"].ativo is False
    tratar_produto_cadastrado(arm, _evento("produto_atualizado", event_id="evt-4",
                                           timestamp="2026-12-01T00:00:00Z"))
    assert arm.produtos_referencia["prod-1"].ativo is False
    with pytest.raises(ProdutoIndisponivel):
        registrar_demanda(arm, demanda("dem-1"), T0, "c")


def test_produto_id_pelo_aggregate_id():
    arm = ArmazenamentoMemoria()
    ev = _evento(produto_id="prod-7")
    del ev["payload"]["produtoId"]
    tratar_produto_cadastrado(arm, ev)
    assert "prod-7" in arm.produtos_referencia


@pytest.mark.parametrize("estragar", [
    lambda e: e.update(eventType="pedido_criado"),
    lambda e: e.pop("eventId"),
    lambda e: e.update(timestamp="ontem"),
    lambda e: e.pop("timestamp"),
])
def test_evento_malformado_recusado(estragar):
    ev = _evento()
    estragar(ev)
    with pytest.raises(EventoInvalido):
        tratar_produto_cadastrado(ArmazenamentoMemoria(), ev)


def test_falha_no_meio_desfaz_a_marcacao_de_processado(monkeypatch):
    arm = ArmazenamentoMemoria()

    def explode(*a, **k):
        raise RuntimeError("banco caiu")

    monkeypatch.setattr(arm, "salvar_produto_referencia", explode)
    with pytest.raises(RuntimeError):
        tratar_produto_cadastrado(arm, _evento())
    assert arm.eventos_processados == set()  # reentregue depois, será processado


def test_consumidor_despacha_pelo_topico():
    arm = ArmazenamentoMemoria()
    tratar_mensagem(arm, "produto_cadastrado", json.dumps(_evento()).encode())
    assert "prod-1" in arm.produtos_referencia
    with pytest.raises(EventoInvalido):
        tratar_mensagem(arm, "topico_estranho", json.dumps(_evento(event_id="e9")).encode())
    with pytest.raises(ValueError):
        tratar_mensagem(arm, "produto_cadastrado", b"{nao e json")
