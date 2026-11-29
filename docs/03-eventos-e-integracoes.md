# 03. Eventos e integrações

Proposta para revisão do grupo e envio ao Mercado. Formato do envelope: ver `comum/contratos/`.

## Eventos publicados

### `demanda_criada`
Produtor: demanda-service. Chave: `demandaId`. Consumidor: Mercado.

| Campo | Tipo | Descrição |
|---|---|---|
| demandaId | texto | Identificador da demanda |
| compradorId | texto | Empresa compradora (vem do token) |
| produtoId | texto | Produto desejado (deve existir na cópia local) |
| unidade | texto | KG, TON, UN, CX ou L |
| quantidade | número | Maior que zero |
| precoMaximo | número ou null | Por unidade, em BRL, até 2 casas |
| destino | objeto | `{cidade, uf}` (a Logística precisa do destino) |
| prazoDesejado | data e hora ou null | Até quando precisa receber |
| tipo | texto | `UNICA` ou `RECORRENTE` |
| frequencia | texto ou null | Para `RECORRENTE`: periodicidade (ex.: `SEMANAL`). Valores a definir |
| criadoPor | objeto | `{empresaId, usuarioId}` |
| criadoEm | data e hora | Momento da criação |

### `demanda_recorrente_gerada`
Ocorrência concreta gerada por uma demanda recorrente.

Campos: `demandaId` (recorrente de origem), `ocorrenciaId`, `compradorId`, `produtoId`, `unidade`, `quantidade`,
`precoMaximo`, `destino`, `prazoDesejado`, `geradoEm`, `proximaOcorrenciaEm`.

### `demanda_cancelada` (proposto)
Campos: `demandaId`, `compradorId`, `motivo` (opcional), `canceladoEm`, `canceladoPor`.

## Eventos consumidos

| Evento | Origem | Uso |
|---|---|---|
| `produto_cadastrado` | Fornecimento e Produtos | Preencher `produto_referencia` (contrato v2.6 revisado e aprovado) |
| `produto_atualizado`, `produto_excluido` | Fornecimento e Produtos | Manter `produto_referencia` sincronizada e cancelar demandas de produto excluído (contrato v2.6 aprovado; aguardando criação dos tópicos pela Infraestrutura) |
| `pedido_atualizado` | Pedidos | A confirmar, só se formos mostrar status de compra |

### Decisões registradas sobre eventos de Fornecimento e Produtos (contrato v2.6)

- **`estoque_atualizado`:** confirmado que o `demanda-service` **não consome** este evento na v1. A lista de consumidores do contrato v2.6 está correta ao não incluir a Demanda, pois a avaliação automática de reposição ficou fora do escopo da v1.
- **`fornecimento_criado` e `fornecimento_atualizado`:** não são consumidos pela Demanda na v1 (o cruzamento entre oferta e demanda é responsabilidade do `mercado-service`).
- **Campos ignorados nos eventos de produto:** em `produto_cadastrado`, `produto_atualizado` e `produto_excluido`, o `demanda-service` não utiliza `tipoTransporte`, `pesoUnitarioKg`, `cadastradoPor`, `atualizadoPor` nem `excluidoPor` na v1.

## O que pedir a cada grupo

- **Mercado/Pedidos:** os campos acima servem? Precisam de `demanda_cancelada`? O `destino` precisa chegar no `pedido_criado` para a Logística.
- **Fornecimento e Produtos:** revisão do contrato v2.6 respondida (campos de produto aprovados; confirmado que a Demanda não consome `estoque_atualizado`, `fornecimento_criado` nem `fornecimento_atualizado` na v1). Aguardando criação dos tópicos `produto_atualizado` e `produto_excluido` pela Infraestrutura.
- **Autenticação:** HS256 ou RS256? Issuer e audience? Claim `tenant_id`?
- **Infraestrutura:** porta, schema e usuário do banco; criação dos tópicos (incluindo `produto_atualizado`, `produto_excluido` e `demanda.dlt`); rotas no gateway.
- **Banco de Dados:** quem escreve o DDL do schema `demanda`.
- **UX/UI:** telas de cadastro, lista e alertas de demanda.
- **Teste:** endpoints e payloads de exemplo.
