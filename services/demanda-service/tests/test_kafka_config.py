import pytest

from demanda.kafka_config import opcoes_kafka


def test_local_plaintext_sem_credenciais():
    assert opcoes_kafka({}) == {"security_protocol": "PLAINTEXT"}


def test_sasl_ssl_exige_credenciais():
    with pytest.raises(ValueError):
        opcoes_kafka({"KAFKA_SECURITY_PROTOCOL": "SASL_SSL"})


def test_sasl_ssl_monta_opcoes():
    op = opcoes_kafka({
        "KAFKA_SECURITY_PROTOCOL": "SASL_SSL",
        "KAFKA_SASL_USERNAME": "svc_demanda",
        "KAFKA_SASL_PASSWORD": "segredo",
    })
    assert op["security_protocol"] == "SASL_SSL"
    assert op["sasl_mechanism"] == "SCRAM-SHA-256"
    assert op["sasl_plain_username"] == "svc_demanda"
    assert "ssl_context" in op


def test_broker_alcancavel_sem_broker_no_ar():
    from demanda.kafka_config import broker_alcancavel
    # porta 1 em localhost não tem serviço escutando
    assert broker_alcancavel("127.0.0.1:1", timeout=0.2) is False


def test_broker_alcancavel_com_servidor_no_ar():
    import socket
    from demanda.kafka_config import broker_alcancavel
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        porta = s.getsockname()[1]
        assert broker_alcancavel(f"127.0.0.1:1,127.0.0.1:{porta}", timeout=1.0) is True


def test_ready_recusa_quando_kafka_fora(monkeypatch):
    from fastapi.testclient import TestClient
    import demanda.main as m
    original = getattr(m.app.state, "armazenamento", None)
    monkeypatch.setenv("KAFKA_BOOTSTRAP", "127.0.0.1:1")
    m.app.state.armazenamento = type("A", (), {"ping": lambda self: True})()
    try:
        r = TestClient(m.app).get("/health/ready")
    finally:
        if original is None:
            del m.app.state.armazenamento
        else:
            m.app.state.armazenamento = original
    assert r.status_code == 503
    assert r.json()["codigo"] == "DEPENDENCIA_INDISPONIVEL"
