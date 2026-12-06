# ESP-01 · Especificação do demanda-service

| Campo | Valor |
|---|---|
| Serviço | `demanda-service` (Portal B2B, serviço 4) |
| Grupo | Compra e Demanda |
| Versão | 1.0 (para revisão no gate G1) |
| Destinatário | Grupo de Teste (QA) |
| Fontes | `README.md`, `docs/02-arquitetura.md`, `docs/03-eventos-e-integracoes.md`, `comum/contratos/` |

Esta especificação lista o que o serviço **deve** fazer, cada requisito com critério de aceite
verificável e o teste automatizado que o cobre. Os testes ficam em `services/demanda-service/tests/`
e rodam com:

```bash
cd services/demanda-service
pip install -r requirements-test.txt
pytest
```

Testes marcados com **[PG]** só rodam com `DATABASE_URL_TESTE` apontando para um Postgres com o DDL do
Banco e as migrações `003` e `004` aplicadas; sem a variável, são pulados.

---

## 1. Escopo

**Dentro:** cadastro, consulta, listagem e cancelamento de demandas (única e recorrente); geração das
ocorrências recorrentes; publicação de `demanda_criada`, `demanda_recorrente_gerada` e
`demanda_cancelada`; consumo de `produto_cadastrado`, `produto_atualizado` e `produto_excluido`;
saúde e métricas.

**Fora:** emissão de token (Autenticação), matching (Mercado), pedidos, logística, telas.

---

## 2. Requisitos funcionais

### RF-01 · Criar demanda — `POST /api/v1/demandas`

| # | Critério de aceite | Teste |
|---|---|---|
| 1 | Corpo válido de demanda `UNICA` responde **201**, cabeçalho `Location` com `/api/v1/demandas/{id}` e o corpo da demanda | `test_api.py::test_criar_unica` |
| 2 | O comprador vem do token (`tenant_id`); `compradorId` no corpo responde **422** | `test_api.py::test_compradorId_no_corpo_e_recusado` |
| 3 | `quantidade` e `precoMaximo` com mais de 2 casas decimais respondem **422** e nada é gravado | `test_api.py::test_mais_de_duas_casas_decimais_recusado` |
| 4 | `quantidade` fracionada responde **422** (o Banco guarda inteiro, DR-BD-002) | `test_api.py::test_quantidade_fracionada_recusada` |
| 5 | `uf` e `cidade` perdem espaços nas pontas e `uf` vira maiúscula (`" go "` → `"GO"`); UF fora das 27 siglas responde **422** | `test_api.py::test_uf_e_cidade_limpas`, `test_api.py::test_criar_invalido_422` |
| 6 | `RECORRENTE` sem `frequencia`, ou `UNICA` com `frequencia`, responde **422** | `test_api.py::test_criar_invalido_422` |
| 7 | Produto excluído responde **422** | `test_api.py::test_produto_excluido_422` |
| 8 | Unidade diferente da unidade do produto na cópia local responde **422** | `test_produto_cadastrado.py::test_unidade_diferente_da_do_produto_recusa_demanda` |
| 9 | A demanda e o evento `demanda_criada` são gravados na mesma transação (outbox) | `test_recorrencia.py::test_falha_na_transacao_desfaz_demanda_ocorrencia_e_outbox`, **[PG]** `test_armazenamento_pg.py::test_transacao_com_falha_desfaz_demanda_e_outbox` |

### RF-02 · Consultar e listar

| # | Critério de aceite | Teste |
|---|---|---|
| 1 | `GET /api/v1/demandas/{id}` do dono responde **200** com a demanda | `test_api.py::test_consultar` |
| 2 | Demanda inexistente **ou de outro comprador** responde **404** | `test_api.py::test_consultar_inexistente_404`, `test_api.py::test_consultar_de_outro_comprador_404` |
| 3 | `GET /api/v1/demandas?page&size` lista só as do comprador, da mais nova para a mais antiga, com `items`, `page`, `size`, `total` | `test_api.py::test_listar_so_as_do_comprador_com_paginacao` |
| 4 | Padrão `page=1`, `size=10`; `size` de 1 a 100; fora disso **422** | `test_api.py::test_listar_padrao_page_1_size_10`, `test_api.py::test_paginacao_invalida_422`, `test_api.py::test_size_100_aceito` |

