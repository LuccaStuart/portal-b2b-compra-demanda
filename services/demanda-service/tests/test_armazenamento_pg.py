"""Testes contra PostgreSQL real. Rodam só com DATABASE_URL_TESTE apontando para um banco de teste
com o esquema oficial do grupo de Banco aplicado (zzMaverick/BDSD: 01_estrutura.sql,
02_carga_perfis.sql e migrations/*.sql, incluindo a 007 do schema demanda).
DATABASE_URL_TESTE deve usar o svc_demanda (só DML, como no RDS); DATABASE_URL_TESTE_ADMIN,
um usuário que pode TRUNCATE, para limpar e semear. Sem DATABASE_URL_TESTE, são pulados."""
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
# Limpeza e massa de teste com um usuário que pode TRUNCATE (o svc_demanda só tem DML, como no RDS).
DSN_ADMIN = os.getenv("DATABASE_URL_TESTE_ADMIN") or DSN
pytestmark = pytest.mark.skipif(not DSN, reason="DATABASE_URL_TESTE não definida")
SEGREDO = "segredo-de-teste-com-pelo-menos-32-bytes!"
# Tabelas do Banco (public) e as nossas (schema demanda). Empresa, produto e categoria são
# semeados pelo fixture, porque o Banco exige que existam (chaves estrangeiras).
TABELAS = ("public.demanda, demanda.detalhe, demanda.outbox, demanda.processed_events, "
           "demanda.ocorrencia")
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
    with psycopg.connect(DSN_ADMIN, autocommit=True) as con:
        con.execute(f"TRUNCATE {TABELAS} CASCADE")
        con.execute("INSERT INTO public.categoria_produto (id, nome) VALUES (%s, 'Teste') "
                    "ON CONFLICT DO NOTHING", (CATEGORIA_ID,))
        # Produto ativo e sem unidade (não restringe) no início de cada teste.
        con.execute("INSERT INTO public.produto (id, categoria_id, nome) VALUES (%s, %s, 'Produto teste') "
                    "ON CONFLICT (id) DO UPDATE SET ativo = TRUE, unidade_medida = NULL",
                    (PRODUTO_ID, CATEGORIA_ID))
        con.execute("INSERT INTO public.empresa (id, razao_social, cnpj, email, senha_hash) "
                    "VALUES (%s, 'Empresa teste', '00000000000191', 'teste@empresa.local', 'hash') "
                    "ON CONFLICT DO NOTHING", (EMPRESA_ID,))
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
    r1.salvar_demanda(demanda(DEM1, recorrente=True))  # ocorrencia tem FK para public.demanda
    assert r1.registrar_ocorrencia(DEM1, 0) is True
    assert r2.registrar_ocorrencia(DEM1, 0) is False  # a outra réplica não gera de novo


def _produto(**campos):
    """Simula o serviço de Produtos alterando public.produto (dono da tabela)."""
    import psycopg
    sets = ", ".join(f"{k} = %({k})s" for k in campos)
    with psycopg.connect(DSN_ADMIN, autocommit=True) as con:
        con.execute(f"UPDATE public.produto SET {sets} WHERE id = %(id)s", {**campos, "id": PRODUTO_ID})


def test_produto_inativo_recusa_nova_demanda(replicas):
    _, r2 = replicas
    _produto(ativo=False)
    with pytest.raises(ProdutoIndisponivel):
        registrar_demanda(r2, demanda(DEM9, produto_id=PRODUTO_ID), T0, "c")


def test_produto_inexistente_recusa_nova_demanda(replicas):
    r1, _ = replicas
    with pytest.raises(ProdutoIndisponivel):
        registrar_demanda(r1, demanda(DEM9, produto_id="99999999-9999-9999-9999-999999999999"), T0, "c")


