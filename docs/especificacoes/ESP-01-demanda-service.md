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
Banco e as migrações `003` a `005` aplicadas; sem a variável, são pulados. No CI (workflow `testes.yml`) eles rodam
contra um PostgreSQL de verdade, com o DDL do Banco.

---

## 1. Escopo

**Dentro:** cadastro, consulta, listagem e cancelamento de demandas (única e recorrente); consulta das
demandas abertas pelo fornecedor; geração das
ocorrências recorrentes; publicação de `demanda_criada`, `demanda_recorrente_gerada` e
`demanda_cancelada`; consumo de `empresa_cadastrada`, `produto_cadastrado`, `produto_atualizado` e
`produto_excluido`, com retry e DLT;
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
| 5 | `sort=campo,asc\|desc` (CT-A05) com `criadoEm`, `prazoDesejado`, `quantidade`, `precoMaximo`, `status`, `tipo`, `produtoId`; padrão `criadoEm,desc`; nulos no fim; inválido **422** | `test_api.py::test_ordenacao_*` |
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
| 7 | **RF-05.2 oficial:** com `frequenciaSegundos = 10`, em 30 s saem ≥ 2 `demanda_recorrente_gerada` (agendador a cada 1 s) | `test_frequencia_segundos.py::test_criterio_oficial_10s_em_30s_gera_pelo_menos_2_eventos`, `test_frequencia_segundos.py::test_agendador_real_gera_ocorrencias_em_tempo_de_execucao` |
| 8 | Recorrente aceita `frequencia` **ou** `frequenciaSegundos` (inteiro ≥ 1), nunca os dois; única não aceita nenhum | `test_api.py::test_frequencia_segundos_invalida_422`, `test_api.py::test_criar_recorrente_em_segundos` |

### RF-05 · Consumo de `produto_cadastrado` / `produto_atualizado`

> Em produção (Postgres) não há cópia local: produto e unidade são lidos de `public.produto`, e o evento só é
> marcado como processado. Os critérios abaixo valem para o armazenamento em memória, usado nos testes.

| # | Critério de aceite | Teste |
|---|---|---|
| 1 | O evento grava/atualiza `demanda.produto_referencia` (nome, unidade, ativo) | `test_produto_cadastrado.py::test_preenche_produto_referencia` |
| 2 | Evento repetido (mesmo `eventId`) é ignorado | `test_produto_cadastrado.py::test_evento_repetido_ignorado` |
| 3 | Evento mais antigo que o último aplicado é descartado | `test_produto_cadastrado.py::test_atualizacao_mais_nova_aplica_e_mais_antiga_descarta`, **[PG]** `test_armazenamento_pg.py::test_unidade_vem_de_public_produto` |
| 4 | Produto excluído não volta a ficar ativo por um cadastrado atrasado | `test_produto_cadastrado.py::test_produto_excluido_desativa_e_cadastrado_atrasado_nao_reativa` |
| 5 | Mensagem malformada é recusada sem efeito | `test_produto_cadastrado.py::test_evento_malformado_recusado` |

### RF-05b · Consumo de `empresa_cadastrada` (Identity)

> Em produção (Postgres) a empresa fica em `public.empresa`, gravada pelo Identity (BDSD, migrations 015 e 016);
> o evento só é marcado como processado. Os critérios abaixo valem para o armazenamento em memória.

| # | Critério de aceite | Teste |
|---|---|---|
| 1 | O evento grava/atualiza `demanda.empresa_referencia` (razão social, CNPJ, compradora = escopo `BUYER`, ativa) | `test_empresa_cadastrada.py::test_preenche_empresa_referencia` |
| 2 | Evento repetido ou mais antigo que o último aplicado é ignorado | `test_empresa_cadastrada.py::test_repetido_e_mais_antigo_ignorados` |
| 3 | Aceita o formato híbrido do Identity (`payload.tenantId` ou `tenant_id` na raiz) | `test_empresa_cadastrada.py::test_aceita_so_os_campos_da_raiz_em_snake_case` |

### RF-05c · Retry e Dead Letter Topic (CT-E05, CT-E06)

| # | Critério de aceite | Teste |
|---|---|---|
| 1 | Falha no processamento: novas tentativas após 1 s, 2 s e 4 s | `test_consumidor.py::test_falha_persistente_tenta_com_1_2_4_s_e_vai_ao_dlt`, `test_consumidor.py::test_falha_temporaria_e_recuperada_no_retry` |
| 2 | Ainda falhando: mensagem vai para `demanda.dlt` com cabeçalhos do erro (tópico, partição, offset, tipo e mensagem do erro, tentativas) e o consumo continua | `test_consumidor.py::test_cabecalhos_dlt_tem_origem_e_erro_e_preservam_os_originais` |
| 3 | Mensagem malformada vai direto ao DLT, sem retry | `test_consumidor.py::test_mensagem_malformada_vai_direto_ao_dlt_sem_retry` |
| 4 | Se o envio ao DLT falhar, o offset não é confirmado (mensagem reentregue) | `test_consumidor.py::test_falha_ao_enviar_ao_dlt_sobe_para_nao_confirmar_o_offset` |
| 5 | Conexão perdida com o broker: o consumidor reconecta sozinho | `test_consumidor.py::test_consumo_supervisionado_reconecta_depois_de_falha` |

