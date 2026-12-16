-- Issue #8 - Logística e Transporte / logistica-service e transportadoras-service
-- Só o que não existe no public nem pode ser calculado dele.
-- A solicitação de frete é public.solicitacao_frete, a cotação é public.cotacao_frete e a
-- transportadora é public.transportadora. Produto, comprador, fornecedor e valor da carga vêm de
-- public.pedido; nome e tipo de transporte, de public.produto; nome e telefone da transportadora,
-- de public.empresa. Posição, progresso e última sequência da entrega saem de
-- logistica.evento_rastreio; pontualidade, de logistica.entrega.
-- Se portal_ddl existir, ele fica dono dos schemas e das tabelas.
BEGIN;

-- O executor cria os schemas; portal_ddl não tem CREATE no banco.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'portal_ddl') THEN
        CREATE SCHEMA IF NOT EXISTS logistica AUTHORIZATION portal_ddl;
        CREATE SCHEMA IF NOT EXISTS transportadoras AUTHORIZATION portal_ddl;
        -- portal_ddl precisa de REFERENCES para criar as chaves estrangeiras.
        GRANT REFERENCES ON public.solicitacao_frete, public.cotacao_frete, public.transportadora TO portal_ddl;
        PERFORM pg_catalog.set_config('role', 'portal_ddl', true);
    ELSE
        CREATE SCHEMA IF NOT EXISTS logistica;
        CREATE SCHEMA IF NOT EXISTS transportadoras;
    END IF;
END $$;

-- ============================ schema transportadoras ============================

-- Dados da transportadora que o public não tem (nome e telefone ficam em public.empresa).
CREATE TABLE transportadoras.transportadora_detalhe (
    transportadora_id UUID          PRIMARY KEY REFERENCES public.transportadora (id),
    simulada          BOOLEAN       NOT NULL DEFAULT TRUE,
    tipos_carga       VARCHAR(20)[] NOT NULL,
    ufs_atendidas     CHAR(2)[],    -- NULL = atende todo o país
    prob_atraso       NUMERIC(4,3)  NOT NULL DEFAULT 0.100 CHECK (prob_atraso BETWEEN 0 AND 1)
);

-- Parâmetros do motor de cotação.
CREATE TABLE transportadoras.regra_cotacao (
    transportadora_id UUID          PRIMARY KEY REFERENCES public.transportadora (id),
    preco_minimo      NUMERIC(12,2) NOT NULL CHECK (preco_minimo >= 0),
    tarifa_km         NUMERIC(10,4) NOT NULL CHECK (tarifa_km >= 0),
    tarifa_ton        NUMERIC(10,4) NOT NULL CHECK (tarifa_ton >= 0),
    fator_tipo_carga  JSONB         NOT NULL DEFAULT '{}'::jsonb,
    km_por_dia        INT           NOT NULL CHECK (km_por_dia > 0),
    prazo_base_dias   INT           NOT NULL CHECK (prazo_base_dias >= 0)
);

-- Dados da cotação que o public não tem. Quem emite a cotação grava a linha de
-- public.cotacao_frete e esta (o nome da transportadora vem de public.empresa).
CREATE TABLE transportadoras.cotacao_frete_detalhe (
    cotacao_frete_id      UUID         PRIMARY KEY REFERENCES public.cotacao_frete (id),
    data_entrega_prevista DATE         NOT NULL,
    valida_ate            TIMESTAMPTZ  NOT NULL,
    origem_cotacao        VARCHAR(10)  NOT NULL CHECK (origem_cotacao IN ('SIMULADA', 'DIGITADA')),
    usuario_id            VARCHAR(64)  -- quem digitou (cotação manual)
);

-- Motoristas. Telefone e CNH são dados pessoais (LGPD).
CREATE TABLE transportadoras.motorista (
    id                UUID         PRIMARY KEY DEFAULT gen_random_uuid(),
    transportadora_id UUID         NOT NULL REFERENCES public.transportadora (id),
    nome              VARCHAR(200) NOT NULL,
    telefone          VARCHAR(30),
    cnh_numero        VARCHAR(20)  NOT NULL,
    cnh_categoria     CHAR(1)      NOT NULL CHECK (cnh_categoria IN ('A', 'B', 'C', 'D', 'E')),
    cnh_validade      DATE         NOT NULL,
    ativo             BOOLEAN      NOT NULL DEFAULT TRUE,
    viagem_atual_id   UUID,        -- NULL = livre
    criado_em         TIMESTAMPTZ  NOT NULL DEFAULT now(),
    UNIQUE (transportadora_id, cnh_numero)
);

