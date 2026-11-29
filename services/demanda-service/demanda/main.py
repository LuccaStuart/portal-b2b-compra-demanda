import os

from fastapi import FastAPI

SERVICE_NAME = os.getenv("SERVICE_NAME", "demanda-service")

app = FastAPI(title="demanda-service", version="0.1.0")


# /health e /health/ready são exigidos pelo deploy da infra; /saude é mantido por compatibilidade.
@app.get("/health")
@app.get("/saude")
def health():
    return {"status": "ok", "servico": SERVICE_NAME}


@app.get("/health/ready")
def ready():
    # Ainda sem banco/Kafka em uso, então não há dependência a conferir.
    return {"status": "ready", "servico": SERVICE_NAME}


# TODO (ver docs/04-plano-de-trabalho.md):
# - POST   /api/v1/demandas        criar (comprador vem do token JWT)
# - GET    /api/v1/demandas        listar
# - GET    /api/v1/demandas/{id}   consultar
# - DELETE /api/v1/demandas/{id}   cancelar
