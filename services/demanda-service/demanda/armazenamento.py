"""Armazenamento em memória com transação.

Existe para que a lógica de recorrência e de produto_excluido possa ser escrita e testada
antes de o Postgres e a Outbox ficarem prontos. Quando eles chegarem, a implementação
Postgres expõe os mesmos métodos: `transacao()` vira a transação do banco e
`adicionar_outbox()` vira o INSERT na tabela `outbox` (mesma transação da demanda).
"""
from __future__ import annotations

import copy
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from .dominio import Demanda, Frequencia, Status, Tipo, instante_da_ocorrencia


@dataclass
class SaidaOutbox:
    topico: str
    chave: str
    valor: dict


@dataclass
class ProdutoReferencia:
    """Cópia local do produto (tabela demanda.produto_referencia)."""
    produto_id: str
    nome: str | None
    unidade: str | None
    ativo: bool
    evento_em: datetime  # timestamp do último evento aplicado (ordem)


@dataclass
class EmpresaReferencia:
    """Cópia local da empresa (tabela demanda.empresa_referencia)."""
    empresa_id: str
    razao_social: str | None
    cnpj: str | None
    compradora: bool
    ativa: bool
    evento_em: datetime


class ArmazenamentoMemoria:
    def __init__(self) -> None:
        self.demandas: dict[str, Demanda] = {}
        self.ocorrencias: set[tuple[str, int]] = set()  # unique (demanda_id, slot)
        self.produtos_excluidos: dict[str, datetime] = {}
        self.produtos_referencia: dict[str, ProdutoReferencia] = {}
        self.empresas_referencia: dict[str, EmpresaReferencia] = {}
        self.eventos_processados: set[str] = set()  # processed_events
        self.outbox: list[SaidaOutbox] = []
        self._profundidade = 0

    _ESTADO = ("demandas", "ocorrencias", "produtos_excluidos", "produtos_referencia",
               "empresas_referencia", "eventos_processados", "outbox")

    @contextmanager
    def transacao(self):
        """Tudo ou nada. Reentrante: só a transação mais externa desfaz."""
        if self._profundidade > 0:
            self._profundidade += 1
            try:
                yield self
            finally:
                self._profundidade -= 1
            return
        copia = {nome: copy.deepcopy(getattr(self, nome)) for nome in self._ESTADO}
        self._profundidade = 1
        try:
            yield self
        except BaseException:
            for nome, valor in copia.items():
                setattr(self, nome, valor)
            raise
        finally:
            self._profundidade = 0

    # --- acesso às demandas (mesma interface que a versão Postgres) ---
    def obter_demanda(self, demanda_id: str, bloquear: bool = False) -> Demanda | None:
        return self.demandas.get(demanda_id)

    def existe_demanda(self, demanda_id: str) -> bool:
        return demanda_id in self.demandas

    def salvar_demanda(self, d: Demanda) -> None:
        self.demandas[d.demanda_id] = d

    def listar_demandas_do_comprador(self, empresa_id: str) -> list[Demanda]:
        return [d for d in self.demandas.values() if d.comprador_id == empresa_id]

    def listar_demandas_abertas(self, produto_id: str | None = None, uf: str | None = None,
                                tipo: Tipo | None = None) -> list[Demanda]:
        """Demandas ATIVAS de TODAS as empresas. Quem chama não pode expor o comprador nem o preço."""
        return [d for d in self.demandas.values()
                if d.status is Status.ATIVA
                and (produto_id is None or d.produto_id == produto_id)
                and (uf is None or d.destino["uf"] == uf)
                and (tipo is None or d.tipo is tipo)]

    def resumo_demandas_abertas(self, produto_id: str) -> dict:
        """Quantas demandas ATIVAS o produto tem e quanto somam, no total e por UF."""
        abertas = self.listar_demandas_abertas(produto_id)
        por_uf: dict[str, list[Decimal]] = {}
        for d in abertas:
            por_uf.setdefault(d.destino["uf"], []).append(d.quantidade)
        return {
            "unidade": self.unidade_do_produto(produto_id) or (abertas[0].unidade if abertas else None),
            "totalDemandas": len(abertas),
            "quantidadeTotal": sum(d.quantidade for d in abertas),
            "porUf": [{"uf": uf, "totalDemandas": len(q), "quantidadeTotal": sum(q)}
                      for uf, q in sorted(por_uf.items())],
        }

    def ping(self) -> bool:
        return True

    # --- outbox ---
    def adicionar_outbox(self, topico: str, chave: str, valor: dict) -> None:
        self.outbox.append(SaidaOutbox(topico, chave, valor))

    # --- demandas ---
    def demandas_ativas_do_produto(self, produto_id: str) -> list[Demanda]:
        return [d for d in self.demandas.values()
                if d.produto_id == produto_id and d.status is Status.ATIVA]

    def recorrentes_vencidas(self, agora: datetime) -> list[Demanda]:
        """Modelos recorrentes ativos cujo próximo slot já chegou."""
        return [d for d in self.demandas.values()
                if d.tipo is Tipo.RECORRENTE and d.status is Status.ATIVA
                and d.proximo_slot is not None
                and instante_da_ocorrencia(d, d.proximo_slot) <= agora]

    def registrar_ocorrencia(self, demanda_id: str, slot: int, gerada_em: datetime | None = None) -> bool:
        """False se o slot já foi gerado (equivale à violação da chave única no banco)."""
        chave = (demanda_id, slot)
        if chave in self.ocorrencias:
            return False
        self.ocorrencias.add(chave)
        return True

    # --- produtos ---
    def produto_disponivel(self, produto_id: str) -> bool:
        """Em memória (dev/testes) um produto desconhecido é aceito; só o excluído é recusado."""
        if produto_id in self.produtos_excluidos:
            return False
        ref = self.produtos_referencia.get(produto_id)
        return ref is None or ref.ativo

    def unidade_do_produto(self, produto_id: str) -> str | None:
        ref = self.produtos_referencia.get(produto_id)
        return ref.unidade if ref else None

    def ultimo_evento_do_produto(self, produto_id: str) -> datetime | None:
        ref = self.produtos_referencia.get(produto_id)
        return ref.evento_em if ref else None

    def marcar_produto_excluido(self, produto_id: str, quando: datetime,
                                evento_em: datetime | None = None) -> None:
        self.produtos_excluidos.setdefault(produto_id, quando)
        ref = self.produtos_referencia.get(produto_id)
        if ref is None:
            ref = self.produtos_referencia[produto_id] = ProdutoReferencia(
                produto_id, None, None, ativo=False, evento_em=evento_em or quando)
        ref.ativo = False
        if evento_em is not None and evento_em > ref.evento_em:
            ref.evento_em = evento_em

    def salvar_produto_referencia(self, produto_id: str, nome: str | None, unidade: str | None,
                                  evento_em: datetime) -> bool:
        """Upsert ordenado: False (sem mudança) se já há um evento mais novo aplicado."""
        atual = self.produtos_referencia.get(produto_id)
        if atual is not None and atual.evento_em >= evento_em:
            return False
        self.produtos_referencia[produto_id] = ProdutoReferencia(
            produto_id, nome, unidade, ativo=produto_id not in self.produtos_excluidos,
            evento_em=evento_em)
        return True

    # --- empresas ---
    def salvar_empresa_referencia(self, empresa_id: str, razao_social: str | None, cnpj: str | None,
                                  compradora: bool, ativa: bool, evento_em: datetime) -> bool:
        """Upsert ordenado: False (sem mudança) se já há um evento mais novo aplicado."""
        atual = self.empresas_referencia.get(empresa_id)
        if atual is not None and atual.evento_em >= evento_em:
            return False
        self.empresas_referencia[empresa_id] = EmpresaReferencia(
            empresa_id, razao_social, cnpj, compradora, ativa, evento_em)
        return True

    # --- idempotência ---
    def marcar_evento_processado(self, event_id: str) -> bool:
        """True se é a primeira vez que este eventId é visto."""
        if event_id in self.eventos_processados:
            return False
        self.eventos_processados.add(event_id)
        return True
