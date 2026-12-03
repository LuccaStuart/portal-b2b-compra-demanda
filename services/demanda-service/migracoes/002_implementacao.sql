-- =============================================================================
-- 002 - Ajustes do schema `demanda` exigidos pela implementação (demanda-service)
-- Complementa 001_rascunho.sql. Idempotente: pode rodar mais de uma vez.
-- Para o grupo de Banco: revisar e aplicar via repositório BDSD (migrations/).
-- =============================================================================

-- 1. Demanda pode ser feita para produto ainda não presente na cópia local
--    (decisão D10 em aberto). Sem esta alteração, o INSERT falha por chave estrangeira.
ALTER TABLE demanda.demanda DROP CONSTRAINT IF EXISTS demanda_produto_id_fkey;

-- 2. Colunas que a API e o agendador usam e que o rascunho 001 não tinha.
ALTER TABLE demanda.demanda
    ADD COLUMN IF NOT EXISTS criado_por_empresa  VARCHAR(64),
    ADD COLUMN IF NOT EXISTS criado_por_usuario  VARCHAR(64),
    ADD COLUMN IF NOT EXISTS proximo_slot        INTEGER,
    ADD COLUMN IF NOT EXISTS cancelada_em        TIMESTAMPTZ;

-- 3. Ocorrências de recorrência: (demanda, slot) é único, o que impede gerar duas vezes.
CREATE TABLE IF NOT EXISTS demanda.ocorrencia (
    demanda_id  VARCHAR(64) NOT NULL,
    slot        INTEGER     NOT NULL,
    gerada_em   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (demanda_id, slot)
);

-- 4. Produtos excluídos (evento produto_excluido): novas demandas deles são recusadas.
CREATE TABLE IF NOT EXISTS demanda.produto_excluido (
    produto_id   VARCHAR(64) PRIMARY KEY,
    excluido_em  TIMESTAMPTZ NOT NULL
);

-- 5. Índice para o publicador da outbox achar rapidamente o que falta enviar.
CREATE INDEX IF NOT EXISTS outbox_pendentes_idx ON demanda.outbox (criado_em) WHERE enviado_em IS NULL;
