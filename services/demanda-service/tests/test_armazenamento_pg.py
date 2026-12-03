"""Testes contra PostgreSQL real. Rodam só com DATABASE_URL_TESTE apontando para um banco de teste
com as migrações 001 e 002 aplicadas. Sem a variável, são pulados."""
import asyncio
import os
import time

import jwt
import pytest
from fastapi.testclient import TestClient

from demanda.armazenamento_pg import ArmazenamentoPostgres
from demanda.demandas import ProdutoIndisponivel, registrar_demanda
from demanda.dominio import Status
from demanda.main import app
from demanda.publicador import publicar_pendentes

from .helpers import T0, demanda

DSN = os.getenv("DATABASE_URL_TESTE")
pytestmark = pytest.mark.skipif(not DSN, reason="DATABASE_URL_TESTE não definida")
SEGREDO = "segredo-de-teste-com-pelo-menos-32-bytes!"
TABELAS = ("demanda.demanda, demanda.outbox, demanda.processed_events, demanda.ocorrencia, "
           "demanda.produto_excluido, demanda.produto_referencia")


@pytest.fixture(autouse=True)
def limpar_banco(monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", SEGREDO)
    import psycopg
    with psycopg.connect(DSN, autocommit=True) as con:
        con.execute(f"TRUNCATE {TABELAS} RESTART IDENTITY CASCADE")
    original = app.state.armazenamento
    yield
    app.state.armazenamento = original  # não vaza o Postgres para os outros testes


@pytest.fixture
def replicas():
    """Duas instâncias do armazenamento apontando para o mesmo banco, como duas réplicas."""
    r1, r2 = ArmazenamentoPostgres(DSN), ArmazenamentoPostgres(DSN)
    yield r1, r2
    r1.fechar()
    r2.fechar()


def auth(empresa="emp-12"):
    t = jwt.encode({"sub": "usr-3", "empresa_id": empresa, "perfil": "comprador",
                    "exp": int(time.time()) + 300}, SEGREDO, algorithm="HS256")
    return {"Authorization": f"Bearer {t}"}


CORPO = {"produtoId": "prod-1", "unidade": "L", "quantidade": 5000, "precoMaximo": 4.8,
         "destino": {"cidade": "Goiânia", "uf": "GO"}, "tipo": "UNICA"}


def test_duas_replicas_enxergam_a_mesma_demanda(replicas):
    """Critério de aceite do QA: criada numa réplica, lida na outra."""
    r1, r2 = replicas
    app.state.armazenamento = r1
    c = TestClient(app)
    criada = c.post("/api/v1/demandas", json=CORPO, headers=auth()).json()
    app.state.armazenamento = r2  # a próxima chamada cai na outra réplica
    resposta = c.get(f"/api/v1/demandas/{criada['demandaId']}", headers=auth())
    assert resposta.status_code == 200
    assert resposta.json()["produtoId"] == "prod-1"


def test_cancelamento_persiste_entre_instancias(replicas):
    r1, r2 = replicas
    registrar_demanda(r1, demanda("dem-1"), T0, "c")
    from demanda.demandas import cancelar_demanda
    cancelar_demanda(r1, "dem-1", T0, "c")
    assert r2.obter_demanda("dem-1").status is Status.CANCELADA


def test_transacao_com_falha_desfaz_demanda_e_outbox(replicas):
    r1, r2 = replicas
    with pytest.raises(RuntimeError):
        with r1.transacao():
            r1.salvar_demanda(demanda("dem-1"))
            r1.adicionar_outbox("demanda_criada", "dem-1", {"eventId": "e-1"})
            raise RuntimeError("falha no meio")
    assert r2.obter_demanda("dem-1") is None
    assert r2.reservar_outbox(10) == []


def test_outbox_gravada_na_mesma_transacao_e_marcada_como_enviada(replicas):
    r1, _ = replicas
    registrar_demanda(r1, demanda("dem-1"), T0, "c")
    pendentes = r1.reservar_outbox(10)
    assert [p.topico for p in pendentes] == ["demanda_criada"]
    r1.marcar_outbox_enviada(pendentes[0].valor["eventId"])
    assert r1.reservar_outbox(10) == []


def test_ocorrencia_unica_por_slot(replicas):
    r1, r2 = replicas
    assert r1.registrar_ocorrencia("dem-1", 0) is True
    assert r2.registrar_ocorrencia("dem-1", 0) is False  # a outra réplica não gera de novo


def test_produto_excluido_recusa_nova_demanda(replicas):
    r1, r2 = replicas
    r1.marcar_produto_excluido("prod-1", T0)
    with pytest.raises(ProdutoIndisponivel):
        registrar_demanda(r2, demanda("dem-9", produto_id="prod-1"), T0, "c")


class ProdutorFalso:
    def __init__(self):
        self.enviadas = []

    async def send_and_wait(self, topico, key, value):
        self.enviadas.append((topico, key, value))


def test_publicador_envia_pendentes_e_nao_repete(replicas):
    r1, _ = replicas
    registrar_demanda(r1, demanda("dem-1"), T0, "c")
    produtor = ProdutorFalso()
    assert asyncio.run(publicar_pendentes(r1, produtor)) == 1
    topico, chave, _valor = produtor.enviadas[0]
    assert topico == "demanda_criada" and chave == b"dem-1"
    assert asyncio.run(publicar_pendentes(r1, produtor)) == 0  # já enviada, não repete
