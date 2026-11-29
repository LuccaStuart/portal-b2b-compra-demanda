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


def test_rota_provisoria_do_gateway():
    c = TestClient(app)
    assert c.get("/api/v1/demandas").json()["items"] == []
    assert c.get("/api/v1/demandas?size=101").status_code == 422