CREATE TABLE transportadoras.veiculo (
    id                    UUID          PRIMARY KEY DEFAULT gen_random_uuid(),
    transportadora_id     UUID          NOT NULL REFERENCES public.transportadora (id),
    placa                 VARCHAR(8)    NOT NULL UNIQUE,
    tipo                  VARCHAR(30)   NOT NULL,
    capacidade_kg         NUMERIC(12,2) NOT NULL CHECK (capacidade_kg > 0),
    tipos_carga           VARCHAR(20)[] NOT NULL,
    categoria_cnh_exigida CHAR(1)       NOT NULL DEFAULT 'E' CHECK (categoria_cnh_exigida IN ('B', 'C', 'D', 'E')),
    ativo                 BOOLEAN       NOT NULL DEFAULT TRUE,
    viagem_atual_id       UUID,         -- NULL = livre
    criado_em             TIMESTAMPTZ   NOT NULL DEFAULT now()
);

CREATE INDEX motorista_livre ON transportadoras.motorista (transportadora_id) WHERE ativo AND viagem_atual_id IS NULL;
CREATE INDEX veiculo_livre   ON transportadoras.veiculo (transportadora_id)   WHERE ativo AND viagem_atual_id IS NULL;

-- Viagem simulada, uma por entrega. Pedido sai da solicitação e transportadora do motorista;
-- no prazo e atraso real saem de entregue_em e data_prometida.
CREATE TABLE transportadoras.viagem (
    id               UUID          PRIMARY KEY DEFAULT gen_random_uuid(),
    entrega_id       UUID          NOT NULL UNIQUE,  -- logistica.entrega, de outro serviço
    solicitacao_id   UUID          NOT NULL REFERENCES public.solicitacao_frete (id),
    motorista_id     UUID          NOT NULL REFERENCES transportadoras.motorista (id),
    veiculo_id       UUID          NOT NULL REFERENCES transportadoras.veiculo (id),
    rota             JSONB         NOT NULL,          -- [[lat, lon], ...]
    data_prometida   DATE,
    coleta_em        TIMESTAMPTZ   NOT NULL,          -- hora do módulo
    chegada_prevista TIMESTAMPTZ   NOT NULL,          -- hora do módulo
    atraso_horas     NUMERIC(6,1)  NOT NULL DEFAULT 0, -- sorteado no início
    atraso_revelado  BOOLEAN       NOT NULL DEFAULT FALSE,
    parada_publicada BOOLEAN       NOT NULL DEFAULT FALSE,
    marco_tempo      TIMESTAMPTZ   NOT NULL,
    marco_progresso  NUMERIC(5,4)  NOT NULL DEFAULT 0,
    progresso        NUMERIC(5,4)  NOT NULL DEFAULT 0,
    sequencia        INT           NOT NULL DEFAULT 0,
    status           VARCHAR(20)   NOT NULL CHECK (status IN ('AGENDADA', 'EM_TRANSITO', 'ENTREGUE', 'CANCELADA')),
    proximo_passo_em TIMESTAMPTZ   NOT NULL,          -- hora real
    entregue_em      TIMESTAMPTZ,
    correlation_id   VARCHAR(128),
    criado_em        TIMESTAMPTZ   NOT NULL DEFAULT now()
);
CREATE INDEX viagem_proximo_passo ON transportadoras.viagem (proximo_passo_em)
    WHERE status IN ('AGENDADA', 'EM_TRANSITO');

CREATE TABLE transportadoras.relogio (
    id           SMALLINT      PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    base_real    TIMESTAMPTZ   NOT NULL,
    base_virtual TIMESTAMPTZ   NOT NULL,
    fator        NUMERIC(10,2) NOT NULL CHECK (fator > 0),
    versao       INT           NOT NULL
);

CREATE TABLE transportadoras.outbox (
    seq          BIGSERIAL    PRIMARY KEY,
    event_id     VARCHAR(64)  NOT NULL UNIQUE,
    topico       VARCHAR(100) NOT NULL,
    chave        VARCHAR(100) NOT NULL,
    envelope     JSONB        NOT NULL,
    criado_em    TIMESTAMPTZ  NOT NULL DEFAULT now(),
    publicado_em TIMESTAMPTZ
);
CREATE INDEX outbox_pendentes ON transportadoras.outbox (seq) WHERE publicado_em IS NULL;

CREATE TABLE transportadoras.processed_events (
    event_id     VARCHAR(64)  PRIMARY KEY,
    topico       VARCHAR(100),
    processed_at TIMESTAMPTZ  NOT NULL DEFAULT now()
);

-- =============================== schema logistica ===============================

