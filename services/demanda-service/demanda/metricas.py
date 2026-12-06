"""Métricas Prometheus expostas em GET /metrics.

O rótulo `path` usa o template da rota (/api/v1/demandas/{demanda_id}), nunca a URL
concreta, para não criar uma série por id.
"""
from __future__ import annotations

import os

from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from starlette.requests import Request
from starlette.responses import Response

# Rótulos no padrão do kit (GUIA-OBSERVABILIDADE-GRUPOS, RNF-31): o ADOT agrupa por service e path.
SERVICE_NAME = os.getenv("SERVICE_NAME", "demanda-service")
REQUISICOES = Counter(
    "http_requests_total", "Requisições HTTP atendidas",
    ["service", "method", "path", "status_code"])
DURACAO = Histogram(
    "http_request_duration_seconds", "Duração das requisições HTTP",
    ["service", "method", "path"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0))
DEMANDAS_CRIADAS = Counter(
    "demandas_criadas_total", "Demandas criadas pela API", ["tipo"])
DEMANDAS_CANCELADAS = Counter(
    "demandas_canceladas_total", "Demandas canceladas pela API")

ROTA_NAO_MAPEADA = "nao_mapeada"


def rota_de(request: Request) -> str:
    rota = request.scope.get("route")
    return getattr(rota, "path", ROTA_NAO_MAPEADA)


def registrar(request: Request, status: int, duracao_s: float) -> None:
    if request.url.path == "/metrics":  # o scrape do ADOT não conta como requisição
        return
    rota = rota_de(request)
    REQUISICOES.labels(SERVICE_NAME, request.method, rota, str(status)).inc()
    DURACAO.labels(SERVICE_NAME, request.method, rota).observe(duracao_s)


def endpoint() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
