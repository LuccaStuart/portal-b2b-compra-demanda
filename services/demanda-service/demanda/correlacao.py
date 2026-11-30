"""X-Correlation-Id: lido da requisição (ou gerado), propagado para logs, eventos e resposta.

O valor fica num ContextVar durante a requisição. Assim, qualquer log emitido no caminho
sai com o mesmo id, e as rotas o repassam como `correlationId` dos eventos da outbox.
"""
from __future__ import annotations

import logging
import re
from contextvars import ContextVar

from .eventos import novo_correlation_id

CABECALHO = "X-Correlation-Id"

# Aceita UUIDs, hex e ids parecidos. Recusa espaços, quebras de linha e textos longos,
# para que um cabeçalho malicioso não injete linhas falsas no log.
_VALIDO = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")

_atual: ContextVar[str | None] = ContextVar("correlation_id", default=None)


def resolver(valor_recebido: str | None) -> str:
    """Usa o id recebido se for válido; senão gera um novo."""
    if valor_recebido and _VALIDO.match(valor_recebido):
        return valor_recebido
    return novo_correlation_id()


def definir(correlation_id: str):
    return _atual.set(correlation_id)


def restaurar(token) -> None:
    _atual.reset(token)


def atual() -> str | None:
    return _atual.get()


def instalar_no_logging() -> None:
    """Todo LogRecord ganha o atributo `correlation_id` ("-" fora de uma requisição)."""
    fabrica_original = logging.getLogRecordFactory()
    if getattr(fabrica_original, "_com_correlacao", False):
        return

    def fabrica(*args, **kwargs):
        registro = fabrica_original(*args, **kwargs)
        registro.correlation_id = _atual.get() or "-"
        return registro

    fabrica._com_correlacao = True
    logging.setLogRecordFactory(fabrica)
