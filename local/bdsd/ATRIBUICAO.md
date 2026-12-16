# Esquema do banco — crédito

Os arquivos `01_estrutura.sql`, `02_carga_perfis.sql` e `migrations/*.sql` desta pasta
são o **esquema oficial do projeto**, de autoria do **grupo de Banco de Dados**
(repositório `zzMaverick/BDSD`). Estão incluídos aqui apenas para permitir subir o
ambiente local de avaliação sem depender de clonar outro repositório.

O serviço de Compra e Demanda não cria tabelas próprias no banco; ele usa:
- `public.demanda`, `public.produto`, `public.empresa` (de `01_estrutura.sql`)
- `demanda.detalhe`, `demanda.ocorrencia`, `demanda.processed_events`, `demanda.outbox`
  (de `migrations/007_demanda_schema.sql`)
