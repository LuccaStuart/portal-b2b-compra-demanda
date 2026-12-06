"""empresa_cadastrada (Identity) alimenta demanda.empresa_referencia."""
import json

import pytest

from demanda.armazenamento import ArmazenamentoMemoria
from demanda.consumidor import tratar_mensagem
from demanda.empresas import tratar_empresa_cadastrada
from demanda.produtos import EventoInvalido

TENANT = "01900000-0000-7000-8000-000000000010"


def _evento(event_id="01900000-0000-7000-9000-000000000001", timestamp="2026-11-09T20:00:00Z",
            scopes=("BUYER", "SUPPLIER"), status="ACTIVE", **payload):
    """Formato do Identity-Service (envelope + espelho snake_case na raiz)."""
    return {
        "eventId": event_id, "eventType": "empresa_cadastrada", "eventVersion": "1.0",
        "timestamp": timestamp, "source": "identity-service", "correlationId": "c",
        "aggregateId": TENANT,
        "payload": {"tenantId": TENANT, "cnpj": "11222333000181", "legalName": "AgroBrasil S.A.",
                    "status": status, "scopes": list(scopes), **payload},
        "tenant_id": TENANT, "legal_name": "AgroBrasil S.A.", "cnpj": "11222333000181",
    }


def test_preenche_empresa_referencia():
    arm = ArmazenamentoMemoria()
    assert tratar_empresa_cadastrada(arm, _evento()) is True
    e = arm.empresas_referencia[TENANT]
    assert (e.razao_social, e.cnpj, e.compradora, e.ativa) == ("AgroBrasil S.A.", "11222333000181", True, True)


def test_empresa_sem_escopo_buyer_nao_e_compradora():
    arm = ArmazenamentoMemoria()
    tratar_empresa_cadastrada(arm, _evento(scopes=("SUPPLIER",)))
    assert arm.empresas_referencia[TENANT].compradora is False


def test_repetido_e_mais_antigo_ignorados():
    arm = ArmazenamentoMemoria()
    tratar_empresa_cadastrada(arm, _evento())
    assert tratar_empresa_cadastrada(arm, _evento()) is False
    assert tratar_empresa_cadastrada(arm, _evento(event_id="e-velho", timestamp="2026-11-01T00:00:00Z",
                                                  status="BLOCKED")) is False
    assert arm.empresas_referencia[TENANT].ativa is True


def test_aceita_so_os_campos_da_raiz_em_snake_case():
    arm = ArmazenamentoMemoria()
    ev = _evento()
    ev["payload"] = {}
    tratar_empresa_cadastrada(arm, ev)
    assert arm.empresas_referencia[TENANT].razao_social == "AgroBrasil S.A."


@pytest.mark.parametrize("estragar", [
    lambda e: e.update(eventType="produto_cadastrado"),
    lambda e: e.pop("eventId"),
    lambda e: e.pop("timestamp"),
    lambda e: (e["payload"].pop("tenantId"), e.pop("tenant_id"), e.pop("aggregateId")),
])
def test_malformado_recusado(estragar):
    ev = _evento()
    estragar(ev)
    with pytest.raises(EventoInvalido):
        tratar_empresa_cadastrada(ArmazenamentoMemoria(), ev)


def test_consumidor_despacha_empresa_cadastrada():
    arm = ArmazenamentoMemoria()
    tratar_mensagem(arm, "empresa_cadastrada", json.dumps(_evento()).encode())
    assert TENANT in arm.empresas_referencia
