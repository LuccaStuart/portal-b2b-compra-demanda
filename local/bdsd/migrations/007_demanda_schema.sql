-- Issue #16 - Compra e Demanda / demanda-service
-- Schema demanda só com o que não existe no public nem pode ser calculado dele.
-- A demanda é public.demanda; o comprador é public.demanda.comprador_id. Nome, unidade e
-- situação do produto vêm de public.produto; empresa e perfil COMPRADOR, de public.empresa e
-- public.empresa_perfil. A unidade da demanda é a do produto, e o próximo slot da recorrência
-- sai de demanda.ocorrencia, da frequência, de public.demanda.data_criacao e do status.
-- Se portal_ddl existir, ele fica dono do schema e das tabelas.
-- Se svc_demanda existir, recebe os privilégios do serviço.
BEGIN;

-- O executor cria o schema; portal_ddl não tem CREATE no banco.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'portal_ddl') THEN
        CREATE SCHEMA IF NOT EXISTS demanda AUTHORIZATION portal_ddl;
        -- portal_ddl precisa de REFERENCES para criar as chaves estrangeiras.
        GRANT REFERENCES ON public.demanda TO portal_ddl;
        PERFORM pg_catalog.set_config('role', 'portal_ddl', true);
    ELSE
        CREATE SCHEMA IF NOT EXISTS demanda;
    END IF;
END $$;

-- Dados da demanda que o public não tem: destino, usuário que criou, momento do
-- cancelamento e periodicidade em segundos (RF-05.2; public.demanda.frequencia fica NULL).
CREATE TABLE IF NOT EXISTS demanda.detalhe (
    demanda_id           UUID PRIMARY KEY REFERENCES public.demanda (id),
    cidade               VARCHAR(255) NOT NULL,
    uf                   CHAR(2)      NOT NULL,
    criado_por_usuario   VARCHAR(64)  NOT NULL,
    cancelada_em         TIMESTAMPTZ,
    frequencia_segundos  INTEGER CHECK (frequencia_segundos IS NULL OR frequencia_segundos >= 1)
);

-- Ocorrências geradas de demanda recorrente: (demanda, slot) único impede gerar duas vezes.
CREATE TABLE IF NOT EXISTS demanda.ocorrencia (
    demanda_id  UUID        NOT NULL REFERENCES public.demanda (id),
    slot        INTEGER     NOT NULL CHECK (slot >= 0),
    gerada_em   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (demanda_id, slot)
);

-- Idempotência do consumidor (CT-E04).
CREATE TABLE IF NOT EXISTS demanda.processed_events (
    event_id      VARCHAR(64) PRIMARY KEY,
    processado_em TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Outbox: eventos gravados na mesma transação da demanda e publicados no Kafka.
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

-- Só o svc_demanda, só DML, sem CREATE no schema (RFI-09.2, RFI-09.3).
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
