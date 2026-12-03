"""Configuração de segurança do cliente Kafka (Redpanda), lida das variáveis de ambiente.

Local: sem variáveis, usa PLAINTEXT (broker de teste).
AWS (RNF-20): KAFKA_SECURITY_PROTOCOL=SASL_SSL, SCRAM-SHA-256 e usuário/senha do serviço.
"""
from __future__ import annotations

import os
import ssl


def opcoes_kafka(env: dict | None = None) -> dict:
    """Devolve os argumentos extras para AIOKafkaProducer/AIOKafkaConsumer."""
    env = os.environ if env is None else env
    protocolo = env.get("KAFKA_SECURITY_PROTOCOL", "PLAINTEXT").upper()
    opcoes: dict = {"security_protocol": protocolo}
    if protocolo in ("SASL_SSL", "SASL_PLAINTEXT"):
        usuario = env.get("KAFKA_SASL_USERNAME")
        senha = env.get("KAFKA_SASL_PASSWORD")
        if not usuario or not senha:
            raise ValueError("KAFKA_SASL_USERNAME e KAFKA_SASL_PASSWORD são obrigatórios com SASL")
        opcoes["sasl_mechanism"] = env.get("KAFKA_SASL_MECHANISM", "SCRAM-SHA-256")
        opcoes["sasl_plain_username"] = usuario
        opcoes["sasl_plain_password"] = senha
    if protocolo in ("SSL", "SASL_SSL"):
        cafile = env.get("KAFKA_SSL_CAFILE")
        contexto = ssl.create_default_context(cafile=cafile) if cafile else ssl.create_default_context()
        opcoes["ssl_context"] = contexto
    return opcoes
