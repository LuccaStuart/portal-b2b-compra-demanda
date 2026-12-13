"""Consulta de demandas abertas para o fornecedor (RF-07): /abertas e /abertas/resumo."""
from datetime import timedelta

import pytest

from .helpers import T0
from .test_api import URL, arm, assert_problema, auth, c, criar, segredo  # noqa: F401 (fixtures)

ABERTAS = f"{URL}/abertas"
RESUMO = f"{ABERTAS}/resumo"
CAMPOS = {"demandaId", "produtoId", "unidade", "quantidade", "destino", "prazoDesejado", "tipo",
          "frequencia", "frequenciaSegundos", "criadoEm"}
GOIANIA = {"cidade": "Goiânia", "uf": "GO"}
SAO_PAULO = {"cidade": "São Paulo", "uf": "SP"}


def fornecedor():
    return auth(empresa="forn-1", usuario="usr-forn", perfil="SUPPLIER")


def listar(c, **params):
    r = c.get(ABERTAS, params=params, headers=fornecedor())
    assert r.status_code == 200, r.text
    return r.json()


def ids(pagina):
    return [d["demandaId"] for d in pagina["items"]]


# ---------- acesso ----------

@pytest.mark.parametrize("rota", [ABERTAS, f"{RESUMO}?produtoId=prod-1"])
def test_sem_token_ou_token_invalido_401(c, rota):
    assert_problema(c.get(rota), 401)
    assert_problema(c.get(rota, headers={"Authorization": "Bearer nao-e-um-jwt"}), 401)


@pytest.mark.parametrize("perfil", ["BUYER", "CARRIER", "PLATFORM_ADMIN"])
@pytest.mark.parametrize("rota", [ABERTAS, f"{RESUMO}?produtoId=prod-1"])
def test_outro_escopo_403(c, rota, perfil):
    p = assert_problema(c.get(rota, headers=auth(perfil=perfil)), 403)
    assert p["detail"] == "Escopo SUPPLIER ou TENANT_ADMIN exigido"


def test_administrador_da_empresa_tambem_consulta(c):
    """TENANT_ADMIN cadastra oferta no fornecimentos-service (RN-01 deles): vê o mesmo que o fornecedor."""
    criar(c, auth(empresa="emp-99"), precoMaximo=987.65)
    admin = auth(empresa="emp-12", usuario="usr-admin", perfil="TENANT_ADMIN")
    lista = c.get(ABERTAS, headers=admin)
    resumo = c.get(RESUMO, params={"produtoId": "prod-1"}, headers=admin)
    assert lista.status_code == resumo.status_code == 200
    assert lista.json()["total"] == 1 and set(lista.json()["items"][0]) == CAMPOS
    assert resumo.json()["totalDemandas"] == 1
    for proibido in ("compradorId", "precoMaximo", "criadoPor", "emp-99", "987.65"):
        assert proibido not in lista.text + resumo.text


@pytest.mark.parametrize("perfil", ["SUPPLIER", "TENANT_ADMIN"])
def test_quem_ve_as_abertas_nao_cria_consulta_nem_cancela(c, arm, perfil):
    """O demandaId que aparece em /abertas não abre as rotas do comprador."""
    h = auth(empresa="emp-12", usuario="usr-x", perfil=perfil)  # mesma empresa da demanda, outro escopo
    d = criar(c)
    [demanda_id] = ids(c.get(ABERTAS, headers=h).json())
    assert demanda_id == d["demandaId"]
    assert_problema(c.post(URL, json={"produtoId": "prod-1", "unidade": "L", "quantidade": 1,
                                      "destino": {"cidade": "Goiânia", "uf": "GO"}}, headers=h), 403)
    assert_problema(c.get(URL, headers=h), 403)
    assert_problema(c.get(f"{URL}/{demanda_id}", headers=h), 403)
    assert_problema(c.delete(f"{URL}/{demanda_id}", headers=h), 403)
    assert len(arm.demandas) == 1 and arm.demandas[demanda_id].status.value == "ATIVA"


# ---------- vazamento ----------

def test_nao_expoe_comprador_criador_nem_preco(c):
    """Confere o JSON cru: nem as chaves nem os valores aparecem."""
    criar(c, auth(empresa="empresa-secreta", usuario="usuario-secreto"), precoMaximo=987.65)
    lista = c.get(ABERTAS, headers=fornecedor())
    resumo = c.get(RESUMO, params={"produtoId": "prod-1"}, headers=fornecedor())
    assert set(lista.json()) == {"items", "page", "size", "total"}
    assert set(lista.json()["items"][0]) == CAMPOS
    assert set(lista.json()["items"][0]["destino"]) == {"cidade", "uf"}
    assert set(resumo.json()) == {"produtoId", "unidade", "totalDemandas", "quantidadeTotal", "porUf"}
    for texto in (lista.text, resumo.text):
        for proibido in ("compradorId", "precoMaximo", "criadoPor", "empresaId", "usuarioId",
                         "empresa-secreta", "usuario-secreto", "987.65"):
            assert proibido not in texto


