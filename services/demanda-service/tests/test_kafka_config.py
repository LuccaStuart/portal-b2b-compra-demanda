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
