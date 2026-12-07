-- Schema demanda (issue #16 / #35): o que o Banco não tem nem pode calcular a partir de public.*.
-- Aplicar depois do DDL do Banco (01_estrutura.sql). Repetível: IF NOT EXISTS.
BEGIN;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'portal_ddl') THEN
        CREATE SCHEMA IF NOT EXISTS demanda AUTHORIZATION portal_ddl;
        GRANT REFERENCES ON public.demanda TO portal_ddl;
        PERFORM pg_catalog.set_config('role', 'portal_ddl', true);
    ELSE
        CREATE SCHEMA IF NOT EXISTS demanda;
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS demanda.detalhe (
    demanda_id           UUID PRIMARY KEY REFERENCES public.demanda (id),
    cidade               VARCHAR(255) NOT NULL,
    uf                   CHAR(2)      NOT NULL,
    criado_por_usuario   VARCHAR(64)  NOT NULL,
    cancelada_em         TIMESTAMPTZ,
    frequencia_segundos  INTEGER CHECK (frequencia_segundos IS NULL OR frequencia_segundos >= 1)
);

CREATE TABLE IF NOT EXISTS demanda.ocorrencia (
    demanda_id  UUID        NOT NULL REFERENCES public.demanda (id),
    slot        INTEGER     NOT NULL CHECK (slot >= 0),
    gerada_em   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (demanda_id, slot)
);

CREATE TABLE IF NOT EXISTS demanda.processed_events (
    event_id      VARCHAR(64) PRIMARY KEY,
    processado_em TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS demanda.outbox (
    id           VARCHAR(64)  PRIMARY KEY,
    event_type   VARCHAR(100) NOT NULL,
    aggregate_id VARCHAR(64)  NOT NULL,
    payload      JSONB        NOT NULL,
    criado_em    TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    enviado_em   TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS outbox_pendentes_idx
    ON demanda.outbox (criado_em) WHERE enviado_em IS NULL;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'svc_demanda') THEN
        GRANT USAGE ON SCHEMA demanda TO svc_demanda;
        GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA demanda TO svc_demanda;
    ELSE
        RAISE NOTICE 'svc_demanda não existe; reexecute os GRANTs depois de criá-la.';
    END IF;
END $$;

COMMIT;
