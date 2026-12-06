"""Registro dos contratos que publicamos no Schema Registry do Redpanda (CT-E07).

A Infra configura a compatibilidade global BACKWARD (scripts/init_topics.sh do kit); cada
serviço registra os schemas dos tópicos de que é dono. Subject = `<tópico>-value`, tipo JSON.
Roda no startup quando SCHEMA_REGISTRY_URL está definida (a infra injeta na AWS). É idempotente:
registrar o mesmo schema de novo devolve o mesmo id. Falha só gera log, nunca derruba o serviço.
"""
from __future__ import annotations

import json
import logging
import os
import urllib.error
import urllib.request
from pathlib import Path

log = logging.getLogger(__name__)

TOPICOS_PROPRIOS = ("demanda_criada", "demanda_recorrente_gerada", "demanda_cancelada")
_TIPO = "application/vnd.schemaregistry.v1+json"


def pasta_contratos() -> Path:
    """CONTRATOS_DIR, ou /app/contratos (imagem Docker), ou comum/contratos (repositório)."""
    candidatos = [os.getenv("CONTRATOS_DIR"), "/app/contratos",
                  Path(__file__).resolve().parents[3] / "comum" / "contratos"]
    for c in candidatos:
        if c and Path(c).is_dir():
            return Path(c)
    raise FileNotFoundError("pasta dos contratos não encontrada (defina CONTRATOS_DIR)")


def registrar_schemas(url_registry: str, pasta: Path | None = None, timeout: float = 5) -> dict[str, int]:
    """Registra os schemas próprios. Devolve {subject: id}. Levanta erro na primeira falha."""
    pasta = pasta or pasta_contratos()
    ids: dict[str, int] = {}
    for topico in TOPICOS_PROPRIOS:
        schema = (pasta / f"{topico}.schema.json").read_text(encoding="utf-8")
        subject = f"{topico}-value"
        corpo = json.dumps({"schemaType": "JSON", "schema": schema}).encode("utf-8")
        req = urllib.request.Request(f"{url_registry.rstrip('/')}/subjects/{subject}/versions",
                                     data=corpo, method="POST",
                                     headers={"Content-Type": _TIPO, "Accept": _TIPO})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            ids[subject] = json.loads(resp.read())["id"]
    return ids


def registrar_no_startup() -> None:
    url = os.getenv("SCHEMA_REGISTRY_URL", "").strip()
    if not url:
        return
    try:
        ids = registrar_schemas(url)
        log.info("schemas registrados no Schema Registry: %s", ids)
    except urllib.error.HTTPError as e:
        detalhe = e.read().decode("utf-8", "replace")[:300]
        log.warning("Schema Registry recusou o schema (HTTP %s): %s", e.code, detalhe)
    except Exception as e:
        log.warning("não foi possível registrar os schemas em %s: %s", url, e)
