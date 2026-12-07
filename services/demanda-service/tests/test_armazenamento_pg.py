"""Testes contra PostgreSQL real. Rodam só com DATABASE_URL_TESTE apontando para um banco de teste
com o DDL do Banco (01_estrutura.sql) e a migração 003 do demanda-service aplicados.
Sem a variável, são pulados."""
import asyncio
import os
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from demanda.armazenamento_pg import ArmazenamentoPostgres
from demanda.demandas import ProdutoIndisponivel, registrar_demanda
from demanda.dominio import Status
from demanda.main import app
from demanda.publicador import publicar_pendentes

from .helpers import T0, demanda as _demanda_base, token_teste

DSN = os.getenv("DATABASE_URL_TESTE")
pytestmark = pytest.mark.skipif(not DSN, reason="DATABASE_URL_TESTE não definida")
SEGREDO = "segredo-de-teste-com-pelo-menos-32-bytes!"
# Tabelas do Banco (public) e as nossas (schema demanda). Empresa, produto e categoria são
# semeados pelo fixture, porque o Banco exige que existam (chaves estrangeiras).
TABELAS = "public.demanda, demanda.detalhe, demanda.outbox, demanda.processed_events, demanda.ocorrencia"
EMPRESA_ID = "11111111-1111-1111-1111-111111111111"
PRODUTO_ID = "22222222-2222-2222-2222-222222222222"
CATEGORIA_ID = "33333333-3333-3333-3333-333333333333"
DEM1 = "aaaaaaaa-0000-0000-0000-000000000001"
DEM9 = "aaaaaaaa-0000-0000-0000-000000000009"


def demanda(demanda_id=DEM1, produto_id=PRODUTO_ID, recorrente=False):
    """Demanda com ids em UUID, como o Banco exige."""
    base = _demanda_base(demanda_id, produto_id, recorrente)
    return replace(base, comprador_id=EMPRESA_ID, criado_por={"empresaId": EMPRESA_ID, "usuarioId": "usr-3"})


