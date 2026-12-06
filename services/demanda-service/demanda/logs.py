"""Logs em JSON, uma linha por evento, em stdout (SW-07, RF-15, RNF-29).

Formato do kit (GUIA-OBSERVABILIDADE-GRUPOS): timestamp, level, service, correlationId, message.
Acrescenta `logger`, `traceId` (quando há trace ativo, para cruzar com o X-Ray) e `exception`.
LGPD (RNF-27): o serviço não registra tokens, senhas nem corpo de requisição.
"""
from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone

try:
    from opentelemetry import trace as _trace
except ImportError:  # pragma: no cover
    _trace = None


def _trace_id() -> str | None:
    if _trace is None:
        return None
    ctx = _trace.get_current_span().get_span_context()
    if not ctx.is_valid:
        return None
    t = f"{ctx.trace_id:032x}"
    return f"1-{t[:8]}-{t[8:]}"  # formato X-Ray (o AwsXRayIdGenerator põe o epoch nos 8 primeiros)


class FormatadorJson(logging.Formatter):
    def __init__(self, service: str) -> None:
        super().__init__()
        self.service = service

    def format(self, record: logging.LogRecord) -> str:
        cid = getattr(record, "correlation_id", None)
        linha = {
            "timestamp": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
            "level": record.levelname,
            "service": self.service,
            "correlationId": cid if cid and cid != "-" else None,
            "message": record.getMessage(),
            "logger": record.name,
        }
        trace_id = _trace_id()
        if trace_id:
            linha["traceId"] = trace_id
        if record.exc_info:
            linha["exception"] = self.formatException(record.exc_info)
        return json.dumps(linha, ensure_ascii=False)


def configurar(service: str, nivel: str = "INFO") -> None:
    """Troca os handlers da raiz por um único handler JSON em stdout."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(FormatadorJson(service))
    raiz = logging.getLogger()
    raiz.handlers[:] = [handler]
    raiz.setLevel(nivel)
    # Uvicorn: os logs de acesso e de erro passam pelo mesmo formato.
    for nome in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        lg = logging.getLogger(nome)
        lg.handlers[:] = []
        lg.propagate = True
