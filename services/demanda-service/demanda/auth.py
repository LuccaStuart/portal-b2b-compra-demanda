"""Autenticação: validação do JWT (HS256) e dependência do FastAPI.

O token é emitido pelo grupo de Autenticação; este serviço só valida a assinatura
com o segredo compartilhado (variável JWT_SECRET_KEY) e lê as claims:

- ``sub``        -> id do usuário
- ``empresa_id`` -> id da empresa (é o comprador da demanda)
- ``perfil``     -> perfil do usuário ("comprador" para criar/consultar/cancelar)

Uso nas rotas (a empresa/comprador SEMPRE vem do token, nunca do corpo)::

    from fastapi import Depends
    from demanda.auth import Usuario, exigir_comprador

    @app.post("/api/v1/demandas")
    def criar(corpo: CriarDemanda, usuario: Usuario = Depends(exigir_comprador)):
        comprador_id = usuario.empresa_id
"""
import os
from dataclasses import dataclass

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

ALGORITMO = "HS256"
PERFIL_COMPRADOR = "comprador"

# auto_error=False: quem decide o código (401) é esta dependência, não o FastAPI.
_esquema = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class Usuario:
    usuario_id: str
    empresa_id: str
    perfil: str


def _nao_autenticado(detalhe: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detalhe,
        headers={"WWW-Authenticate": "Bearer"},
    )


def _segredo() -> str:
    segredo = os.getenv("JWT_SECRET_KEY", "")
    if not segredo:
        # Falha de configuração do serviço, não do cliente.
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="JWT_SECRET_KEY não configurada",
        )
    return segredo


def decodificar_token(token: str) -> Usuario:
    """Valida assinatura (HS256) e expiração; devolve o usuário das claims.

    Levanta HTTPException 401 se o token for inválido, expirado ou sem as claims.
    """
    try:
        # algorithms fixo em HS256: impede aceitar "none" ou outro algoritmo.
        claims = jwt.decode(token, _segredo(), algorithms=[ALGORITMO], options={"require": ["sub"]})
    except jwt.ExpiredSignatureError:
        raise _nao_autenticado("Token expirado")
    except jwt.InvalidTokenError:
        raise _nao_autenticado("Token inválido")

    usuario_id, empresa_id, perfil = claims.get("sub"), claims.get("empresa_id"), claims.get("perfil")
    for valor in (usuario_id, empresa_id, perfil):
        if not isinstance(valor, str) or not valor.strip():
            raise _nao_autenticado("Token sem as claims sub, empresa_id e perfil")
    return Usuario(usuario_id=usuario_id, empresa_id=empresa_id, perfil=perfil)


def usuario_atual(credenciais: HTTPAuthorizationCredentials | None = Depends(_esquema)) -> Usuario:
    """Dependência: exige 'Authorization: Bearer <token>' válido (401 caso contrário)."""
    if credenciais is None:
        raise _nao_autenticado("Cabeçalho Authorization ausente")
    return decodificar_token(credenciais.credentials)


def exigir_comprador(usuario: Usuario = Depends(usuario_atual)) -> Usuario:
    """Dependência: além de autenticado, o perfil precisa ser 'comprador' (403 caso contrário)."""
    if usuario.perfil.casefold() != PERFIL_COMPRADOR:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Perfil sem permissão")
    return usuario
