-- Issue #3 - Autenticacao / Identity-Service
-- Migration incremental: AddUserProvisioning
-- Requer a migration 001_schema_usuarios.sql

BEGIN;

SET LOCAL search_path TO usuarios, public;

ALTER TABLE user_account
    ADD COLUMN IF NOT EXISTS must_change_password
    boolean NOT NULL DEFAULT false;

ALTER TABLE user_account
    ADD COLUMN IF NOT EXISTS temporary_password_expires_at
    timestamptz NULL;

ALTER TABLE user_account
    DROP CONSTRAINT IF EXISTS ck_user_account_temporary_password;

ALTER TABLE user_account
    ADD CONSTRAINT ck_user_account_temporary_password
    CHECK (must_change_password = (temporary_password_expires_at IS NOT NULL));

ALTER TABLE auth_audit_log
    DROP CONSTRAINT IF EXISTS ck_auth_audit_log_event_type;

ALTER TABLE auth_audit_log
    ADD CONSTRAINT ck_auth_audit_log_event_type
    CHECK (event_type IN (
        'LOGIN_SUCCESS',
        'LOGIN_FAILED',
        'USER_LOCKED',
        'CONTEXT_SWITCHED',
        'TOKEN_REFRESHED',
        'TOKEN_REUSE_DETECTED',
        'LOGOUT',
        'IMPERSONATION_STARTED',
        'TENANT_CREATED',
        'MEMBER_ADDED',
        'TENANT_STATUS_CHANGED',
        'USER_STATUS_CHANGED',
        'SERVICE_TOKEN_ISSUED',
        'USER_CREATED',
        'PASSWORD_CHANGED',
        'TEMP_PASSWORD_REISSUED'
    ));

ALTER TABLE outbox_message
    DROP CONSTRAINT IF EXISTS ck_outbox_message_topic;

ALTER TABLE outbox_message
    ADD CONSTRAINT ck_outbox_message_topic
    CHECK (topic IN (
        'empresa_cadastrada',
        'tenant_bloqueado',
        'usuario_bloqueado',
        'sessao_comprometida',
        'usuario_cadastrado'
    ));

UPDATE role
SET permissions = ARRAY(
    SELECT DISTINCT p
    FROM unnest(permissions || '{usuario:criar}'::text[]) AS p
    ORDER BY p
)
WHERE id = '01900000-0000-7000-8000-000000000004'
AND NOT ('usuario:criar' = ANY (permissions));

INSERT INTO "__EFMigrationsHistory" (
    migration_id,
    product_version
)
VALUES (
    '20261204004614_AddUserProvisioning',
    '10.0.13'
)
ON CONFLICT (migration_id) DO NOTHING;

COMMIT;
