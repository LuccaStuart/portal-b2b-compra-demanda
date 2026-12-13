"""Autenticação: dependências do FastAPI sobre o JWT do Identity (validação em identidade.py).

- Sem token, token inválido, expirado, com assinatura errada ou view_mode diferente de SINGLE: 401.
- Token válido sem o escopo da rota (claim active_scope): 403. BUYER nas rotas do comprador,
  SUPPLIER ou TENANT_ADMIN na consulta de demandas abertas.
- A empresa (comprador) vem SEMPRE do token (claim tenant_id), nunca do corpo.

Uso nas rotas::

    from fastapi import Depends
    from demanda.auth import Usuario, exigir_comprador

    @app.post("/api/v1/demandas")
    def criar(corpo: CriarDemanda, usuario: Usuario = Depends(exigir_comprador)):
        comprador_id = usuario.empresa_id
"""
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .identidade import (ESCOPO_COMPRADOR, ESCOPOS_QUE_OFERTAM, AutenticacaoIndisponivel,
                         TokenInvalido, Usuario, decodificar)

__all__ = ["Usuario", "decodificar_token", "usuario_atual", "exigir_comprador",
           "exigir_fornecedor"]

# auto_error=False: quem decide o código (401) é esta dependência, não o FastAPI.
_esquema = HTTPBearer(auto_error=False)


def _nao_autenticado(detalhe: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detalhe,
        headers={"WWW-Authenticate": "Bearer"},
    )


def decodificar_token(token: str) -> Usuario:
    """Valida o token e devolve o usuário; converte os erros em HTTPException."""
    try:
        return decodificar(token)
    except TokenInvalido as e:
        raise _nao_autenticado(str(e))
    except AutenticacaoIndisponivel as e:
        raise HTTPException(status_code=e.status, detail=str(e))


def usuario_atual(credenciais: HTTPAuthorizationCredentials | None = Depends(_esquema)) -> Usuario:
    """Dependência: exige 'Authorization: Bearer <token>' válido (401 caso contrário)."""
    if credenciais is None:
        raise _nao_autenticado("Cabeçalho Authorization ausente")
    return decodificar_token(credenciais.credentials)


def exigir_comprador(usuario: Usuario = Depends(usuario_atual)) -> Usuario:
    """Dependência: além de autenticado, o escopo ativo precisa ser BUYER (403 caso contrário)."""
    if usuario.perfil != ESCOPO_COMPRADOR:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Escopo BUYER exigido")
    return usuario


def exigir_fornecedor(usuario: Usuario = Depends(usuario_atual)) -> Usuario:
    """Dependência: além de autenticado, o escopo ativo precisa ser SUPPLIER ou TENANT_ADMIN, os que
    cadastram oferta (403 caso contrário). TENANT_ADMIN vale para qualquer empresa, inclusive compradora."""
    if usuario.perfil not in ESCOPOS_QUE_OFERTAM:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="Escopo SUPPLIER ou TENANT_ADMIN exigido")
    return usuario
