-- Issues #3 e #15
-- Permitir a consulta ao historico de migrations pelo Identity-Service.

BEGIN;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM pg_roles
        WHERE rolname = 'svc_usuarios'
    ) THEN
        GRANT SELECT
        ON TABLE usuarios."__EFMigrationsHistory"
        TO svc_usuarios;
    END IF;
END $$;

COMMIT;
