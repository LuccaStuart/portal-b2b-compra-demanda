# Migrações do schema `demanda`

Este serviço **não tem migrações próprias**. O esquema é o oficial do grupo de Banco
([`zzMaverick/BDSD`](https://github.com/zzMaverick/BDSD)), aplicado no RDS pelo workflow deles:

| Onde | O que o demanda-service usa |
|---|---|
| `01_estrutura.sql` | `public.demanda` (dados da demanda), `public.produto` (situação e unidade), `public.empresa` |
| `migrations/007_demanda_schema.sql` | `demanda.detalhe`, `demanda.ocorrencia`, `demanda.processed_events`, `demanda.outbox` |

Regras que o código segue (decisão do grupo de Banco):

- A unidade da demanda é `public.produto.unidade_medida` (nomes por extenso, como "Litro" ou
  "UNIDADE", são convertidos para `L`, `UN` etc.).
- A empresa que criou a demanda é `public.demanda.comprador_id`.
- O próximo slot da recorrência é calculado pelo último registro em `demanda.ocorrencia`.
- Produto disponível = existe em `public.produto` com `ativo = TRUE`. Não há cópia local de
  produtos nem de empresas: os eventos `produto_*` e `empresa_cadastrada` só são marcados como
  processados, e `produto_excluido` cancela as demandas do produto.

As antigas `003`, `004` e `005` foram removidas: criavam colunas e tabelas que o esquema oficial
não tem, e o `svc_demanda` não tem permissão de `CREATE` no RDS.

## Testar contra o esquema oficial

```bash
# Banco local com 01_estrutura.sql, 02_carga_perfis.sql e migrations/*.sql do BDSD aplicados
export DATABASE_URL_TESTE=postgresql://svc_demanda:SENHA@localhost:5432/portal_b2b
export DATABASE_URL_TESTE_ADMIN=postgresql://postgres:SENHA@localhost:5432/portal_b2b
pytest tests/test_armazenamento_pg.py
```
