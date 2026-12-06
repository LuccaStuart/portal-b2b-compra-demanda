"""Consumidor Kafka: retry 1 s / 2 s / 4 s (CT-E05), DLT com cabeçalhos do erro (CT-E06)
e publicação com envelope de 8 campos (CT-E01)."""
import asyncio
import json
from dataclasses import dataclass, field

import pytest

from demanda import consumidor
from demanda.armazenamento import ArmazenamentoMemoria
from demanda.consumidor import cabecalhos_dlt, processar_com_retry, topicos_consumidos
from demanda.publicador import publicar_pendentes


@dataclass
class Msg:
    topic: str
    value: bytes
    key: bytes = b"prod-1"
    partition: int = 2
    offset: int = 41
    headers: list = field(default_factory=lambda: [("traceparent", b"00-abc-def-01")])


def _evento(event_id="e1"):
    return {"eventId": event_id, "eventType": "produto_cadastrado", "timestamp": "2026-11-12T10:00:00Z",
            "aggregateId": "prod-1", "payload": {"produtoId": "prod-1", "unidade": "L"}}


class Dlt:
    def __init__(self, falhar=False):
        self.enviadas, self.falhar = [], falhar

    async def __call__(self, msg, erro, tentativas):
        if self.falhar:
            raise ConnectionError("broker fora")
        self.enviadas.append((msg, erro, tentativas))


def _rodar(arm, msg, dlt, esperas):
    async def esperar(s):
        esperas.append(s)
    return asyncio.run(processar_com_retry(arm, msg, dlt, esperar))


def test_mensagem_ok_nao_vai_ao_dlt():
    arm, dlt, esperas = ArmazenamentoMemoria(), Dlt(), []
    assert _rodar(arm, Msg("produto_cadastrado", json.dumps(_evento()).encode()), dlt, esperas) is True
    assert "prod-1" in arm.produtos_referencia and dlt.enviadas == [] and esperas == []


def test_falha_temporaria_e_recuperada_no_retry(monkeypatch):
    arm, dlt, esperas = ArmazenamentoMemoria(), Dlt(), []
    original = arm.salvar_produto_referencia
    falhas = {"n": 2}

    def instavel(*a, **k):
        if falhas["n"]:
            falhas["n"] -= 1
            raise ConnectionError("banco piscou")
        return original(*a, **k)

    monkeypatch.setattr(arm, "salvar_produto_referencia", instavel)
    assert _rodar(arm, Msg("produto_cadastrado", json.dumps(_evento()).encode()), dlt, esperas) is True
    assert esperas == [1, 2]
    assert dlt.enviadas == []


def test_falha_persistente_tenta_com_1_2_4_s_e_vai_ao_dlt(monkeypatch):
    arm, dlt, esperas = ArmazenamentoMemoria(), Dlt(), []

    def sempre_falha(*a, **k):
        raise ConnectionError("banco fora")

    monkeypatch.setattr(arm, "salvar_produto_referencia", sempre_falha)
    msg = Msg("produto_cadastrado", json.dumps(_evento()).encode())
    assert _rodar(arm, msg, dlt, esperas) is False
    assert esperas == [1, 2, 4]
    [(enviada, erro, tentativas)] = dlt.enviadas
    assert enviada is msg and isinstance(erro, ConnectionError) and tentativas == 4
    assert arm.eventos_processados == set()  # nada aplicado pela metade


@pytest.mark.parametrize("valor", [b"{nao e json", json.dumps({"eventType": "produto_cadastrado"}).encode()])
def test_mensagem_malformada_vai_direto_ao_dlt_sem_retry(valor):
    dlt, esperas = Dlt(), []
    assert _rodar(ArmazenamentoMemoria(), Msg("produto_cadastrado", valor), dlt, esperas) is False
    assert esperas == [] and dlt.enviadas[0][2] == 1


def test_falha_ao_enviar_ao_dlt_sobe_para_nao_confirmar_o_offset():
    with pytest.raises(ConnectionError):
        _rodar(ArmazenamentoMemoria(), Msg("produto_cadastrado", b"lixo"), Dlt(falhar=True), [])


def test_cabecalhos_dlt_tem_origem_e_erro_e_preservam_os_originais():
    msg = Msg("produto_cadastrado", b"x")
    h = dict(cabecalhos_dlt(msg, ValueError("campo X ausente"), 4))
    assert h["traceparent"] == b"00-abc-def-01"
    assert h["dlt.topico_origem"] == b"produto_cadastrado"
    assert h["dlt.particao"] == b"2" and h["dlt.offset"] == b"41"
    assert h["dlt.erro_tipo"] == b"ValueError"
    assert h["dlt.erro_mensagem"] == b"campo X ausente"
    assert h["dlt.tentativas"] == b"4"
    assert h["dlt.servico"] == b"demanda-service"


def test_topico_dlt_e_o_do_kit():
    assert consumidor.TOPICO_DLT == "demanda.dlt"


def test_assina_os_topicos_do_catalogo():
    assert set(topicos_consumidos()) == {"empresa_cadastrada", "produto_cadastrado",
                                         "produto_atualizado", "produto_excluido"}


def test_consumo_supervisionado_reconecta_depois_de_falha(monkeypatch):
    chamadas = []

    async def falha_e_depois_cancela(arm, bootstrap, grupo):
        chamadas.append(1)
        if len(chamadas) == 1:
            raise ConnectionError("broker caiu")
        raise asyncio.CancelledError

    monkeypatch.setattr(consumidor, "_consumir_uma_vez", falha_e_depois_cancela)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(consumidor.consumir_eventos(ArmazenamentoMemoria(), "x:1", espera_reconexao_s=0))
    assert len(chamadas) == 2


# ---------- publicação ----------

class _Produtor:
    def __init__(self):
        self.enviadas = []

    async def send_and_wait(self, topico, key, value, headers=None):
        self.enviadas.append(json.loads(value))


def test_publicado_tem_so_os_8_campos_do_envelope_mesmo_com_traceparent_na_outbox():
    from tests.helpers import T0, demanda
    from demanda.demandas import registrar_demanda

    arm = ArmazenamentoMemoria()
    registrar_demanda(arm, demanda("dem-1"), T0, "c")
    pendentes = list(arm.outbox)
    pendentes[0].valor["traceparent"] = "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01"
    arm.reservar_outbox = lambda limite: pendentes
    arm.marcar_outbox_enviada = lambda event_id: None
    produtor = _Produtor()
    asyncio.run(publicar_pendentes(arm, produtor))
    assert set(produtor.enviadas[0]) == {"eventId", "eventType", "eventVersion", "timestamp", "source",
                                         "correlationId", "aggregateId", "payload"}