-- Dados da solicitação que o public não tem. aberta_em = data_solicitacao,
-- prazo_decisao_em = data_limite, status em public.solicitacao_frete.status. Origem e destino
-- são public.endereco (cidade, estado, latitude, longitude) por origem_id e destino_id; a rodada
-- é a ordem da solicitação entre as do mesmo pedido, por data_solicitacao.
CREATE TABLE logistica.solicitacao_frete_detalhe (
    solicitacao_frete_id  UUID          PRIMARY KEY REFERENCES public.solicitacao_frete (id),
    peso_kg               NUMERIC(13,3) NOT NULL CHECK (peso_kg > 0),
    distancia_km          NUMERIC(8,1)  NOT NULL,
    data_entrega_desejada DATE,
    rodada_ate            TIMESTAMPTZ   NOT NULL,  -- hora real
    cotacao_escolhida_id  UUID          REFERENCES public.cotacao_frete (id),
    criterio              VARCHAR(30)   CHECK (criterio IN ('ESCOLHA_COMPRADOR', 'AUTOMATICO_MENOR_PRECO')),
    escolhida_por         VARCHAR(64),             -- NULL = escolha automática
    escolhida_em          TIMESTAMPTZ,             -- hora do módulo
    correlation_id        VARCHAR(128)
);
CREATE INDEX solicitacao_frete_rodada ON logistica.solicitacao_frete_detalhe (rodada_ate);

-- Entrega. Pedido sai da solicitação e transportadora da cotação; posição, progresso e
-- última sequência saem de evento_rastreio; ocorrência, de logistica.ocorrencia; no prazo e
-- atraso, de entregue_em e da data prevista da cotação. Motorista e veículo chegam por evento
-- do transportadoras-service (só a CNH mascarada).
CREATE TABLE logistica.entrega (
    id                      UUID         PRIMARY KEY DEFAULT gen_random_uuid(),
    solicitacao_id          UUID         NOT NULL REFERENCES public.solicitacao_frete (id),
    tentativa               INT          NOT NULL CHECK (tentativa >= 1),
    cotacao_id              UUID         NOT NULL REFERENCES public.cotacao_frete (id),
    status                  VARCHAR(24)  NOT NULL
                            CHECK (status IN ('AGUARDANDO_ALOCACAO', 'AGUARDANDO_COLETA', 'EM_TRANSITO',
                                              'ENTREGUE', 'RECUSADA', 'CANCELADA')),
    motorista_nome          VARCHAR(200),
    motorista_telefone      VARCHAR(30),
    motorista_cnh_mascarada VARCHAR(20),
    veiculo_placa           VARCHAR(8),
    veiculo_tipo            VARCHAR(30),
    rota                    JSONB,
    coleta_prevista         TIMESTAMPTZ,
    coletada_em             TIMESTAMPTZ,
    previsao_chegada        TIMESTAMPTZ,
    entregue_em             TIMESTAMPTZ,
    criado_em               TIMESTAMPTZ  NOT NULL DEFAULT now(),
    atualizado_em           TIMESTAMPTZ  NOT NULL DEFAULT now(),
    CONSTRAINT uq_entrega_solicitacao_tentativa UNIQUE (solicitacao_id, tentativa)
);

-- Linha do tempo da entrega: um registro por rastreio_atualizado.
CREATE TABLE logistica.evento_rastreio (
    entrega_id  UUID         NOT NULL REFERENCES logistica.entrega (id),
    sequencia   INT          NOT NULL,
    tipo        VARCHAR(30)  NOT NULL,
    descricao   VARCHAR(300) NOT NULL,
    lat         NUMERIC(9,6),
    lon         NUMERIC(9,6),
    progresso   NUMERIC(5,4),
    ocorrido_em TIMESTAMPTZ  NOT NULL,   -- hora do módulo
    event_id    VARCHAR(64)  NOT NULL UNIQUE,
    recebido_em TIMESTAMPTZ  NOT NULL DEFAULT now(),
    PRIMARY KEY (entrega_id, sequencia)
);

-- Ocorrências reportadas pelo comprador ou fornecedor (o pedido sai da entrega).
CREATE TABLE logistica.ocorrencia (
    id          UUID         PRIMARY KEY DEFAULT gen_random_uuid(),
    entrega_id  UUID         NOT NULL REFERENCES logistica.entrega (id),
    autor_id    VARCHAR(64)  NOT NULL,
    autor_papel VARCHAR(20)  NOT NULL CHECK (autor_papel IN ('comprador', 'fornecedor')),
    tipo        VARCHAR(20)  NOT NULL DEFAULT 'OUTRO' CHECK (tipo IN ('ATRASO', 'AVARIA', 'DESVIO_ROTA', 'OUTRO')),
    descricao   VARCHAR(500) NOT NULL,
    ocorrida_em TIMESTAMPTZ  NOT NULL,   -- hora do módulo
    criado_em   TIMESTAMPTZ  NOT NULL DEFAULT now()
);
CREATE INDEX ocorrencia_entrega ON logistica.ocorrencia (entrega_id, ocorrida_em);

