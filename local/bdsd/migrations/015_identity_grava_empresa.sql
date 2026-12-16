-- Identity-Service grava public.empresa e public.empresa_perfil (Matheus-Allvz/Identity-Service#40).
-- A sincronização do Identity copia usuarios.tenant e usuarios.tenant_scope para essas duas tabelas,
-- pelo mesmo id, em transação separada do cadastro do tenant. Ela grava com a role identity_app:
-- o serviço conecta como svc_usuarios e faz SET ROLE identity_app, e até aqui o identity_app não
-- tinha acesso às tabelas do public (#15).
--
-- public.perfil é só leitura, para achar o perfil_id de COMPRADOR, FORNECEDOR e TRANSPORTADORA.
-- Sem DELETE e sem acesso às outras tabelas do public. O identity_app segue sem BYPASSRLS (003).
-- O 01_roles_e_permissoes.sql da Infra, reaplicado a cada deploy, não mexe no identity_app.
BEGIN;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'identity_app') THEN
        GRANT USAGE ON SCHEMA public TO identity_app;
        GRANT SELECT, INSERT, UPDATE ON public.empresa, public.empresa_perfil TO identity_app;
        GRANT SELECT ON public.perfil TO identity_app;
    ELSE
        RAISE NOTICE 'Role identity_app inexistente. Permissões do Identity no public não aplicadas.';
    END IF;
END $$;

COMMIT;
