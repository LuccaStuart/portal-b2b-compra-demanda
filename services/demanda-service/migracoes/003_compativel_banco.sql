-- =============================================================================
-- 003 - Tabelas do demanda-service compatíveis com o DDL do Banco (DR-BD-002).
-- As tabelas de negócio (public.demanda, public.produto, public.empresa) são do Banco
-- e não são alteradas aqui. Este arquivo cria só o que é nosso, no schema `demanda`.
-- Aplicar DEPOIS do 01_estrutura.sql do Banco. Substitui 001 e 002 (obsoletas).
-- =============================================================================
CREATE SCHEMA IF NOT EXISTS demanda;

-- Campos que o Banco não tem na demanda (unidade, destino, criador, controle de recorrência).
CREATE TABLE IF NOT EXISTS demanda.detalhe (
    demanda_id           UUID PRIMARY KEY,
    unidade              VARCHAR(30)  NOT NULL,
    cidade               VARCHAR(255) NOT NULL,
    uf                   CHAR(2)      NOT NULL,
    criado_por_empresa   VARCHAR(64)  NOT NULL,
    criado_por_usuario   VARCHAR(64)  NOT NULL,
    proximo_slot         INTEGER,
    cancelada_em         TIMESTAMPTZ
);

-- Ocorrências de recorrência: (demanda, slot) é único, o que impede gerar duas vezes.
CREATE TABLE IF NOT EXISTS demanda.ocorrencia (
    demanda_id  UUID        NOT NULL,
    slot        INTEGER     NOT NULL,
    gerada_em   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (demanda_id, slot)
);

-- Produtos excluídos (evento produto_excluido): novas demandas deles são recusadas.
CREATE TABLE IF NOT EXISTS demanda.produto_excluido (
    produto_id   UUID PRIMARY KEY,
    excluido_em  TIMESTAMPTZ NOT NULL
);

-- Eventos já processados pelo consumidor (idempotência por eventId).
CREATE TABLE IF NOT EXISTS demanda.processed_events (
    event_id      VARCHAR(64) PRIMARY KEY,
    processado_em TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Outbox: eventos gravados na mesma transação da demanda, enviados ao Kafka pelo publicador.
CREATE TABLE IF NOT EXISTS demanda.outbox (
    id           VARCHAR(64)  PRIMARY KEY,
    event_type   VARCHAR(100) NOT NULL,
    aggregate_id VARCHAR(64)  NOT NULL,
    payload      JSONB        NOT NULL,
    criado_em    TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    enviado_em   TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS outbox_pendentes_idx ON demanda.outbox (criado_em) WHERE enviado_em IS NULL;
