# 03. Eventos e integrações

Documento oficial dos eventos do serviço de Demanda. Formato do envelope e dos schemas: ver `comum/contratos/`.

## Eventos publicados

### `demanda_criada`
Produtor: demanda-service. Chave: `demandaId`. Consumidor: Mercado.

| Campo | Tipo | Descrição |
|---|---|---|
| demandaId | texto (1 a 64 caracteres) | Identificador da demanda |
| compradorId | texto (1 a 64 caracteres) | Empresa compradora (vem do token) |
| produtoId | texto (1 a 64 caracteres) | Produto desejado (deve existir na cópia local) |
| unidade | texto | KG, TON, UN, CX ou L |
| quantidade | número | Maior que zero, com no máximo 2 casas decimais |
| precoMaximo | número ou null | Maior que zero, ou null para "sem teto". Até 2 casas decimais, por unidade, em BRL |
| destino | objeto | `{cidade, uf}`. A cidade tem de 1 a 255 caracteres; a UF é uma das 27 siglas, em maiúsculas. A Logística precisa do destino |
| prazoDesejado | data e hora ou null | Até quando precisa receber |
| tipo | texto | `UNICA` ou `RECORRENTE`. O valor `PONTUAL` não é usado |
| frequencia | texto ou null | Para `RECORRENTE`: periodicidade. Valores: `DIARIA`, `SEMANAL`, `QUINZENAL`, `MENSAL` (ou `frequenciaSegundos` para recorrência em segundos) |
| criadoPor | objeto | `{empresaId, usuarioId}` |
| criadoEm | data e hora | Momento da criação |

Para `RECORRENTE`, este evento é o **modelo** da demanda. O Mercado guarda o modelo, mas ele não entra no balanço. As necessidades concretas saem em `demanda_recorrente_gerada`.

### `demanda_recorrente_gerada`
Consumidor: Mercado. Chave: `demandaId` da demanda recorrente de origem.

Ocorrência concreta gerada por uma demanda recorrente. Campos: `demandaId` (recorrente de origem), `ocorrenciaId` (UUID, único no sistema, nunca igual a outro `demandaId` ou `ocorrenciaId`), `compradorId`, `produtoId`, `unidade`, `quantidade`, `precoMaximo`, `destino`, `prazoDesejado`, `geradoEm`, `proximaOcorrenciaEm`.

Regras:
- A primeira ocorrência sai como `demanda_recorrente_gerada` na criação da recorrente. As seguintes saem pelo agendador, no período definido.
- Depois do `demanda_cancelada` de um modelo, o serviço não gera mais ocorrências dele.

### `demanda_cancelada`
Consumidor: Mercado. Chave: `demandaId` cancelado.

Campos: `demandaId`, `compradorId`, `motivo` (opcional), `canceladoEm`, `canceladoPor`.

Regras:
- Para uma demanda única, tira a demanda do balanço.
- Para um modelo recorrente, o Mercado cancela também as ocorrências pendentes. Não é preciso enviar um cancelamento por ocorrência.
- Para cancelar uma única ocorrência, o evento usa `demandaId` igual ao `ocorrenciaId`.
- Quando o produto é excluído, o serviço publica este evento para cada demanda única aberta e para cada modelo recorrente do produto.

## Eventos consumidos

| Evento | Origem | Uso |
|---|---|---|
| `produto_cadastrado` | Fornecimento e Produtos | Marcar como processado; o produto é lido de `public.produto` (contrato v2.6 revisado e aprovado) |
| `produto_atualizado`, `produto_excluido` | Fornecimento e Produtos | `produto_atualizado`: marcar como processado. `produto_excluido`: cancelar as demandas do produto (contrato v2.6 aprovado) |
| `pedido_atualizado` | Pedidos | A confirmar, só se formos mostrar status de compra |

### Decisões registradas sobre eventos de Fornecimento e Produtos (contrato v2.6)

- **`estoque_atualizado`:** confirmado que o `demanda-service` **não consome** este evento na v1. A lista de consumidores do contrato v2.6 está correta ao não incluir a Demanda, pois a avaliação automática de reposição ficou fora do escopo da v1.
- **`fornecimento_criado` e `fornecimento_atualizado`:** não são consumidos pela Demanda na v1 (o cruzamento entre oferta e demanda é responsabilidade do `mercado-service`).
- **Campos ignorados nos eventos de produto:** em `produto_cadastrado`, `produto_atualizado` e `produto_excluido`, o `demanda-service` não utiliza `tipoTransporte`, `pesoUnitarioKg`, `cadastradoPor`, `atualizadoPor` nem `excluidoPor` na v1.

## Regras acordadas com o Mercado

Respostas dadas ao grupo de Mercado nas issues de consistência e validação dos eventos.

- **Chave das mensagens:** `demanda_criada` e `demanda_cancelada` usam `demandaId`. `demanda_recorrente_gerada` usa o `demandaId` da recorrente de origem. Assim, o cancelamento de um modelo chega depois das ocorrências dele.
- **Primeira ocorrência:** sai como `demanda_recorrente_gerada` na criação da recorrente.
- **Expiração:** não existe evento de expiração na v1. O Mercado trata a demanda com `prazoDesejado` vencido por conta própria.
- **Edição:** a demanda não é editável na v1. Para mudar, o comprador cancela e cria outra. Não existe evento de atualização.
- **Casas decimais:** `quantidade` e `precoMaximo` têm no máximo 2 casas decimais. O serviço recusa valores com mais casas antes de gravar e publicar.
- **Tipo:** apenas `UNICA` e `RECORRENTE`. Não se publica `PONTUAL`.
- **Destino:** o `pedido_criado` não precisa do destino, que é informado no Pedidos depois da venda. O destino continua obrigatório nos eventos de demanda.

## O que pedir a cada grupo

- **Mercado/Pedidos:** os campos acima servem? Precisam de `demanda_cancelada`? O `destino` precisa chegar no `pedido_criado` para a Logística.
- **Fornecimento e Produtos:** revisão do contrato v2.6 respondida (campos de produto aprovados; confirmado que a Demanda não consome `estoque_atualizado`, `fornecimento_criado` nem `fornecimento_atualizado` na v1). Aguardando criação dos tópicos `produto_atualizado` e `produto_excluido` pela Infraestrutura.
- **Autenticação:** HS256 ou RS256? Issuer e audience? Claim `tenant_id`?
- **Infraestrutura:** porta, schema e usuário do banco; criação dos tópicos (incluindo `produto_atualizado`, `produto_excluido` e `demanda.dlt`); rotas no gateway.
- **Banco de Dados:** quem escreve o DDL do schema `demanda`.
- **UX/UI:** telas de cadastro, lista e alertas de demanda.
- **Teste:** endpoints e payloads de exemplo.
