import logging
import os
import time
from datetime import datetime, timezone

from fastapi import FastAPI, Request

from . import correlacao, metricas, problemas
from .api import router as rotas_demandas
from .armazenamento import ArmazenamentoMemoria

SERVICE_NAME = os.getenv("SERVICE_NAME", "demanda-service")

correlacao.instalar_no_logging()
logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s [%(correlation_id)s] %(name)s: %(message)s",
)
log = logging.getLogger("demanda.http")

app = FastAPI(title="demanda-service", version="0.1.0")
# PROVISÓRIO: armazenamento em memória até o Postgres + Outbox (issue #10).
app.state.armazenamento = ArmazenamentoMemoria()

problemas.instalar(app)
app.include_router(rotas_demandas)


@app.middleware("http")
async def correlacao_e_metricas(request: Request, call_next):
    cid = correlacao.resolver(request.headers.get(correlacao.CABECALHO))
    token = correlacao.definir(cid)
    inicio = time.perf_counter()
    status = 500
    try:
        resposta = await call_next(request)
        status = resposta.status_code
        resposta.headers[correlacao.CABECALHO] = cid
        return resposta
    finally:
        duracao = time.perf_counter() - inicio
        metricas.registrar(request, status, duracao)
        log.info("%s %s -> %s (%.1f ms)", request.method, request.url.path, status, duracao * 1000)
        correlacao.restaurar(token)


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


@app.get("/metrics", include_in_schema=False)
def metrics():
    return metricas.endpoint()
