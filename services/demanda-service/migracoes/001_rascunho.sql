-- =============================================================================
-- RASCUNHO - PROPOSTA DE DDL DO SCHEMA `demanda` (demanda-service)
-- =============================================================================
-- ATENCAO: Este arquivo e apenas um rascunho para revisao e aprovacao do
-- grupo de Banco de Dados. O DDL oficial e a execucao no banco sao de
-- responsabilidade do grupo de Banco de Dados.
-- =============================================================================

CREATE SCHEMA IF NOT EXISTS demanda;

-- -----------------------------------------------------------------------------
-- Copia local de produtos (alimentada pelos eventos de Fornecimento/Produtos)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS demanda.produto_referencia (
    produto_id        VARCHAR(64)  PRIMARY KEY,
    nome              VARCHAR(255) NOT NULL,
    unidade           VARCHAR(10)  NOT NULL CHECK (unidade IN ('KG', 'TON', 'UN', 'CX', 'L')),
    ativo             BOOLEAN      NOT NULL DEFAULT TRUE,
    ultimo_evento_em  TIMESTAMPTZ  NOT NULL
);

-- -----------------------------------------------------------------------------
-- Demandas registradas pelos compradores (unica ou recorrente)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS demanda.demanda (
    id              VARCHAR(64)   PRIMARY KEY,
    tipo            VARCHAR(20)   NOT NULL CHECK (tipo IN ('UNICA', 'RECORRENTE')),
    comprador_id    VARCHAR(64)   NOT NULL,
    produto_id      VARCHAR(64)   NOT NULL REFERENCES demanda.produto_referencia (produto_id),
    unidade         VARCHAR(10)   NOT NULL CHECK (unidade IN ('KG', 'TON', 'UN', 'CX', 'L')),
    quantidade      NUMERIC(12,2) NOT NULL CHECK (quantidade > 0),
    preco_maximo    NUMERIC(12,2)          CHECK (preco_maximo IS NULL OR preco_maximo > 0),
    cidade          VARCHAR(255)  NOT NULL,
    uf              CHAR(2)       NOT NULL,
    prazo_desejado  TIMESTAMPTZ,
    frequencia      VARCHAR(20),
    status          VARCHAR(20)   NOT NULL DEFAULT 'ATIVA',
    criado_em       TIMESTAMPTZ   NOT NULL DEFAULT NOW()
);

-- -----------------------------------------------------------------------------
-- Padrao Outbox: eventos gravados na mesma transacao da demanda para envio ao Kafka
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS demanda.outbox (
    id            VARCHAR(64)  PRIMARY KEY,
    event_type    VARCHAR(100) NOT NULL,
    aggregate_id  VARCHAR(64)  NOT NULL,
    payload       JSONB        NOT NULL,
    criado_em     TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    enviado_em    TIMESTAMPTZ
);

-- -----------------------------------------------------------------------------
-- Controle de idempotencia: eventos Kafka ja processados pelo servico
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS demanda.processed_events (
    event_id       VARCHAR(64) PRIMARY KEY,
    processado_em  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
