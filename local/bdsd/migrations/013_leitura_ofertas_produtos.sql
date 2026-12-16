-- Issue #7 - Produtos / produtos-service.
-- O produtos-service não deixa alterar nem excluir produto que já tem fornecimento (ESP-PRD-001).
-- Desde a 008, a oferta publicada pelo fornecedor fica em fornecimentos.oferta, que o svc_produtos
-- não lia. Esta migration só dá leitura dessa tabela ao svc_produtos, sem CREATE e sem escrita.
-- Sugestão do grupo de Fornecimento e Produtos (davicalvarenga/Sistema-MicServ-SD,
-- docs/banco/03-sugestao-leitura-ofertas.sql).
BEGIN;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'svc_produtos') THEN
        GRANT USAGE ON SCHEMA fornecimentos TO svc_produtos;
        GRANT SELECT ON fornecimentos.oferta TO svc_produtos;
    ELSE
        RAISE NOTICE 'svc_produtos não existe; reexecute os GRANTs depois de criá-la.';
    END IF;
END $$;

COMMIT;
