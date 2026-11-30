"""Respostas de erro no formato RFC 7807 (application/problem+json).

Corpo: type, title, status, detail, instance, mais as extensões `correlationId` e,
em erros de validação, `errors` (lista de {campo, mensagem}).
"""
from __future__ import annotations

import logging
from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import correlacao

log = logging.getLogger(__name__)

MEDIA_TYPE = "application/problem+json"


def problema(request: Request, status: int, detail: str | None = None,
             headers: dict | None = None, **extensoes) -> JSONResponse:
    try:
        titulo = HTTPStatus(status).phrase
    except ValueError:
        titulo = "Erro"
    corpo = {
        "type": "about:blank",  # RFC 7807: sem tipo próprio, o title é a frase do status
        "title": titulo,
        "status": status,
        "detail": detail or titulo,
        "instance": request.url.path,
        "correlationId": correlacao.atual(),
        **extensoes,
    }
    return JSONResponse(corpo, status_code=status, headers=headers, media_type=MEDIA_TYPE)


def _campo(loc) -> str:
    return ".".join(str(p) for p in loc)


def instalar(app: FastAPI) -> None:
    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException):
        detalhe = exc.detail if isinstance(exc.detail, str) else None
        return problema(request, exc.status_code, detalhe, headers=getattr(exc, "headers", None))

    @app.exception_handler(RequestValidationError)
    async def _validacao(request: Request, exc: RequestValidationError):
        erros = [{"campo": _campo(e.get("loc", ())), "mensagem": e.get("msg", "")} for e in exc.errors()]
        return problema(request, 422, "Requisição inválida", errors=erros)

    @app.exception_handler(Exception)
    async def _inesperado(request: Request, exc: Exception):
        log.exception("erro não tratado em %s %s", request.method, request.url.path)
        return problema(request, 500, "Erro interno")
