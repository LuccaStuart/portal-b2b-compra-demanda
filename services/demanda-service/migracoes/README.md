# Migrações do schema `demanda`

As tabelas de negócio (`public.demanda`, `public.produto`, `public.empresa`, `public.empresa_perfil`,
`public.perfil`) são do grupo de Banco (DDL oficial, DR-BD-002). Aqui fica só o schema `demanda`,
das tabelas que o `demanda-service` precisa e que o Banco não tem.

Aplicar depois do `01_estrutura.sql` do Banco:

| Arquivo | Tabelas |
|---|---|
| `003_compativel_banco.sql` | `demanda.detalhe`, `demanda.ocorrencia`, `demanda.processed_events`, `demanda.outbox` |

O CI (`testes.yml`) aplica todos os `0*.sql` desta pasta, nessa ordem. Se o Banco publicar a migração
oficial deste schema, esta versão deve ser substituída por ela.

Versões antigas (`001`, `002`, `004` produto_referencia, `005` empresa_referencia e produto_excluido)
foram removidas: esse desenho saiu com a 006 do Banco (issue #35).
