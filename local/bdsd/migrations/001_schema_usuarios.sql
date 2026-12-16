-- Issue #3: DDL base do Identity-Service (InitialCreate e AddServiceAccount).
-- Adaptado para execução atômica pelo BDSD. Grants de runtime na migration 003.
BEGIN;

CREATE SCHEMA IF NOT EXISTS usuarios;
SET LOCAL search_path TO usuarios, pg_catalog;

-- 01-ddl-usuarios.sql gerado via EF Core
CREATE TABLE IF NOT EXISTS "__EFMigrationsHistory" (
    migration_id character varying(150) NOT NULL,
    product_version character varying(32) NOT NULL,
    CONSTRAINT pk___ef_migrations_history PRIMARY KEY (migration_id)
);

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261103011650_InitialCreate') THEN
    CREATE TABLE economic_group (
        id uuid NOT NULL,
        name character varying(160) NOT NULL,
        status character varying(16) NOT NULL DEFAULT 'ACTIVE',
        created_at timestamptz NOT NULL,
        updated_at timestamptz NOT NULL,
        CONSTRAINT pk_economic_group PRIMARY KEY (id),
        CONSTRAINT ck_economic_group_name CHECK (char_length(btrim(name)) >= 2),
        CONSTRAINT ck_economic_group_status CHECK (status IN ('ACTIVE','SUSPENDED'))
    );
    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261103011650_InitialCreate') THEN
    CREATE TABLE outbox_message (
        id uuid NOT NULL,
        topic character varying(64) NOT NULL,
        partition_key character varying(36) NOT NULL,
        headers jsonb NOT NULL,
        payload jsonb NOT NULL,
        status character varying(16) NOT NULL DEFAULT 'PENDING',
        retry_count integer NOT NULL DEFAULT 0,
        created_at timestamptz NOT NULL,
        processed_at timestamptz,
        CONSTRAINT pk_outbox_message PRIMARY KEY (id),
        CONSTRAINT ck_outbox_message_failed_retry CHECK ((status = 'FAILED') = (retry_count = 5)),
        CONSTRAINT ck_outbox_message_headers CHECK (jsonb_typeof(headers) = 'object'),
        CONSTRAINT ck_outbox_message_partition_key CHECK (partition_key ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'),
        CONSTRAINT ck_outbox_message_payload CHECK (jsonb_typeof(payload) = 'object'),
        CONSTRAINT ck_outbox_message_processed_at CHECK ((status = 'PENDING') = (processed_at IS NULL)),
        CONSTRAINT ck_outbox_message_retry_count CHECK (retry_count BETWEEN 0 AND 5),
        CONSTRAINT ck_outbox_message_status CHECK (status IN ('PENDING','PUBLISHED','FAILED')),
        CONSTRAINT ck_outbox_message_topic CHECK (topic IN ('empresa_cadastrada','tenant_bloqueado','usuario_bloqueado','sessao_comprometida'))
    );
    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261103011650_InitialCreate') THEN
    CREATE TABLE role (
        id uuid NOT NULL,
        name character varying(64) NOT NULL,
        scope character varying(16) NOT NULL,
        permissions text[] NOT NULL,
        created_at timestamptz NOT NULL,
        CONSTRAINT pk_role PRIMARY KEY (id),
        CONSTRAINT ck_role_name CHECK (name ~ '^[A-Z0-9_]{3,64}$'),
        CONSTRAINT ck_role_permissions CHECK (cardinality(permissions) >= 1 AND array_to_string(permissions, ',') ~ '^[a-z_]+:[a-z_]+(,[a-z_]+:[a-z_]+)*$' AND char_length(array_to_string(permissions, ',')) - char_length(replace(array_to_string(permissions, ','), ',', '')) = cardinality(permissions) - 1),
        CONSTRAINT ck_role_scope CHECK (scope IN ('BUYER','SUPPLIER','CARRIER','TENANT_ADMIN'))
    );
    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261103011650_InitialCreate') THEN
    CREATE TABLE user_account (
        id uuid NOT NULL,
        email character varying(320) NOT NULL,
        password_hash character varying(255) NOT NULL,
        name character varying(160) NOT NULL,
        status character varying(16) NOT NULL DEFAULT 'ACTIVE',
        platform_role character varying(24) NOT NULL DEFAULT 'NONE',
        failed_login_attempts integer NOT NULL DEFAULT 0,
        locked_until timestamptz,
        created_at timestamptz NOT NULL,
        updated_at timestamptz NOT NULL,
        CONSTRAINT pk_user_account PRIMARY KEY (id),
        CONSTRAINT ck_user_account_email CHECK (email = lower(btrim(email)) AND char_length(email) >= 5),
        CONSTRAINT ck_user_account_failed_login_attempts CHECK (failed_login_attempts BETWEEN 0 AND 5),
        CONSTRAINT ck_user_account_locked_until CHECK ((status = 'LOCKED') = (locked_until IS NOT NULL)),
        CONSTRAINT ck_user_account_name CHECK (char_length(btrim(name)) >= 2),
        CONSTRAINT ck_user_account_password_hash CHECK (starts_with(password_hash, '$argon2id$v=19$m=19456,t=2,p=1$')),
        CONSTRAINT ck_user_account_platform_role CHECK (platform_role IN ('NONE','SUPPORT_AGENT','PLATFORM_ADMIN')),
        CONSTRAINT ck_user_account_status CHECK (status IN ('ACTIVE','LOCKED','SUSPENDED'))
    );
    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261103011650_InitialCreate') THEN
    CREATE TABLE tenant (
        id uuid NOT NULL,
        group_id uuid NOT NULL,
        cnpj char(14) NOT NULL,
        legal_name character varying(200) NOT NULL,
        branch_type character varying(16) NOT NULL,
        geo_lat numeric(9,6) NOT NULL,
        geo_lng numeric(9,6) NOT NULL,
        status character varying(16) NOT NULL DEFAULT 'ACTIVE',
        created_at timestamptz NOT NULL,
        updated_at timestamptz NOT NULL,
        CONSTRAINT pk_tenant PRIMARY KEY (id),
        CONSTRAINT ck_tenant_branch_type CHECK (branch_type IN ('HQ','BRANCH')),
        CONSTRAINT ck_tenant_cnpj CHECK (cnpj ~ '^[0-9]{14}$'),
        CONSTRAINT ck_tenant_geo_lat CHECK (geo_lat BETWEEN -90 AND 90),
        CONSTRAINT ck_tenant_geo_lng CHECK (geo_lng BETWEEN -180 AND 180),
        CONSTRAINT ck_tenant_legal_name CHECK (char_length(btrim(legal_name)) >= 2),
        CONSTRAINT ck_tenant_status CHECK (status IN ('ACTIVE','SUSPENDED')),
        CONSTRAINT fk_tenant_group_id FOREIGN KEY (group_id) REFERENCES economic_group (id) ON DELETE RESTRICT
    );
    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261103011650_InitialCreate') THEN
    CREATE TABLE auth_audit_log (
        id uuid NOT NULL,
        event_type character varying(32) NOT NULL,
        user_id uuid,
        actor_user_id uuid,
        tenant_id uuid,
        group_id uuid,
        ticket_id character varying(32),
        ip_address character varying(45) NOT NULL,
        correlation_id uuid NOT NULL,
        metadata jsonb NOT NULL DEFAULT '{}',
        created_at timestamptz NOT NULL,
        CONSTRAINT pk_auth_audit_log PRIMARY KEY (id),
        CONSTRAINT ck_auth_audit_log_event_type CHECK (event_type IN ('LOGIN_SUCCESS','LOGIN_FAILED','USER_LOCKED','CONTEXT_SWITCHED','TOKEN_REFRESHED','TOKEN_REUSE_DETECTED','LOGOUT','IMPERSONATION_STARTED','TENANT_CREATED','MEMBER_ADDED','TENANT_STATUS_CHANGED','USER_STATUS_CHANGED')),
        CONSTRAINT ck_auth_audit_log_ip_address CHECK (char_length(ip_address) BETWEEN 2 AND 45),
        CONSTRAINT ck_auth_audit_log_metadata CHECK (jsonb_typeof(metadata) = 'object'),
        CONSTRAINT ck_auth_audit_log_ticket_id CHECK (ticket_id IS NULL OR ticket_id ~ '^[A-Z]{2,10}-[0-9]{1,10}$'),
        CONSTRAINT fk_auth_audit_log_actor_user_id FOREIGN KEY (actor_user_id) REFERENCES user_account (id) ON DELETE RESTRICT,
        CONSTRAINT fk_auth_audit_log_group_id FOREIGN KEY (group_id) REFERENCES economic_group (id) ON DELETE RESTRICT,
        CONSTRAINT fk_auth_audit_log_tenant_id FOREIGN KEY (tenant_id) REFERENCES tenant (id) ON DELETE RESTRICT,
        CONSTRAINT fk_auth_audit_log_user_id FOREIGN KEY (user_id) REFERENCES user_account (id) ON DELETE RESTRICT
    );
    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261103011650_InitialCreate') THEN
    CREATE TABLE refresh_token (
        id uuid NOT NULL,
        family_id uuid NOT NULL,
        user_id uuid NOT NULL,
        token_hash char(64) NOT NULL,
        status character varying(16) NOT NULL DEFAULT 'ACTIVE',
        replaced_by_id uuid,
        view_mode character varying(16) NOT NULL DEFAULT 'NONE',
        group_id uuid,
        active_tenant_id uuid,
        allowed_tenants uuid[] NOT NULL DEFAULT ARRAY[]::uuid[],
        active_scope character varying(16),
        expires_at timestamptz NOT NULL,
        consumed_at timestamptz,
        revoked_at timestamptz,
        created_at timestamptz NOT NULL,
        CONSTRAINT pk_refresh_token PRIMARY KEY (id),
        CONSTRAINT ck_refresh_token_active_scope CHECK (active_scope IS NULL OR active_scope IN ('BUYER','SUPPLIER','CARRIER','TENANT_ADMIN')),
        CONSTRAINT ck_refresh_token_context CHECK ((view_mode = 'NONE' AND group_id IS NULL AND active_tenant_id IS NULL AND active_scope IS NULL AND cardinality(allowed_tenants) = 0) OR (view_mode = 'SINGLE' AND group_id IS NOT NULL AND active_tenant_id IS NOT NULL AND active_scope IS NOT NULL AND allowed_tenants = ARRAY[active_tenant_id]) OR (view_mode = 'MACRO_GROUP' AND group_id IS NOT NULL AND active_tenant_id IS NULL AND active_scope IS NOT NULL AND cardinality(allowed_tenants) BETWEEN 1 AND 50)),
        CONSTRAINT ck_refresh_token_expires_at CHECK (expires_at > created_at),
        CONSTRAINT ck_refresh_token_status CHECK (status IN ('ACTIVE','CONSUMED','REVOKED')),
        CONSTRAINT ck_refresh_token_status_dates CHECK ((status <> 'ACTIVE' OR (consumed_at IS NULL AND revoked_at IS NULL)) AND (status <> 'CONSUMED' OR (consumed_at IS NOT NULL AND revoked_at IS NULL)) AND (status <> 'REVOKED' OR revoked_at IS NOT NULL)),
        CONSTRAINT ck_refresh_token_token_hash CHECK (token_hash ~ '^[0-9a-f]{64}$'),
        CONSTRAINT ck_refresh_token_view_mode CHECK (view_mode IN ('NONE','SINGLE','MACRO_GROUP')),
        CONSTRAINT fk_refresh_token_active_tenant_id FOREIGN KEY (active_tenant_id) REFERENCES tenant (id) ON DELETE RESTRICT,
        CONSTRAINT fk_refresh_token_group_id FOREIGN KEY (group_id) REFERENCES economic_group (id) ON DELETE RESTRICT,
        CONSTRAINT fk_refresh_token_replaced_by_id FOREIGN KEY (replaced_by_id) REFERENCES refresh_token (id) ON DELETE RESTRICT,
        CONSTRAINT fk_refresh_token_user_id FOREIGN KEY (user_id) REFERENCES user_account (id) ON DELETE RESTRICT
    );
    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261103011650_InitialCreate') THEN
    CREATE TABLE tenant_member (
        id uuid NOT NULL,
        tenant_id uuid NOT NULL,
        user_id uuid NOT NULL,
        is_owner boolean NOT NULL DEFAULT FALSE,
        can_view_group boolean NOT NULL DEFAULT FALSE,
        status character varying(16) NOT NULL DEFAULT 'ACTIVE',
        created_at timestamptz NOT NULL,
        updated_at timestamptz NOT NULL,
        CONSTRAINT pk_tenant_member PRIMARY KEY (id),
        CONSTRAINT ak_tenant_member_id_tenant_id UNIQUE (id, tenant_id),
        CONSTRAINT ck_tenant_member_status CHECK (status IN ('ACTIVE','SUSPENDED')),
        CONSTRAINT fk_tenant_member_tenant_id FOREIGN KEY (tenant_id) REFERENCES tenant (id) ON DELETE RESTRICT,
        CONSTRAINT fk_tenant_member_user_id FOREIGN KEY (user_id) REFERENCES user_account (id) ON DELETE RESTRICT
    );
    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261103011650_InitialCreate') THEN
    CREATE TABLE tenant_scope (
        id uuid NOT NULL,
        tenant_id uuid NOT NULL,
        scope character varying(16) NOT NULL,
        is_active boolean NOT NULL DEFAULT TRUE,
        created_at timestamptz NOT NULL,
        CONSTRAINT pk_tenant_scope PRIMARY KEY (id),
        CONSTRAINT ck_tenant_scope_scope CHECK (scope IN ('BUYER','SUPPLIER','CARRIER','TENANT_ADMIN')),
        CONSTRAINT fk_tenant_scope_tenant_id FOREIGN KEY (tenant_id) REFERENCES tenant (id) ON DELETE RESTRICT
    );
    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261103011650_InitialCreate') THEN
    CREATE TABLE member_role (
        id uuid NOT NULL,
        tenant_id uuid NOT NULL,
        tenant_member_id uuid NOT NULL,
        role_id uuid NOT NULL,
        created_at timestamptz NOT NULL,
        CONSTRAINT pk_member_role PRIMARY KEY (id),
        CONSTRAINT fk_member_role_role_id FOREIGN KEY (role_id) REFERENCES role (id) ON DELETE RESTRICT,
        CONSTRAINT fk_member_role_tenant_id FOREIGN KEY (tenant_id) REFERENCES tenant (id) ON DELETE RESTRICT,
        CONSTRAINT fk_member_role_tenant_member FOREIGN KEY (tenant_member_id, tenant_id) REFERENCES tenant_member (id, tenant_id) ON DELETE RESTRICT
    );
    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261103011650_InitialCreate') THEN
    CREATE INDEX ix_auth_audit_log_actor_user_id ON auth_audit_log (actor_user_id);
    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261103011650_InitialCreate') THEN
    CREATE INDEX ix_auth_audit_log_group_id ON auth_audit_log (group_id);
    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261103011650_InitialCreate') THEN
    CREATE INDEX ix_auth_audit_log_tenant_id_created_at ON auth_audit_log (tenant_id, created_at);
    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261103011650_InitialCreate') THEN
    CREATE INDEX ix_auth_audit_log_user_id_created_at ON auth_audit_log (user_id, created_at);
    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261103011650_InitialCreate') THEN
    CREATE INDEX ix_member_role_role_id ON member_role (role_id);
    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261103011650_InitialCreate') THEN
    CREATE INDEX ix_member_role_tenant_id ON member_role (tenant_id);
    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261103011650_InitialCreate') THEN
    CREATE INDEX ix_member_role_tenant_member_id_tenant_id ON member_role (tenant_member_id, tenant_id);
    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261103011650_InitialCreate') THEN
    CREATE UNIQUE INDEX uq_member_role_member_role ON member_role (tenant_member_id, role_id);
    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261103011650_InitialCreate') THEN
    CREATE INDEX ix_outbox_message_pending ON outbox_message (created_at) WHERE status = 'PENDING';
    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261103011650_InitialCreate') THEN
    CREATE INDEX ix_refresh_token_active_tenant_id ON refresh_token (active_tenant_id);
    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261103011650_InitialCreate') THEN
    CREATE INDEX ix_refresh_token_allowed_tenants ON refresh_token USING GIN (allowed_tenants);
    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261103011650_InitialCreate') THEN
    CREATE INDEX ix_refresh_token_group_id ON refresh_token (group_id);
    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261103011650_InitialCreate') THEN
    CREATE INDEX ix_refresh_token_replaced_by_id ON refresh_token (replaced_by_id);
    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261103011650_InitialCreate') THEN
    CREATE INDEX ix_refresh_token_user_id_status ON refresh_token (user_id, status);
    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261103011650_InitialCreate') THEN
    CREATE UNIQUE INDEX uq_refresh_token_family_active ON refresh_token (family_id) WHERE status = 'ACTIVE';
    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261103011650_InitialCreate') THEN
    CREATE UNIQUE INDEX uq_refresh_token_token_hash ON refresh_token (token_hash);
    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261103011650_InitialCreate') THEN
    CREATE INDEX ix_role_scope ON role (scope);
    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261103011650_InitialCreate') THEN
    CREATE UNIQUE INDEX uq_role_name ON role (name);
    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261103011650_InitialCreate') THEN
    CREATE INDEX ix_tenant_group_id ON tenant (group_id);
    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261103011650_InitialCreate') THEN
    CREATE UNIQUE INDEX uq_tenant_cnpj ON tenant (cnpj);
    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261103011650_InitialCreate') THEN
    CREATE INDEX ix_tenant_member_user_id ON tenant_member (user_id);
    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261103011650_InitialCreate') THEN
    CREATE UNIQUE INDEX uq_tenant_member_id_tenant_id ON tenant_member (id, tenant_id);
    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261103011650_InitialCreate') THEN
    CREATE UNIQUE INDEX uq_tenant_member_tenant_user ON tenant_member (tenant_id, user_id);
    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261103011650_InitialCreate') THEN
    CREATE UNIQUE INDEX uq_tenant_scope_tenant_id_scope ON tenant_scope (tenant_id, scope);
    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261103011650_InitialCreate') THEN
    CREATE UNIQUE INDEX uq_user_account_email ON user_account (email);
    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261103011650_InitialCreate') THEN

    DO $$ BEGIN
      IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'identity_app') THEN
        CREATE ROLE identity_app NOLOGIN;
      END IF;
    END $$;
    GRANT identity_app TO CURRENT_USER;
    GRANT SELECT, INSERT, UPDATE ON economic_group, tenant, tenant_scope, user_account, tenant_member,
      role, member_role, refresh_token, outbox_message TO identity_app;
    GRANT SELECT, INSERT ON auth_audit_log TO identity_app;
    ALTER TABLE tenant_scope ENABLE ROW LEVEL SECURITY;
    ALTER TABLE tenant_scope FORCE ROW LEVEL SECURITY;
    ALTER TABLE tenant_member ENABLE ROW LEVEL SECURITY;
    ALTER TABLE tenant_member FORCE ROW LEVEL SECURITY;
    ALTER TABLE member_role ENABLE ROW LEVEL SECURITY;
    ALTER TABLE member_role FORCE ROW LEVEL SECURITY;
    CREATE POLICY p_tenant_scope_isolation ON tenant_scope
      USING (current_setting('app.auth_flow', true) = 'true'
             OR tenant_id = ANY (string_to_array(current_setting('app.allowed_tenants', true), ',')::uuid[])
             OR tenant_id = ANY (string_to_array(current_setting('app.write_tenants', true), ',')::uuid[]))
      WITH CHECK (current_setting('app.auth_flow', true) = 'true'
             OR tenant_id = ANY (string_to_array(current_setting('app.write_tenants', true), ',')::uuid[]));
    CREATE POLICY p_tenant_member_isolation ON tenant_member
      USING (current_setting('app.auth_flow', true) = 'true'
             OR tenant_id = ANY (string_to_array(current_setting('app.allowed_tenants', true), ',')::uuid[])
             OR tenant_id = ANY (string_to_array(current_setting('app.write_tenants', true), ',')::uuid[]))
      WITH CHECK (current_setting('app.auth_flow', true) = 'true'
             OR tenant_id = ANY (string_to_array(current_setting('app.write_tenants', true), ',')::uuid[]));
    CREATE POLICY p_member_role_isolation ON member_role
      USING (current_setting('app.auth_flow', true) = 'true'
             OR tenant_id = ANY (string_to_array(current_setting('app.allowed_tenants', true), ',')::uuid[])
             OR tenant_id = ANY (string_to_array(current_setting('app.write_tenants', true), ',')::uuid[]))
      WITH CHECK (current_setting('app.auth_flow', true) = 'true'
             OR tenant_id = ANY (string_to_array(current_setting('app.write_tenants', true), ',')::uuid[]));

    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261103011650_InitialCreate') THEN

    INSERT INTO role (id, name, scope, permissions, created_at) VALUES
     ('01900000-0000-7000-8000-000000000001','BUYER_OPERATOR','BUYER','{demanda:criar,demanda:listar,leilao:participar,pedido:visualizar}','2026-01-01T00:00:00Z'),
     ('01900000-0000-7000-8000-000000000002','SUPPLIER_SALES','SUPPLIER','{estoque:atualizar,fornecimento:publicar,leilao:lance,pedido:confirmar}','2026-01-01T00:00:00Z'),
     ('01900000-0000-7000-8000-000000000003','CARRIER_DISPATCHER','CARRIER','{frete:cotar,frete:visualizar,transportadora:configurar}','2026-01-01T00:00:00Z'),
     ('01900000-0000-7000-8000-000000000004','GROUP_MANAGER','TENANT_ADMIN','{mapa:visualizar,membro:listar,membro:vincular,tenant:criar,tenant:listar,usuario:suspender}','2026-01-01T00:00:00Z')
     ON CONFLICT (name) DO NOTHING;

    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261103011650_InitialCreate') THEN
    INSERT INTO "__EFMigrationsHistory" (migration_id, product_version)
    VALUES ('20261103011650_InitialCreate', '10.0.13');
    END IF;
