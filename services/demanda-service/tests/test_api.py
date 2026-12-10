import logging

import pytest
from fastapi.testclient import TestClient

from demanda.armazenamento import ArmazenamentoMemoria
from demanda.main import app

from .helpers import token_teste, validar_contrato

SEGREDO = "segredo-de-teste-com-pelo-menos-32-bytes!"
URL = "/api/v1/demandas"
PROBLEMA = "application/problem+json"


@pytest.fixture(autouse=True)
def segredo(monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", SEGREDO)


@pytest.fixture
def arm():
    app.state.armazenamento = ArmazenamentoMemoria()
    return app.state.armazenamento


@pytest.fixture
def c(arm):
    return TestClient(app)


def auth(empresa="emp-12", usuario="usr-3", perfil="BUYER", **extra):
    t = token_teste(empresa=empresa, usuario=usuario, escopo=perfil)
    return {"Authorization": f"Bearer {t}", **extra}


def corpo(**mudancas):
    base = {"produtoId": "prod-1", "unidade": "L", "quantidade": 5000, "precoMaximo": 4.8,
            "destino": {"cidade": "Goiânia", "uf": "GO"}}
    base.update(mudancas)
    return base


def criar(c, headers=None, **mudancas):
    r = c.post(URL, json=corpo(**mudancas), headers=headers or auth())
    assert r.status_code == 201, r.text
    return r.json()


def assert_problema(r, status):
    assert r.status_code == status, r.text
    assert r.headers["content-type"].startswith(PROBLEMA)
    p = r.json()
    assert p["status"] == status
    assert {"type", "title", "detail", "instance"} <= set(p)
    return p


# ---------- POST ----------

def test_criar_unica(c, arm):
    r = c.post(URL, json=corpo(prazoDesejado="2026-12-20T12:00:00Z"), headers=auth())
    assert r.status_code == 201
    d = r.json()
    assert r.headers["Location"] == f"{URL}/{d['demandaId']}"
    assert d["compradorId"] == "emp-12"
    assert d["criadoPor"] == {"empresaId": "emp-12", "usuarioId": "usr-3"}
    assert d["status"] == "ATIVA" and d["tipo"] == "UNICA"
    assert d["quantidade"] == 5000 and d["precoMaximo"] == 4.8
    assert d["demandaId"] in arm.demandas
    [evento] = [s.valor for s in arm.outbox]
    assert evento["eventType"] == "demanda_criada"
    validar_contrato(evento)


def test_criar_recorrente_gera_primeira_ocorrencia(c, arm):
    d = criar(c, tipo="RECORRENTE", frequencia="SEMANAL")
    assert d["frequencia"] == "SEMANAL"
    tipos = [s.valor["eventType"] for s in arm.outbox]
    assert tipos == ["demanda_criada", "demanda_recorrente_gerada"]
    for s in arm.outbox:
        validar_contrato(s.valor)


def test_criar_recorrente_em_segundos(c, arm):
    """RF-05.2: frequenciaSegundos na API, na resposta e no evento."""
    d = criar(c, tipo="RECORRENTE", frequenciaSegundos=10)
    assert d["frequenciaSegundos"] == 10 and d["frequencia"] is None
    criada = arm.outbox[0].valor
    assert criada["payload"]["frequenciaSegundos"] == 10
    validar_contrato(criada)


@pytest.mark.parametrize("mudanca", [
    {"tipo": "RECORRENTE", "frequencia": "SEMANAL", "frequenciaSegundos": 10},  # os dois
    {"tipo": "UNICA", "frequenciaSegundos": 10},
    {"tipo": "RECORRENTE", "frequenciaSegundos": 0},
    {"tipo": "RECORRENTE", "frequenciaSegundos": "10"},   # texto não vale
    {"tipo": "RECORRENTE", "frequenciaSegundos": 2.5},
])
def test_frequencia_segundos_invalida_422(c, arm, mudanca):
    assert_problema(c.post(URL, json=corpo(**mudanca), headers=auth()), 422)
    assert arm.demandas == {}


@pytest.mark.parametrize("mudanca", [
    {"tipo": "RECORRENTE"},                       # sem frequencia
    {"tipo": "UNICA", "frequencia": "SEMANAL"},   # unica com frequencia
    {"unidade": "M3"},
    {"quantidade": 0},
    {"precoMaximo": -1},
    {"destino": {"cidade": "  ", "uf": "GO"}},
    {"destino": {"cidade": "Goiânia", "uf": "XX"}},
    {"produtoId": ""},
])
def test_criar_invalido_422(c, arm, mudanca):
    p = assert_problema(c.post(URL, json=corpo(**mudanca), headers=auth()), 422)
    assert p["errors"]
    assert arm.demandas == {} and arm.outbox == []


def test_compradorId_no_corpo_e_recusado(c, arm):
    p = assert_problema(c.post(URL, json=corpo(compradorId="emp-99"), headers=auth()), 422)
    assert any("compradorId" in e["campo"] for e in p["errors"])
    assert arm.demandas == {}


@pytest.mark.parametrize("campo,valor", [
    ("quantidade", 10.123), ("quantidade", "10.001"), ("precoMaximo", 4.999),
])
def test_mais_de_duas_casas_decimais_recusado(c, arm, campo, valor):
    p = assert_problema(c.post(URL, json=corpo(**{campo: valor}), headers=auth()), 422)
    assert any(campo in e["campo"] for e in p["errors"])
    assert arm.demandas == {} and arm.outbox == []  # recusado antes de gravar e publicar


@pytest.mark.parametrize("campo,valor", [("precoMaximo", 4.5), ("precoMaximo", None)])
def test_duas_casas_ou_menos_aceito(c, campo, valor):
    criar(c, **{campo: valor})


@pytest.mark.parametrize("valor", [10.12, "10.10", 10.5])
def test_quantidade_fracionada_recusada(c, arm, valor):
    # Banco (DR-BD-002): quantidade_desejada é INT. Fração é recusada antes de gravar.
    p = assert_problema(c.post(URL, json=corpo(quantidade=valor), headers=auth()), 422)
    assert any("quantidade" in e["campo"] for e in p["errors"])
    assert arm.demandas == {} and arm.outbox == []


def test_uf_e_cidade_limpas(c, arm):
    d = criar(c, destino={"cidade": "  Goiânia ", "uf": " go "})
    assert d["destino"] == {"cidade": "Goiânia", "uf": "GO"}
    assert arm.demandas[d["demandaId"]].destino == {"cidade": "Goiânia", "uf": "GO"}


def test_produto_excluido_422(c, arm):
    from datetime import datetime, timezone
    arm.marcar_produto_excluido("prod-1", datetime.now(timezone.utc))
    assert_problema(c.post(URL, json=corpo(), headers=auth()), 422)


# ---------- autenticação e perfil ----------

@pytest.mark.parametrize("metodo,rota", [
    ("post", URL), ("get", URL), ("get", f"{URL}/x"), ("delete", f"{URL}/x"),
])
def test_sem_token_401(c, metodo, rota):
    kwargs = {"json": corpo()} if metodo == "post" else {}
    r = getattr(c, metodo)(rota, **kwargs)
    assert_problema(r, 401)
    assert r.headers["WWW-Authenticate"] == "Bearer"


@pytest.mark.parametrize("metodo,rota", [
    ("post", URL), ("get", URL), ("get", f"{URL}/x"), ("delete", f"{URL}/x"),
])
def test_perfil_diferente_de_comprador_403(c, arm, metodo, rota):
    kwargs = {"json": corpo()} if metodo == "post" else {}
    r = getattr(c, metodo)(rota, headers=auth(perfil="SUPPLIER"), **kwargs)
    assert_problema(r, 403)
    assert arm.demandas == {}


# ---------- GET {id} ----------

def test_consultar(c):
    d = criar(c)
    r = c.get(f"{URL}/{d['demandaId']}", headers=auth())
    assert r.status_code == 200
    assert r.json() == d


def test_consultar_inexistente_404(c):
    assert_problema(c.get(f"{URL}/nao-existe", headers=auth()), 404)


def test_consultar_de_outro_comprador_404(c):
    d = criar(c)
    assert_problema(c.get(f"{URL}/{d['demandaId']}", headers=auth(empresa="emp-99")), 404)


# ---------- DELETE ----------

def test_cancelar(c, arm):
    d = criar(c)
    r = c.delete(f"{URL}/{d['demandaId']}", headers=auth(usuario="usr-7"))
    assert r.status_code == 204 and r.content == b""
    salvo = c.get(f"{URL}/{d['demandaId']}", headers=auth()).json()
    assert salvo["status"] == "CANCELADA" and salvo["canceladaEm"]
    cancelado = arm.outbox[-1].valor
    assert cancelado["eventType"] == "demanda_cancelada"
    assert cancelado["payload"]["canceladoPor"] == {"empresaId": "emp-12", "usuarioId": "usr-7"}
    validar_contrato(cancelado)


def test_cancelar_de_novo_e_idempotente(c, arm):
    d = criar(c)
    c.delete(f"{URL}/{d['demandaId']}", headers=auth())
    eventos = len(arm.outbox)
    assert c.delete(f"{URL}/{d['demandaId']}", headers=auth()).status_code == 204
    assert len(arm.outbox) == eventos  # nenhum evento novo


def test_so_o_dono_cancela(c, arm):
    d = criar(c)
    assert_problema(c.delete(f"{URL}/{d['demandaId']}", headers=auth(empresa="emp-99")), 404)
    assert arm.demandas[d["demandaId"]].status.value == "ATIVA"


def test_cancelar_inexistente_404(c):
    assert_problema(c.delete(f"{URL}/nao-existe", headers=auth()), 404)


# ---------- GET listagem e paginação ----------

def test_listar_so_as_do_comprador_com_paginacao(c):
    ids = [criar(c)["demandaId"] for _ in range(3)]
    criar(c, headers=auth(empresa="emp-99"))

    p1 = c.get(f"{URL}?page=1&size=2", headers=auth()).json()
    p2 = c.get(f"{URL}?page=2&size=2", headers=auth()).json()
    assert (p1["page"], p1["size"], p1["total"]) == (1, 2, 3)
    assert len(p1["items"]) == 2 and len(p2["items"]) == 1
    vistos = [d["demandaId"] for d in p1["items"] + p2["items"]]
    assert sorted(vistos) == sorted(ids)
    assert all(d["compradorId"] == "emp-12" for d in p1["items"] + p2["items"])


def test_listar_padrao_page_1_size_10(c):
    r = c.get(URL, headers=auth())
    assert r.json() == {"items": [], "page": 1, "size": 10, "total": 0}


@pytest.mark.parametrize("query", ["size=101", "size=0", "page=0", "page=abc"])
def test_paginacao_invalida_422(c, query):
    p = assert_problema(c.get(f"{URL}?{query}", headers=auth()), 422)
    assert p["errors"]


def test_size_100_aceito(c):
    assert c.get(f"{URL}?size=100", headers=auth()).status_code == 200


# ---------- RFC 7807 em rotas desconhecidas ----------

def test_rota_inexistente_vira_problema(c):
    assert_problema(c.get("/nao-existe"), 404)


# ---------- X-Correlation-Id ----------

def test_correlation_id_recebido_vai_para_resposta_evento_e_problema(c, arm):
    cid = "abc-123"
    r = c.post(URL, json=corpo(), headers=auth(**{"X-Correlation-Id": cid}))
    assert r.headers["X-Correlation-Id"] == cid
    assert arm.outbox[0].valor["correlationId"] == cid

    r = c.get(f"{URL}/nao-existe", headers=auth(**{"X-Correlation-Id": cid}))
    assert r.json()["correlationId"] == cid


def test_correlation_id_gerado_quando_ausente_ou_invalido(c, arm):
    r = c.post(URL, json=corpo(), headers=auth())
    gerado = r.headers["X-Correlation-Id"]
    assert gerado and arm.outbox[0].valor["correlationId"] == gerado

    r = c.get(URL, headers=auth(**{"X-Correlation-Id": "linha\tfalsa no log"}))
    assert r.headers["X-Correlation-Id"] != "linha\tfalsa no log"


def test_correlation_id_nos_logs(c, caplog):
    with caplog.at_level(logging.INFO):
        c.post(URL, json=corpo(), headers=auth(**{"X-Correlation-Id": "cid-log-1"}))
    registros = [r for r in caplog.records if r.name.startswith("demanda")]
    assert registros and all(r.correlation_id == "cid-log-1" for r in registros)


# ---------- /metrics ----------

def test_metrics_prometheus(c):
    criar(c)
    c.get(f"{URL}/abc", headers=auth())
    r = c.get("/metrics")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/plain")
    texto = r.text
    from prometheus_client.parser import text_string_to_metric_families
    amostras = [(s.name, s.labels) for f in text_string_to_metric_families(texto) for s in f.samples]
    assert ("http_requests_total", {"service": "demanda-service", "method": "POST",
                                    "path": "/api/v1/demandas", "status_code": "201"}) in amostras
    # rótulo com o template, não com o id concreto
    assert ("http_requests_total", {"service": "demanda-service", "method": "GET",
                                    "path": "/api/v1/demandas/{demanda_id}", "status_code": "404"}) in amostras
    assert not any(l.get("path") == "/metrics" for _, l in amostras)
    assert 'demandas_criadas_total{tipo="UNICA"}' in texto
    assert "http_request_duration_seconds_bucket" in texto


# ---------- ordenação (CT-A05) ----------

def test_ordenacao_por_campo_asc_e_desc(c):
    for q in (30, 10, 20):
        criar(c, quantidade=q)
    asc = c.get(f"{URL}?sort=quantidade,asc", headers=auth()).json()["items"]
    assert [d["quantidade"] for d in asc] == [10, 20, 30]
    desc = c.get(f"{URL}?sort=quantidade,desc&size=2", headers=auth()).json()
    assert [d["quantidade"] for d in desc["items"]] == [30, 20] and desc["total"] == 3


def test_ordenacao_padrao_e_mais_nova_primeiro(c):
    a, b = criar(c), criar(c)
    ids = [d["demandaId"] for d in c.get(URL, headers=auth()).json()["items"]]
    assert ids.index(b["demandaId"]) < ids.index(a["demandaId"])


def test_ordenacao_com_nulos_no_fim(c):
    criar(c, precoMaximo=None)
    criar(c, precoMaximo=9.5)
    criar(c, precoMaximo=2.0)
    precos = [d["precoMaximo"] for d in c.get(f"{URL}?sort=precoMaximo,desc", headers=auth()).json()["items"]]
    assert precos == [9.5, 2.0, None]


@pytest.mark.parametrize("sort", ["senha,asc", "quantidade,cima", "quantidade,asc,extra", ""])
def test_ordenacao_invalida_422(c, sort):
    assert_problema(c.get(f"{URL}?sort={sort}", headers=auth()), 422)


def test_erro_500_devolve_correlation_id_e_loga_com_ele(arm, monkeypatch, caplog):
    """Issue #38: o 500 da AWS saía sem correlationId, e o log do erro também, sem como achar no
    CloudWatch. Simula o banco falhando no GET (como a coluna inexistente no RDS)."""
    def falha(_empresa_id):
        raise RuntimeError('column x.unidade does not exist')
    monkeypatch.setattr(arm, "listar_demandas_do_comprador", falha)
    c = TestClient(app, raise_server_exceptions=False)
    with caplog.at_level(logging.ERROR, logger="demanda.problemas"):
        r = c.get(URL, headers=auth(**{"X-Correlation-ID": "qa-38-abc"}))
    assert r.status_code == 500
    assert r.headers["content-type"].startswith(PROBLEMA)
    assert r.json()["correlationId"] == "qa-38-abc"
    assert r.json()["detail"] == "Erro interno"  # sem vazar a mensagem do banco
    assert r.headers["x-correlation-id"] == "qa-38-abc"
    erros = [x for x in caplog.records if x.levelno == logging.ERROR]
    assert erros and erros[0].correlation_id == "qa-38-abc" and erros[0].exc_info


def test_erro_500_sem_cabecalho_gera_correlation_id(arm, monkeypatch):
    monkeypatch.setattr(arm, "listar_demandas_do_comprador", lambda _e: 1 / 0)
    r = TestClient(app, raise_server_exceptions=False).get(URL, headers=auth())
    assert r.status_code == 500
    assert r.json()["correlationId"] and r.json()["correlationId"] == r.headers["x-correlation-id"]
