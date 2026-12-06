"""Armazenamento em PostgreSQL (schema `demanda`), com a mesma interface de ArmazenamentoMemoria.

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
from datetime import date, datetime, time, timezone
from decimal import Decimal

from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from .armazenamento import SaidaOutbox
from .dominio import Demanda, Frequencia, Status, Tipo, instante_da_ocorrencia

# Tabela de negócio do Banco (public.demanda) + detalhes nossos (demanda.detalhe), pelo mesmo id.
_COLUNAS = ("d.id, d.tipo_demanda, d.comprador_id, d.produto_id, x.unidade, d.quantidade_desejada, "
            "d.preco_maximo, x.cidade, x.uf, d.data_limite, d.frequencia, d.status, d.data_criacao, "
            "x.criado_por_empresa, x.criado_por_usuario, x.proximo_slot, x.cancelada_em, "
            "x.frequencia_segundos")
_FROM = "FROM public.demanda d JOIN demanda.detalhe x ON x.demanda_id = d.id"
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

    def ping(self) -> bool:
        try:
            with self._pool.connection(timeout=TIMEOUT_PING_S) as c, c.cursor() as cur:
                cur.execute("SELECT 1")
                return cur.fetchone() == (1,)
        except Exception:
            return False

    # --- conversão ---
    @staticmethod
    def _para_demanda(r) -> Demanda:
        (demanda_id, tipo, comprador_id, produto_id, unidade, quantidade, preco_maximo, cidade, uf,
         prazo, frequencia, status, criado_em, criado_empresa, criado_usuario, proximo_slot,
         cancelada_em, frequencia_segundos) = r
        return Demanda(
            demanda_id=str(demanda_id), comprador_id=str(comprador_id), produto_id=str(produto_id),
            unidade=unidade,
            quantidade=Decimal(quantidade), destino={"cidade": cidade, "uf": uf},
            tipo=Tipo(tipo), criado_por={"empresaId": criado_empresa, "usuarioId": criado_usuario},
            criado_em=criado_em, preco_maximo=Decimal(preco_maximo) if preco_maximo is not None else None,
            prazo_desejado=_data_para_datetime(prazo), frequencia=Frequencia(frequencia) if frequencia else None,
            status=Status(status), proximo_slot=proximo_slot, cancelada_em=cancelada_em,
            frequencia_segundos=frequencia_segundos,
        )

    # --- demandas ---
    def obter_demanda(self, demanda_id: str, bloquear: bool = False) -> Demanda | None:
        did = _uuid_ou_none(demanda_id)
        if did is None:
            return None
        sql = f"SELECT {_COLUNAS} {_FROM} WHERE d.id = %s"
        if bloquear:
            sql += " FOR UPDATE"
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
        with self._cursor() as cur:
            cur.execute(
                """
                INSERT INTO public.demanda (id, comprador_id, produto_id, quantidade_desejada,
                    tipo_demanda, preco_maximo, frequencia, data_limite, status, data_criacao)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (id) DO UPDATE SET status = EXCLUDED.status
                """,
                (d.demanda_id, d.comprador_id, d.produto_id, int(d.quantidade), d.tipo.value,
                 d.preco_maximo, d.frequencia.value if d.frequencia else None, prazo,
                 d.status.value, d.criado_em),
            )
            cur.execute(
                """
                INSERT INTO demanda.detalhe (demanda_id, unidade, cidade, uf, criado_por_empresa,
                    criado_por_usuario, proximo_slot, cancelada_em, frequencia_segundos)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (demanda_id) DO UPDATE SET proximo_slot = EXCLUDED.proximo_slot,
                    cancelada_em = EXCLUDED.cancelada_em
                """,
                (d.demanda_id, d.unidade, destino["cidade"], destino["uf"],
                 d.criado_por["empresaId"], d.criado_por["usuarioId"], d.proximo_slot, d.cancelada_em,
                 d.frequencia_segundos),
            )

    def listar_demandas_do_comprador(self, empresa_id: str) -> list[Demanda]:
        eid = _uuid_ou_none(empresa_id)
        if eid is None:
            return []
        with self._cursor() as cur:
            cur.execute(f"SELECT {_COLUNAS} {_FROM} WHERE d.comprador_id = %s ORDER BY d.data_criacao", (eid,))
            return [self._para_demanda(r) for r in cur.fetchall()]

    def demandas_ativas_do_produto(self, produto_id: str) -> list[Demanda]:
        with self._cursor() as cur:
            cur.execute(f"SELECT {_COLUNAS} {_FROM} "
                        "WHERE d.produto_id = %s AND d.status = 'ATIVA'", (_uuid_ou_none(produto_id),))
            return [self._para_demanda(r) for r in cur.fetchall()]

    def recorrentes_vencidas(self, agora: datetime) -> list[Demanda]:
        with self._cursor() as cur:
            cur.execute(f"SELECT {_COLUNAS} {_FROM} WHERE d.tipo_demanda = 'RECORRENTE' "
                        "AND d.status = 'ATIVA' AND x.proximo_slot IS NOT NULL")
            candidatas = [self._para_demanda(r) for r in cur.fetchall()]
        return [d for d in candidatas
                if instante_da_ocorrencia(d, d.proximo_slot) <= agora]

    # --- ocorrências, produtos, idempotência ---
    def registrar_ocorrencia(self, demanda_id: str, slot: int) -> bool:
        with self._cursor() as cur:
            cur.execute("INSERT INTO demanda.ocorrencia (demanda_id, slot) VALUES (%s, %s) "
                        "ON CONFLICT DO NOTHING RETURNING 1", (_uuid_ou_none(demanda_id), slot))
            return cur.fetchone() is not None

    def produto_disponivel(self, produto_id: str) -> bool:
        """O produto precisa ser conhecido e não pode ter sido excluído (evento).

        Conhecido = está na cópia local `demanda.produto_referencia` (alimentada por
        produto_cadastrado) ou, enquanto o tópico não está no ar, em `public.produto` do Banco.
        """
        pid = _uuid_ou_none(produto_id)
        if pid is None:
            return False
        with self._cursor() as cur:
            cur.execute("SELECT 1 FROM demanda.produto_excluido WHERE produto_id = %s", (pid,))
            if cur.fetchone() is not None:
                return False
            cur.execute("SELECT ativo FROM demanda.produto_referencia WHERE produto_id = %s", (pid,))
            r = cur.fetchone()
            if r is not None:
                return bool(r[0])
            cur.execute("SELECT 1 FROM public.produto WHERE id = %s", (pid,))
            return cur.fetchone() is not None

    def unidade_do_produto(self, produto_id: str) -> str | None:
        pid = _uuid_ou_none(produto_id)
        if pid is None:
            return None
        with self._cursor() as cur:
            cur.execute("SELECT unidade FROM demanda.produto_referencia WHERE produto_id = %s", (pid,))
            r = cur.fetchone()
        return r[0] if r else None

    def ultimo_evento_do_produto(self, produto_id: str) -> datetime | None:
        pid = _uuid_ou_none(produto_id)
        if pid is None:
            return None
        with self._cursor() as cur:
            cur.execute("SELECT evento_em FROM demanda.produto_referencia WHERE produto_id = %s", (pid,))
            r = cur.fetchone()
        return r[0] if r else None

    def marcar_produto_excluido(self, produto_id: str, quando: datetime,
                                evento_em: datetime | None = None) -> None:
        pid = _uuid_ou_none(produto_id)
        if pid is None:
            return
        with self._cursor() as cur:
            cur.execute("INSERT INTO demanda.produto_excluido (produto_id, excluido_em) VALUES (%s, %s) "
                        "ON CONFLICT DO NOTHING", (pid, quando))
            cur.execute(
                """
                INSERT INTO demanda.produto_referencia (produto_id, ativo, evento_em)
                VALUES (%(id)s, FALSE, %(em)s)
                ON CONFLICT (produto_id) DO UPDATE
                    SET ativo = FALSE,
                        evento_em = GREATEST(demanda.produto_referencia.evento_em, EXCLUDED.evento_em),
                        atualizado_em = NOW()
                """,
                {"id": pid, "em": evento_em or quando},
            )

    def salvar_produto_referencia(self, produto_id: str, nome: str | None, unidade: str | None,
                                  evento_em: datetime) -> bool:
        """Upsert ordenado: só aplica se o evento é mais novo que o último aplicado."""
        pid = _uuid_ou_none(produto_id)
        if pid is None:
            return False  # ids do Banco são UUID; um id fora do formato nunca será usado
        with self._cursor() as cur:
            cur.execute(
                """
                INSERT INTO demanda.produto_referencia (produto_id, nome, unidade, ativo, evento_em)
                VALUES (%(id)s, %(nome)s, %(unidade)s,
                        NOT EXISTS (SELECT 1 FROM demanda.produto_excluido WHERE produto_id = %(id)s),
                        %(em)s)
                ON CONFLICT (produto_id) DO UPDATE
                    SET nome = EXCLUDED.nome, unidade = EXCLUDED.unidade,
                        ativo = EXCLUDED.ativo, evento_em = EXCLUDED.evento_em,
                        atualizado_em = NOW()
                    WHERE demanda.produto_referencia.evento_em < EXCLUDED.evento_em
                RETURNING 1
                """,
                {"id": pid, "nome": nome, "unidade": unidade, "em": evento_em},
            )
            return cur.fetchone() is not None

    def salvar_empresa_referencia(self, empresa_id: str, razao_social: str | None, cnpj: str | None,
                                  compradora: bool, ativa: bool, evento_em: datetime) -> bool:
        """Upsert ordenado: só aplica se o evento é mais novo que o último aplicado."""
        eid = _uuid_ou_none(empresa_id)
        if eid is None:
            return False
        with self._cursor() as cur:
            cur.execute(
                """
                INSERT INTO demanda.empresa_referencia
                    (empresa_id, razao_social, cnpj, compradora, ativa, evento_em)
                VALUES (%(id)s, %(razao)s, %(cnpj)s, %(compradora)s, %(ativa)s, %(em)s)
                ON CONFLICT (empresa_id) DO UPDATE
                    SET razao_social = EXCLUDED.razao_social, cnpj = EXCLUDED.cnpj,
                        compradora = EXCLUDED.compradora, ativa = EXCLUDED.ativa,
                        evento_em = EXCLUDED.evento_em, atualizado_em = NOW()
                    WHERE demanda.empresa_referencia.evento_em < EXCLUDED.evento_em
                RETURNING 1
                """,
                {"id": eid, "razao": razao_social, "cnpj": cnpj, "compradora": compradora,
                 "ativa": ativa, "em": evento_em},
            )
            return cur.fetchone() is not None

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
