import pytest

from demanda import identidade

from .helpers import SEGREDO_TESTE
from .jwks_fake import AUDIENCE, ISSUER, ServidorJwks


@pytest.fixture(scope="session")
def servidor_jwks():
    s = ServidorJwks()
    yield s
    s.parar()


@pytest.fixture
def identity(monkeypatch, servidor_jwks):
    """Ambiente de produção: RS256 via JWKS, issuer e audience conferidos, HS256 de teste ligado."""
    identidade.limpar_cache_jwks()
    monkeypatch.setenv("JWT_JWKS_URL", servidor_jwks.url)
    monkeypatch.setenv("JWT_ISSUER", ISSUER)
    monkeypatch.setenv("JWT_AUDIENCE", AUDIENCE)
    monkeypatch.setenv("JWT_SECRET_KEY", SEGREDO_TESTE)
    yield servidor_jwks
    identidade.limpar_cache_jwks()
