# Compra e Demanda | Portal B2B Distribuído

Microsserviço de **Demanda** do Portal B2B Distribuído, trabalho da disciplina de **Sistemas Distribuídos (2026)**.

O comprador registra o que precisa comprar (produto, quantidade, destino, prazo, preço máximo). O serviço guarda essa
demanda e **avisa o resto do sistema por eventos Kafka (Redpanda)**, para que o serviço de Mercado faça o cruzamento
entre oferta e demanda.

---

## Sumário

1. [Situação atual](#1-situação-atual)
2. [Contexto: o Portal B2B](#2-contexto-o-portal-b2b)
3. [Responsabilidades do grupo](#3-responsabilidades-do-grupo)
4. [Fluxo principal](#4-fluxo-principal)
5. [Eventos Kafka](#5-eventos-kafka)
6. [API REST](#6-api-rest-proposta)
7. [Modelo de dados](#7-modelo-de-dados-proposta)
8. [Conceitos de sistemas distribuídos aplicados](#8-conceitos-de-sistemas-distribuídos)
9. [Integração com os outros grupos](#9-integração-com-os-outros-grupos)
10. [Como rodar](#10-como-rodar)
11. [Estrutura do repositório](#11-estrutura-do-repositório)
12. [Decisões em aberto](#12-decisões-em-aberto)
13. [Integrantes](#13-integrantes)
14. [Documentação](#14-documentação)

---

## 1. Situação atual

| Item | Situação |
|---|---|
| Estrutura do repositório e documentação inicial | Pronto |
| Contratos dos eventos (JSON Schema + exemplo) | Pronto: validados com o grupo de Mercado |
| Serviço no ar com endpoints de saúde | Pronto: `/health/ready`, `/health/live` e `/saude` (compatibilidade) |
| Ambiente Docker (Postgres, Redpanda, serviço) | Pronto: `docker-compose` sobe tudo localmente; em produção, imagem no ECR e deploy na AWS |
| API de demandas (criar, listar, consultar, cancelar) | Pronta e testada, com JWT RS256 do Identity (JWKS), paginação, erros RFC 7807, `/metrics` e `X-Correlation-Id` |
| Consulta de demandas abertas para quem oferta | Pronta: `GET /api/v1/demandas/abertas` e `/abertas/resumo`, só leitura, escopo `SUPPLIER` ou `TENANT_ADMIN`, sem expor comprador nem preço máximo |
| Persistência em Postgres e publicação com outbox | Pronta: demanda e evento na mesma transação; publicador envia ao Kafka; réplicas compartilham o banco |
| Consumo de `produto_cadastrado` / `produto_atualizado` | Pronto: evento marcado como processado; produto e unidade são validados direto em `public.produto` (esquema oficial do BDSD) |
| Consumo de `produto_excluido` (cancela demandas do produto e recusa novas) | Pronto (Postgres e memória); tópico configurável por `TOPICO_PRODUTO_EXCLUIDO` |
| Demanda recorrente (agendador + `demanda_recorrente_gerada`) | Pronta: 1ª ocorrência na criação, UUID por ocorrência, parada no cancelamento, ligada à API, ao Postgres e à outbox |
| Idempotência, retry e DLT | Prontos: `processed_events`, retry após 1 s/2 s/4 s e envio ao `demanda.dlt` |
| Recorrência em segundos (RF-05.2) | Pronta: `frequenciaSegundos` (ex.: 10) e agendador a cada 1 s |
| Consumo de `empresa_cadastrada` | Pronto: evento marcado como processado; a empresa fica em `public.empresa`, gravada pelo Identity |
| Observabilidade | Logs JSON com `correlationId`, `/metrics` no padrão do kit, OpenTelemetry → X-Ray e `traceparent` nos eventos Kafka |
| Deploy | Workflow do kit: Trivy (0 CRITICAL) antes do ECR e rolling update app1 → app2 |
| Prontidão (`/health/ready`) | 503 `DEPENDENCIA_INDISPONIVEL` com Postgres ou Kafka fora |
| Especificação para o QA | [`docs/especificacoes/ESP-01-demanda-service.md`](docs/especificacoes/ESP-01-demanda-service.md) |
| Previsão, alertas, reposição, orçamento | Dependem de decisão (ver [seção 12](#12-decisões-em-aberto)) |

> Esta tabela reflete o estado real do repositório.

---

## 2. Contexto: o Portal B2B

Portal de compra e venda entre empresas, construído como **microsserviços orientados a eventos**, usando Kafka como
plataforma de streaming. Cada grupo da turma cuida de um ou mais serviços.

| # | Serviço | Grupo responsável |
|---|---|---|
| 1 | Usuários / Acesso | Autenticação |
| 2 | Produtos | Fornecimento e Produtos |
| 3 | Fornecimentos | Fornecimento e Produtos |
| **4** | **Demanda** | **Compra e Demanda (este repositório)** |
| 5 | Mercado (matching engine) | Mercado, Negociação/Leilão e Pedidos |
| 6 | Negociação / Leilão | Mercado, Negociação/Leilão e Pedidos |
| 7 | Pedidos | Mercado, Negociação/Leilão e Pedidos |
| 8 | Logística / Frete | Logística/Transporte |
| 9 | Transportadoras | Logística/Transporte |

Grupos transversais: **Banco de Dados**, **Infraestrutura** (Kafka, Docker, gateway), **Teste** e **UX/UI** (frontend).

**Posição da Demanda no fluxo de negócio:** é a porta de entrada das necessidades de compra. Depois que a demanda é
registrada e publicada no Kafka, o Mercado calcula oferta versus demanda e define o modo de negociação.

---

## 3. Responsabilidades do grupo

### Escopo confirmado (vem do diagrama de arquitetura)

- Cadastro de **demanda única**
- Cadastro de **demanda recorrente** (frequência e quantidade)
- Geração das ocorrências de demandas recorrentes
- Publicação dos eventos `demanda_criada` e `demanda_recorrente_gerada`
- Banco de dados próprio (schema `demanda`)

### Levantado pelo grupo, ainda em definição

| Responsabilidade | Situação |
|---|---|
| Análise e previsão de demanda | Em aberto: definir profundidade |
| Avaliação de necessidade de reposição | Em aberto: depende de o serviço consumir `estoque_atualizado` |
| Geração de alertas de alta/baixa demanda | Em aberto: via evento Kafka; envio de notificação é de "Sistemas Externos (futuro)" |
| Acompanhamento de status de compra | Parcial: status do pedido é do grupo de Pedidos (`pedido_atualizado`) |
| Controle de orçamento de compras | Em aberto: não aparece no diagrama |
| Relatórios e histórico de compras | Parcial: histórico de **demandas** é nosso; pedidos são do grupo de Pedidos |

### Fora do escopo do grupo

Processamento e gestão de pedidos (serviço 7), matching (serviço 5), negociação (serviço 6), logística, autenticação e telas.

---

## 4. Fluxo principal

```mermaid
sequenceDiagram
    autonumber
    actor C as Comprador
    participant GW as API Gateway
    participant D as demanda-service
    participant DB as DB demanda
    participant K as Kafka (Redpanda)
    participant M as Mercado

    C->>GW: POST /api/v1/demandas (token JWT)
    GW->>D: requisição autenticada
    D->>D: valida produto e unidade (cópia local)
    D->>DB: grava demanda + evento na outbox (mesma transação)
    D-->>C: 201 Created
    D->>K: publica demanda_criada
    K->>M: demanda_criada
    M->>M: cruza oferta x demanda (matching)
```

Para demandas recorrentes, um agendador interno gera cada ocorrência no período definido e publica
`demanda_recorrente_gerada`.

---

## 5. Eventos Kafka

Todos os eventos usam um envelope comum e a chave da mensagem é o `aggregateId`.

### Publicados

| Evento | Quando | Consumidor |
|---|---|---|
| `demanda_criada` | Uma demanda é criada | Mercado |
| `demanda_recorrente_gerada` | Uma demanda recorrente gera uma nova ocorrência | Mercado |
| `demanda_cancelada` (proposto) | Uma demanda é cancelada | Mercado |

### Consumidos

| Evento | Origem | Uso |
|---|---|---|
| `empresa_cadastrada` | Autenticação | Marcado como processado; a empresa fica em `public.empresa` (gravada pelo Identity) |
| `produto_cadastrado`, `produto_atualizado` | Fornecimento e Produtos | Marcados como processados; produto e unidade são lidos de `public.produto` |
| `produto_excluido` | Fornecimento e Produtos | Cancela as demandas do produto e recusa novas |

Mensagem que falha é tentada de novo após 1 s, 2 s e 4 s; depois vai para `demanda.dlt` com os
cabeçalhos do erro. `estoque_atualizado` e `pedido_atualizado` não são consumidos na v1.

### Exemplo: `demanda_criada`

```json
{
  "eventId": "9a1e5c70-2b3d-4c8f-a6e1-0d4f7b2c9e31",
  "eventType": "demanda_criada",
  "eventVersion": "1.0",
  "timestamp": "2026-11-10T15:00:00.000Z",
  "source": "demanda-service",
  "correlationId": "e5f4d3c2b1a09f8e7d6c5b4a39281706",
  "aggregateId": "3f6c2a91-8b4e-4d7a-9c15-2e8f0b6d4a73",
  "payload": {
    "demandaId": "3f6c2a91-8b4e-4d7a-9c15-2e8f0b6d4a73",
    "compradorId": "5b1e9c44-2f7a-4d8e-b3c6-0a9d8e7f6c21",
    "produtoId": "c7a4f2e8-9d1b-4e6a-8f3c-5b2d0e9a7c14",
    "unidade": "L",
    "quantidade": 5000,
    "precoMaximo": 4.80,
    "destino": { "cidade": "Goiânia", "uf": "GO" },
    "prazoDesejado": "2026-11-30T23:59:59Z",
    "tipo": "UNICA",
    "frequencia": null,
    "criadoPor": { "empresaId": "5b1e9c44-2f7a-4d8e-b3c6-0a9d8e7f6c21", "usuarioId": "e2b8d6a1-7c4f-4a9e-b5d3-1f0c8e6a2b97" },
    "criadoEm": "2026-11-10T15:00:00.000Z"
  }
}
```

Campos de todos os eventos, JSON Schemas e exemplo completo: [`docs/03-eventos-e-integracoes.md`](docs/03-eventos-e-integracoes.md)
e [`comum/contratos/`](comum/contratos/).

> O campo `destino` existe porque a Logística precisa de origem e destino da entrega. A origem vem do fornecimento;
> o destino só pode vir da demanda do comprador.

---

## 6. API REST

| Método | Rota | Descrição |
|---|---|---|
| POST | `/api/v1/demandas` | Cria uma demanda (única ou recorrente). 201 + `Location` |
| GET | `/api/v1/demandas?page=1&size=10&sort=criadoEm,desc` | Lista as demandas do comprador (`size` de 1 a 100; acima disso, 422; `sort` por `criadoEm`, `prazoDesejado`, `quantidade`, `precoMaximo`, `status`, `tipo` ou `produtoId`) |
| GET | `/api/v1/demandas/{id}` | Consulta uma demanda |
| GET | `/api/v1/demandas/abertas?produtoId=&uf=&tipo=&page=1&size=10&sort=criadoEm,desc` | **Fornecedor ou administrador da empresa.** Demandas `ATIVA` de todas as empresas. Filtros opcionais; `sort` por `criadoEm`, `prazoDesejado`, `quantidade`, `tipo` ou `produtoId` |
| GET | `/api/v1/demandas/abertas/resumo?produtoId=` | **Fornecedor ou administrador da empresa.** Total de demandas `ATIVA` e quantidade somada do produto, no geral e por UF. Sem demanda aberta: zeros |
| DELETE | `/api/v1/demandas/{id}` | Cancela uma demanda (muda o status, não apaga). 204, idempotente |
| GET | `/health`, `/health/live`, `/saude` | Vivo: 200 enquanto o processo está de pé |
| GET | `/health/ready` | Pronto: 200 com Postgres e Kafka acessíveis, 503 caso contrário |
| GET | `/metrics` | Métricas Prometheus (requisições por rota/status, latência, demandas criadas e canceladas) |

Regras:
- O token é o RS256 emitido pelo Identity, validado com a chave pública do JWKS (`JWT_JWKS_URL`, cache de 1 h).
- O comprador vem **do token** (claim `tenant_id`), nunca do corpo: `compradorId` no corpo dá 422.
- Sem token, token inválido ou `view_mode` diferente de `SINGLE`: 401. `active_scope` diferente do exigido pela rota: 403 (`SUPPLIER` ou `TENANT_ADMIN` em `/abertas` e `/abertas/resumo`, `BUYER` nas demais).
- `/abertas` e `/abertas/resumo` **não** devolvem `compradorId`, `precoMaximo` nem `criadoPor`, e recusam (422) ordenar por `precoMaximo`: a ordem já revelaria quem paga mais.
- HS256 com `JWT_SECRET_KEY` só existe para testes e desenvolvimento; em produção a variável fica vazia.
- Demanda de outro comprador responde 404 (só o dono consulta e cancela).
- `quantidade` e `precoMaximo` aceitam no máximo 2 casas decimais (422 caso contrário). `uf` e `cidade` perdem os espaços das pontas; `uf` vira maiúscula.
- Todo erro sai em RFC 7807 (`application/problem+json`), com `correlationId` e, em validação, a lista `errors`.
- O cabeçalho `X-Correlation-Id` é lido (ou gerado), devolvido na resposta, gravado nos logs e usado como `correlationId` dos eventos.

---

## 7. Modelo de dados

Esquema oficial do grupo de Banco ([`zzMaverick/BDSD`](https://github.com/zzMaverick/BDSD)); o serviço
não cria tabelas. Detalhes em [`services/demanda-service/migracoes/README.md`](services/demanda-service/migracoes/README.md).

| Tabela | Função |
|---|---|
| `public.demanda` | Dados da demanda: tipo, comprador, produto, quantidade, prazo, preço máximo, frequência, status |
| `demanda.detalhe` | Destino, usuário que criou, cancelamento e frequência em segundos |
| `demanda.ocorrencia` | Ocorrências geradas da demanda recorrente; dela sai o próximo slot |
| `demanda.outbox` | Eventos a publicar, gravados na mesma transação da demanda |
| `demanda.processed_events` | `eventId` já processados, para idempotência |
| `public.produto` | Lida para validar produto ativo e unidade (dono: Fornecimento e Produtos) |

---

## 8. Conceitos de sistemas distribuídos

Pontos previstos para a implementação e para o relatório:

- **Comunicação assíncrona por eventos:** o serviço de Demanda não chama o Mercado diretamente; publica no Kafka.
- **Banco por serviço:** cada microsserviço tem seu schema; dados de outros serviços são replicados por evento.
- **Padrão Outbox:** o evento é gravado na mesma transação da demanda, evitando perder eventos se o broker cair.
- **Idempotência:** tabela `processed_events` impede processar a mesma mensagem duas vezes.
- **Ordem de eventos:** ao consumir atualizações, descartar eventos mais antigos que o último aplicado.
- **Tolerância a falhas:** retry (3 tentativas com espera crescente) e fila de mensagens mortas (`demanda.dlt`).
- **Consistência eventual:** a cópia local de produtos pode estar levemente atrasada em relação ao serviço de Produtos.

> Parte dessas regras foi repassada por um membro do grupo a partir do kit de infraestrutura da turma e deve ser
> conferida no `contrato-eventos.md` oficial antes de implementar.

---

## 9. Integração com os outros grupos

| Grupo | Relação | O que precisamos combinar |
|---|---|---|
| Mercado, Negociação/Leilão e Pedidos | Consome nossos eventos | Campos de `demanda_criada` e `demanda_recorrente_gerada`; evento de cancelamento; repasse do `destino` à Logística |
| Fornecimento e Produtos | Fornecemos validação com os eventos deles; o fornecedor consulta as demandas abertas em `GET /api/v1/demandas/abertas` (token `SUPPLIER` ou `TENANT_ADMIN`, via gateway) | Tópicos de atualização/exclusão de produto; se consumimos `estoque_atualizado`; se os campos e filtros da consulta atendem |
| Autenticação | Token JWT | Algoritmo (HS256 ou RS256), issuer, audience, claim `tenant_id` |
| Infraestrutura | Kafka, gateway, Docker | Porta, schema, tópicos, `demanda.dlt`, rotas |
| Banco de Dados | Schema `demanda` | Quem escreve o DDL |
| UX/UI | Telas | Cadastro, lista e alertas de demanda |
| Teste | QA | Endpoints e payloads de exemplo |
| Logística/Transporte | Indireta, via `pedido_criado` | Garantir que o destino chegue até eles |

---

## 10. Como rodar

### 10.1. Rodar do zero para avaliação (recomendado)

Sobe tudo — Postgres (com o esquema oficial do Banco + um produto de exemplo), Redpanda (Kafka) e o serviço — com **um comando**. Não precisa de mais nada além do Docker.

Requisito: **Docker Desktop aberto**.

```bash
cd local
docker compose up --build
```

Na primeira subida o Postgres aplica o esquema (pode levar ~1 min). Quando o serviço estiver de pé, abra o Swagger:

**http://localhost:8104/docs**

**1. Gerar um token (crachá) para autenticar.** O ambiente local aceita tokens de teste HS256. Em outro terminal:

```bash
docker exec demanda-demo python -c "import jwt,time; print(jwt.encode({'sub':'usr-1','tenant_id':'11111111-1111-1111-1111-111111111111','active_scope':'BUYER','view_mode':'SINGLE','exp':int(time.time())+3600}, 'segredo-de-teste-com-pelo-menos-32-bytes!', algorithm='HS256'))"
```

No Swagger, clique em **Authorize**, cole o token (só o `eyJ...`, sem "Bearer") e confirme.

**2. Criar uma demanda** — POST `/api/v1/demandas` → **Try it out** → cole o corpo → **Execute**:

```json
{"produtoId":"22222222-2222-2222-2222-222222222222","unidade":"UN","quantidade":100,"precoMaximo":9.90,"destino":{"cidade":"Goiânia","uf":"GO"},"tipo":"UNICA"}
```

Deve responder **201** com a demanda criada.

**3. Listar** — GET `/api/v1/demandas` → **Execute**: a demanda recém-criada aparece (com paginação e ordenação).

**4. Demandas abertas (visão do fornecedor)** — gere um token com `active_scope` igual a `SUPPLIER` (troque no comando acima) e use `GET /api/v1/demandas/abertas` e `/abertas/resumo`.

Conferir que a demanda foi gravada no banco (opcional):

```bash
docker exec pg-demo psql -U teste -d portal_b2b -c "SELECT id, produto_id, quantidade_desejada, status FROM public.demanda ORDER BY data_criacao DESC LIMIT 5;"
```

Derrubar tudo e apagar os dados:

```bash
docker compose down -v
```

> O esquema em `local/bdsd/` é de autoria do grupo de Banco (`zzMaverick/BDSD`); está incluído apenas para a avaliação local (ver `local/bdsd/ATRIBUICAO.md`).

### 10.2. Rodar integrado ao kit de Infraestrutura

Em produção e integração, o Postgres e o Redpanda são providos pelo `portal-b2b-kit-infra`; neste modo sobe apenas o serviço, apontando para eles via `.env`:

```bash
cp .env.example .env        # preencha os endereços do kit de Infra
docker compose up -d --build
docker compose ps           # aguarde ficar healthy/running
```

### 10.3. Testes unitários (sem Docker)

```bash
cd services/demanda-service
python -m venv .venv
pip install -r requirements-test.txt
pytest
```

---

## 11. Estrutura do repositório

```
.
├── README.md
├── docker-compose.yml            # ambiente de desenvolvimento
├── .env.example
├── local/                        # ambiente autossuficiente p/ avaliação (compose + esquema BDSD + seed)
├── comum/                        # código compartilhado: envelope de eventos, JWT, erros
│   └── contratos/                # JSON Schemas e exemplos dos eventos
├── services/
│   └── demanda-service/
│       ├── demanda/              # código do serviço (FastAPI)
│       ├── migracoes/            # tabelas do schema demanda
│       └── tests/
├── infra/                        # Postgres, tópicos, gateway
├── testes_integracao/            # cenários contra o ambiente no ar
└── docs/
    ├── 01-contexto-e-escopo.md
    ├── 02-arquitetura.md
    ├── 03-eventos-e-integracoes.md
    ├── 04-plano-de-trabalho.md
    ├── 05-pauta-de-decisoes.md
    ├── contratos/                # propostas enviadas a outros grupos
    └── especificacoes/           # especificações para o grupo de Teste
```

---

## 12. Decisões em aberto

As principais (lista completa em [`docs/05-pauta-de-decisoes.md`](docs/05-pauta-de-decisoes.md)):

1. **"Compra" no nome do grupo:** o diagrama só tem o serviço de Demanda. Cobrimos também orçamento, histórico e status de compra, ou só Demanda?
2. **Entregáveis do trabalho:** código rodando, documentação, relatório, apresentação, testes?
3. **Profundidade** de previsão de demanda e alertas.
4. **Obrigatoriedade** de outbox, DLT, retry e JSON Schema.
5. **Mercado:** os campos propostos nos eventos atendem? Precisam de `demanda_cancelada`?
6. **Fornecimento:** a Demanda deve consumir `estoque_atualizado`?
7. **Autenticação:** RS256 via JWKS implementado; faltam os valores definitivos de issuer e audience.

---

## 13. Integrantes

| Nome |
|---|
| Lucca Stuart |
| Gabriel Martins |
| Matheus Caetano |
| Daniel Junior Teixeira |
| Gabriel Whinter |

---

## 14. Documentação

| Documento | Conteúdo |
|---|---|
| [01 Contexto e escopo](docs/01-contexto-e-escopo.md) | O que é de Demanda, o que não é, o que está em aberto |
| [02 Arquitetura](docs/02-arquitetura.md) | Serviço, banco, eventos e API |
| [03 Eventos e integrações](docs/03-eventos-e-integracoes.md) | Payloads, tópicos e o que pedir a cada grupo |
| [04 Plano de trabalho](docs/04-plano-de-trabalho.md) | Etapas e divisão de tarefas |
| [05 Pauta de decisões](docs/05-pauta-de-decisoes.md) | Perguntas para a turma e para o professor |