def test_ordenar_por_preco_e_recusado(c):
    """A ordem por precoMaximo revelaria quem paga mais, mesmo sem mostrar o valor."""
    p = assert_problema(c.get(ABERTAS, params={"sort": "precoMaximo,desc"}, headers=fornecedor()), 422)
    assert "precoMaximo" not in p["detail"]


def test_consulta_nao_gera_evento(c, arm):
    criar(c)
    antes = len(arm.outbox)
    listar(c)
    c.get(RESUMO, params={"produtoId": "prod-1"}, headers=fornecedor())
    assert len(arm.outbox) == antes


# ---------- lista ----------

def test_lista_ativas_de_todas_as_empresas(c):
    a = criar(c, auth(empresa="emp-12"))
    b = criar(c, auth(empresa="emp-99"))
    cancelada = criar(c, auth(empresa="emp-99"))
    c.delete(f"{URL}/{cancelada['demandaId']}", headers=auth(empresa="emp-99"))
    pagina = listar(c)
    assert set(ids(pagina)) == {a["demandaId"], b["demandaId"]}
    assert pagina["total"] == 2


def test_filtros(c):
    go = criar(c, produtoId="prod-1", destino=GOIANIA)["demandaId"]
    sp = criar(c, produtoId="prod-1", destino=SAO_PAULO, tipo="RECORRENTE", frequenciaSegundos=10)["demandaId"]
    outro = criar(c, produtoId="prod-2", destino=GOIANIA)["demandaId"]
    assert set(ids(listar(c, produtoId="prod-1"))) == {go, sp}
    assert set(ids(listar(c, uf=" go "))) == {go, outro}  # minúscula e com espaço, como na criação
    assert ids(listar(c, tipo="RECORRENTE")) == [sp]
    assert set(ids(listar(c, tipo="UNICA"))) == {go, outro}
    assert ids(listar(c, produtoId="prod-1", uf="GO", tipo="UNICA")) == [go]
    assert listar(c, produtoId="nao-existe") == {"items": [], "page": 1, "size": 10, "total": 0}


@pytest.mark.parametrize("params", [
    {"uf": "XX"}, {"uf": ""}, {"tipo": "OUTRO"}, {"produtoId": ""}, {"page": 0}, {"size": 0}, {"size": 101},
    {"sort": "compradorId,asc"}, {"sort": "status,asc"}, {"sort": "criadoEm,cima"},
])
def test_parametro_invalido_422(c, params):
    assert_problema(c.get(ABERTAS, params=params, headers=fornecedor()), 422)


def test_paginacao_e_ordenacao(c, arm):
    for i, q in enumerate((30, 10, 20)):
        d = criar(c, quantidade=q)
        arm.demandas[d["demandaId"]].criado_em = T0 + timedelta(minutes=i)  # sem empate de relógio
    padrao = listar(c)
    assert (padrao["page"], padrao["size"], padrao["total"]) == (1, 10, 3)
    assert [d["quantidade"] for d in padrao["items"]] == [20, 10, 30]  # da mais nova para a mais antiga
    p1 = listar(c, sort="quantidade,asc", size=2)
    p2 = listar(c, sort="quantidade,asc", size=2, page=2)
    assert [d["quantidade"] for d in p1["items"] + p2["items"]] == [10, 20, 30]
    assert p2["total"] == 3


# ---------- resumo ----------

def test_resumo_soma_por_uf(c):
    criar(c, auth(empresa="emp-12"), quantidade=100, destino=SAO_PAULO)
    criar(c, auth(empresa="emp-99"), quantidade=50, destino=GOIANIA)
    criar(c, auth(empresa="emp-99"), quantidade=25, destino=GOIANIA)
    criar(c, quantidade=999, produtoId="prod-2")
    cancelada = criar(c, quantidade=999)
    c.delete(f"{URL}/{cancelada['demandaId']}", headers=auth())
    r = c.get(RESUMO, params={"produtoId": "prod-1"}, headers=fornecedor())
    assert r.status_code == 200
    assert r.json() == {
        "produtoId": "prod-1", "unidade": "L", "totalDemandas": 3, "quantidadeTotal": 175,
        "porUf": [{"uf": "GO", "totalDemandas": 2, "quantidadeTotal": 75},
                  {"uf": "SP", "totalDemandas": 1, "quantidadeTotal": 100}]}


def test_resumo_sem_demanda_devolve_zeros(c):
    r = c.get(RESUMO, params={"produtoId": "prod-9"}, headers=fornecedor())
    assert r.status_code == 200
    assert r.json() == {"produtoId": "prod-9", "unidade": None, "totalDemandas": 0,
                        "quantidadeTotal": 0, "porUf": []}


def test_resumo_exige_produto_422(c):
    assert_problema(c.get(RESUMO, headers=fornecedor()), 422)
