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
