import json
import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import jwt
from jsonschema import Draft202012Validator, FormatChecker

from demanda.dominio import Demanda, Frequencia, Tipo

CONTRATOS = Path(__file__).resolve().parents[3] / "comum" / "contratos"
T0 = datetime(2026, 11, 10, 15, 0, tzinfo=timezone.utc)


def validar_contrato(evento: dict) -> None:
    schema = json.loads((CONTRATOS / f"{evento['eventType']}.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(evento)
    uuid.UUID(evento["eventId"])  # o validador de formato nem sempre confere uuid


def demanda(demanda_id="dem-1", produto_id="prod-1", recorrente=False,
            frequencia=Frequencia.SEMANAL, criado_em=T0) -> Demanda:
    return Demanda(
        demanda_id=demanda_id, comprador_id="emp-12", produto_id=produto_id, unidade="L",
        quantidade=Decimal("5000"), preco_maximo=Decimal("4.80"),
        destino={"cidade": "Goiânia", "uf": "GO"},
        tipo=Tipo.RECORRENTE if recorrente else Tipo.UNICA,
        frequencia=frequencia if recorrente else None,
        criado_por={"empresaId": "emp-12", "usuarioId": "usr-3"}, criado_em=criado_em,
    )


def eventos(arm, topico):
    return [s.valor for s in arm.outbox if s.topico == topico]


SEGREDO_TESTE = "segredo-de-teste-com-pelo-menos-32-bytes!"


def token_teste(empresa="emp-12", usuario="usr-3", escopo="BUYER", view_mode="SINGLE",
                segredo=SEGREDO_TESTE, alg="HS256", **extra) -> str:
    """Token HS256 com as mesmas claims do Identity (tenant_id, active_scope, view_mode).
    Claim com valor None é omitida."""
    claims = {"sub": usuario, "tenant_id": empresa, "active_scope": escopo,
              "view_mode": view_mode, "exp": int(time.time()) + 300, **extra}
    return jwt.encode({k: v for k, v in claims.items() if v is not None}, segredo, algorithm=alg)
