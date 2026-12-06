"""Validação do JWT do Identity (issues #12 e #23), sem FastAPI."""
import base64
import hashlib
import hmac
import json
import time

import jwt
import pytest

from demanda.identidade import AutenticacaoIndisponivel, TokenInvalido, decodificar

from .helpers import token_teste
from .jwks_fake import CHAVE_INTRUSA, pem_publica_identity, token_identity

pytestmark = pytest.mark.usefixtures("identity")


# ---------- critérios de aceite do QA (#23) ----------

def test_aceita_token_rs256_do_identity():
    u = decodificar(token_identity())
    assert (u.usuario_id, u.empresa_id, u.perfil) == ("usr-3", "emp-12", "BUYER")


def test_assinatura_invalida_recusada():
    # Mesmo kid, chave privada diferente: a assinatura não confere com o JWKS.
    with pytest.raises(TokenInvalido):
        decodificar(token_identity(chave=CHAVE_INTRUSA))


@pytest.mark.parametrize("view_mode", ["MULTI", "single", None])
def test_view_mode_diferente_de_single_recusado(view_mode):
    with pytest.raises(TokenInvalido):
        decodificar(token_identity(view_mode=view_mode))


# ---------- issuer, audience, expiração, claims ----------

def test_issuer_errado_recusado():
    with pytest.raises(TokenInvalido):
        decodificar(token_identity(iss="https://outro"))


def test_audience_errada_recusada():
    with pytest.raises(TokenInvalido):
        decodificar(token_identity(aud="outro-sistema"))


def test_sem_issuer_quando_configurado_recusado():
    with pytest.raises(TokenInvalido):
        decodificar(token_identity(iss=None))


def test_issuer_e_audience_opcionais_quando_nao_configurados(monkeypatch):
    monkeypatch.delenv("JWT_ISSUER")
    monkeypatch.delenv("JWT_AUDIENCE")
    assert decodificar(token_identity(iss=None, aud=None)).empresa_id == "emp-12"


def test_expirado_recusado():
    with pytest.raises(TokenInvalido, match="expirado"):
        decodificar(token_identity(exp=int(time.time()) - 120))


@pytest.mark.parametrize("faltando", ["sub", "tenant_id", "active_scope", "exp"])
def test_claim_ausente_recusada(faltando):
    with pytest.raises(TokenInvalido):
        decodificar(token_identity(**{faltando: None}))


def test_escopo_normalizado_para_maiusculas():
    assert decodificar(token_identity(active_scope="buyer")).perfil == "BUYER"


def test_escopo_de_fornecedor_passa_na_validacao_mas_nao_e_buyer():
    assert decodificar(token_identity(active_scope="SUPPLIER")).perfil == "SUPPLIER"


# ---------- JWKS ----------

def test_kid_desconhecido_recusado():
    with pytest.raises(TokenInvalido):
        decodificar(token_identity(kid="nao-existe"))


def test_jwks_em_cache(identity):
    antes = identity.buscas
    for _ in range(3):
        decodificar(token_identity())
    assert identity.buscas - antes == 1


def test_jwks_fora_do_ar_e_indisponibilidade_nao_401(monkeypatch):
    monkeypatch.setenv("JWT_JWKS_URL", "http://127.0.0.1:9/jwks.json")  # porta fechada
    with pytest.raises(AutenticacaoIndisponivel) as e:
        decodificar(token_identity())
    assert e.value.status == 503


def test_rs256_sem_jwks_configurado_recusado(monkeypatch):
    monkeypatch.delenv("JWT_JWKS_URL")
    with pytest.raises(TokenInvalido):
        decodificar(token_identity())


# ---------- HS256 (só testes e desenvolvimento) ----------

def test_hs256_de_teste_aceito_com_as_mesmas_claims():
    assert decodificar(token_teste()).empresa_id == "emp-12"


def test_hs256_recusado_sem_segredo_configurado(monkeypatch):
    monkeypatch.delenv("JWT_SECRET_KEY")  # produção: só RS256
    with pytest.raises(TokenInvalido):
        decodificar(token_teste())


def test_hs256_com_segredo_errado_recusado():
    with pytest.raises(TokenInvalido):
        decodificar(token_teste(segredo="outro-segredo-qualquer-com-32-bytes-ok"))


def test_confusao_de_algoritmo_recusada(monkeypatch):
    """HS256 assinado com a chave PÚBLICA do Identity como segredo HMAC."""
    monkeypatch.delenv("JWT_SECRET_KEY")

    def b64(b):
        return base64.urlsafe_b64encode(b).rstrip(b"=").decode()

    cab = b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    corpo = b64(json.dumps({"sub": "usr-3", "tenant_id": "emp-12", "active_scope": "BUYER",
                            "view_mode": "SINGLE", "exp": int(time.time()) + 300}).encode())
    assin = b64(hmac.new(pem_publica_identity(), f"{cab}.{corpo}".encode(), hashlib.sha256).digest())
    with pytest.raises(TokenInvalido):
        decodificar(f"{cab}.{corpo}.{assin}")


def test_algoritmo_none_recusado():
    t = jwt.encode({"sub": "usr-3", "tenant_id": "emp-12", "active_scope": "BUYER",
                    "view_mode": "SINGLE", "exp": int(time.time()) + 300}, None, algorithm="none")
    with pytest.raises(TokenInvalido):
        decodificar(t)


def test_outro_hmac_recusado():
    with pytest.raises(TokenInvalido):
        decodificar(token_teste(alg="HS512"))


def test_lixo_recusado():
    with pytest.raises(TokenInvalido):
        decodificar("isto-nao-e-jwt")


def test_claim_vazia_recusada():
    with pytest.raises(TokenInvalido):
        decodificar(token_teste(empresa="  "))


def test_nada_configurado_e_erro_do_servico(monkeypatch):
    monkeypatch.delenv("JWT_SECRET_KEY")
    monkeypatch.delenv("JWT_JWKS_URL")
    with pytest.raises(AutenticacaoIndisponivel) as e:
        decodificar(token_teste())
    assert e.value.status == 500
