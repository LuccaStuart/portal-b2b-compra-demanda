"""Modelo de domínio da demanda e regras de calendário da recorrência."""
from __future__ import annotations

import calendar
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from enum import Enum

# Namespace fixo: o ocorrenciaId é derivado de (demandaId, slot), então reenviar o
# mesmo slot (retry do agendador, reinício do serviço) gera sempre o mesmo UUID.
NAMESPACE_OCORRENCIA = uuid.UUID("6f1d7a52-3c0e-4b8a-9e47-2a5c8d1b0f93")


class Tipo(str, Enum):
    UNICA = "UNICA"
    RECORRENTE = "RECORRENTE"


class Status(str, Enum):
    ATIVA = "ATIVA"
    CANCELADA = "CANCELADA"


class Frequencia(str, Enum):
    # Valores provisórios: o doc 03 ainda diz "valores a definir".
    DIARIA = "DIARIA"
    SEMANAL = "SEMANAL"
    QUINZENAL = "QUINZENAL"
    MENSAL = "MENSAL"


@dataclass
class Demanda:
    demanda_id: str
    comprador_id: str
    produto_id: str
    unidade: str
    quantidade: Decimal
    destino: dict  # {"cidade": ..., "uf": ...}
    tipo: Tipo
    criado_por: dict  # {"empresaId": ..., "usuarioId": ...}
    criado_em: datetime  # timezone-aware (UTC); também é a âncora da recorrência
    preco_maximo: Decimal | None = None
    prazo_desejado: datetime | None = None
    frequencia: Frequencia | None = None
    # RF-05.2 (versão reduzida da turma): periodicidade em segundos, alternativa a `frequencia`.
    frequencia_segundos: int | None = None
    status: Status = Status.ATIVA
    # Recorrente: índice do próximo slot a gerar. None = nada mais a gerar.
    proximo_slot: int | None = None
    cancelada_em: datetime | None = None


def _somar_meses(base: datetime, meses: int) -> datetime:
    indice = base.month - 1 + meses
    ano, mes = base.year + indice // 12, indice % 12 + 1
    dia = min(base.day, calendar.monthrange(ano, mes)[1])
    return base.replace(year=ano, month=mes, day=dia)


def instante_do_slot(inicio: datetime, frequencia: Frequencia, slot: int) -> datetime:
    """Momento do slot `slot` (0 = primeira ocorrência, na criação).

    Sempre calculado a partir da âncora `inicio`, não do slot anterior, para a data
    não derivar (31/01 -> 28/02 -> 31/03, e não 28/03).
    """
    if frequencia is Frequencia.MENSAL:
        return _somar_meses(inicio, slot)
    dias = {Frequencia.DIARIA: 1, Frequencia.SEMANAL: 7, Frequencia.QUINZENAL: 14}[frequencia]
    return inicio + timedelta(days=dias * slot)


def instante_da_ocorrencia(d: "Demanda", slot: int) -> datetime:
    """Momento do slot de uma demanda recorrente, pela frequência em segundos ou pelo calendário."""
    if d.frequencia_segundos:
        return d.criado_em + timedelta(seconds=d.frequencia_segundos * slot)
    if d.frequencia is None:
        raise ValueError(f"demanda {d.demanda_id} sem frequência")
    return instante_do_slot(d.criado_em, d.frequencia, slot)


def id_ocorrencia(demanda_id: str, slot: int) -> str:
    return str(uuid.uuid5(NAMESPACE_OCORRENCIA, f"{demanda_id}:{slot}"))
