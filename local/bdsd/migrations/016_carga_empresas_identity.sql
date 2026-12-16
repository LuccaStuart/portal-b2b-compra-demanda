-- PROVISÓRIA. Carga única: copia as empresas do Identity (usuarios.tenant) para public.empresa,
-- com o mesmo id. Oferta, demanda, pedido e transportadora gravam o empresa_id do token, que é o
-- id de usuarios.tenant, com FK para public.empresa (#3, #7, #10, #16).
-- Adaptada de davicalvarenga/Sistema-MicServ-SD, docs/banco/04-carga-teste-empresas.sql.
--
-- O dono de public.empresa e public.empresa_perfil é o Identity (Matheus-Allvz/Identity-Service#40):
-- a sincronização dele faz upsert pelo mesmo id e com o mesmo mapeamento desta carga, e cobre as
-- empresas cadastradas depois. Esta carga só copia os tenants que existem quando o deploy roda.
--
-- Para cada tenant que ainda não está em public.empresa:
-- 1. public.empresa: mesmo id, CNPJ, razão social (sem espaços nas pontas e cortada em 150
--    caracteres) e situação.
--    email e senha_hash são obrigatórios e o tenant não tem nenhum dos dois (o login é do
--    Identity): recebem <tenant_id>@identity.invalid e '!IDENTITY_MANAGED!', que não serve de senha.
-- 2. public.empresa_perfil: BUYER vira COMPRADOR, SUPPLIER vira FORNECEDOR e CARRIER vira
--    TRANSPORTADORA. TENANT_ADMIN não é perfil de empresa.
-- O endereço não entra: o tenant não guarda cidade nem UF.
--
-- Só lê o schema usuarios; não cria gatilho nem objeto nele. tenant_scope tem RLS forçada, e
-- app.auth_flow libera a leitura só dentro desta transação.
BEGIN;

SELECT pg_catalog.set_config('app.auth_flow', 'true', true);

-- 1. Empresas
INSERT INTO public.empresa (id, razao_social, cnpj, email, senha_hash, status)
SELECT t.id,
       left(btrim(t.legal_name), 150),
       t.cnpj,
       t.id::text || '@identity.invalid',
       '!IDENTITY_MANAGED!',
       CASE t.status WHEN 'SUSPENDED' THEN 'SUSPENSA' ELSE 'ATIVA' END
FROM usuarios.tenant t
ON CONFLICT DO NOTHING;

-- 2. Perfis
INSERT INTO public.empresa_perfil (empresa_id, perfil_id, ativo)
SELECT s.tenant_id, p.id, s.is_active
FROM usuarios.tenant_scope s
JOIN public.perfil p ON p.nome = CASE s.scope WHEN 'BUYER' THEN 'COMPRADOR'
                                              WHEN 'SUPPLIER' THEN 'FORNECEDOR'
                                              WHEN 'CARRIER' THEN 'TRANSPORTADORA' END
JOIN public.empresa e ON e.id = s.tenant_id
ON CONFLICT (empresa_id, perfil_id) DO NOTHING;

-- O log do deploy mostra quantos tenants estão em public.empresa e quantos ficaram de fora
-- (CNPJ já usado por outra empresa, que o upsert do Identity também não resolve).
DO $$
DECLARE
    total integer;
    faltando integer;
BEGIN
    SELECT count(*), count(*) - count(e.id) INTO total, faltando
    FROM usuarios.tenant t
    LEFT JOIN public.empresa e ON e.id = t.id;
    RAISE NOTICE 'Carga de empresas: % tenant(s) no Identity, % em public.empresa.', total, total - faltando;
    IF faltando > 0 THEN
        RAISE NOTICE '% tenant(s) não entraram em public.empresa: CNPJ já usado por outra empresa.', faltando;
    END IF;
END $$;

SELECT pg_catalog.set_config('app.auth_flow', '', true);

COMMIT;
