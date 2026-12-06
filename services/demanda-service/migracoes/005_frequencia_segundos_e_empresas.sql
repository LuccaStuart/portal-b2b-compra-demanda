-- =============================================================================
-- 005 - Frequência em segundos (RF-05.2) e cópia local de empresas (empresa_cadastrada).
-- Aplicar DEPOIS da 004.
-- =============================================================================

-- RF-05.2 (versão reduzida da turma): demanda recorrente com periodicidade em segundos.
-- public.demanda.frequencia (do Banco) fica NULL nesse caso; o valor mora aqui.
ALTER TABLE demanda.detalhe
    ADD COLUMN IF NOT EXISTS frequencia_segundos INTEGER
        CHECK (frequencia_segundos IS NULL OR frequencia_segundos >= 1);

-- Cópia local das empresas, alimentada por empresa_cadastrada (Autenticação/Identity).
-- `evento_em` = timestamp do último evento aplicado (evento mais antigo é descartado).
CREATE TABLE IF NOT EXISTS demanda.empresa_referencia (
    empresa_id     UUID         PRIMARY KEY,
    razao_social   VARCHAR(255),
    cnpj           VARCHAR(20),
    compradora     BOOLEAN      NOT NULL DEFAULT FALSE,  -- escopo BUYER no evento
    ativa          BOOLEAN      NOT NULL DEFAULT TRUE,
    evento_em      TIMESTAMPTZ  NOT NULL,
    atualizado_em  TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);