### RF-03 · Cancelar — `DELETE /api/v1/demandas/{id}`

| # | Critério de aceite | Teste |
|---|---|---|
| 1 | Muda o status para `CANCELADA` (não apaga), responde **204** e publica `demanda_cancelada` | `test_api.py::test_cancelar` |
| 2 | Cancelar de novo responde **204** sem novo evento (idempotente) | `test_api.py::test_cancelar_de_novo_e_idempotente` |
| 3 | Só o dono cancela; outro comprador recebe **404** | `test_api.py::test_so_o_dono_cancela` |

### RF-04 · Demanda recorrente

| # | Critério de aceite | Teste |
|---|---|---|
| 1 | A 1ª ocorrência (`demanda_recorrente_gerada`) sai na criação, depois de `demanda_criada` | `test_recorrencia.py::test_criar_recorrente_publica_primeira_ocorrencia`, `test_api.py::test_criar_recorrente_gera_primeira_ocorrencia` |
| 2 | Cada ocorrência tem `ocorrenciaId` UUID próprio, estável para o mesmo slot | `test_recorrencia.py::test_agendador_gera_na_data_e_cada_ocorrencia_tem_uuid_proprio`, `test_recorrencia.py::test_ocorrencia_id_e_estavel_para_o_mesmo_slot` |
| 3 | O mesmo slot nunca é gerado duas vezes, nem por duas réplicas | `test_recorrencia.py::test_mesmo_instante_nao_gera_duas_vezes`, **[PG]** `test_armazenamento_pg.py::test_ocorrencia_unica_por_slot` |
| 4 | Depois do cancelamento, o agendador não gera mais ocorrências | `test_recorrencia.py::test_cancelar_modelo_para_o_agendador` |
| 5 | Serviço parado: gera uma ocorrência e pula para o próximo slot futuro (sem rajada) | `test_recorrencia.py::test_servico_parado_gera_uma_ocorrencia_e_pula_para_o_futuro` |
| 6 | Mensal não deriva o dia (31/01 → 28/02 → 31/03) | `test_recorrencia.py::test_mensal_nao_deriva_o_dia` |

### RF-05 · Consumo de `produto_cadastrado` / `produto_atualizado`

| # | Critério de aceite | Teste |
|---|---|---|
| 1 | O evento grava/atualiza `demanda.produto_referencia` (nome, unidade, ativo) | `test_produto_cadastrado.py::test_preenche_produto_referencia` |
| 2 | Evento repetido (mesmo `eventId`) é ignorado | `test_produto_cadastrado.py::test_evento_repetido_ignorado` |
| 3 | Evento mais antigo que o último aplicado é descartado | `test_produto_cadastrado.py::test_atualizacao_mais_nova_aplica_e_mais_antiga_descarta`, **[PG]** `test_armazenamento_pg.py::test_produto_referencia_ordenada_e_unidade_validada` |
| 4 | Produto excluído não volta a ficar ativo por um cadastrado atrasado | `test_produto_cadastrado.py::test_produto_excluido_desativa_e_cadastrado_atrasado_nao_reativa` |
| 5 | Mensagem malformada é recusada sem efeito | `test_produto_cadastrado.py::test_evento_malformado_recusado` |

### RF-06 · Consumo de `produto_excluido`

