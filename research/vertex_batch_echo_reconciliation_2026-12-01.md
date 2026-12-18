# Reconciliação de ecos em lotes Vertex

Data da análise: 2026-12-01  
Escopo: interpretar linhas históricas de `predictions.jsonl` que contêm somente a chave opaca e a requisição original, e decidir se elas permitem reduzir a contagem conservadora do teto de avaliações.

## Fontes primárias

- A [API oficial de batch prediction para Gemini](https://docs.cloud.google.com/gemini-enterprise-agent-platform/reference/models/batch-prediction-api) documenta criação e consulta de jobs e mostra os estados terminais usados nos exemplos (`JOB_STATE_SUCCEEDED`, `JOB_STATE_FAILED`, `JOB_STATE_CANCELLED` e `JOB_STATE_PAUSED`).
- A [referência oficial de `BatchPredictionJob`](https://docs.cloud.google.com/gemini-enterprise-agent-platform/reference/rpc/google.cloud.aiplatform.v1) expõe `state`, `error` para jobs com falha/cancelados, `partial_failures`, `resources_consumed`, `completion_stats` e os horários de criação, início, término e atualização. `resources_consumed` é apresentado como melhor esforço durante a execução e valor final quando o job termina; `completion_stats` resume instâncias concluídas e falhadas. Para saídas GCS, a referência descreve arquivos `predictions_*.jsonl` para previsões bem-sucedidas e `errors_*.jsonl` para instâncias que falharam, com código e mensagem de erro.

## Evidência local consultada

O checkpoint `outputs/dot-vertex-historical-cap-20261130-v1/CHECKPOINT.md` registra uma consulta somente de leitura ao PostgreSQL, no esquema `0015_gemini_batch`:

- 159.080 UUIDs canônicos distintos na união de itens de lote e snapshots remotos.
- 159.080 UUIDs têm recibo de envio de lote ou snapshot remoto na mesma união; os 159.080 também têm snapshot remoto.
- 68.589 têm ao menos um snapshot com tokens positivos; 67.319 têm ao menos um snapshot com estado `classified`.
- Há 74.343 UUIDs em lotes marcados `failed` sem nome de job nem horário de envio. Mesmo excluindo esses lotes da união, todos os IDs ainda aparecem em snapshots remotos.
- Os dois maiores arquivos preservados têm 159.009 linhas ligadas por chave aos itens de seus lotes. Entre elas, 59.708 contêm resposta com ID do provedor, 59.702 têm uso positivo de tokens e 99.301 contêm apenas chave e requisição original.
- Para 90.262 UUIDs, o único indício de execução encontrado é um eco da requisição, sem resposta observada nesses dois arquivos e sem outro job enviado ou snapshot remoto no cruzamento local.

O mesmo pacote informa que não havia conta `gcloud` ativa nem ADC para consultar o estado remoto dos jobs. Reconfirmei em 2026-12-01 com `gcloud auth list --format='value(status)'` (sem status `ACTIVE`) e `gcloud auth application-default print-access-token` (falhou; token não foi emitido). O arquivo `provider-output-audit.json` guarda hashes e contagens por lote. A simulação `postgres-migration-rehearsal.json` foi feita em backup isolado: ela projeta 159.080 reservas e capacidade restante zero ao aplicar `0017_durable_vertex_receipts`; informa explicitamente `live_migration_performed=false`. Isso não prova o estado atual do schema live.

Também foram consultados `catalog-automatic-preparation-coverage.json` e `remaining-exact-uuid-assessment.json`: a auditoria local do catálogo aponta 165 gravações que passam os três critérios técnicos (evidência anual, recibo de texto estrito e UUID exato), mas mantém `dispatch_allowed=false`; no conjunto de 42 casos revisados, 13 passaram todos os três critérios e 29 seguem pendentes. Esses critérios não substituem aprovação científica do rubric, autorização de direitos, reserva canônica compartilhada nem evidência do job remoto.

O contrato local em `src/chart_observatory/lyrics/research_contract.py` identifica a rubrica `research-26-topics-v1` como `draft_requires_scientific_review`. A camada `ResearchClassificationService.prepare_batch` prepara artefatos locais sem chamadas pagas; o envio verifica autorização explícita, direitos, destino Vertex e reserva canônica compartilhada antes de chamar o transporte.

## Interpretação e decisão

Uma linha que só repete chave e requisição não demonstra que o modelo respondeu. Porém, isolada dos registros do job, ela também não demonstra que a requisição não foi submetida ou que não consumiu capacidade. A documentação do provedor oferece evidências de reconciliação mais fortes no recurso do job: estado, estatísticas de sucesso/falha, consumo de recursos, horários e os arquivos de saída correspondentes. Não foi possível recuperá-las para os casos sem nome/horário de job.

Por isso, manter **159.080 como contagem conservadora** e **zero capacidade livre** é a única posição auditável com os dados locais atuais. O valor hipotético de 68.818 UUIDs que resta após retirar os 90.262 ecos é uma comparação de cenários, não saldo operacional. Não reduzir as reservas nem repetir avaliações desses IDs com base apenas na forma das linhas JSONL. Para liberar capacidade, exigir reconciliação por nome de job com os campos oficiais do job e, quando a dúvida envolver cobrança, confronto com exportação/recibo de faturamento do projeto.

Esse número conservador já excede o teto acordado de 150.000 UUIDs distintos em 9.080; não enviar novas avaliações até resolver o histórico e restaurar um ledger live que faça cumprir o teto. A leitura local de 30/11 ocorreu em `0015_gemini_batch`; a migração `0017` foi apenas ensaiada em backup isolado. Nenhuma migração live, chamada Vertex ou alteração do catálogo foi feita nesta auditoria.

## Próximas verificações permitidas

1. Recuperar, por credenciais já existentes e sem criar novas, os jobs relacionados a `41934591-0444-4fce-bfde-238497f31e3a` e `9361b92b-64b6-4cb5-adb9-1a23dd78ec50`; registrar o recurso completo, `state`, `completion_stats`, `resources_consumed`, tempos e locais de `predictions`/`errors`.
2. Cruzar os jobs e períodos com a exportação de faturamento antes de alterar a interpretação de cobrança ou capacidade.
3. Preservar a rubrica como rascunho até revisão científica formal; manter os portões de direitos, identidade, qualidade do texto e reserva canônica separados.
4. Não usar o ensaio de migração do backup como prova de capacidade live e não despachar enquanto a reconciliação do teto não for resolvida.
