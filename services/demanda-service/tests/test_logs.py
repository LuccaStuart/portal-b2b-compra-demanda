"""Logs JSON em stdout no formato do kit (SW-07, RF-15)."""
import json
import logging
import sys

from demanda import logs


def _registro(msg="demanda criada", cid="cid-1", exc=None):
    r = logging.LogRecord("demanda.api", logging.INFO, __file__, 1, msg, None, exc)
    r.correlation_id = cid
    return r


def test_log_sai_em_json_com_os_campos_do_kit():
    linha = json.loads(logs.FormatadorJson("demanda-service").format(_registro()))
    assert {"timestamp", "level", "service", "correlationId", "message"} <= set(linha)
    assert linha["service"] == "demanda-service"
    assert linha["correlationId"] == "cid-1"
    assert linha["level"] == "INFO"
    assert linha["message"] == "demanda criada"


def test_log_fora_de_requisicao_tem_correlation_id_nulo():
    assert json.loads(logs.FormatadorJson("s").format(_registro(cid="-")))["correlationId"] is None


def test_log_com_excecao_continua_uma_linha_json():
    try:
        raise RuntimeError("falhou")
    except RuntimeError:
        texto = logs.FormatadorJson("s").format(_registro(exc=sys.exc_info()))
    assert "\n" not in texto
    assert "RuntimeError" in json.loads(texto)["exception"]


