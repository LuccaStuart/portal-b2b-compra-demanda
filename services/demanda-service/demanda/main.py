import asyncio
import logging
import os
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from . import correlacao, logs, metricas, problemas, schema_registry, telemetria
from .api import router as rotas_demandas
from .armazenamento import ArmazenamentoMemoria
from .armazenamento_pg import ArmazenamentoPostgres
from .kafka_config import broker_alcancavel
from .consumidor import consumir_eventos
from .publicador import laco_publicador
from .recorrencia import rodar_agendador

SERVICE_NAME = os.getenv("SERVICE_NAME", "demanda-service")

correlacao.instalar_no_logging()
logs.configurar(SERVICE_NAME, os.getenv("LOG_LEVEL", "INFO"))  # JSON em stdout (SW-07)
log = logging.getLogger("demanda.http")

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Sobe o agendador e, se configurado, o publicador da outbox e o consumidor do Kafka."""
    arm = app.state.armazenamento
    # CT-E07: registra os contratos que publicamos (em segundo plano; nunca bloqueia o startup).
    asyncio.get_running_loop().run_in_executor(None, schema_registry.registrar_no_startup)
    tarefas = [asyncio.create_task(rodar_agendador(
        arm, float(os.getenv("AGENDADOR_INTERVALO_SEGUNDOS", "1"))))]
    bootstrap = os.getenv("KAFKA_BOOTSTRAP")
    if bootstrap and isinstance(arm, ArmazenamentoPostgres):
        tarefas.append(asyncio.create_task(laco_publicador(arm, bootstrap)))
        tarefas.append(asyncio.create_task(consumir_eventos(arm, bootstrap)))
    try:
        yield
    finally:
        for t in tarefas:
            t.cancel()
        await asyncio.gather(*tarefas, return_exceptions=True)
        if isinstance(arm, ArmazenamentoPostgres):
            arm.fechar()


app = FastAPI(title="demanda-service", version="0.1.0", lifespan=lifespan)
# Com DATABASE_URL, as demandas ficam no Postgres (compartilhado entre réplicas).
# Sem ela, usa memória (desenvolvimento e testes).
_dsn = os.getenv("DATABASE_URL")
app.state.armazenamento = ArmazenamentoPostgres(_dsn) if _dsn else ArmazenamentoMemoria()

problemas.instalar(app)
app.include_router(rotas_demandas)


@app.middleware("http")
async def correlacao_e_metricas(request: Request, call_next):
    cid = correlacao.resolver(request.headers.get(correlacao.CABECALHO))
    token = correlacao.definir(cid)
    inicio = time.perf_counter()
    status = 500
    try:
        try:
            resposta = await call_next(request)
        except Exception:
            # Erro inesperado tratado aqui, ainda com o correlation_id da requisição: assim ele
            # sai no corpo, no cabeçalho e no log do CloudWatch (issue #38). O handler genérico
            # do FastAPI roda fora deste middleware, quando o id já foi descartado.
            logging.getLogger("demanda.problemas").exception(
                "erro não tratado em %s %s", request.method, request.url.path)
            resposta = problemas.problema(request, 500, "Erro interno")
        status = resposta.status_code
        telemetria.nomear_span_http(request.method, metricas.rota_de(request))
        resposta.headers[correlacao.CABECALHO] = cid
        return resposta
    finally:
        duracao = time.perf_counter() - inicio
        metricas.registrar(request, status, duracao)
        log.info("%s %s -> %s (%.1f ms)", request.method, request.url.path, status, duracao * 1000)
        correlacao.restaurar(token)


def _agora() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# Por último: o middleware do OpenTelemetry precisa ser o mais externo (RNF-32).
telemetria.configurar(app, SERVICE_NAME)


# /health, /health/live e /health/ready são exigidos pelo kit de infra (GUIA-DEPLOY-GRUPOS).
# /health e /health/live = liveness: o processo está de pé; não consultam banco nem Kafka,
# para o container não ser reiniciado por causa de uma dependência fora do ar.
# /saude é mantido por compatibilidade.
@app.get("/health")
@app.get("/health/live")
@app.get("/saude")
def health():
    return {"status": "UP", "service": SERVICE_NAME, "timestamp": _agora()}


@app.get("/health/ready")
def ready():
    # Confere o banco e, quando configurado, o Kafka (pelo menos um broker alcançável).
    bootstrap = os.getenv("KAFKA_BOOTSTRAP")
    kafka_ok = broker_alcancavel(bootstrap) if bootstrap else True
    if not app.state.armazenamento.ping() or not kafka_ok:
        return JSONResponse(status_code=503, content={
            "status": "DOWN", "codigo": "DEPENDENCIA_INDISPONIVEL",
            "service": SERVICE_NAME, "timestamp": _agora()})
    return {"status": "UP", "service": SERVICE_NAME, "timestamp": _agora()}


@app.get("/metrics", include_in_schema=False)
def metrics():
    return metricas.endpoint()