### RF-06 · Consumo de `produto_excluido`

| # | Critério de aceite | Teste |
|---|---|---|
| 1 | Cancela as demandas ativas do produto e publica `demanda_cancelada` com `motivo = PRODUTO_EXCLUIDO` | `test_produto_excluido.py::test_cancela_demandas_do_produto_e_publica_demanda_cancelada` |
| 2 | Novas demandas do produto são recusadas | `test_produto_excluido.py::test_recusa_novas_demandas_do_produto_excluido` |
| 3 | Evento repetido não publica de novo | `test_produto_excluido.py::test_evento_repetido_nao_publica_de_novo` |
| 4 | Modelo recorrente do produto para de gerar | `test_produto_excluido.py::test_recorrente_do_produto_para_de_gerar` |
| 5 | Evento com `timestamp` mais antigo que o último aplicado ao produto é ignorado | `test_produto_excluido.py::test_evento_mais_antigo_que_o_ultimo_aplicado_e_ignorado` |

### RF-07 · Demandas abertas para o fornecedor — `GET /api/v1/demandas/abertas`

Consulta somente leitura para quem oferta decidir o que ofertar. Exige token com
`active_scope = SUPPLIER` ou `TENANT_ADMIN` e devolve as demandas `ATIVA` de **todas** as empresas.

`GET /api/v1/demandas/abertas`

- Filtros opcionais: `produtoId`, `uf` (aceita minúsculas), `tipo` (`UNICA` ou `RECORRENTE`).
- `page` (padrão 1), `size` (padrão 10, de 1 a 100) e `sort=campo,asc|desc` (padrão `criadoEm,desc`), com
  `criadoEm`, `prazoDesejado`, `quantidade`, `tipo` ou `produtoId`.
- Resposta: `items`, `page`, `size`, `total`. Cada item tem `demandaId`, `produtoId`, `unidade`, `quantidade`,
  `destino` (`cidade`, `uf`), `prazoDesejado`, `tipo`, `frequencia`, `frequenciaSegundos` e `criadoEm`.

`GET /api/v1/demandas/abertas/resumo?produtoId=...` (`produtoId` obrigatório)

- Resposta: `produtoId`, `unidade`, `totalDemandas`, `quantidadeTotal` e `porUf` (lista de `uf`, `totalDemandas`,
  `quantidadeTotal`). `unidade` é `null` quando o produto não é conhecido.

**Campos omitidos de propósito:** `compradorId`, `precoMaximo` e `criadoPor` (`empresaId`, `usuarioId`). O preço
máximo é dado de negociação e a identidade do comprador não vai para o fornecedor.

