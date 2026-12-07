"""Armazenamento em PostgreSQL, com a mesma interface de ArmazenamentoMemoria.

Desenho (issue #16 / #35, DR-BD-002):
- `public.demanda` é a tabela principal (criada pelo Banco). Comprador, produto e quantidade vêm dela.
- `demanda.detalhe` guarda só o que `public.demanda` não tem: cidade, uf, quem criou, cancelamento e a
  periodicidade em segundos (public.demanda.frequencia fica NULL).
- Unidade e situação do produto vêm de `public.produto` (unidade_medida, ativo).
  Comprador vem de `public.empresa_perfil` + `public.perfil` (perfil COMPRADOR).
- O próximo slot da recorrência não é gravado: sai da última linha de `demanda.ocorrencia`.
- `transacao()` vira uma transação do banco. Chamadas aninhadas reaproveitam a transação externa.
- `obter_demanda(..., bloquear=True)` usa SELECT ... FOR UPDATE: duas réplicas não geram a mesma
  ocorrência nem cancelam a mesma demanda ao mesmo tempo.
- A outbox é gravada na mesma transação da demanda; o publicador (publicador.py) envia ao Kafka.

Pool de conexões limitado a 5 por réplica (regra do kit, RNF-10).
"""
from __future__ import annotations

import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, time, timezone
from decimal import Decimal

from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from .armazenamento import SaidaOutbox
from .dominio import Demanda, Frequencia, Status, Tipo, instante_da_ocorrencia

# Periodicidade gravada em demanda.detalhe.frequencia_segundos. MENSAL é guardado como 30 dias
# (valor aproximado); ao ler, 2592000 volta a ser MENSAL e o calendário é usado.
_SEGUNDOS_POR_FREQUENCIA = {
    Frequencia.DIARIA: 86_400,
    Frequencia.SEMANAL: 604_800,
    Frequencia.QUINZENAL: 1_209_600,
    Frequencia.MENSAL: 2_592_000,
}
_FREQUENCIA_POR_SEGUNDOS = {v: k for k, v in _SEGUNDOS_POR_FREQUENCIA.items()}

_COLUNAS = ("d.id, d.tipo_demanda, d.comprador_id, d.produto_id, p.unidade_medida, d.quantidade_desejada, "
            "d.preco_maximo, x.cidade, x.uf, d.data_limite, x.frequencia_segundos, d.status, d.data_criacao, "
            "x.criado_por_usuario, x.cancelada_em, "
            "(SELECT MAX(o.slot) FROM demanda.ocorrencia o WHERE o.demanda_id = d.id)")
_FROM = ("FROM public.demanda d "
         "JOIN demanda.detalhe x ON x.demanda_id = d.id "
         "JOIN public.produto p ON p.id = d.produto_id")
TIMEOUT_PING_S = 3.0


def _uuid_ou_none(valor: str):
    """IDs do Banco são UUID. Um id que não é UUID nunca existe: devolve None em vez de erro."""
    try:
        return str(uuid.UUID(str(valor)))
    except (ValueError, TypeError, AttributeError):
        return None


def _data_para_datetime(valor):
    if valor is None:
        return None
    if isinstance(valor, datetime):
        return valor
    return datetime.combine(valor, time.min, tzinfo=timezone.utc)