@pytest.fixture(autouse=True)
def limpar_banco(monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", SEGREDO)
    import psycopg
    with psycopg.connect(DSN, autocommit=True) as con:
        con.execute(f"TRUNCATE {TABELAS} CASCADE")
        con.execute("INSERT INTO public.categoria_produto (id, nome) VALUES (%s, 'Teste') "
                    "ON CONFLICT DO NOTHING", (CATEGORIA_ID,))
        con.execute("INSERT INTO public.produto (id, categoria_id, nome, unidade_medida) "
                    "VALUES (%s, %s, 'Produto teste', 'L') ON CONFLICT DO NOTHING", (PRODUTO_ID, CATEGORIA_ID))
        con.execute("UPDATE public.produto SET ativo = true, unidade_medida = 'L' WHERE id = %s", (PRODUTO_ID,))
        con.execute("INSERT INTO public.empresa (id, razao_social, cnpj, email, senha_hash) "
                    "VALUES (%s, 'Empresa teste', '00000000000191', 'teste@empresa.local', 'hash') "
                    "ON CONFLICT DO NOTHING", (EMPRESA_ID,))
        con.execute("INSERT INTO public.perfil (id, nome) VALUES (gen_random_uuid(), 'COMPRADOR') "
                    "ON CONFLICT (nome) DO NOTHING")
        con.execute("INSERT INTO public.empresa_perfil (empresa_id, perfil_id) "
                    "SELECT %s, id FROM public.perfil WHERE nome = 'COMPRADOR' ON CONFLICT DO NOTHING",
                    (EMPRESA_ID,))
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


def auth(empresa=EMPRESA_ID):
    t = token_teste(empresa=empresa)
    return {"Authorization": f"Bearer {t}"}


CORPO = {"produtoId": PRODUTO_ID, "unidade": "L", "quantidade": 5000, "precoMaximo": 4.8,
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
    assert resposta.json()["produtoId"] == PRODUTO_ID


def test_cancelamento_persiste_entre_instancias(replicas):
    r1, r2 = replicas
    registrar_demanda(r1, demanda(DEM1), T0, "c")
    from demanda.demandas import cancelar_demanda
    cancelar_demanda(r1, DEM1, T0, "c")
    assert r2.obter_demanda(DEM1).status is Status.CANCELADA


def test_transacao_com_falha_desfaz_demanda_e_outbox(replicas):
    r1, r2 = replicas
    with pytest.raises(RuntimeError):
        with r1.transacao():
            r1.salvar_demanda(demanda(DEM1))
            r1.adicionar_outbox("demanda_criada", DEM1, {"eventId": "e-1"})
            raise RuntimeError("falha no meio")
    assert r2.obter_demanda(DEM1) is None
    assert r2.reservar_outbox(10) == []


def test_outbox_gravada_na_mesma_transacao_e_marcada_como_enviada(replicas):
    r1, _ = replicas
    registrar_demanda(r1, demanda(DEM1), T0, "c")
    pendentes = r1.reservar_outbox(10)
    assert [p.topico for p in pendentes] == ["demanda_criada"]
    r1.marcar_outbox_enviada(pendentes[0].valor["eventId"])
    assert r1.reservar_outbox(10) == []


def test_ocorrencia_unica_por_slot(replicas):
    r1, r2 = replicas
    registrar_demanda(r1, demanda(DEM1, recorrente=True), T0, "c")  # slot 0 já gerado
    assert r1.registrar_ocorrencia(DEM1, 1) is True
    assert r2.registrar_ocorrencia(DEM1, 1) is False
    assert r2.registrar_ocorrencia(DEM1, 0) is False  # slot 0 já existe


def _sql(comando, *params):
    import psycopg
    with psycopg.connect(DSN, autocommit=True) as con:
        con.execute(comando, params)


def test_produto_excluido_recusa_nova_demanda(replicas):
    """Quem exclui é o dono: public.produto.ativo = false. A outra réplica enxerga."""
    r1, r2 = replicas
    _sql("UPDATE public.produto SET ativo = false WHERE id = %s", PRODUTO_ID)
    assert r2.produto_disponivel(PRODUTO_ID) is False
    with pytest.raises(ProdutoIndisponivel):
        registrar_demanda(r1, demanda(DEM9, produto_id=PRODUTO_ID), T0, "c")


def test_unidade_diferente_da_do_produto_e_recusada(replicas):
    from demanda.demandas import UnidadeIncompativel
    r1, _ = replicas
    with pytest.raises(UnidadeIncompativel):
        registrar_demanda(r1, replace(demanda(DEM9), unidade="KG"), T0, "c")  # produto é em L
    assert r1.obter_demanda(DEM9) is None


def test_comprador_sem_perfil_comprador_e_recusado(replicas):
    from demanda.demandas import DemandaInvalida
    r1, _ = replicas
    _sql("DELETE FROM public.empresa_perfil WHERE empresa_id = %s", EMPRESA_ID)
    with pytest.raises(DemandaInvalida):
        registrar_demanda(r1, demanda(DEM9), T0, "c")


def test_frequencia_em_segundos_persiste(replicas):
    """RF-05.2: frequencia_segundos gravada em demanda.detalhe e lida pela outra réplica."""
    r1, r2 = replicas
    d = replace(demanda(DEM1, recorrente=True), frequencia=None, frequencia_segundos=10)
    registrar_demanda(r1, d, T0, "c")
    lida = r2.obter_demanda(DEM1)
    assert lida.frequencia_segundos == 10 and lida.frequencia is None
    assert lida.proximo_slot == 1


def test_frequencia_conhecida_volta_como_enum(replicas):
    """Semanal gravada como 604800 s volta como SEMANAL; o calendário continua o mesmo."""
    from demanda.dominio import Frequencia
    r1, r2 = replicas
    registrar_demanda(r1, demanda(DEM1, recorrente=True), T0, "c")
    lida = r2.obter_demanda(DEM1)
    assert lida.frequencia is Frequencia.SEMANAL and lida.frequencia_segundos is None


class ProdutorFalso:
    def __init__(self):
        self.enviadas = []

    async def send_and_wait(self, topico, key, value, headers=None):
        self.enviadas.append((topico, key, value))


def test_publicador_envia_pendentes_e_nao_repete(replicas):
    r1, _ = replicas
    registrar_demanda(r1, demanda(DEM1), T0, "c")
    produtor = ProdutorFalso()
    assert asyncio.run(publicar_pendentes(r1, produtor)) == 1
    topico, chave, _valor = produtor.enviadas[0]
    assert topico == "demanda_criada" and chave == DEM1.encode()
    assert asyncio.run(publicar_pendentes(r1, produtor)) == 0  # já enviada, não repete
