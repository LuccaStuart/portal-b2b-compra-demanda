import time

import jwt
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from demanda.auth import Usuario, exigir_comprador, usuario_atual

SEGREDO = "segredo-de-teste-com-pelo-menos-32-bytes!"


@pytest.fixture(autouse=True)
def segredo(monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", SEGREDO)


@pytest.fixture
def client():
    app = FastAPI()

    @app.get("/logado")
    def logado(u: Usuario = Depends(usuario_atual)):
        return {"usuario": u.usuario_id, "empresa": u.empresa_id, "perfil": u.perfil}

    @app.get("/comprador")
    def comprador(u: Usuario = Depends(exigir_comprador)):
        return {"empresa": u.empresa_id}

    return TestClient(app)


def token(segredo=SEGREDO, alg="HS256", **claims):
    base = {"sub": "usr-3", "empresa_id": "emp-12", "perfil": "comprador", "exp": int(time.time()) + 300}
    base.update(claims)
    base = {k: v for k, v in base.items() if v is not None}
    return jwt.encode(base, segredo, algorithm=alg)


def h(t):
    return {"Authorization": f"Bearer {t}"}


def test_token_valido_entrega_empresa_e_usuario(client):
    r = client.get("/logado", headers=h(token()))
    assert r.status_code == 200
    assert r.json() == {"usuario": "usr-3", "empresa": "emp-12", "perfil": "comprador"}


def test_sem_header_401(client):
    r = client.get("/logado")
    assert r.status_code == 401
    assert r.headers["www-authenticate"] == "Bearer"


def test_assinatura_errada_401(client):
    assert client.get("/logado", headers=h(token(segredo="outro-segredo-qualquer-com-32-bytes-ok"))).status_code == 401


def test_token_expirado_401(client):
    assert client.get("/logado", headers=h(token(exp=int(time.time()) - 10))).status_code == 401


def test_lixo_no_lugar_do_token_401(client):
    assert client.get("/logado", headers=h("isto-nao-e-jwt")).status_code == 401


def test_algoritmo_none_recusado(client):
    t = jwt.encode({"sub": "usr-3", "empresa_id": "emp-12", "perfil": "comprador"}, None, algorithm="none")
    assert client.get("/logado", headers=h(t)).status_code == 401


def test_outro_algoritmo_hmac_recusado(client):
    assert client.get("/logado", headers=h(token(alg="HS512"))).status_code == 401


@pytest.mark.parametrize("faltando", ["sub", "empresa_id", "perfil"])
def test_claim_ausente_401(client, faltando):
    assert client.get("/logado", headers=h(token(**{faltando: None}))).status_code == 401


def test_claim_vazia_401(client):
    assert client.get("/logado", headers=h(token(empresa_id="  "))).status_code == 401


def test_perfil_comprador_passa(client):
    r = client.get("/comprador", headers=h(token()))
    assert r.status_code == 200 and r.json() == {"empresa": "emp-12"}


def test_perfil_diferente_de_comprador_403(client):
    assert client.get("/comprador", headers=h(token(perfil="fornecedor"))).status_code == 403


def test_comprador_sem_token_continua_401_e_nao_403(client):
    assert client.get("/comprador").status_code == 401


def test_segredo_nao_configurado_500(client, monkeypatch):
    monkeypatch.delenv("JWT_SECRET_KEY")
    assert client.get("/logado", headers=h(token())).status_code == 500