| # | Critério de aceite | Teste |
|---|---|---|
| 1 | Cancela as demandas ativas do produto e publica `demanda_cancelada` com `motivo = PRODUTO_EXCLUIDO` | `test_produto_excluido.py::test_cancela_demandas_do_produto_e_publica_demanda_cancelada` |
| 2 | Novas demandas do produto são recusadas | `test_produto_excluido.py::test_recusa_novas_demandas_do_produto_excluido` |
| 3 | Evento repetido não publica de novo | `test_produto_excluido.py::test_evento_repetido_nao_publica_de_novo` |
| 4 | Modelo recorrente do produto para de gerar | `test_produto_excluido.py::test_recorrente_do_produto_para_de_gerar` |
| 5 | Evento com `timestamp` mais antigo que o último aplicado ao produto é ignorado | `test_produto_excluido.py::test_evento_mais_antigo_que_o_ultimo_aplicado_e_ignorado` |

---

## 3. Requisitos de segurança

### RS-01 · Autenticação pelo token do Identity

| # | Critério de aceite | Teste |
|---|---|---|
| 1 | Token RS256 emitido pelo Identity (chave pública via JWKS) é aceito | `test_identidade.py::test_aceita_token_rs256_do_identity`, `test_auth.py::test_token_rs256_do_identity_passa_como_comprador` |
| 2 | Assinatura inválida ou `kid` desconhecido: **401** | `test_identidade.py::test_assinatura_invalida_recusada`, `test_identidade.py::test_kid_desconhecido_recusado`, `test_auth.py::test_assinatura_invalida_401` |
| 3 | `view_mode` diferente de `SINGLE`: **401** | `test_identidade.py::test_view_mode_diferente_de_single_recusado`, `test_auth.py::test_view_mode_diferente_de_single_401` |
| 4 | Token sem escopo `BUYER` (`active_scope`): **403** | `test_auth.py::test_sem_escopo_buyer_403`, `test_api.py::test_perfil_diferente_de_comprador_403` |
| 5 | Sem token, expirado, `alg=none`, issuer/audience errados (quando configurados): **401** | `test_identidade.py` (vários), `test_api.py::test_sem_token_401` |
| 6 | HS256 com segredo compartilhado só é aceito quando `JWT_SECRET_KEY` está definida (testes); token HS256 assinado com a chave pública é recusado | `test_identidade.py::test_hs256_recusado_sem_segredo_configurado`, `test_identidade.py::test_confusao_de_algoritmo_recusada` |
| 7 | A chave pública do JWKS fica em cache (1 h por padrão) | `test_identidade.py::test_jwks_em_cache` |
| 8 | JWKS fora do ar: **503** (falha do serviço, não do cliente) | `test_auth.py::test_jwks_fora_do_ar_503` |

---

## 4. Requisitos não funcionais

