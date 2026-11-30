import copy
import json
import uuid
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker

CONTRATOS = Path(__file__).resolve().parents[3] / "comum" / "contratos"
UFS = ["AC", "AL", "AP", "AM", "BA", "CE", "DF", "ES", "GO", "MA", "MT", "MS", "MG", "PA",
       "PB", "PR", "PE", "PI", "RJ", "RN", "RS", "RO", "RR", "SC", "SP", "SE", "TO"]


def _evento(tipo):
    base = {"eventId": str(uuid.uuid4()), "eventType": tipo, "eventVersion": "1.0",
            "timestamp": "2026-11-10T15:00:00.000Z", "source": "demanda-service",
            "correlationId": "e5f4d3c2b1a09f8e7d6c5b4a39281706", "aggregateId": "dem-1"}
    comum = {"demandaId": "dem-1", "compradorId": "emp-12", "produtoId": "prod-1", "unidade": "L",
             "quantidade": 5000, "precoMaximo": 4.8, "destino": {"cidade": "Goiânia", "uf": "GO"},
             "prazoDesejado": None}
    if tipo == "demanda_criada":
        comum.update(tipo="UNICA", frequencia=None, criadoPor={"empresaId": "emp-12", "usuarioId": "usr-3"},
                     criadoEm="2026-11-10T15:00:00.000Z")
    else:
        comum.update(ocorrenciaId=str(uuid.uuid4()), geradoEm="2026-11-10T15:00:00.000Z",
                     proximaOcorrenciaEm=None)
    base["payload"] = comum
    return base


def _erros(evento):
    schema = json.loads((CONTRATOS / f"{evento['eventType']}.schema.json").read_text(encoding="utf-8"))
    return list(Draft202012Validator(schema, format_checker=FormatChecker()).iter_errors(evento))


TIPOS = ["demanda_criada", "demanda_recorrente_gerada"]


def _com(tipo, **mudancas):
    e = copy.deepcopy(_evento(tipo))
    for caminho, valor in mudancas.items():
        alvo = e
        *pai, folha = caminho.split("__")
        for p in pai:
            alvo = alvo[p]
        alvo[folha] = valor
    return e


@pytest.mark.parametrize("tipo", TIPOS)
def test_evento_base_valido(tipo):
    assert _erros(_evento(tipo)) == []


@pytest.mark.parametrize("tipo", TIPOS)
@pytest.mark.parametrize("preco", [0, -1])
def test_preco_maximo_deve_ser_maior_que_zero(tipo, preco):
    assert _erros(_com(tipo, payload__precoMaximo=preco))


@pytest.mark.parametrize("tipo", TIPOS)
def test_preco_maximo_nulo_continua_valido(tipo):
    assert _erros(_com(tipo, payload__precoMaximo=None)) == []


@pytest.mark.parametrize("tipo", TIPOS)
@pytest.mark.parametrize("uf", UFS)
def test_27_ufs_validas(tipo, uf):
    e = _evento(tipo)
    e["payload"]["destino"]["uf"] = uf
    assert _erros(e) == []


@pytest.mark.parametrize("tipo", TIPOS)
@pytest.mark.parametrize("uf", ["XX", "go", "G", "GOO", ""])
def test_uf_invalida_recusada(tipo, uf):
    e = _evento(tipo)
    e["payload"]["destino"]["uf"] = uf
    assert _erros(e)


@pytest.mark.parametrize("tipo", TIPOS)
def test_cidade_de_1_a_255(tipo):
    for cidade, ok in [("A", True), ("A" * 255, True), ("", False), ("A" * 256, False)]:
        e = _evento(tipo)
        e["payload"]["destino"]["cidade"] = cidade
        assert (_erros(e) == []) is ok, len(cidade)


@pytest.mark.parametrize("tipo", TIPOS)
@pytest.mark.parametrize("campo", ["demandaId", "compradorId", "produtoId"])
def test_ids_do_payload_de_1_a_64(tipo, campo):
    assert _erros(_com(tipo, **{f"payload__{campo}": "x" * 64})) == []
    assert _erros(_com(tipo, **{f"payload__{campo}": "x" * 65}))
    assert _erros(_com(tipo, **{f"payload__{campo}": ""}))


def test_ocorrencia_id_de_1_a_64():
    assert _erros(_com("demanda_recorrente_gerada", payload__ocorrenciaId="x" * 64)) == []
    assert _erros(_com("demanda_recorrente_gerada", payload__ocorrenciaId="x" * 65))
    assert _erros(_com("demanda_recorrente_gerada", payload__ocorrenciaId=""))


def _cancelada():
    e = _evento("demanda_criada")
    e["eventType"] = "demanda_cancelada"
    e["payload"] = {"demandaId": "dem-1", "compradorId": "emp-12", "motivo": None,
                    "canceladoEm": "2026-11-10T15:00:00.000Z",
                    "canceladoPor": {"empresaId": "emp-12", "usuarioId": "usr-3"}}
    return e


def test_cancelada_valida_e_ids_de_1_a_64():
    assert _erros(_cancelada()) == []
    for campo in ["demandaId", "compradorId"]:
        for valor, ok in [("x" * 64, True), ("x" * 65, False), ("", False)]:
            e = _cancelada()
            e["payload"][campo] = valor
            assert (_erros(e) == []) is ok, (campo, len(valor))
