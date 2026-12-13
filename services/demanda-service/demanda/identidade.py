"""Validação do JWT emitido pelo Identity (grupo de Autenticação). Sem dependência do FastAPI.

Produção (issues #12 e #23):
- RS256, chave pública buscada no JWKS do Identity (JWT_JWKS_URL, ex.: .../.well-known/jwks.json),
  guardada em cache por 1 hora (JWT_JWKS_CACHE_SEGUNDOS). Este serviço nunca vê a chave privada.
- Issuer e audience são conferidos quando JWT_ISSUER / JWT_AUDIENCE estão definidas
  (valores ainda a confirmar com o grupo de Autenticação).

Claims lidas (as mesmas dos outros serviços do portal):
- ``sub``          -> id do usuário
- ``tenant_id``    -> id da empresa (é o comprador da demanda)
- ``active_scope`` -> perfil ativo (``BUYER`` para criar/consultar/cancelar, ``SUPPLIER`` ou
                      ``TENANT_ADMIN`` para ver as demandas abertas)
- ``view_mode``    -> precisa ser ``SINGLE`` (token de uma empresa só)

Testes e desenvolvimento local: com JWT_SECRET_KEY definida, tokens HS256 assinados com esse
segredo também são aceitos, com as MESMAS claims. Em produção a variável fica vazia.
"""
from __future__ import annotations

import os
import threading
from dataclasses import dataclass

import jwt

ESCOPO_COMPRADOR = "BUYER"
ESCOPO_FORNECEDOR = "SUPPLIER"
# Quem cadastra oferta no fornecimentos-service (RN-01 deles): fornecedor e administrador da empresa.
ESCOPOS_QUE_OFERTAM = (ESCOPO_FORNECEDOR, "TENANT_ADMIN")
VIEW_MODE_ACEITO = "SINGLE"
CACHE_JWKS_PADRAO_S = 3600


class TokenInvalido(Exception):
    """Token recusado: vira 401."""


class AutenticacaoIndisponivel(Exception):
    """Serviço mal configurado ou JWKS fora do ar: vira 500/503, a culpa não é do cliente."""

    def __init__(self, mensagem: str, status: int = 503) -> None:
        super().__init__(mensagem)
        self.status = status


@dataclass(frozen=True)
class Usuario:
    usuario_id: str
    empresa_id: str
    perfil: str  # active_scope do token, ex.: "BUYER"


# ---------- JWKS (cache por URL) ----------

_clientes_jwks: dict[str, jwt.PyJWKClient] = {}
_trava = threading.Lock()


def _cliente_jwks(url: str) -> jwt.PyJWKClient:
    with _trava:
        cliente = _clientes_jwks.get(url)
        if cliente is None:
            cache_s = float(os.getenv("JWT_JWKS_CACHE_SEGUNDOS", CACHE_JWKS_PADRAO_S))
            cliente = jwt.PyJWKClient(url, cache_jwk_set=True, lifespan=cache_s,
                                      cache_keys=True, timeout=5)
            _clientes_jwks[url] = cliente
        return cliente


def limpar_cache_jwks() -> None:
    """Para os testes (ou para forçar nova busca depois de rotação de chave)."""
    with _trava:
        _clientes_jwks.clear()


def _chave_rs256(token: str):
    url = os.getenv("JWT_JWKS_URL", "").strip()
    if not url:
        raise TokenInvalido("Tokens RS256 não estão habilitados (JWT_JWKS_URL vazia)")
    try:
        return _cliente_jwks(url).get_signing_key_from_jwt(token).key
    except jwt.PyJWKClientConnectionError as e:
        raise AutenticacaoIndisponivel(f"JWKS do Identity indisponível: {e}") from e
    except (jwt.PyJWKClientError, jwt.DecodeError) as e:
        # kid desconhecido ou cabeçalho sem kid: assinatura não pode ser de uma chave do Identity.
        raise TokenInvalido("Chave do token não encontrada no JWKS") from e


# ---------- validação ----------

def _algoritmo(token: str) -> str:
    try:
        return jwt.get_unverified_header(token).get("alg", "")
    except jwt.DecodeError as e:
        raise TokenInvalido("Token malformado") from e


def decodificar(token: str) -> Usuario:
    """Valida assinatura, expiração, issuer/audience (se configurados) e as claims do Identity."""
    jwks_url = os.getenv("JWT_JWKS_URL", "").strip()
    segredo = os.getenv("JWT_SECRET_KEY", "")
    if not jwks_url and not segredo:
        raise AutenticacaoIndisponivel("Nem JWT_JWKS_URL nem JWT_SECRET_KEY configuradas", status=500)

    alg = _algoritmo(token)
    # A chave depende do algoritmo, e cada algoritmo só é aceito com a sua chave:
    # um token "HS256" nunca é conferido com a chave pública RSA (ataque de confusão de algoritmo).
    if alg == "RS256":
        chave = _chave_rs256(token)
    elif alg == "HS256" and segredo:
        chave = segredo
    else:
        raise TokenInvalido(f"Algoritmo {alg or 'ausente'} não aceito")

    # Issuer e audience são do Identity: valem só para RS256. O HS256 de teste não os carrega.
    issuer = (os.getenv("JWT_ISSUER") or None) if alg == "RS256" else None
    audience = (os.getenv("JWT_AUDIENCE") or None) if alg == "RS256" else None
    exigidas = ["sub", "exp"] + (["iss"] if issuer else []) + (["aud"] if audience else [])
    try:
        claims = jwt.decode(token, chave, algorithms=[alg], issuer=issuer, audience=audience,
                            options={"require": exigidas, "verify_aud": audience is not None},
                            leeway=30)
    except jwt.ExpiredSignatureError as e:
        raise TokenInvalido("Token expirado") from e
    except jwt.InvalidTokenError as e:
        raise TokenInvalido("Token inválido") from e

    usuario_id, empresa_id, escopo = claims.get("sub"), claims.get("tenant_id"), claims.get("active_scope")
    for valor in (usuario_id, empresa_id, escopo):
        if not isinstance(valor, str) or not valor.strip():
            raise TokenInvalido("Token sem as claims sub, tenant_id e active_scope")
    if claims.get("view_mode") != VIEW_MODE_ACEITO:
        raise TokenInvalido(f"view_mode precisa ser {VIEW_MODE_ACEITO}")
    return Usuario(usuario_id=usuario_id, empresa_id=empresa_id, perfil=escopo.strip().upper())
