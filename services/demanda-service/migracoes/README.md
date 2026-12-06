# Migrações do schema `demanda`

As tabelas de negócio (`public.demanda`, `public.produto`, `public.empresa`) são do grupo de Banco
(DDL oficial, DR-BD-002). Aqui ficam só as tabelas do `demanda-service`, no schema `demanda`.
Aplicar em ordem, depois do `01_estrutura.sql` do Banco:

| Arquivo | Tabelas |
|---|---|
| `003_compativel_banco.sql` | `detalhe`, `ocorrencia`, `produto_excluido`, `processed_events`, `outbox` |
| `004_produto_referencia.sql` | `produto_referencia` (cópia local alimentada por `produto_cadastrado`) |
| `005_frequencia_segundos_e_empresas.sql` | coluna `detalhe.frequencia_segundos` (RF-05.2) e `empresa_referencia` (`empresa_cadastrada`) |

As versões `001` e `002` foram substituídas pela `003`.