| ID | Requisito | Critério de aceite | Teste |
|---|---|---|---|
| RNF-01 | Erros em RFC 7807 | Todo erro sai como `application/problem+json` com `type`, `title`, `status`, `detail`, `instance`, `correlationId` | `test_api.py::assert_problema` (usado em todos os testes de erro), `test_api.py::test_rota_inexistente_vira_problema` |
| RNF-02 | Correlação | `X-Correlation-Id` é lido ou gerado, devolvido, gravado nos logs e usado nos eventos | `test_api.py::test_correlation_id_*` |
| RNF-03 | Métricas | `/metrics` em formato Prometheus | `test_api.py::test_metrics_prometheus` |
| RNF-04 | Prontidão | `/health/ready` responde **503** `DEPENDENCIA_INDISPONIVEL` com Postgres ou Kafka fora, e **200** quando voltam; `/health` fica em 200 | `test_saude.py::test_ready_reflete_dependencias_banco_fora_503`, `test_saude.py::test_ready_volta_a_200_quando_banco_volta`, `test_kafka_config.py::test_ready_recusa_quando_kafka_fora` |
| RNF-04b | Liveness | `/health` e `/health/live` respondem **200** mesmo com Postgres ou Kafka fora (não reiniciam o container por falha de dependência) | `test_saude.py::test_health_live_responde_200_mesmo_com_dependencias_fora` |
| RNF-05 | Tempo da prontidão | Checagem do banco limitada a 3 s e de cada broker a 2 s, para responder em menos de 10 s | revisão de código (`armazenamento_pg.TIMEOUT_PING_S`, `kafka_config.broker_alcancavel`) |
| RNF-06 | Réplicas | Demanda criada numa réplica é lida na outra; sobrevive a reinício | **[PG]** `test_armazenamento_pg.py::test_duas_replicas_enxergam_a_mesma_demanda`, **[PG]** `test_armazenamento_pg.py::test_cancelamento_persiste_entre_instancias` |
| RNF-07 | Entrega dos eventos | `demanda_criada` chega ao tópico com o mesmo `eventId` gravado na outbox; reenvio não duplica | **[PG]** `test_armazenamento_pg.py::test_publicador_envia_pendentes_e_nao_repete` |
| RNF-08 | Contratos | Todo evento publicado valida contra o JSON Schema em `comum/contratos/` | `test_schemas_validacoes.py`, `helpers.validar_contrato` |
| RNF-09 | Kafka na AWS | `SASL_SSL` + `SCRAM-SHA-256` configurável por variável de ambiente | `test_kafka_config.py` |
| RNF-10 | Logs estruturados (SW-07, RF-15) | Cada linha de log é JSON em stdout com `timestamp`, `level`, `service`, `correlationId`, `message` | `test_logs.py` |
| RNF-11 | Métricas no padrão do kit (RNF-31 do portal) | `http_requests_total` com `service`, `method`, `path` (template da rota), `status_code`; `http_request_duration_seconds` com `service`, `method`, `path`; o scrape de `/metrics` não é contado | `test_api.py::test_metrics_prometheus` |
| RNF-12 | Tracing distribuído (RNF-32 do portal) | OpenTelemetry com IDs do X-Ray exporta para `OTEL_EXPORTER_OTLP_ENDPOINT`; `traceparent` vai no envelope e no header Kafka publicado, e o consumo continua o trace recebido; sem a variável, o serviço sobe normalmente | `test_telemetria.py` |

---

## 5. Configuração (variáveis de ambiente)

| Variável | Uso |
|---|---|
| `DATABASE_URL` | Postgres (sem ela, armazenamento em memória, só para desenvolvimento) |
| `KAFKA_BOOTSTRAP`, `KAFKA_SECURITY_PROTOCOL`, `KAFKA_SASL_*`, `KAFKA_SSL_CAFILE` | Broker Kafka/Redpanda |
| `JWT_JWKS_URL` | JWKS do Identity (ex.: `http://identity-service/.well-known/jwks.json`) |
| `JWT_ISSUER`, `JWT_AUDIENCE` | Conferidos nos tokens RS256 quando definidos (valores a confirmar com Autenticação) |
| `JWT_JWKS_CACHE_SEGUNDOS` | Cache da chave pública (padrão 3600) |
| `JWT_SECRET_KEY` | **Só testes/dev**: habilita HS256. Vazia em produção |
| `TOPICO_PRODUTO_CADASTRADO`, `TOPICO_PRODUTO_ATUALIZADO`, `TOPICO_PRODUTO_EXCLUIDO` | Nomes dos tópicos consumidos |
| `AGENDADOR_INTERVALO_SEGUNDOS` | Intervalo do agendador de recorrência (padrão 30) |

---

## 6. Pendências externas (não bloqueiam o reteste)

- **Autenticação:** valores definitivos de `iss` e `aud`.
- **Fornecimento e Produtos:** nome exato do campo de unidade em `produto_cadastrado` (o serviço aceita
  `unidade`, `unidadeMedida` ou `unidadePadrao`).
- **Banco de Dados:** aprovação das migrações `003` e `004` do schema `demanda`.
- **Etapa 8 do plano:** retry com espera crescente e envio ao `demanda.dlt` (hoje a mensagem malformada é
  descartada com log).
