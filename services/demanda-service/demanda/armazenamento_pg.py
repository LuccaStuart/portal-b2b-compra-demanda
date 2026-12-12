"""Armazenamento em PostgreSQL (schema `demanda`), com a mesma interface de ArmazenamentoMemoria.

- `transacao()` vira uma transação do banco. Chamadas aninhadas reaproveitam a transação externa.
- `obter_demanda(..., bloquear=True)` usa SELECT ... FOR UPDATE: duas réplicas não geram a mesma
  ocorrência nem cancelam a mesma demanda ao mesmo tempo.
- A outbox é gravada na mesma transação da demanda; o publicador (publicador.py) envia ao Kafka.

Segue o esquema oficial do grupo de Banco (zzMaverick/BDSD, migration 007), sem tabelas extras:
- `demanda.detalhe` guarda só destino, usuário criador, cancelamento e frequência em segundos.
- A unidade da demanda é `public.produto.unidade_medida`; a empresa criadora é
  `public.demanda.comprador_id`.
- O próximo slot da recorrência é calculado de `demanda.ocorrencia` (último slot e quando saiu).
- Produto disponível e unidade vêm de `public.produto` (dono: Fornecimento e Produtos), e empresa
  de `public.empresa` (dono: Identity). Não há cópia local: os eventos produto_* e
  empresa_cadastrada só marcam o eventId como processado e, no caso de produto_excluido,
  cancelam as demandas.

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
# Unidade vem do produto; último slot gerado e quando, da tabela de ocorrências.
_COLUNAS = ("d.id, d.tipo_demanda, d.comprador_id, d.produto_id, p.unidade_medida, d.quantidade_desejada, "
            "d.preco_maximo, x.cidade, x.uf, d.data_limite, d.frequencia, d.status, d.data_criacao, "
            "x.criado_por_usuario, x.cancelada_em, x.frequencia_segundos, o.slot, o.gerada_em")
_FROM = ("FROM public.demanda d JOIN demanda.detalhe x ON x.demanda_id = d.id "
         "LEFT JOIN public.produto p ON p.id = d.produto_id "
         "LEFT JOIN LATERAL (SELECT slot, gerada_em FROM demanda.ocorrencia "
         "WHERE demanda_id = d.id ORDER BY slot DESC LIMIT 1) o ON TRUE")
# Unidades aceitas pela API e os nomes por extenso que o cadastro de produto pode usar.
_UNIDADES = {"KG": "KG", "QUILO": "KG", "QUILOS": "KG", "QUILOGRAMA": "KG", "QUILOGRAMAS": "KG",
             "KILO": "KG", "KILOS": "KG", "TON": "TON", "T": "TON", "TONELADA": "TON",
             "TONELADAS": "TON", "UN": "UN", "UND": "UN", "UNID": "UN", "UNIDADE": "UN",
             "UNIDADES": "UN", "CX": "CX", "CAIXA": "CX", "CAIXAS": "CX", "L": "L", "LT": "L",
             "LITRO": "L", "LITROS": "L"}
TIMEOUT_PING_S = 3.0


def _uuid_ou_none(valor: str):
    """IDs do Banco são UUID. Um id que não é UUID nunca existe: devolve None em vez de erro."""
    try:
        return str(uuid.UUID(str(valor)))
    except (ValueError, TypeError, AttributeError):
        return None


def normalizar_unidade(valor) -> str | None:
    """Unidade de `public.produto.unidade_medida` no formato da API, ou None se não reconhecida."""
    if not isinstance(valor, str):
        return None
    return _UNIDADES.get(valor.strip().upper())


def _unidade_exibida(valor: str | None) -> str:
    """Produto sem unidade reconhecida: devolve o texto do cadastro (ou "UN" se vazio)."""
    return normalizar_unidade(valor) or (valor.strip() if valor and valor.strip() else "UN")


def proximo_slot_calculado(d: Demanda, ultimo_slot: int | None, gerado_em: datetime | None) -> int | None:
    """Próximo slot a gerar, pela mesma regra de `recorrencia.gerar_ocorrencia`.

    Sem ocorrência ainda: slot 0. Depois: o primeiro slot após o último cujo instante é
    posterior ao momento em que o último foi gerado (pula slots atrasados, sem rajada).
    Demanda única ou não ativa: None (nada a gerar).
    """
    if d.tipo is not Tipo.RECORRENTE or d.status is not Status.ATIVA:
        return None
    if ultimo_slot is None:
        return 0
    proximo = ultimo_slot + 1
    if gerado_em is None:
        return proximo
    if d.frequencia_segundos:  # conta direta: evita laço longo com frequência de segundos
        decorridos = (gerado_em - d.criado_em).total_seconds()
        return max(proximo, int(decorridos // d.frequencia_segundos) + 1)
    while instante_da_ocorrencia(d, proximo) <= gerado_em:
        proximo += 1
    return proximo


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
         prazo, frequencia, status, criado_em, criado_usuario, cancelada_em, frequencia_segundos,
         ultimo_slot, gerado_em) = r
        d = Demanda(
            demanda_id=str(demanda_id), comprador_id=str(comprador_id), produto_id=str(produto_id),
            unidade=_unidade_exibida(unidade),
            quantidade=Decimal(quantidade), destino={"cidade": cidade, "uf": uf},
            tipo=Tipo(tipo), criado_por={"empresaId": str(comprador_id), "usuarioId": criado_usuario},
            criado_em=criado_em, preco_maximo=Decimal(preco_maximo) if preco_maximo is not None else None,
            prazo_desejado=_data_para_datetime(prazo), frequencia=Frequencia(frequencia) if frequencia else None,
            status=Status(status), cancelada_em=cancelada_em,
            frequencia_segundos=frequencia_segundos,
        )
        d.proximo_slot = proximo_slot_calculado(d, ultimo_slot, gerado_em)
        return d

    # --- demandas ---
    def obter_demanda(self, demanda_id: str, bloquear: bool = False) -> Demanda | None:
        did = _uuid_ou_none(demanda_id)
        if did is None:
            return None
        sql = f"SELECT {_COLUNAS} {_FROM} WHERE d.id = %s"
        if bloquear:
            sql += " FOR UPDATE OF d, x"  # só a demanda; produto e ocorrências não são travados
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
                INSERT INTO demanda.detalhe (demanda_id, cidade, uf, criado_por_usuario,
                    cancelada_em, frequencia_segundos)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (demanda_id) DO UPDATE SET cancelada_em = EXCLUDED.cancelada_em
                """,
                (d.demanda_id, destino["cidade"], destino["uf"], d.criado_por["usuarioId"],
                 d.cancelada_em, d.frequencia_segundos),
            )

    def listar_demandas_do_comprador(self, empresa_id: str) -> list[Demanda]:
        eid = _uuid_ou_none(empresa_id)
        if eid is None:
            return []
        with self._cursor() as cur:
            cur.execute(f"SELECT {_COLUNAS} {_FROM} WHERE d.comprador_id = %s ORDER BY d.data_criacao", (eid,))
            return [self._para_demanda(r) for r in cur.fetchall()]

    def listar_demandas_abertas(self, produto_id: str | None = None, uf: str | None = None,
                                tipo: Tipo | None = None) -> list[Demanda]:
        """Demandas ATIVAS de TODAS as empresas. Quem chama não pode expor o comprador nem o preço."""
        condicoes, valores = ["d.status = 'ATIVA'"], []
        if produto_id is not None:
            condicoes.append("d.produto_id = %s")
            valores.append(_uuid_ou_none(produto_id))  # id que não é UUID vira NULL: nenhuma linha
        if uf is not None:
            condicoes.append("x.uf = %s")
            valores.append(uf)
        if tipo is not None:
            condicoes.append("d.tipo_demanda = %s")
            valores.append(tipo.value)
        with self._cursor() as cur:
            cur.execute(f"SELECT {_COLUNAS} {_FROM} WHERE {' AND '.join(condicoes)}", valores)
            return [self._para_demanda(r) for r in cur.fetchall()]

    def resumo_demandas_abertas(self, produto_id: str) -> dict:
        """Quantas demandas ATIVAS o produto tem e quanto somam, no total e por UF."""
        pid = _uuid_ou_none(produto_id)
        with self._cursor() as cur:
            cur.execute("SELECT unidade_medida FROM public.produto WHERE id = %s", (pid,))
            produto = cur.fetchone()
            cur.execute("SELECT x.uf, COUNT(*), SUM(d.quantidade_desejada) "
                        "FROM public.demanda d JOIN demanda.detalhe x ON x.demanda_id = d.id "
                        "WHERE d.produto_id = %s AND d.status = 'ATIVA' GROUP BY x.uf ORDER BY x.uf", (pid,))
            linhas = cur.fetchall()
        return {
            "unidade": _unidade_exibida(produto[0]) if produto else None,
            "totalDemandas": sum(n for _, n, _q in linhas),
            "quantidadeTotal": sum(q for _, _n, q in linhas),
            "porUf": [{"uf": uf, "totalDemandas": n, "quantidadeTotal": q} for uf, n, q in linhas],
        }

    def demandas_ativas_do_produto(self, produto_id: str) -> list[Demanda]:
        with self._cursor() as cur:
            cur.execute(f"SELECT {_COLUNAS} {_FROM} "
                        "WHERE d.produto_id = %s AND d.status = 'ATIVA'", (_uuid_ou_none(produto_id),))
            return [self._para_demanda(r) for r in cur.fetchall()]

    def recorrentes_vencidas(self, agora: datetime) -> list[Demanda]:
        with self._cursor() as cur:
            cur.execute(f"SELECT {_COLUNAS} {_FROM} WHERE d.tipo_demanda = 'RECORRENTE' "
                        "AND d.status = 'ATIVA'")
            candidatas = [self._para_demanda(r) for r in cur.fetchall()]
        return [d for d in candidatas
                if instante_da_ocorrencia(d, d.proximo_slot) <= agora]

    # --- ocorrências, produtos, idempotência ---
    def registrar_ocorrencia(self, demanda_id: str, slot: int, gerada_em: datetime | None = None) -> bool:
        """`gerada_em` é o relógio do serviço; dele sai o cálculo do próximo slot."""
        with self._cursor() as cur:
            cur.execute("INSERT INTO demanda.ocorrencia (demanda_id, slot, gerada_em) "
                        "VALUES (%s, %s, COALESCE(%s, NOW())) "
                        "ON CONFLICT DO NOTHING RETURNING 1",
                        (_uuid_ou_none(demanda_id), slot, gerada_em))
            return cur.fetchone() is not None

    def produto_disponivel(self, produto_id: str) -> bool:
        """O produto precisa existir em `public.produto` e estar ativo."""
        pid = _uuid_ou_none(produto_id)
        if pid is None:
            return False
        with self._cursor() as cur:
            cur.execute("SELECT ativo FROM public.produto WHERE id = %s", (pid,))
            r = cur.fetchone()
        return bool(r and r[0])

    def unidade_do_produto(self, produto_id: str) -> str | None:
        """Unidade de `public.produto` no formato da API. None = não restringe a demanda."""
        pid = _uuid_ou_none(produto_id)
        if pid is None:
            return None
        with self._cursor() as cur:
            cur.execute("SELECT unidade_medida FROM public.produto WHERE id = %s", (pid,))
            r = cur.fetchone()
        return normalizar_unidade(r[0]) if r else None

    def ultimo_evento_do_produto(self, produto_id: str) -> datetime | None:
        # Sem cópia local não há ordem a conferir: o estado do produto é lido do dono.
        return None

    def marcar_produto_excluido(self, produto_id: str, quando: datetime,
                                evento_em: datetime | None = None) -> None:
        # public.produto é do grupo de Produtos: quem desativa o produto é o serviço deles.
        # Aqui só cancelamos as demandas (feito em produtos.tratar_produto_excluido).
        return None

    def salvar_produto_referencia(self, produto_id: str, nome: str | None, unidade: str | None,
                                  evento_em: datetime) -> bool:
        # Nada a copiar: nome, unidade e situação são lidos de public.produto na hora.
        return True

    def salvar_empresa_referencia(self, empresa_id: str, razao_social: str | None, cnpj: str | None,
                                  compradora: bool, ativa: bool, evento_em: datetime) -> bool:
        # Nada a copiar: o Identity grava a empresa em public.empresa (BDSD, migration 015).
        return True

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
