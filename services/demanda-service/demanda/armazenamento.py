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

from .dominio import Demanda, Frequencia, Status, Tipo, instante_da_ocorrencia


@dataclass
class SaidaOutbox:
    topico: str
    chave: str
    valor: dict


class ArmazenamentoMemoria:
    def __init__(self) -> None:
        self.demandas: dict[str, Demanda] = {}
        self.ocorrencias: set[tuple[str, int]] = set()  # unique (demanda_id, slot)
        self.produtos_excluidos: dict[str, datetime] = {}
        self.eventos_processados: set[str] = set()  # processed_events
        self.outbox: list[SaidaOutbox] = []
        self._profundidade = 0

    _ESTADO = ("demandas", "ocorrencias", "produtos_excluidos", "eventos_processados", "outbox")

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

    def registrar_ocorrencia(self, demanda_id: str, slot: int) -> bool:
        """False se o slot já foi gerado (equivale à violação da chave única no banco)."""
        chave = (demanda_id, slot)
        if chave in self.ocorrencias:
            return False
        self.ocorrencias.add(chave)
        return True

    # --- produtos e empresas (lidos do Banco: public.produto, public.empresa_perfil) ---
    def produto_disponivel(self, produto_id: str) -> bool:
        """Em memória (dev/testes) não há catálogo: só o produto excluído é recusado."""
        return produto_id not in self.produtos_excluidos

    def unidade_do_produto(self, produto_id: str) -> str | None:
        """Em memória não há catálogo: None quer dizer 'não verificado'."""
        return None

    def comprador_habilitado(self, empresa_id: str) -> bool:
        """Em memória não há catálogo: não verifica o perfil COMPRADOR."""
        return True

    def marcar_produto_excluido(self, produto_id: str, quando: datetime) -> None:
        self.produtos_excluidos.setdefault(produto_id, quando)

    # --- idempotência ---
    def marcar_evento_processado(self, event_id: str) -> bool:
        """True se é a primeira vez que este eventId é visto."""
        if event_id in self.eventos_processados:
            return False
        self.eventos_processados.add(event_id)
        return True
