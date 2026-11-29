import os
from datetime import datetime, timezone

from fastapi import FastAPI, Query

SERVICE_NAME = os.getenv("SERVICE_NAME", "demanda-service")

app = FastAPI(title="demanda-service", version="0.1.0")


def _agora() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# /health e /health/ready são exigidos pelo deploy da infra; /saude é mantido por compatibilidade.
@app.get("/health")
@app.get("/saude")
def health():
    return {"status": "UP", "service": SERVICE_NAME, "timestamp": _agora()}


@app.get("/health/ready")
def ready():
    # PROVISÓRIO: ainda sem banco/Kafka em uso, então não há dependência a conferir.
    # Quando o Postgres entrar, devolver 503 se o banco ou o Kafka estiverem fora.
    return {"status": "UP", "service": SERVICE_NAME, "timestamp": _agora()}


@app.get("/api/v1/demandas")
def listar_demandas(page: int = Query(1, ge=1), size: int = Query(10, ge=1, le=100)):
    # PROVISÓRIO: rota só para o gateway chegar no serviço. A API real (com JWT e banco)
    # substitui esta função. size > 100 devolve 422, como exige a infra.
    return {"items": [], "page": page, "size": size, "total": 0}


# TODO (ver docs/04-plano-de-trabalho.md):
# - POST   /api/v1/demandas        criar (comprador vem do token JWT)
# - GET    /api/v1/demandas/{id}   consultar
# - DELETE /api/v1/demandas/{id}   cancelar
