"""Armazenamento em PostgreSQL (schema `demanda`), com a mesma interface de ArmazenamentoMemoria.

- `transacao()` vira uma transação do banco. Chamadas aninhadas reaproveitam a transação externa.
- `obter_demanda(..., bloquear=True)` usa SELECT ... FOR UPDATE: duas réplicas não geram a mesma
  ocorrência nem cancelam a mesma demanda ao mesmo tempo.
- A outbox é gravada na mesma transação da demanda; o publicador (publicador.py) envia ao Kafka.

Pool de conexões limitado a 5 por réplica (regra do kit, RNF-10).
"""
from __future__ import annotations

import json
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal

from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from .armazenamento import SaidaOutbox
from .dominio import Demanda, Frequencia, Status, Tipo, instante_do_slot

_COLUNAS = ("id, tipo, comprador_id, produto_id, unidade, quantidade, preco_maximo, cidade, uf, "
            "prazo_desejado, frequencia, status, criado_em, criado_por_empresa, criado_por_usuario, "
            "proximo_slot, cancelada_em")


class ArmazenamentoPostgres:
    def __init__(self, dsn: str, schema: str = "demanda", tamanho_pool: int = 5) -> None:
        if schema != "demanda":
            raise ValueError("schema fixo em 'demanda' (regra de isolamento de banco)")
        self._pool = ConnectionPool(dsn, min_size=1, max_size=tamanho_pool, open=True,
                                    kwargs={"autocommit": False})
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
            with self._pool.connection() as c, c.cursor() as cur:
                cur.execute("SELECT 1")
                return cur.fetchone() == (1,)
        except Exception:
            return False

    # --- conversão ---
    @staticmethod
    def _para_demanda(r) -> Demanda:
        (demanda_id, tipo, comprador_id, produto_id, unidade, quantidade, preco_maximo, cidade, uf,
         prazo, frequencia, status, criado_em, criado_empresa, criado_usuario, proximo_slot,
         cancelada_em) = r
        return Demanda(
            demanda_id=demanda_id, comprador_id=comprador_id, produto_id=produto_id, unidade=unidade,
            quantidade=Decimal(quantidade), destino={"cidade": cidade, "uf": uf},
            tipo=Tipo(tipo), criado_por={"empresaId": criado_empresa, "usuarioId": criado_usuario},
            criado_em=criado_em, preco_maximo=Decimal(preco_maximo) if preco_maximo is not None else None,
            prazo_desejado=prazo, frequencia=Frequencia(frequencia) if frequencia else None,
            status=Status(status), proximo_slot=proximo_slot, cancelada_em=cancelada_em,
        )

    # --- demandas ---
    def obter_demanda(self, demanda_id: str, bloquear: bool = False) -> Demanda | None:
        sql = f"SELECT {_COLUNAS} FROM demanda.demanda WHERE id = %s"
        if bloquear:
            sql += " FOR UPDATE"
        with self._cursor() as cur:
            cur.execute(sql, (demanda_id,))
            r = cur.fetchone()
        return self._para_demanda(r) if r else None

    def existe_demanda(self, demanda_id: str) -> bool:
        with self._cursor() as cur:
            cur.execute("SELECT 1 FROM demanda.demanda WHERE id = %s", (demanda_id,))
            return cur.fetchone() is not None

    def salvar_demanda(self, d: Demanda) -> None:
        destino = d.destino
        with self._cursor() as cur:
            cur.execute(
                """
                INSERT INTO demanda.demanda (id, tipo, comprador_id, produto_id, unidade, quantidade,
                    preco_maximo, cidade, uf, prazo_desejado, frequencia, status, criado_em,
                    criado_por_empresa, criado_por_usuario, proximo_slot, cancelada_em)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (id) DO UPDATE SET status = EXCLUDED.status,
                    proximo_slot = EXCLUDED.proximo_slot, cancelada_em = EXCLUDED.cancelada_em
                """,
                (d.demanda_id, d.tipo.value, d.comprador_id, d.produto_id, d.unidade, d.quantidade,
                 d.preco_maximo, destino["cidade"], destino["uf"], d.prazo_desejado,
                 d.frequencia.value if d.frequencia else None, d.status.value, d.criado_em,
                 d.criado_por["empresaId"], d.criado_por["usuarioId"], d.proximo_slot, d.cancelada_em),
            )

    def listar_demandas_do_comprador(self, empresa_id: str) -> list[Demanda]:
        with self._cursor() as cur:
            cur.execute(f"SELECT {_COLUNAS} FROM demanda.demanda WHERE comprador_id = %s", (empresa_id,))
            return [self._para_demanda(r) for r in cur.fetchall()]

    def demandas_ativas_do_produto(self, produto_id: str) -> list[Demanda]:
        with self._cursor() as cur:
            cur.execute(f"SELECT {_COLUNAS} FROM demanda.demanda "
                        "WHERE produto_id = %s AND status = 'ATIVA'", (produto_id,))
            return [self._para_demanda(r) for r in cur.fetchall()]

    def recorrentes_vencidas(self, agora: datetime) -> list[Demanda]:
        with self._cursor() as cur:
            cur.execute(f"SELECT {_COLUNAS} FROM demanda.demanda WHERE tipo = 'RECORRENTE' "
                        "AND status = 'ATIVA' AND proximo_slot IS NOT NULL")
            candidatas = [self._para_demanda(r) for r in cur.fetchall()]
        return [d for d in candidatas
                if instante_do_slot(d.criado_em, d.frequencia, d.proximo_slot) <= agora]

    # --- ocorrências, produtos, idempotência ---
    def registrar_ocorrencia(self, demanda_id: str, slot: int) -> bool:
        with self._cursor() as cur:
            cur.execute("INSERT INTO demanda.ocorrencia (demanda_id, slot) VALUES (%s, %s) "
                        "ON CONFLICT DO NOTHING RETURNING 1", (demanda_id, slot))
            return cur.fetchone() is not None

    def produto_disponivel(self, produto_id: str) -> bool:
        with self._cursor() as cur:
            cur.execute("SELECT 1 FROM demanda.produto_excluido WHERE produto_id = %s", (produto_id,))
            return cur.fetchone() is None

    def marcar_produto_excluido(self, produto_id: str, quando: datetime) -> None:
        with self._cursor() as cur:
            cur.execute("INSERT INTO demanda.produto_excluido (produto_id, excluido_em) VALUES (%s, %s) "
                        "ON CONFLICT DO NOTHING", (produto_id, quando))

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