END $EF$;


DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261117001520_AddServiceAccount') THEN
    ALTER TABLE auth_audit_log DROP CONSTRAINT ck_auth_audit_log_event_type;
    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261117001520_AddServiceAccount') THEN
    CREATE TABLE service_account (
        id uuid NOT NULL,
        client_id character varying(64) NOT NULL,
        client_secret_hash character varying(255) NOT NULL,
        tenant_id uuid NOT NULL,
        role_id uuid NOT NULL,
        status character varying(16) NOT NULL DEFAULT 'ACTIVE',
        created_at timestamptz NOT NULL,
        updated_at timestamptz NOT NULL,
        CONSTRAINT pk_service_account PRIMARY KEY (id),
        CONSTRAINT ck_service_account_client_id CHECK (client_id ~ '^[a-z0-9][a-z0-9-]{2,63}$'),
        CONSTRAINT ck_service_account_client_secret_hash CHECK (starts_with(client_secret_hash, '$argon2id$v=19$m=19456,t=2,p=1$')),
        CONSTRAINT ck_service_account_status CHECK (status IN ('ACTIVE','SUSPENDED')),
        CONSTRAINT fk_service_account_role_id FOREIGN KEY (role_id) REFERENCES role (id) ON DELETE RESTRICT,
        CONSTRAINT fk_service_account_tenant_id FOREIGN KEY (tenant_id) REFERENCES tenant (id) ON DELETE RESTRICT
    );
    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261117001520_AddServiceAccount') THEN
    ALTER TABLE auth_audit_log ADD CONSTRAINT ck_auth_audit_log_event_type CHECK (event_type IN ('LOGIN_SUCCESS','LOGIN_FAILED','USER_LOCKED','CONTEXT_SWITCHED','TOKEN_REFRESHED','TOKEN_REUSE_DETECTED','LOGOUT','IMPERSONATION_STARTED','TENANT_CREATED','MEMBER_ADDED','TENANT_STATUS_CHANGED','USER_STATUS_CHANGED','SERVICE_TOKEN_ISSUED'));
    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261117001520_AddServiceAccount') THEN
    CREATE INDEX ix_service_account_role_id ON service_account (role_id);
    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261117001520_AddServiceAccount') THEN
    CREATE INDEX ix_service_account_tenant_id ON service_account (tenant_id);
    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261117001520_AddServiceAccount') THEN
    CREATE UNIQUE INDEX uq_service_account_client_id ON service_account (client_id);
    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261117001520_AddServiceAccount') THEN

    GRANT SELECT ON service_account TO identity_app;
    ALTER TABLE service_account ENABLE ROW LEVEL SECURITY;
    ALTER TABLE service_account FORCE ROW LEVEL SECURITY;
    CREATE POLICY p_service_account_isolation ON service_account
      USING (current_setting('app.auth_flow', true) = 'true'
             OR tenant_id = ANY (string_to_array(current_setting('app.allowed_tenants', true), ',')::uuid[]));

    END IF;
END $EF$;

DO $EF$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM "__EFMigrationsHistory" WHERE "migration_id" = '20261117001520_AddServiceAccount') THEN
    INSERT INTO "__EFMigrationsHistory" (migration_id, product_version)
    VALUES ('20261117001520_AddServiceAccount', '10.0.13');
    END IF;
END $EF$;
COMMIT;
