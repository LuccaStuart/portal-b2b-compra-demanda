"""API REST de demandas: criar, listar, consultar e cancelar (comprador) e ver as abertas (fornecedor).

- O comprador (empresa) vem SEMPRE do token (`exigir_comprador`); `compradorId` no corpo dá 422.
- Demanda de outro comprador responde 404, como se não existisse, para não revelar que existe.
- `/abertas` e `/abertas/resumo` são só leitura, exigem SUPPLIER ou TENANT_ADMIN e cruzam empresas: têm saída própria,
  sem comprador, criador nem preço máximo, e também não ordenam por preço.
- Erros saem em RFC 7807 (ver problemas.py).

As rotas são `async def` de propósito: rodam no laço de eventos, uma por vez, então não
disputam o ArmazenamentoMemoria (que não é thread-safe). Quando o Postgres entrar, a
transação do banco assume esse papel.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import (BaseModel, BeforeValidator, ConfigDict, Field, field_validator,
                      model_validator)
from pydantic.alias_generators import to_camel

from . import correlacao, metricas
from .armazenamento import ArmazenamentoMemoria
from .auth import Usuario, exigir_comprador, exigir_fornecedor
from .demandas import (DemandaInvalida, DemandaNaoEncontrada, ProdutoIndisponivel,
                       cancelar_demanda, registrar_demanda)
from .dominio import Demanda, Frequencia, Tipo
from .eventos import iso, novo_correlation_id

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/demandas", tags=["demandas"])

UFS = ("AC", "AL", "AP", "AM", "BA", "CE", "DF", "ES", "GO", "MA", "MT", "MS", "MG", "PA",
       "PB", "PR", "PE", "PI", "RJ", "RN", "RS", "RO", "RR", "SC", "SP", "SE", "TO")
TAMANHO_MAXIMO_PAGINA = 100


def _ler_uf(v):
    # Issue #6: " go " é aceito e gravado como "GO".
    if not isinstance(v, str):
        raise ValueError("uf deve ser texto")
    v = v.strip().upper()
    if v not in UFS:
        raise ValueError("uf deve ser uma das 27 siglas")
    return v


Uf = Annotated[str, BeforeValidator(_ler_uf)]


def _ler_produto_id(v):
    # Issue #45: produtoId fora do formato UUID responde 422, como as demais rotas.
    if not isinstance(v, str):
        raise ValueError("produtoId deve ser texto")
    v = v.strip()
    try:
        uuid.UUID(v)
    except ValueError:
        raise ValueError("produtoId deve ser um UUID")
    return v


ProdutoId = Annotated[str, BeforeValidator(_ler_produto_id)]


# ---------- corpo da requisição ----------

class _Entrada(BaseModel):
    model_config = ConfigDict(extra="forbid", alias_generator=to_camel,
                              populate_by_name=True, str_strip_whitespace=True)


class DestinoEntrada(_Entrada):
    cidade: str = Field(min_length=1, max_length=255)
    uf: Uf


class CriarDemanda(_Entrada):
    produto_id: str = Field(min_length=1, max_length=64)
    unidade: Literal["KG", "TON", "UN", "CX", "L"]
    # Issue #6: no máximo 2 casas decimais. 10.123 é recusado com 422 antes de gravar.
    quantidade: Decimal = Field(gt=0, decimal_places=2)
    preco_maximo: Decimal | None = Field(default=None, gt=0, decimal_places=2)
    destino: DestinoEntrada
    prazo_desejado: datetime | None = None
    tipo: Tipo = Tipo.UNICA
    frequencia: Frequencia | None = None
    # RF-05.2: periodicidade em segundos (ex.: 10). Alternativa a `frequencia`.
    frequencia_segundos: int | None = Field(default=None, ge=1, le=31_536_000, strict=True)

    @field_validator("quantidade")
    @classmethod
    def _quantidade_inteira(cls, v: Decimal) -> Decimal:
        # O Banco guarda quantidade_desejada como INT (DR-BD-002): não aceitamos fração.
        if v != v.to_integral_value():
            raise ValueError("quantidade deve ser um número inteiro")
        return v

    @field_validator("prazo_desejado")
    @classmethod
    def _prazo_utc(cls, v: datetime | None):
        if v is not None and v.tzinfo is None:
            v = v.replace(tzinfo=timezone.utc)  # sem fuso: assume UTC
        return v

    @model_validator(mode="after")
    def _frequencia_conforme_tipo(self):
        informadas = (self.frequencia is not None) + (self.frequencia_segundos is not None)
        if self.tipo is Tipo.RECORRENTE and informadas == 0:
            raise ValueError("demanda RECORRENTE exige frequencia ou frequenciaSegundos")
        if self.tipo is Tipo.RECORRENTE and informadas == 2:
            raise ValueError("informe frequencia OU frequenciaSegundos, não os dois")
        if self.tipo is Tipo.UNICA and informadas:
            raise ValueError("demanda UNICA não pode ter frequencia")
        return self


# ---------- resposta ----------

class DestinoSaida(BaseModel):
    cidade: str
    uf: str


class AtorSaida(BaseModel):
    empresaId: str
    usuarioId: str


class DemandaSaida(BaseModel):
    demandaId: str
    compradorId: str
    produtoId: str
    unidade: str
    quantidade: float
    precoMaximo: float | None
    destino: DestinoSaida
    prazoDesejado: str | None
    tipo: Tipo
    frequencia: Frequencia | None
    frequenciaSegundos: int | None
    status: str
    criadoPor: AtorSaida
    criadoEm: str
    canceladaEm: str | None


class PaginaDemandas(BaseModel):
    items: list[DemandaSaida]
    page: int
    size: int
    total: int


def _saida(d: Demanda) -> dict:
    return {
        "demandaId": d.demanda_id,
        "compradorId": d.comprador_id,
        "produtoId": d.produto_id,
        "unidade": d.unidade,
        "quantidade": float(d.quantidade),
        "precoMaximo": float(d.preco_maximo) if d.preco_maximo is not None else None,
        "destino": d.destino,
        "prazoDesejado": iso(d.prazo_desejado) if d.prazo_desejado else None,
        "tipo": d.tipo,
        "frequencia": d.frequencia,
        "frequenciaSegundos": d.frequencia_segundos,
        "status": d.status.value,
        "criadoPor": d.criado_por,
        "criadoEm": iso(d.criado_em),
        "canceladaEm": iso(d.cancelada_em) if d.cancelada_em else None,
    }


class DemandaAbertaSaida(BaseModel):
    """O que o fornecedor vê. Não herda de DemandaSaida de propósito: campo novo lá não vaza aqui."""
    demandaId: str
    produtoId: str
    unidade: str
    quantidade: float
    destino: DestinoSaida
    prazoDesejado: str | None
    tipo: Tipo
    frequencia: Frequencia | None
    frequenciaSegundos: int | None
    criadoEm: str


class PaginaDemandasAbertas(BaseModel):
    items: list[DemandaAbertaSaida]
    page: int
    size: int
    total: int


class ResumoUf(BaseModel):
    uf: str
    totalDemandas: int
    quantidadeTotal: float


class ResumoDemandasAbertas(BaseModel):
    produtoId: str
    unidade: str | None  # None: produto desconhecido
    totalDemandas: int
    quantidadeTotal: float
    porUf: list[ResumoUf]


def _saida_aberta(d: Demanda) -> dict:
    return {
        "demandaId": d.demanda_id,
        "produtoId": d.produto_id,
        "unidade": d.unidade,
        "quantidade": float(d.quantidade),
        "destino": d.destino,
        "prazoDesejado": iso(d.prazo_desejado) if d.prazo_desejado else None,
        "tipo": d.tipo,
        "frequencia": d.frequencia,
        "frequenciaSegundos": d.frequencia_segundos,
        "criadoEm": iso(d.criado_em),
    }


# ---------- dependências ----------

def armazenamento(request: Request) -> ArmazenamentoMemoria:
    return request.app.state.armazenamento


def _agora() -> datetime:
    return datetime.now(timezone.utc)


def _correlation_id() -> str:
    return correlacao.atual() or novo_correlation_id()


def _demanda_do_comprador(arm: ArmazenamentoMemoria, demanda_id: str, usuario: Usuario) -> Demanda:
    d = arm.obter_demanda(demanda_id)
    if d is None or d.comprador_id != usuario.empresa_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Demanda não encontrada")
    return d


# ---------- ordenação da listagem (CT-A05) ----------

CAMPOS_ORDENACAO = {
    "criadoEm": lambda d: d.criado_em,
    "prazoDesejado": lambda d: d.prazo_desejado,
    "quantidade": lambda d: d.quantidade,
    "precoMaximo": lambda d: d.preco_maximo,
    "status": lambda d: d.status.value,
    "tipo": lambda d: d.tipo.value,
    "produtoId": lambda d: d.produto_id,
}
# Sem precoMaximo: ordenar por ele revelaria ao fornecedor quem paga mais, mesmo sem mostrar o valor.
CAMPOS_ORDENACAO_ABERTAS = ("criadoEm", "prazoDesejado", "quantidade", "tipo", "produtoId")


def _ler_ordenacao(sort: str, campos=tuple(CAMPOS_ORDENACAO)) -> tuple[str, bool]:
    partes = [p.strip() for p in sort.split(",")]
    campo = partes[0]
    direcao = partes[1].lower() if len(partes) > 1 and partes[1] else "asc"
    if len(partes) > 2 or campo not in campos or direcao not in ("asc", "desc"):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            f"sort inválido: use campo,asc|desc com campo em {', '.join(campos)}")
    return campo, direcao == "desc"


def _ordenar(demandas: list[Demanda], campo: str, decrescente: bool) -> list[Demanda]:
    """Ordena pelo campo; empate desfeito pelo id. Valores nulos vão sempre para o fim."""
    valor = CAMPOS_ORDENACAO[campo]
    com = sorted((d for d in demandas if valor(d) is not None),
                 key=lambda d: (valor(d), d.demanda_id), reverse=decrescente)
    sem = sorted((d for d in demandas if valor(d) is None), key=lambda d: d.demanda_id)
    return com + sem


# ---------- rotas ----------

@router.post("", status_code=status.HTTP_201_CREATED, response_model=DemandaSaida)
async def criar(corpo: CriarDemanda, response: Response,
                usuario: Usuario = Depends(exigir_comprador),
                arm: ArmazenamentoMemoria = Depends(armazenamento)):
    agora = _agora()
    d = Demanda(
        demanda_id=str(uuid.uuid4()),
        comprador_id=usuario.empresa_id,  # do token, nunca do corpo
        produto_id=corpo.produto_id,
        unidade=corpo.unidade,
        quantidade=corpo.quantidade,
        preco_maximo=corpo.preco_maximo,
        destino={"cidade": corpo.destino.cidade, "uf": corpo.destino.uf},
        prazo_desejado=corpo.prazo_desejado,
        tipo=corpo.tipo,
        frequencia=corpo.frequencia,
        frequencia_segundos=corpo.frequencia_segundos,
        criado_por={"empresaId": usuario.empresa_id, "usuarioId": usuario.usuario_id},
        criado_em=agora,
    )
    try:
        registrar_demanda(arm, d, agora, _correlation_id())
    except ProdutoIndisponivel:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            f"Produto {d.produto_id} indisponível (excluído)")
    except DemandaInvalida as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(e))
    metricas.DEMANDAS_CRIADAS.labels(d.tipo.value).inc()
    log.info("demanda %s criada (%s) pela empresa %s", d.demanda_id, d.tipo.value, d.comprador_id)
    response.headers["Location"] = f"{router.prefix}/{d.demanda_id}"
    return _saida(d)


@router.get("", response_model=PaginaDemandas)
async def listar(page: int = Query(1, ge=1),
                 size: int = Query(10, ge=1, le=TAMANHO_MAXIMO_PAGINA),
                 sort: str = Query("criadoEm,desc", description=(
                     "campo,direção (CT-A05). Campos: " + ", ".join(CAMPOS_ORDENACAO)
                     + ". Direção: asc ou desc.")),
                 usuario: Usuario = Depends(exigir_comprador),
                 arm: ArmazenamentoMemoria = Depends(armazenamento)):
    campo, decrescente = _ler_ordenacao(sort)
    minhas = _ordenar(arm.listar_demandas_do_comprador(usuario.empresa_id), campo, decrescente)
    inicio = (page - 1) * size
    return {"items": [_saida(d) for d in minhas[inicio:inicio + size]],
            "page": page, "size": size, "total": len(minhas)}


# As rotas /abertas vêm antes de /{demanda_id}: senão "abertas" seria lido como um id.
@router.get("/abertas", response_model=PaginaDemandasAbertas,
            dependencies=[Depends(exigir_fornecedor)])
async def listar_abertas(produto_id: ProdutoId | None = Query(None, alias="produtoId"),
                         uf: Uf | None = Query(None, description="Sigla da UF de destino"),
                         tipo: Tipo | None = Query(None),
                         page: int = Query(1, ge=1),
                         size: int = Query(10, ge=1, le=TAMANHO_MAXIMO_PAGINA),
                         sort: str = Query("criadoEm,desc", description=(
                             "campo,direção. Campos: " + ", ".join(CAMPOS_ORDENACAO_ABERTAS)
                             + ". Direção: asc ou desc.")),
                         arm: ArmazenamentoMemoria = Depends(armazenamento)):
    """Demandas ATIVAS de todas as empresas, para o fornecedor decidir o que ofertar."""
    campo, decrescente = _ler_ordenacao(sort, CAMPOS_ORDENACAO_ABERTAS)
    # ponytail: ordena e pagina em Python, como a listagem do comprador; levar para o SQL
    # (ORDER BY/LIMIT) se o portal passar de alguns milhares de demandas ativas.
    abertas = _ordenar(arm.listar_demandas_abertas(produto_id, uf, tipo), campo, decrescente)
    inicio = (page - 1) * size
    return {"items": [_saida_aberta(d) for d in abertas[inicio:inicio + size]],
            "page": page, "size": size, "total": len(abertas)}


@router.get("/abertas/resumo", response_model=ResumoDemandasAbertas,
            dependencies=[Depends(exigir_fornecedor)])
async def resumir_abertas(produto_id: ProdutoId = Query(alias="produtoId"),
                          arm: ArmazenamentoMemoria = Depends(armazenamento)):
    """Total de demandas ATIVAS do produto e por UF. Sem demanda aberta: zeros, não 404."""
    return {"produtoId": produto_id, **arm.resumo_demandas_abertas(produto_id)}


@router.get("/{demanda_id}", response_model=DemandaSaida)
async def consultar(demanda_id: str, usuario: Usuario = Depends(exigir_comprador),
                    arm: ArmazenamentoMemoria = Depends(armazenamento)):
    return _saida(_demanda_do_comprador(arm, demanda_id, usuario))


@router.delete("/{demanda_id}", status_code=status.HTTP_204_NO_CONTENT)
async def cancelar(demanda_id: str, usuario: Usuario = Depends(exigir_comprador),
                   arm: ArmazenamentoMemoria = Depends(armazenamento)):
    """Muda o status para CANCELADA (não apaga). Cancelar de novo também responde 204, sem novo evento."""
    _demanda_do_comprador(arm, demanda_id, usuario)  # só o dono cancela
    try:
        mudou = cancelar_demanda(
            arm, demanda_id, _agora(), _correlation_id(),
            cancelado_por={"empresaId": usuario.empresa_id, "usuarioId": usuario.usuario_id},
        )
    except DemandaNaoEncontrada:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Demanda não encontrada")
    if mudou:
        metricas.DEMANDAS_CANCELADAS.inc()
        log.info("demanda %s cancelada pela empresa %s", demanda_id, usuario.empresa_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