class ArmazenamentoPostgres:
    def __init__(self, dsn: str, schema: str = "demanda", tamanho_pool: int = 5) -> None:
        if schema != "demanda":
            raise ValueError("schema fixo em 'demanda' (regra de isolamento de banco)")
        # connect_timeout e check: com o Postgres fora, a prontidão responde 503 em poucos
        # segundos (issue #19) em vez de esperar o timeout padrão de 30 s do pool.
        self._pool = ConnectionPool(dsn, min_size=1, max_size=tamanho_pool, open=False,
                                    kwargs={"autocommit": False, "connect_timeout": 3},
                                    check=ConnectionPool.check_connection)
        self._pool.open(wait=False)  # sobe mesmo com o banco fora; /health/ready mostra 503
        self._local = threading.local()

    def fechar(self) -> None:
        self._pool.close()

    # --- transação ---
    @contextmanager
    def transacao(self):
        if getattr(self._local, "conn", None) is not None:  # aninhada: usa a externa
            yield self
            return
        with self._pool.connection() as conn:
            with conn.transaction():
                self._local.conn = conn
                try:
                    yield self
                finally:
                    self._local.conn = None

    @contextmanager
    def _cursor(self):
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            with conn.cursor() as cur:
                yield cur
            return
        with self._pool.connection() as c:
            with c.transaction(), c.cursor() as cur:
                yield cur

    # Tabelas do schema demanda que o serviço usa em todo fluxo (as mesmas do desenho da #16).
    _TABELAS_NECESSARIAS = ("demanda.detalhe", "demanda.ocorrencia",
                            "demanda.processed_events", "demanda.outbox")

    def ping(self) -> bool:
        """Pronto para atender: banco responde E as tabelas do schema demanda existem."""
        try:
            with self._pool.connection(timeout=TIMEOUT_PING_S) as c, c.cursor() as cur:
                cur.execute("SELECT 1")
                if cur.fetchone() != (1,):
                    return False
                for tabela in self._TABELAS_NECESSARIAS:
                    cur.execute("SELECT to_regclass(%s)", (tabela,))
                    if cur.fetchone()[0] is None:
                        return False
                return True
        except Exception:
            return False

    # --- conversão ---
    @staticmethod
    def _para_demanda(r) -> Demanda:
        (demanda_id, tipo, comprador_id, produto_id, unidade, quantidade, preco_maximo, cidade, uf,
         prazo, freq_segundos, status, criado_em, criado_usuario, cancelada_em, ultimo_slot) = r
        tipo_e, status_e = Tipo(tipo), Status(status)
        # Próximo slot = o seguinte ao último gerado. Só faz sentido para recorrente ativa.
        proximo = None
        if tipo_e is Tipo.RECORRENTE and status_e is Status.ATIVA:
            proximo = 0 if ultimo_slot is None else ultimo_slot + 1
        frequencia = _FREQUENCIA_POR_SEGUNDOS.get(freq_segundos)
        comprador = str(comprador_id)
        return Demanda(
            demanda_id=str(demanda_id), comprador_id=comprador, produto_id=str(produto_id),
            unidade=unidade,
            quantidade=Decimal(quantidade), destino={"cidade": cidade, "uf": uf},
            tipo=tipo_e, criado_por={"empresaId": comprador, "usuarioId": criado_usuario},
            criado_em=criado_em, preco_maximo=Decimal(preco_maximo) if preco_maximo is not None else None,
            prazo_desejado=_data_para_datetime(prazo),
            frequencia=frequencia,
            # Periodicidade livre (frequenciaSegundos) só quando não bate com uma frequência conhecida.
            frequencia_segundos=freq_segundos if frequencia is None else None,
            status=status_e, proximo_slot=proximo, cancelada_em=cancelada_em,
        )

    # --- demandas ---
    def obter_demanda(self, demanda_id: str, bloquear: bool = False) -> Demanda | None:
        did = _uuid_ou_none(demanda_id)
        if did is None:
            return None
        sql = f"SELECT {_COLUNAS} {_FROM} WHERE d.id = %s"
        if bloquear:
            sql += " FOR UPDATE OF d"
        with self._cursor() as cur:
            cur.execute(sql, (did,))
            r = cur.fetchone()
        return self._para_demanda(r) if r else None

    def existe_demanda(self, demanda_id: str) -> bool:
        did = _uuid_ou_none(demanda_id)
        if did is None:
            return False
        with self._cursor() as cur:
            cur.execute("SELECT 1 FROM public.demanda WHERE id = %s", (did,))
            return cur.fetchone() is not None

    def salvar_demanda(self, d: Demanda) -> None:
        destino = d.destino
        prazo = d.prazo_desejado.date() if d.prazo_desejado else None
        freq_segundos = d.frequencia_segundos
        if freq_segundos is None and d.frequencia is not None:
            freq_segundos = _SEGUNDOS_POR_FREQUENCIA[d.frequencia]
        with self._cursor() as cur:
            cur.execute(
                """
                INSERT INTO public.demanda (id, comprador_id, produto_id, quantidade_desejada,
                    tipo_demanda, preco_maximo, data_limite, status, data_criacao)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (id) DO UPDATE SET status = EXCLUDED.status
                """,
                (d.demanda_id, d.comprador_id, d.produto_id, int(d.quantidade), d.tipo.value,
                 d.preco_maximo, prazo, d.status.value, d.criado_em),
            )
            cur.execute(
                """
                INSERT INTO demanda.detalhe (demanda_id, cidade, uf, criado_por_usuario,
                    cancelada_em, frequencia_segundos)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (demanda_id) DO UPDATE SET cancelada_em = EXCLUDED.cancelada_em
                """,
                (d.demanda_id, destino["cidade"], destino["uf"], d.criado_por["usuarioId"],
                 d.cancelada_em, freq_segundos),
            )

    def listar_demandas_do_comprador(self, empresa_id: str) -> list[Demanda]:
        eid = _uuid_ou_none(empresa_id)
        if eid is None:
            return []
        with self._cursor() as cur:
            cur.execute(f"SELECT {_COLUNAS} {_FROM} WHERE d.comprador_id = %s ORDER BY d.data_criacao", (eid,))
            return [self._para_demanda(r) for r in cur.fetchall()]

    def demandas_ativas_do_produto(self, produto_id: str) -> list[Demanda]:
        pid = _uuid_ou_none(produto_id)
        if pid is None:
            return []
        with self._cursor() as cur:
            cur.execute(f"SELECT {_COLUNAS} {_FROM} WHERE d.produto_id = %s AND d.status = 'ATIVA'", (pid,))
            return [self._para_demanda(r) for r in cur.fetchall()]

    def recorrentes_vencidas(self, agora: datetime) -> list[Demanda]:
        with self._cursor() as cur:
            cur.execute(f"SELECT {_COLUNAS} {_FROM} WHERE d.tipo_demanda = 'RECORRENTE' "
                        "AND d.status = 'ATIVA'")
            candidatas = [self._para_demanda(r) for r in cur.fetchall()]
        return [d for d in candidatas
                if d.proximo_slot is not None
                and instante_da_ocorrencia(d, d.proximo_slot) <= agora]

    # --- ocorrências, produtos, empresas, idempotência ---
    def registrar_ocorrencia(self, demanda_id: str, slot: int) -> bool:
        with self._cursor() as cur:
            cur.execute("INSERT INTO demanda.ocorrencia (demanda_id, slot) VALUES (%s, %s) "
                        "ON CONFLICT DO NOTHING RETURNING 1", (_uuid_ou_none(demanda_id), slot))
            return cur.fetchone() is not None

    def produto_disponivel(self, produto_id: str) -> bool:
        """O produto existe em public.produto e está ativo (ativo = false quando o dono o exclui)."""
        pid = _uuid_ou_none(produto_id)
        if pid is None:
            return False
        with self._cursor() as cur:
            cur.execute("SELECT ativo FROM public.produto WHERE id = %s", (pid,))
            r = cur.fetchone()
        return r is not None and r[0] is True

    def unidade_do_produto(self, produto_id: str) -> str | None:
        pid = _uuid_ou_none(produto_id)
        if pid is None:
            return None
        with self._cursor() as cur:
            cur.execute("SELECT unidade_medida FROM public.produto WHERE id = %s", (pid,))
            r = cur.fetchone()
        return r[0] if r else None

    def comprador_habilitado(self, empresa_id: str) -> bool:
        """A empresa tem o perfil COMPRADOR ativo em public.empresa_perfil."""
        eid = _uuid_ou_none(empresa_id)
        if eid is None:
            return False
        with self._cursor() as cur:
            cur.execute("SELECT 1 FROM public.empresa_perfil ep "
                        "JOIN public.perfil p ON p.id = ep.perfil_id "
                        "WHERE ep.empresa_id = %s AND ep.ativo AND p.ativo AND p.nome = 'COMPRADOR'",
                        (eid,))
            return cur.fetchone() is not None

    def marcar_produto_excluido(self, produto_id: str, quando: datetime) -> None:
        """No-op: quem exclui o produto é o dono (Produtos), que põe public.produto.ativo = false.
        O cancelamento das demandas do produto é feito por tratar_produto_excluido."""

    def marcar_evento_processado(self, event_id: str) -> bool:
        with self._cursor() as cur:
            cur.execute("INSERT INTO demanda.processed_events (event_id) VALUES (%s) "
                        "ON CONFLICT DO NOTHING RETURNING 1", (event_id,))
            return cur.fetchone() is not None

    # --- outbox ---
    def adicionar_outbox(self, topico: str, chave: str, valor: dict) -> None:
        with self._cursor() as cur:
            cur.execute("INSERT INTO demanda.outbox (id, event_type, aggregate_id, payload) "
                        "VALUES (%s, %s, %s, %s)",
                        (valor["eventId"], topico, chave, Jsonb(valor)))

    def reservar_outbox(self, limite: int) -> list[SaidaOutbox]:
        """Pega pendentes com lock: outra réplica do publicador pula estas linhas."""
        with self._cursor() as cur:
            cur.execute("SELECT id, event_type, aggregate_id, payload FROM demanda.outbox "
                        "WHERE enviado_em IS NULL ORDER BY criado_em, id "
                        "LIMIT %s FOR UPDATE SKIP LOCKED", (limite,))
            return [SaidaOutbox(topico=t, chave=k, valor=p) for (_id, t, k, p) in cur.fetchall()]

    def marcar_outbox_enviada(self, event_id: str) -> None:
        with self._cursor() as cur:
            cur.execute("UPDATE demanda.outbox SET enviado_em = NOW() WHERE id = %s", (event_id,))
