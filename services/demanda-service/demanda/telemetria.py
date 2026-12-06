"""OpenTelemetry -> ADOT -> AWS X-Ray e propagação W3C `traceparent` no Kafka (RNF-32).

Segue o docs/GUIA-OBSERVABILIDADE-GRUPOS.md do kit de infra:
- SDK lido de OTEL_SERVICE_NAME e OTEL_EXPORTER_OTLP_ENDPOINT (injetados pela infra na AWS);
- Trace IDs gerados por AwsXRayIdGenerator, compatíveis com o X-Ray;
- servidor HTTP instrumentado (middleware ASGI), exceto /health*, /saude e /metrics;
- `traceparent` gravado no envelope do evento (atravessa a outbox) e enviado no header Kafka.

Degradação graciosa: sem as bibliotecas ou sem OTEL_EXPORTER_OTLP_ENDPOINT, o serviço sobe
normalmente e as funções abaixo viram no-op.
"""
from __future__ import annotations

import logging
import os
from contextlib import contextmanager, nullcontext

log = logging.getLogger(__name__)

NOME_TRACER = "demanda-service"
CABECALHO_TRACEPARENT = "traceparent"
ROTAS_SEM_TRACE = "/health,/health/live,/health/ready,/saude,/metrics"

try:  # API e propagador são leves; se não estiverem instalados, tudo vira no-op.
    from opentelemetry import trace as _trace
    from opentelemetry.trace import SpanKind as _SpanKind
    from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

    _propagador = TraceContextTextMapPropagator()
except ImportError:  # pragma: no cover - depende do ambiente
    _trace = None
    _SpanKind = None
    _propagador = None

_inicializado = False


def configurar(app, service_name: str) -> bool:
    """Liga o SDK e instrumenta o FastAPI. Devolve True se o tracing ficou ativo."""
    global _inicializado
    if _trace is None:
        log.warning("OpenTelemetry não instalado; seguindo sem tracing")
        return False
    try:
        from opentelemetry.instrumentation.asgi import OpenTelemetryMiddleware
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.util.http import parse_excluded_urls
        from opentelemetry.sdk.trace import TracerProvider

        if not _inicializado:
            resource = Resource.create({
                "service.name": os.getenv("OTEL_SERVICE_NAME", service_name),
                "deployment.environment": os.getenv("ENVIRONMENT", "local"),
            })
            try:
                from opentelemetry.sdk.extension.aws.trace import AwsXRayIdGenerator
                provider = TracerProvider(resource=resource, id_generator=AwsXRayIdGenerator())
            except ImportError:
                provider = TracerProvider(resource=resource)

            endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip()
            if endpoint:
                from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
                from opentelemetry.sdk.trace.export import BatchSpanProcessor

                url = endpoint if endpoint.endswith("/v1/traces") else f"{endpoint.rstrip('/')}/v1/traces"
                provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=url)))
                log.info("OpenTelemetry OTLP habilitado -> %s", url)
            _trace.set_tracer_provider(provider)
            _inicializado = True

        # Middleware ASGI genérico em vez do FastAPIInstrumentor: este percorre as rotas
        # internas do FastAPI e quebra a cada mudança nelas (ex.: FastAPI 0.141). O nome do
        # span ("POST /api/v1/demandas/{demanda_id}") é ajustado depois do roteamento por
        # `nomear_span_http`, chamado no middleware de correlação do main.py.
        # Precisa ser o middleware mais externo: chame `configurar` depois dos outros.
        app.add_middleware(
            OpenTelemetryMiddleware,
            excluded_urls=parse_excluded_urls(ROTAS_SEM_TRACE),
            default_span_details=lambda scope: (scope.get("method", "HTTP"), {}),
        )
        return True
    except Exception as exc:  # nunca derruba o serviço por causa de tracing
        log.warning("OpenTelemetry não inicializado (%s); seguindo sem tracing", exc)
        return False


def nomear_span_http(metodo: str, rota: str) -> None:
    """Dá ao span HTTP ativo o nome com o template da rota (baixa cardinalidade no X-Ray)."""
    if _trace is None:
        return
    span = _trace.get_current_span()
    if span.is_recording():
        span.update_name(f"{metodo} {rota}")
        span.set_attribute("http.route", rota)


def traceparent_atual() -> str | None:
    """`traceparent` do span ativo (ex.: a requisição HTTP), ou None se não houver trace."""
    if _propagador is None:
        return None
    carrier: dict[str, str] = {}
    _propagador.inject(carrier)
    return carrier.get(CABECALHO_TRACEPARENT)


def _contexto(traceparent: str | None):
    if _propagador is None or not traceparent:
        return None
    return _propagador.extract({CABECALHO_TRACEPARENT: traceparent})


def traceparent_dos_headers(headers) -> str | None:
    """Lê `traceparent` dos headers de uma mensagem Kafka (lista de (chave, bytes))."""
    for chave, valor in headers or ():
        if chave == CABECALHO_TRACEPARENT and valor:
            return valor.decode("utf-8") if isinstance(valor, (bytes, bytearray)) else str(valor)
    return None


@contextmanager
def span_kafka(nome: str, traceparent: str | None, produtor: bool):
    """Span de publicação/consumo, filho do `traceparent` recebido (se houver).

    Rende os headers Kafka a enviar (com o `traceparent` deste span) — vazio sem OpenTelemetry.
    """
    if _trace is None:
        with nullcontext():
            yield []
        return
    tipo = _SpanKind.PRODUCER if produtor else _SpanKind.CONSUMER
    tracer = _trace.get_tracer(NOME_TRACER)
    with tracer.start_as_current_span(nome, context=_contexto(traceparent), kind=tipo):
        atual = traceparent_atual()
        yield [(CABECALHO_TRACEPARENT, atual.encode("utf-8"))] if atual else []
