-- =============================================================================
-- 004 - Cópia local dos produtos (issues #11 e #14).
-- Alimentada pelos eventos produto_cadastrado / produto_atualizado (Fornecimento e Produtos).
-- O demanda-service valida produto e unidade da demanda nesta tabela, sem ler o banco de outro
-- serviço. `evento_em` guarda o timestamp do último evento aplicado: evento mais antigo é
-- descartado (ordem). Aplicar DEPOIS da 003.
-- =============================================================================
CREATE TABLE IF NOT EXISTS demanda.produto_referencia (
    produto_id     UUID         PRIMARY KEY,
    nome           VARCHAR(255),
    unidade        VARCHAR(30),             -- KG, TON, UN, CX ou L; NULL = não restringe
    ativo          BOOLEAN      NOT NULL DEFAULT TRUE,
    evento_em      TIMESTAMPTZ  NOT NULL,   -- timestamp do último evento aplicado
    atualizado_em  TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);
