"""CT-E07: registro dos nossos contratos no Schema Registry (servidor HTTP local de mentira)."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from demanda import schema_registry


@pytest.fixture
def registry():
    recebidos = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            corpo = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            recebidos.append((self.path, self.headers["Content-Type"], corpo))
            resposta = json.dumps({"id": len(recebidos)}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/vnd.schemaregistry.v1+json")
            self.send_header("Content-Length", str(len(resposta)))
            self.end_headers()
            self.wfile.write(resposta)

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}", recebidos
    srv.shutdown()
    srv.server_close()


def test_registra_os_tres_topicos_proprios_como_json(registry):
    url, recebidos = registry
    ids = schema_registry.registrar_schemas(url)
    assert set(ids) == {"demanda_criada-value", "demanda_recorrente_gerada-value", "demanda_cancelada-value"}
    for caminho, tipo, corpo in recebidos:
        assert caminho.startswith("/subjects/") and caminho.endswith("-value/versions")
        assert tipo == "application/vnd.schemaregistry.v1+json"
        assert corpo["schemaType"] == "JSON"
        assert json.loads(corpo["schema"])["type"] == "object"  # o schema vai como texto JSON


def test_sem_url_nao_faz_nada(monkeypatch):
    monkeypatch.delenv("SCHEMA_REGISTRY_URL", raising=False)
    schema_registry.registrar_no_startup()  # não levanta


def test_registry_fora_do_ar_so_gera_log(monkeypatch, caplog):
    monkeypatch.setenv("SCHEMA_REGISTRY_URL", "http://127.0.0.1:9")
    schema_registry.registrar_no_startup()
    assert any("não foi possível registrar" in r.getMessage() for r in caplog.records)


def test_acha_a_pasta_dos_contratos_no_repositorio(monkeypatch):
    monkeypatch.delenv("CONTRATOS_DIR", raising=False)
    assert (schema_registry.pasta_contratos() / "demanda_criada.schema.json").is_file()