def test_unidade_vem_de_public_produto(replicas):
    """A unidade da demanda é a do produto (BDSD 007), com nomes por extenso normalizados."""
    from demanda.demandas import UnidadeIncompativel
    r1, r2 = replicas
    _produto(unidade_medida="Quilograma")
    assert r2.unidade_do_produto(PRODUTO_ID) == "KG"
    with pytest.raises(UnidadeIncompativel):
        registrar_demanda(r2, demanda(DEM1), T0, "c")  # demanda de teste é em L
    _produto(unidade_medida="Litro")
    registrar_demanda(r1, demanda(DEM1), T0, "c")
    assert r2.obter_demanda(DEM1).unidade == "L"


def test_evento_produto_excluido_cancela_demandas_sem_gravar_em_produto(replicas):
    from demanda.produtos import tratar_produto_excluido
    r1, r2 = replicas
    registrar_demanda(r1, demanda(DEM1), T0, "c")
    evento = {"eventId": "evt-excl-1", "eventType": "produto_excluido", "aggregateId": PRODUTO_ID,
              "timestamp": "2026-11-10T16:00:00Z", "payload": {"produtoId": PRODUTO_ID}}
    assert tratar_produto_excluido(r2, evento, T0) == 1
    assert r1.obter_demanda(DEM1).status is Status.CANCELADA
    assert tratar_produto_excluido(r2, evento, T0) == 0  # repetido: idempotente
    assert r1.produto_disponivel(PRODUTO_ID) is True  # public.produto é do grupo de Produtos


def test_frequencia_em_segundos_persiste(replicas):
    """RF-05.2: frequencia_segundos gravada em demanda.detalhe e lida pela outra réplica."""
    r1, r2 = replicas
    d = replace(demanda(DEM1, recorrente=True), frequencia=None, frequencia_segundos=10)
    registrar_demanda(r1, d, T0, "c")
    lida = r2.obter_demanda(DEM1)
    assert lida.frequencia_segundos == 10 and lida.frequencia is None


def test_proximo_slot_calculado_das_ocorrencias(replicas):
    """Sem coluna proximo_slot: sai do último slot em demanda.ocorrencia, sem rajada após parada."""
    from datetime import timedelta
    from demanda.recorrencia import executar_ciclo
    r1, r2 = replicas
    d = replace(demanda(DEM1, recorrente=True), frequencia=None, frequencia_segundos=10)
    registrar_demanda(r1, d, T0, "c")  # gera o slot 0 na criação
    assert r2.obter_demanda(DEM1).proximo_slot == 1
    assert executar_ciclo(r2, T0 + timedelta(seconds=5)) == 0  # ainda não venceu
    assert executar_ciclo(r2, T0 + timedelta(seconds=10)) == 1
    assert r1.obter_demanda(DEM1).proximo_slot == 2
    # Serviço parado ~55 s: gera UMA ocorrência (slot 2) e pula para o próximo slot futuro.
    assert executar_ciclo(r1, T0 + timedelta(seconds=65)) == 1
    assert r2.obter_demanda(DEM1).proximo_slot == 7
    assert executar_ciclo(r2, T0 + timedelta(seconds=66)) == 0


def test_cancelar_recorrente_para_o_agendador(replicas):
    from datetime import timedelta
    from demanda.demandas import cancelar_demanda
    from demanda.recorrencia import executar_ciclo
    r1, r2 = replicas
    registrar_demanda(r1, demanda(DEM1, recorrente=True), T0, "c")  # semanal
    cancelar_demanda(r1, DEM1, T0, "c")
    assert r2.obter_demanda(DEM1).proximo_slot is None
    assert executar_ciclo(r2, T0 + timedelta(days=30)) == 0


def test_empresa_cadastrada_nao_precisa_de_copia_local(replicas):
    r1, _ = replicas
    assert r1.salvar_empresa_referencia(EMPRESA_ID, "Empresa", "00000000000191", True, True, T0) is True


# ---------- demandas abertas para o fornecedor (RF-07) ----------

EMPRESA2_ID = "11111111-1111-1111-1111-111111111112"
PRODUTO2_ID = "22222222-2222-2222-2222-222222222223"
DEM2 = "aaaaaaaa-0000-0000-0000-000000000002"
DEM3 = "aaaaaaaa-0000-0000-0000-000000000003"
DEM4 = "aaaaaaaa-0000-0000-0000-000000000004"