**Por que `TENANT_ADMIN`:** o administrador da empresa também cadastra oferta no `fornecimentos-service`
(RN-01 do grupo de Fornecimento, pedido na issue davicalvarenga/Sistema-MicServ-SD#74). O token não diz se a
empresa é fornecedora, então o administrador de uma empresa só compradora também vê as demandas abertas,
sem comprador nem preço máximo. Decisão do grupo de Compra e Demanda.

| # | Critério de aceite | Teste |
|---|---|---|
| 1 | Lista só as `ATIVA`, de empresas diferentes; `CANCELADA` não aparece | `test_demandas_abertas.py::test_lista_ativas_de_todas_as_empresas`, **[PG]** `test_armazenamento_pg.py::test_listar_abertas_cruza_empresas_e_filtra` |
| 2 | Filtros `produtoId`, `uf` e `tipo`, sozinhos ou combinados; sem resultado devolve lista vazia | `test_demandas_abertas.py::test_filtros`, **[PG]** `test_armazenamento_pg.py::test_listar_abertas_cruza_empresas_e_filtra` |
| 3 | `uf`, `tipo`, `page`, `size` ou `sort` inválido responde **422** | `test_demandas_abertas.py::test_parametro_invalido_422` |
| 4 | Paginação e ordenação; o padrão é da mais nova para a mais antiga | `test_demandas_abertas.py::test_paginacao_e_ordenacao` |
| 5 | O resumo soma a quantidade e conta as demandas no total e por UF | `test_demandas_abertas.py::test_resumo_soma_por_uf`, **[PG]** `test_armazenamento_pg.py::test_resumo_abertas_soma_por_uf` |
| 6 | Produto sem demanda aberta devolve zeros e `porUf` vazio, não 404 | `test_demandas_abertas.py::test_resumo_sem_demanda_devolve_zeros`, **[PG]** `test_armazenamento_pg.py::test_resumo_abertas_soma_por_uf` |
| 7 | Resumo sem `produtoId` responde **422** | `test_demandas_abertas.py::test_resumo_exige_produto_422` |
| 8 | A consulta não gera evento | `test_demandas_abertas.py::test_consulta_nao_gera_evento` |

---

## 3. Requisitos de segurança

### RS-01 · Autenticação pelo token do Identity

| # | Critério de aceite | Teste |
|---|---|---|
| 1 | Token RS256 emitido pelo Identity (chave pública via JWKS) é aceito | `test_identidade.py::test_aceita_token_rs256_do_identity`, `test_auth.py::test_token_rs256_do_identity_passa_como_comprador` |
| 2 | Assinatura inválida ou `kid` desconhecido: **401** | `test_identidade.py::test_assinatura_invalida_recusada`, `test_identidade.py::test_kid_desconhecido_recusado`, `test_auth.py::test_assinatura_invalida_401` |
| 3 | `view_mode` diferente de `SINGLE`: **401** | `test_identidade.py::test_view_mode_diferente_de_single_recusado`, `test_auth.py::test_view_mode_diferente_de_single_401` |
| 4 | Token sem escopo `BUYER` (`active_scope`) nas rotas do comprador: **403** | `test_auth.py::test_sem_escopo_buyer_403`, `test_api.py::test_perfil_diferente_de_comprador_403` |
| 5 | Sem token, expirado, `alg=none`, issuer/audience errados (quando configurados): **401** | `test_identidade.py` (vários), `test_api.py::test_sem_token_401` |
| 6 | HS256 com segredo compartilhado só é aceito quando `JWT_SECRET_KEY` está definida (testes); token HS256 assinado com a chave pública é recusado | `test_identidade.py::test_hs256_recusado_sem_segredo_configurado`, `test_identidade.py::test_confusao_de_algoritmo_recusada` |
| 7 | A chave pública do JWKS fica em cache (1 h por padrão) | `test_identidade.py::test_jwks_em_cache` |
| 8 | JWKS fora do ar: **503** (falha do serviço, não do cliente) | `test_auth.py::test_jwks_fora_do_ar_503` |

### RS-02 · Demandas abertas: acesso e vazamento

| # | Critério de aceite | Teste |
|---|---|---|
| 1 | Sem token ou token inválido em `/abertas` e `/abertas/resumo`: **401** | `test_demandas_abertas.py::test_sem_token_ou_token_invalido_401` |
| 2 | Escopo diferente de `SUPPLIER` e `TENANT_ADMIN` (inclusive `BUYER`) nessas rotas: **403** | `test_demandas_abertas.py::test_outro_escopo_403` |
| 2b | `TENANT_ADMIN` vê o mesmo que o fornecedor, sem comprador, criador nem preço | `test_demandas_abertas.py::test_administrador_da_empresa_tambem_consulta` |
| 3 | `SUPPLIER` e `TENANT_ADMIN` continuam sem acesso a `POST`, listagem, consulta por id e `DELETE`: **403** | `test_api.py::test_perfil_diferente_de_comprador_403`, `test_demandas_abertas.py::test_quem_ve_as_abertas_nao_cria_consulta_nem_cancela` |
| 4 | O JSON não contém `compradorId`, `precoMaximo`, `criadoPor`, `empresaId` nem `usuarioId`, nem os valores deles | `test_demandas_abertas.py::test_nao_expoe_comprador_criador_nem_preco`, **[PG]** `test_armazenamento_pg.py::test_rotas_abertas_no_postgres_nao_vazam_comprador` |
| 5 | `sort=precoMaximo` responde **422**: a ordem revelaria quem paga mais | `test_demandas_abertas.py::test_ordenar_por_preco_e_recusado` |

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
| RNF-13 | Envelope estrito (CT-E01) | O evento publicado tem exatamente os 8 campos do envelope; o `traceparent` vai só no header Kafka | `test_consumidor.py::test_publicado_tem_so_os_8_campos_do_envelope_mesmo_com_traceparent_na_outbox` |
| RNF-14 | Schema Registry (CT-E07) | No startup, com `SCHEMA_REGISTRY_URL`, registra `demanda_criada`, `demanda_recorrente_gerada` e `demanda_cancelada` (subject `<tópico>-value`, tipo JSON); falha só gera log | `test_schema_registry.py` |
| RNF-15 | Imagem (SW-01, RNF-26) | Build em múltiplos estágios, usuário não-root, 0 CRITICAL corrigível no Trivy | job `imagem` do workflow `testes.yml` |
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
| `SCHEMA_REGISTRY_URL` | Schema Registry do Redpanda (registro dos contratos no startup) |
| `TOPICO_EMPRESA_CADASTRADA`, `TOPICO_DLT` | Tópico de empresas consumido e Dead Letter Topic (padrões `empresa_cadastrada` e `demanda.dlt`) |
| `AGENDADOR_INTERVALO_SEGUNDOS` | Intervalo do agendador de recorrência (padrão 1) |

---

## 6. Pendências externas (não bloqueiam o reteste)

- **Autenticação:** valores definitivos de `iss` e `aud`.
- **Fornecimento e Produtos:** nome exato do campo de unidade em `produto_cadastrado` (o serviço aceita
  `unidade`, `unidadeMedida` ou `unidadePadrao`).
- **Banco de Dados:** aprovação das migrações `003`, `004` e `005` do schema `demanda`.
