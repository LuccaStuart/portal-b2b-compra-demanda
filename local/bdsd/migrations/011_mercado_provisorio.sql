-- Issue #12 - Mercado / mercado-service. PROVISÓRIA.
-- Cria o schema mercado igual ao que o mercado-service cria com o Alembic até a revisão 0003
-- (brunnoalexcson/portal-b2b-mercado-negociacao-pedidos, services/mercado-service/migracoes), para o
-- serviço subir no RDS sem mudar código: o /health/ready lê mercado.alembic_version = '0003', e o
-- portal_ddl, que o container usa para migrar, não tem CREATE no banco para criar o schema.
-- Com a versão já em 0003, o "alembic upgrade head" do container não executa nada.
--
-- Dívida registrada na #12: produto, oferta e demanda repetem dados de public.produto,
-- public.fornecimento e public.demanda. Quando o serviço passar a usar o public e a 007
-- (processo_negociacao, public.fornecimento por negociação e fornecimentos.fornecimento_oferta),
-- uma migration nova enxuga o schema para o que o public não tem, como sugestao_leilao e aceite_leilao.
--
-- Nenhuma tabela do public muda. Se portal_ddl existir, ele fica dono do schema e das tabelas.
-- Se svc_mercado existir, recebe USAGE no schema, DML nas tabelas, a sequence da outbox e
-- leitura de alembic_version, sem CREATE.
BEGIN;

-- O executor cria o schema; portal_ddl não tem CREATE no banco.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'portal_ddl') THEN
        CREATE SCHEMA mercado AUTHORIZATION portal_ddl;
        PERFORM pg_catalog.set_config('role', 'portal_ddl', true);
    ELSE
        CREATE SCHEMA mercado;
    END IF;
END $$;

-- Revisão 0001 do mercado-service, com as colunas das revisões 0002 e 0003.
CREATE TABLE mercado.produto (
    produto_id varchar(64) PRIMARY KEY,
    nome text NOT NULL,
    unidade varchar(3) NOT NULL,
    atualizado_em timestamptz NOT NULL
);

CREATE TABLE mercado.oferta (
    fornecimento_id varchar(64) PRIMARY KEY,
    fornecedor_id varchar(64) NOT NULL,
    produto_id varchar(64) NOT NULL,
    unidade varchar(3) NOT NULL,
    preco numeric(18,4) NOT NULL CHECK (preco >= 0),
    quantidade_disponivel numeric(12,2) NOT NULL CHECK (quantidade_disponivel >= 0),
    origem jsonb,
    criada_em timestamptz NOT NULL,
    dados_atualizados_em timestamptz NOT NULL,
    estoque_atualizado_em timestamptz NOT NULL
);
CREATE INDEX oferta_produto ON mercado.oferta (produto_id);

CREATE TABLE mercado.demanda (
    demanda_id varchar(64) PRIMARY KEY,
    demanda_origem_id varchar(64),
    comprador_id varchar(64) NOT NULL,
    produto_id varchar(64) NOT NULL,
    unidade varchar(3) NOT NULL,
    quantidade numeric(12,2) NOT NULL CHECK (quantidade > 0),
    preco_maximo numeric(18,4),
    destino jsonb NOT NULL,
    prazo_desejado timestamptz,
    saldo numeric(12,2) NOT NULL CHECK (saldo >= 0),
    em_negociacao numeric(12,2) NOT NULL CHECK (em_negociacao >= 0),
    situacao varchar(16) NOT NULL CHECK (situacao IN ('AGUARDANDO', 'ATENDIDA', 'CANCELADA')),
    prazo_vencido boolean NOT NULL DEFAULT false,
    recebida_em timestamptz NOT NULL,
    encerrada_em timestamptz
);
CREATE INDEX demanda_aberta ON mercado.demanda (produto_id, recebida_em, demanda_id)
    WHERE situacao = 'AGUARDANDO';
CREATE INDEX demanda_origem ON mercado.demanda (demanda_origem_id);
CREATE INDEX demanda_prazo ON mercado.demanda (prazo_desejado)
    WHERE situacao = 'AGUARDANDO' AND NOT prazo_vencido AND prazo_desejado IS NOT NULL;

CREATE TABLE mercado.demanda_modelo (
    demanda_id varchar(64) PRIMARY KEY,
    comprador_id varchar(64) NOT NULL,
    produto_id varchar(64) NOT NULL,
    recebido_em timestamptz NOT NULL,
    cancelado boolean NOT NULL DEFAULT false
);

CREATE TABLE mercado.cancelamento_antecipado (
    demanda_id varchar(64) PRIMARY KEY,
    comprador_id varchar(64) NOT NULL,
    cancelado_em timestamptz NOT NULL,
    recebido_em timestamptz NOT NULL
);

CREATE TABLE mercado.sugestao_leilao (
    sugestao_id uuid PRIMARY KEY,
    produto_id varchar(64) NOT NULL,
    situacao varchar(16) NOT NULL CHECK (situacao IN ('ABERTA', 'EM_FORMACAO', 'CONVERTIDA', 'ENCERRADA')),
    excesso_demanda numeric(18,2) NOT NULL,
    janela_encerra_em timestamptz,
    negociacao_id uuid,
    correlation_id varchar(128),
    aberta_em timestamptz NOT NULL,
    encerrada_em timestamptz,
    duracao_leilao_horas integer CHECK (duracao_leilao_horas > 0)
);
CREATE UNIQUE INDEX sugestao_ativa_por_produto ON mercado.sugestao_leilao (produto_id)
    WHERE situacao IN ('ABERTA', 'EM_FORMACAO');