@pytest.fixture
def abertas(replicas):
    """Duas empresas e dois produtos: DEM1 (GO), DEM2 (SP, recorrente, outra empresa),
    DEM3 (outro produto) e DEM4 (cancelada)."""
    import psycopg
    from demanda.demandas import cancelar_demanda
    with psycopg.connect(DSN_ADMIN, autocommit=True) as con:
        con.execute("INSERT INTO public.empresa (id, razao_social, cnpj, email, senha_hash) "
                    "VALUES (%s, 'Empresa 2', '00000000000272', 'teste2@empresa.local', 'hash') "
                    "ON CONFLICT DO NOTHING", (EMPRESA2_ID,))
        con.execute("INSERT INTO public.produto (id, categoria_id, nome) VALUES (%s, %s, 'Produto 2') "
                    "ON CONFLICT DO NOTHING", (PRODUTO2_ID, CATEGORIA_ID))
    _produto(unidade_medida="Litro")
    r1, r2 = replicas
    registrar_demanda(r1, demanda(DEM1), T0, "c")
    registrar_demanda(r1, replace(demanda(DEM2, recorrente=True), comprador_id=EMPRESA2_ID,
                                  destino={"cidade": "São Paulo", "uf": "SP"}), T0, "c")
    registrar_demanda(r1, demanda(DEM3, produto_id=PRODUTO2_ID), T0, "c")
    registrar_demanda(r1, demanda(DEM4), T0, "c")
    cancelar_demanda(r1, DEM4, T0, "c")
    return r2


def test_listar_abertas_cruza_empresas_e_filtra(abertas):
    from demanda.dominio import Tipo

    def ids(**filtros):
        return {d.demanda_id for d in abertas.listar_demandas_abertas(**filtros)}
    assert ids() == {DEM1, DEM2, DEM3}  # duas empresas, sem a cancelada
    assert ids(produto_id=PRODUTO_ID) == {DEM1, DEM2}
    assert ids(uf="SP") == {DEM2}
    assert ids(tipo=Tipo.UNICA) == {DEM1, DEM3}
    assert ids(produto_id=PRODUTO_ID, uf="GO", tipo=Tipo.UNICA) == {DEM1}
    assert ids(produto_id="nao-e-uuid") == set()


def test_resumo_abertas_soma_por_uf(abertas):
    assert abertas.resumo_demandas_abertas(PRODUTO_ID) == {
        "unidade": "L", "totalDemandas": 2, "quantidadeTotal": 10000,
        "porUf": [{"uf": "GO", "totalDemandas": 1, "quantidadeTotal": 5000},
                  {"uf": "SP", "totalDemandas": 1, "quantidadeTotal": 5000}]}
    vazio = {"unidade": None, "totalDemandas": 0, "quantidadeTotal": 0, "porUf": []}
    assert abertas.resumo_demandas_abertas("99999999-9999-9999-9999-999999999999") == vazio
    assert abertas.resumo_demandas_abertas("nao-e-uuid") == vazio


def test_rotas_abertas_no_postgres_nao_vazam_comprador(abertas):
    app.state.armazenamento = abertas
    c = TestClient(app)
    h = {"Authorization": f"Bearer {token_teste(empresa=EMPRESA2_ID, escopo='SUPPLIER')}"}
    lista = c.get("/api/v1/demandas/abertas", headers=h)
    resumo = c.get("/api/v1/demandas/abertas/resumo", params={"produtoId": PRODUTO_ID}, headers=h)
    assert lista.status_code == resumo.status_code == 200
    assert lista.json()["total"] == 3 and resumo.json()["quantidadeTotal"] == 10000
    for proibido in ("compradorId", "precoMaximo", "criadoPor", EMPRESA_ID, EMPRESA2_ID, "usr-3"):
        assert proibido not in lista.text + resumo.text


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