-- Notificações no portal, endereçadas à empresa.
CREATE TABLE logistica.notificacao (
    id             UUID          PRIMARY KEY DEFAULT gen_random_uuid(),
    empresa_id     UUID          NOT NULL,
    papel          VARCHAR(20)   NOT NULL CHECK (papel IN ('comprador', 'fornecedor')),
    tipo           VARCHAR(40)   NOT NULL,
    titulo         VARCHAR(200)  NOT NULL,
    mensagem       VARCHAR(1000) NOT NULL,
    pedido_id      UUID,
    solicitacao_id UUID,
    lida           BOOLEAN       NOT NULL DEFAULT FALSE,
    criada_em      TIMESTAMPTZ   NOT NULL,   -- hora do módulo
    criado_em_real TIMESTAMPTZ   NOT NULL DEFAULT now()
);
CREATE INDEX notificacao_caixa ON logistica.notificacao (empresa_id, papel, lida, criada_em DESC);

-- Cancelamento que chegou antes do pedido_criado.
CREATE TABLE logistica.pedido_cancelado (
    pedido_id    UUID        PRIMARY KEY,
    cancelado_em TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Partes do pedido de leilão que chegam em eventos sem ordem garantida.
CREATE TABLE logistica.pedido_aguardando (
    pedido_id      UUID         PRIMARY KEY,
    pedido         JSONB,
    fechamento     JSONB,
    correlation_id VARCHAR(128),
    recebido_em    TIMESTAMPTZ  NOT NULL DEFAULT now(),
    atualizado_em  TIMESTAMPTZ  NOT NULL DEFAULT now()
);

CREATE TABLE logistica.relogio (
    id           SMALLINT      PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    base_real    TIMESTAMPTZ   NOT NULL,
    base_virtual TIMESTAMPTZ   NOT NULL,
    fator        NUMERIC(10,2) NOT NULL CHECK (fator > 0),
    versao       INT           NOT NULL
);

CREATE TABLE logistica.outbox (
    seq          BIGSERIAL    PRIMARY KEY,
    event_id     VARCHAR(64)  NOT NULL UNIQUE,
    topico       VARCHAR(100) NOT NULL,
    chave        VARCHAR(100) NOT NULL,
    envelope     JSONB        NOT NULL,
    criado_em    TIMESTAMPTZ  NOT NULL DEFAULT now(),
    publicado_em TIMESTAMPTZ
);
CREATE INDEX outbox_pendentes ON logistica.outbox (seq) WHERE publicado_em IS NULL;

CREATE TABLE logistica.processed_events (
    event_id     VARCHAR(64)  PRIMARY KEY,
    topico       VARCHAR(100),
    processed_at TIMESTAMPTZ  NOT NULL DEFAULT now()
);

CREATE TABLE logistica.idempotency_keys (
    key              VARCHAR(128) PRIMARY KEY,
    response_payload JSONB        NOT NULL,
    criado_em        TIMESTAMPTZ  NOT NULL DEFAULT now()
);

-- Cada serviço: só DML no próprio schema, sem CREATE. Fora dele, só leitura do detalhe
-- que o outro grava e que completa a linha do public.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'svc_logistica') THEN
        GRANT USAGE ON SCHEMA logistica TO svc_logistica;
        GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA logistica TO svc_logistica;
        GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA logistica TO svc_logistica;
        GRANT USAGE ON SCHEMA transportadoras TO svc_logistica;
        GRANT SELECT ON transportadoras.cotacao_frete_detalhe TO svc_logistica;
    ELSE
        RAISE NOTICE 'svc_logistica não existe; reexecute os GRANTs depois de criá-la.';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'svc_transportadoras') THEN
        GRANT USAGE ON SCHEMA transportadoras TO svc_transportadoras;
        GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA transportadoras TO svc_transportadoras;
        GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA transportadoras TO svc_transportadoras;
        GRANT USAGE ON SCHEMA logistica TO svc_transportadoras;
        GRANT SELECT ON logistica.solicitacao_frete_detalhe TO svc_transportadoras;
    ELSE
        RAISE NOTICE 'svc_transportadoras não existe; reexecute os GRANTs depois de criá-la.';
    END IF;
END $$;

COMMIT;
