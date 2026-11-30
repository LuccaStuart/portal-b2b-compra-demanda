"""Métricas Prometheus expostas em GET /metrics.

O rótulo `rota` usa o template da rota (/api/v1/demandas/{demanda_id}), nunca a URL
concreta, para não criar uma série por id.
"""
from __future__ import annotations

from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from starlette.requests import Request
from starlette.responses import Response

REQUISICOES = Counter(
    "http_requests_total", "Requisições HTTP atendidas", ["method", "rota", "status"])
DURACAO = Histogram(
    "http_request_duration_seconds", "Duração das requisições HTTP", ["method", "rota"])
DEMANDAS_CRIADAS = Counter(
    "demandas_criadas_total", "Demandas criadas pela API", ["tipo"])
DEMANDAS_CANCELADAS = Counter(
    "demandas_canceladas_total", "Demandas canceladas pela API")

ROTA_NAO_MAPEADA = "nao_mapeada"


def rota_de(request: Request) -> str:
    rota = request.scope.get("route")
    return getattr(rota, "path", ROTA_NAO_MAPEADA)


def registrar(request: Request, status: int, duracao_s: float) -> None:
    rota = rota_de(request)
    REQUISICOES.labels(request.method, rota, str(status)).inc()
    DURACAO.labels(request.method, rota).observe(duracao_s)


def endpoint() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
