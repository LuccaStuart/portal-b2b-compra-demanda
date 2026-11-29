from fastapi.testclient import TestClient
from demanda.main import app


def test_saude():
    r = TestClient(app).get("/saude")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_health_e_ready_para_o_deploy():
    c = TestClient(app)
    assert c.get("/health").status_code == 200
    assert c.get("/health/ready").status_code == 200
