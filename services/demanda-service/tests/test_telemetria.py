"""OpenTelemetry e traceparent no Kafka (RNF-32). Pulado se o OpenTelemetry não estiver instalado."""
import asyncio
import json

import pytest

from demanda import telemetria
from demanda.armazenamento import ArmazenamentoMemoria
from demanda.demandas import registrar_demanda

from .helpers import T0, demanda

otel = pytest.importorskip("opentelemetry.sdk.trace")
from opentelemetry import trace  # noqa: E402
from opentelemetry.sdk.trace import TracerProvider  # noqa: E402
from opentelemetry.sdk.trace.export import SimpleSpanProcessor  # noqa: E402
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter  # noqa: E402


@pytest.fixture(scope="module")
def spans():
    """Exportador em memória no provider global (criado aqui ou pelo demanda.main)."""
    provider = trace.get_tracer_provider()
    if not isinstance(provider, TracerProvider):
        provider = TracerProvider()
        trace.set_tracer_provider(provider)
    exportador = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(exportador))
    return exportador


def _trace_id(traceparent: str) -> str:
    return traceparent.split("-")[1]


def test_envelope_leva_traceparent_da_requisicao(spans):
    arm = ArmazenamentoMemoria()
    with trace.get_tracer("teste").start_as_current_span("POST /api/v1/demandas") as span:
        registrar_demanda(arm, demanda("dem-1"), T0, "c")
        esperado = f"{span.get_span_context().trace_id:032x}"
    evento = arm.outbox[0].valor
    assert _trace_id(evento["traceparent"]) == esperado


def test_sem_trace_ativo_envelope_nao_tem_traceparent():
    arm = ArmazenamentoMemoria()
    registrar_demanda(arm, demanda("dem-1"), T0, "c")
    assert "traceparent" not in arm.outbox[0].valor


class _Produtor:
    def __init__(self):
        self.enviadas = []

    async def send_and_wait(self, topico, key, value, headers=None):
        self.enviadas.append((topico, headers, json.loads(value)))


def test_publicador_envia_traceparent_no_header_kafka(spans):
    from demanda.publicador import publicar_pendentes

    arm = ArmazenamentoMemoria()
    with trace.get_tracer("teste").start_as_current_span("requisicao") as span:
        registrar_demanda(arm, demanda("dem-1"), T0, "c")
        trace_id = f"{span.get_span_context().trace_id:032x}"
    pendentes = list(arm.outbox)
    arm.reservar_outbox = lambda limite: pendentes
    arm.marcar_outbox_enviada = lambda event_id: None
    produtor = _Produtor()
    asyncio.run(publicar_pendentes(arm, produtor))
    topico, headers, publicado = produtor.enviadas[0]
    assert "traceparent" not in publicado  # envelope com os 8 campos oficiais (CT-E01)
    assert topico == "demanda_criada"
    valor = dict(headers)["traceparent"].decode()
    assert _trace_id(valor) == trace_id  # mesmo trace da requisição
    nomes = [s.name for s in spans.get_finished_spans()]
    assert "kafka.publish demanda_criada" in nomes


def test_consumidor_continua_o_trace_do_header(spans):
    from demanda.consumidor import tratar_mensagem

    traceparent = "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01"
    evento = {"eventId": "e1", "eventType": "produto_cadastrado", "timestamp": "2026-11-12T10:00:00Z",
              "aggregateId": "prod-1", "payload": {"produtoId": "prod-1"}}
    tratar_mensagem(ArmazenamentoMemoria(), "produto_cadastrado", json.dumps(evento).encode(),
                    [("traceparent", traceparent.encode())])
    consumo = [s for s in spans.get_finished_spans() if s.name == "kafka.consume produto_cadastrado"][-1]
    assert f"{consumo.context.trace_id:032x}" == "0af7651916cd43dd8448eb211c80319c"
    assert f"{consumo.parent.span_id:016x}" == "b7ad6b7169203331"


def test_consumidor_usa_traceparent_do_envelope_sem_header(spans):
    from demanda.consumidor import tratar_mensagem

    evento = {"eventId": "e2", "eventType": "produto_cadastrado", "timestamp": "2026-11-12T10:00:00Z",
              "aggregateId": "prod-2", "payload": {"produtoId": "prod-2"},
              "traceparent": "00-1af7651916cd43dd8448eb211c80319c-c7ad6b7169203331-01"}
    tratar_mensagem(ArmazenamentoMemoria(), "produto_cadastrado", json.dumps(evento).encode())
    consumo = [s for s in spans.get_finished_spans() if s.name == "kafka.consume produto_cadastrado"][-1]
    assert f"{consumo.context.trace_id:032x}" == "1af7651916cd43dd8448eb211c80319c"


def test_configurar_sem_endpoint_nao_derruba(monkeypatch):
    pytest.importorskip("fastapi")
    from fastapi import FastAPI

    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    assert telemetria.configurar(FastAPI(), "demanda-service") is True


def test_requisicao_http_vira_span_com_template_da_rota_e_liga_ao_evento(spans, monkeypatch):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from demanda.main import app

    from .helpers import SEGREDO_TESTE, token_teste

    monkeypatch.setenv("JWT_SECRET_KEY", SEGREDO_TESTE)
    monkeypatch.setattr(app.state, "armazenamento", ArmazenamentoMemoria())
    corpo = {"produtoId": "prod-1", "unidade": "L", "quantidade": 10,
             "destino": {"cidade": "Goiânia", "uf": "GO"}}
    r = TestClient(app).post("/api/v1/demandas", json=corpo,
                             headers={"Authorization": f"Bearer {token_teste()}"})
    assert r.status_code == 201
    http = [s for s in spans.get_finished_spans() if s.name == "POST /api/v1/demandas"]
    assert http, [s.name for s in spans.get_finished_spans()]
    evento = app.state.armazenamento.outbox[0].valor
    assert _trace_id(evento["traceparent"]) == f"{http[-1].context.trace_id:032x}"


def test_health_nao_gera_span(spans):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from demanda.main import app

    antes = len(spans.get_finished_spans())
    TestClient(app).get("/health")
    assert all(not s.name.startswith("GET") for s in spans.get_finished_spans()[antes:])
