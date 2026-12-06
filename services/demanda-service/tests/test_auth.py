"""Dependências FastAPI de autenticação: códigos HTTP (a validação do token está em test_identidade.py)."""
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from demanda.auth import Usuario, exigir_comprador, usuario_atual

from .helpers import token_teste
from .jwks_fake import CHAVE_INTRUSA, token_identity

pytestmark = pytest.mark.usefixtures("identity")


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


def h(t):
    return {"Authorization": f"Bearer {t}"}


def test_token_rs256_do_identity_passa_como_comprador(client):
    r = client.get("/comprador", headers=h(token_identity()))
    assert r.status_code == 200
    assert r.json() == {"empresa": "emp-12"}


def test_token_entrega_usuario_empresa_e_escopo(client):
    r = client.get("/logado", headers=h(token_identity()))
    assert r.json() == {"usuario": "usr-3", "empresa": "emp-12", "perfil": "BUYER"}


def test_assinatura_invalida_401(client):
    r = client.get("/logado", headers=h(token_identity(chave=CHAVE_INTRUSA)))
    assert r.status_code == 401
    assert r.headers["www-authenticate"] == "Bearer"


def test_view_mode_diferente_de_single_401(client):
    assert client.get("/logado", headers=h(token_identity(view_mode="MULTI"))).status_code == 401


def test_sem_escopo_buyer_403(client):
    assert client.get("/comprador", headers=h(token_identity(active_scope="SUPPLIER"))).status_code == 403


def test_sem_header_401(client):
    r = client.get("/logado")
    assert r.status_code == 401
    assert r.headers["www-authenticate"] == "Bearer"


def test_comprador_sem_token_continua_401_e_nao_403(client):
    assert client.get("/comprador").status_code == 401


def test_hs256_de_teste_passa(client):
    assert client.get("/comprador", headers=h(token_teste())).status_code == 200


def test_jwks_fora_do_ar_503(client, monkeypatch):
    monkeypatch.setenv("JWT_JWKS_URL", "http://127.0.0.1:9/jwks.json")
    assert client.get("/logado", headers=h(token_identity())).status_code == 503


def test_nada_configurado_500(client, monkeypatch):
    monkeypatch.delenv("JWT_SECRET_KEY")
    monkeypatch.delenv("JWT_JWKS_URL")
    assert client.get("/logado", headers=h(token_teste())).status_code == 500
