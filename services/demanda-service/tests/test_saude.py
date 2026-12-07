from fastapi.testclient import TestClient
from demanda.main import app


def test_saude():
    r = TestClient(app).get("/saude")
    assert r.status_code == 200
    assert r.json()["status"] == "UP"


def test_health_e_ready_para_o_deploy():
    c = TestClient(app)
    r = c.get("/health")
    assert r.status_code == 200
    assert set(r.json()) == {"status", "service", "timestamp"}
    assert c.get("/health/ready").status_code == 200


def test_listagem_exige_token():
    # A rota provisória virou a listagem real: sem token, 401 (detalhes em test_api.py).
    r = TestClient(app).get("/api/v1/demandas")
    assert r.status_code == 401
    assert r.headers["content-type"].startswith("application/problem+json")


def _ready_com(monkeypatch, banco_ok: bool, kafka: str | None = None):
    import demanda.main as m
    if kafka:
        monkeypatch.setenv("KAFKA_BOOTSTRAP", kafka)
    else:
        monkeypatch.delenv("KAFKA_BOOTSTRAP", raising=False)
    monkeypatch.setattr(m.app.state, "armazenamento", type("A", (), {"ping": lambda self: banco_ok})(),
                        raising=False)
    c = TestClient(m.app)
    return c.get("/health/ready"), c.get("/health")


def test_ready_reflete_dependencias_banco_fora_503(monkeypatch):
    """Issue #19: sem banco, /health/ready = 503 DEPENDENCIA_INDISPONIVEL; /health segue 200."""
    ready, health = _ready_com(monkeypatch, banco_ok=False)
    assert ready.status_code == 503
    assert ready.json()["codigo"] == "DEPENDENCIA_INDISPONIVEL"
    assert health.status_code == 200


def test_ready_volta_a_200_quando_banco_volta(monkeypatch):
    ready, _ = _ready_com(monkeypatch, banco_ok=True)
    assert ready.status_code == 200


def test_health_live_responde_200_mesmo_com_dependencias_fora(monkeypatch):
    """Exigida pelo kit (GUIA-DEPLOY-GRUPOS). Liveness não depende de banco nem de Kafka."""
    import demanda.main as m
    monkeypatch.setenv("KAFKA_BOOTSTRAP", "127.0.0.1:1")
    monkeypatch.setattr(m.app.state, "armazenamento", type("A", (), {"ping": lambda self: False})(),
                        raising=False)
    c = TestClient(m.app)
    r = c.get("/health/live")
    assert r.status_code == 200
    assert r.json()["status"] == "UP" and r.json()["service"] == "demanda-service"
    assert c.get("/health/ready").status_code == 503  # só a prontidão reflete as dependências
