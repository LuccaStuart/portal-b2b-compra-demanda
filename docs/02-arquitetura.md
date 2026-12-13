# 02. Arquitetura

## Visão geral

- `demanda-service`: API REST (via API Gateway) + produtor/consumidor Kafka + banco próprio (schema `demanda`).
- Todas as mensagens entre serviços passam pelo Kafka (Redpanda).

## API REST (proposta)

| Método | Rota | Descrição |
|---|---|---|
| POST | `/api/v1/demandas` | Cria demanda. O comprador vem do token JWT, nunca do corpo. |
| GET | `/api/v1/demandas` | Lista as demandas do comprador |
| GET | `/api/v1/demandas/{id}` | Consulta uma demanda |
| DELETE | `/api/v1/demandas/{id}` | Cancela a demanda |
| GET | `/api/v1/demandas/abertas` | Fornecedor ou administrador da empresa: demandas ativas de todas as empresas, sem comprador nem preço máximo |
| GET | `/api/v1/demandas/abertas/resumo` | Fornecedor ou administrador da empresa: total de demandas ativas de um produto, por UF |

Token RS256 emitido pelo Identity, validado com a chave pública do JWKS (cache de 1 h). Escopo exigido: `active_scope = BUYER` nas rotas do comprador e `SUPPLIER` ou `TENANT_ADMIN` nas rotas `/abertas`; `view_mode` precisa ser `SINGLE`. A empresa vem da claim `tenant_id`.

## Banco (esquema oficial do grupo de Banco, [zzMaverick/BDSD](https://github.com/zzMaverick/BDSD))

- `public.demanda`: dados da demanda (tipo, produto, quantidade, prazo, preço máximo, frequência, status)
- `public.produto`: só leitura, para validar produto ativo e unidade
- `demanda.detalhe`: destino, usuário que criou, cancelamento, frequência em segundos
- `demanda.ocorrencia`: ocorrências da demanda recorrente
- `demanda.outbox`: eventos a publicar, gravados na mesma transação da demanda
- `demanda.processed_events`: `eventId` já processados (idempotência)

Sem cópia local de produtos ou empresas. Detalhes em [`services/demanda-service/migracoes/README.md`](../services/demanda-service/migracoes/README.md).

## Padrões da turma a seguir

Envelope de eventos, chave da mensagem = `aggregateId`, payload em camelCase, números com até 2 casas,
`correlationId`, retry (3 tentativas) e DLT. **Confirmar no `contrato-eventos.md` do kit de infra**,
pois estas regras foram repassadas por um membro do grupo.

## Pontos de sistemas distribuídos para o relatório

Idempotência, ordem de eventos, falha do broker (outbox), consistência eventual da cópia de produtos.