CREATE INDEX sugestao_janela ON mercado.sugestao_leilao (janela_encerra_em)
    WHERE situacao = 'EM_FORMACAO';

CREATE TABLE mercado.aceite_leilao (
    sugestao_id uuid NOT NULL REFERENCES mercado.sugestao_leilao(sugestao_id),
    fornecimento_id varchar(64) NOT NULL,
    fornecedor_id varchar(64) NOT NULL,
    quantidade numeric(12,2) NOT NULL CHECK (quantidade > 0),
    aceito_em timestamptz NOT NULL,
    PRIMARY KEY (sugestao_id, fornecimento_id)
);

CREATE TABLE mercado.negociacao (
    negociacao_id uuid PRIMARY KEY,
    modo varchar(16) NOT NULL CHECK (modo IN ('VENDA_DIRETA', 'LEILAO_DIRETO')),
    produto_id varchar(64) NOT NULL,
    unidade varchar(3) NOT NULL,
    situacao varchar(16) NOT NULL CHECK (situacao IN ('ABERTA', 'CONCLUIDA', 'SEM_ACORDO')),
    demanda_id varchar(64),
    comprador_id varchar(64),
    compra_imediata boolean NOT NULL DEFAULT false,
    quantidade_total numeric(12,2) NOT NULL,
    valor_referencia numeric(18,4) NOT NULL,
    preco_inicial numeric(18,4),
    incremento_minimo numeric(18,4),
    sugestao_id uuid,
    inicia_em timestamptz,
    encerra_em timestamptz,
    definida_em timestamptz NOT NULL,
    encerrada_em timestamptz,
    correlation_id varchar(128) NOT NULL
);
CREATE INDEX negociacao_lista ON mercado.negociacao (definida_em DESC, negociacao_id DESC);
CREATE INDEX negociacao_direta ON mercado.negociacao (demanda_id)
    WHERE modo = 'VENDA_DIRETA' AND situacao = 'ABERTA';

CREATE TABLE mercado.negociacao_item (
    negociacao_id uuid NOT NULL REFERENCES mercado.negociacao(negociacao_id),
    fornecimento_id varchar(64) NOT NULL,
    ordem integer NOT NULL,
    fornecedor_id varchar(64) NOT NULL,
    quantidade numeric(12,2) NOT NULL CHECK (quantidade > 0),
    preco_unitario numeric(18,4) NOT NULL,
    valor_item numeric(18,4) NOT NULL,
    participacao numeric(6,4) NOT NULL,
    origem jsonb,
    PRIMARY KEY (negociacao_id, fornecimento_id)
);
CREATE INDEX item_fornecedor ON mercado.negociacao_item (fornecedor_id);

CREATE TABLE mercado.produto_lock (
    produto_id varchar(64) PRIMARY KEY,
    situacao varchar(20),
    situacao_desde timestamptz
);

CREATE TABLE mercado.processed_events (
    source text NOT NULL,
    event_id text NOT NULL,
    topico text NOT NULL,
    processado_em timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (source, event_id)
);

CREATE TABLE mercado.idempotency_keys (
    escopo text PRIMARY KEY,
    hash_corpo varchar(64) NOT NULL,
    status integer NOT NULL,
    corpo json NOT NULL,
    location text,
    criado_em timestamptz NOT NULL
);

CREATE TABLE mercado.outbox (
    id bigserial PRIMARY KEY,
    event_id uuid NOT NULL UNIQUE,
    topico text NOT NULL,
    chave varchar(128) NOT NULL,
    envelope json NOT NULL,
    tentativas integer NOT NULL DEFAULT 0,
    proximo_envio timestamptz NOT NULL DEFAULT now(),
    criado_em timestamptz NOT NULL DEFAULT now(),
    confirmado_em timestamptz,
    traceparent varchar(128)
);
CREATE INDEX outbox_pendente ON mercado.outbox (chave, id) WHERE confirmado_em IS NULL;

-- Mesma tabela que o Alembic cria, já na revisão em que o serviço está.
CREATE TABLE mercado.alembic_version (
    version_num varchar(32) NOT NULL,
    CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num)
);
INSERT INTO mercado.alembic_version (version_num) VALUES ('0003');

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'svc_mercado') THEN
        GRANT USAGE ON SCHEMA mercado TO svc_mercado;
        GRANT SELECT, INSERT, UPDATE, DELETE ON
            mercado.produto, mercado.oferta, mercado.demanda, mercado.demanda_modelo,
            mercado.cancelamento_antecipado, mercado.sugestao_leilao, mercado.aceite_leilao,
            mercado.negociacao, mercado.negociacao_item, mercado.produto_lock,
            mercado.processed_events, mercado.idempotency_keys, mercado.outbox
            TO svc_mercado;
        GRANT USAGE, SELECT ON SEQUENCE mercado.outbox_id_seq TO svc_mercado;
        GRANT SELECT ON mercado.alembic_version TO svc_mercado;
    END IF;
END $$;

RESET ROLE;

COMMIT;
