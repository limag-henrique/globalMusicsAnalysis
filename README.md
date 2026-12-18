# Chart Observatory — Global Musics Analysis

Research observatory and analytical platform for global music charts, popularity dynamics, and automated lyrical classification.

## Estrutura do Repositório

| Diretório / Arquivo | Conteúdo |
|---|---|
| [`publication/github/`](publication/github/README.md) | **Pacote público curado e reproduzível** (artigo congelado, atlas de 68 mercados, figuras, tabelas analíticas verificadas, notebook e scripts de reprodução offline). |
| [`artigo/`](artigo/research.pdf) | Versões do manuscrito científico (`research.tex`, `research.pdf`, `research v1.pdf`). |
| [`src/chart_observatory/`](src/chart_observatory/) | Código-fonte principal (ingestão, catálogo canônico, pipeline de classificação de letras, CLI e interface). |
| [`scripts/`](scripts/) | Scripts operacionais, pipelines de preparação, coleta, auditoria e classificação. |
| [`migrations/`](migrations/) | Migrações Alembic do esquema de banco de dados (PostgreSQL / SQLite). |
| [`config/`](config/) | Configurações de pipeline, taxonomia e quarentena de identidade. |
| [`docs/`](docs/) | Documentação técnica, relatórios de auditoria, guias operacionais e especificações. |
| [`research/`](research/) | Notas metodológicas, revisões de fontes por país/ano e protocolos da pesquisa. |
| [`CONTEXT.md`](CONTEXT.md) · [`report.md`](report.md) | Glossário conceitual da pesquisa e relatório de estado da remediação. |

> [!NOTE]
> Por questões de tamanho, direitos autorais e privacidade, testes locais (`tests/`, `pytest-*`), bancos locais, dumps brutos (`data/derived/`, `mgd/`), saídas de execução (`outputs/`), pacotes Kaggle e arquivos temporários são mantidos fora do GitHub via `.gitignore`. Para validação externa offline, utilize [`publication/github/`](publication/github/README.md).

## Entrada consolidada — 16/11/2026

As três operações agora têm uma entrada única, com retomada e catálogo compartilhado:

```powershell
.venv/Scripts/python.exe scripts/run_final_pipeline.py rankings
.venv/Scripts/python.exe scripts/run_final_pipeline.py lyrics
.venv/Scripts/python.exe scripts/run_final_pipeline.py vertex
```

Consulte [configuração, reaproveitamento do AntiGravity e pendências reais](docs/operations/final-pipeline.md).
O teto desta entrada é de **150.000 músicas preparadas para classificação**.
Letras parciais e identidades não verificadas permanecem pendentes. A preparação
não dispara cobrança no Vertex. As seções históricas abaixo descrevem versões
anteriores e não substituem esse limite de quantidade nem o relatório atual.

## Execução em outro computador — nova fase de 30/10/2026

Para transferir por pendrive, instalar o ambiente do zero, restaurar o banco,
aplicar as cotas variáveis por país/ano e preparar a classificação Gemini, seguir
[o guia de transferência e execução](docs/operations/execucao-outro-computador-20261030.md).
Ele inclui um resumo e um texto de continuidade para o Codex no computador novo.

Nesta fase, o teto informado é **US$150**, com meta principal de até 30 mil candidatos
globais. A importação por cotas já tem staging PostgreSQL e uma página de revisão
em Streamlit (`Importação por cotas`). Letras pendentes não estão liberadas para
classificação; o despacho pago do novo protocolo ainda precisa de integração.
Consulte [a importação e revisão pendente](docs/operations/postgres-lyric-staging-20261031.md).
Novas classificações online e batch, inclusive `--force` e `--estimate-cost`,
exigem [adjudicação explícita de identidade e integridade por documento/hash](docs/operations/classification-eligibility-gate.md).
Documentos históricos sem essa evidência são preservados e ficam fora de novas
chamadas; o backfill de aquisição deve usar `--skip-gemini`.
Receitas antigas de Top 80 e tetos de
US$180/600 abaixo ou em documentos históricos não configuram esta execução.

---

## 1. Visão Geral e Arquitetura

### Fluxo verificável de pesquisa — 11/11/2026

O grupo `chart-observatory research` oferece auditoria G1–G5, reconstrução
independente de rankings, bloqueio executável por portão e preparação privada
do contrato de 26 tópicos. Exige 80% global e em cada país/ano, sem transformar
texto adquirido ou importação íntegra em aprovação científica. Consulte
[o guia executável e os contratos de evidência](docs/operations/research-flow-20261110.md).
Essa preparação não inicia inferência ou upload Vertex.
O comando `research progress` informa percentuais com denominadores explícitos;
`research project-mgd` prepara a reconstrução diretamente dos arquivos nativos.
Consulte [a conferência de andamento e os resultados reais](docs/operations/research-native-progress-20261110.md).
O [estado verificável de 11/11/2026](docs/operations/research-flow-live-status-20261111.md)
registra a seleção v3, os gates reprovados e o estado atual do staging. A
[avaliação de fontes e restrições](docs/operations/research-source-availability-20261111.md)
documenta a cobertura histórica que falta, as verificações de profundidade e os
bloqueios de direitos/retensão antes de Vertex AI.

O **Chart Observatory** coleta, normaliza e reconcilia metadados de faixas musicais e observações de paradas (Spotify, YouTube, MGD, Kaggle) e integra um pipeline de classificação semântica e taxonômica de letras musicais com inteligência artificial via **Google Cloud Vertex AI** (`google-genai` SDK).

### Componentes Principais

- **Ingestão e Normalização (`chart_observatory.ingestion`, `sources`)**: Processamento de datasets históricos, streaming em lotes e reconciliação canônica de títulos e artistas.
- **Catálogo Canônico (`chart_observatory.corpus`)**: Estruturação de faixas canônicas (`track_master`), observações temporais e verificação de direitos autorais de letras (`LyricDocument`).
- **Classificação Automática de Letras (`chart_observatory.lyrics`)**:
  - Taxonomia Pydantic v2 imutável com 6 dimensões temáticas (sexualidade, relacionamentos, representação de gênero, status material, elementos antissociais, identidade territorial).
  - Políticas de geração por família de modelos (suporte nativo a Gemini 3 com `thinking_level` e Gemini 2 com `temperature=0`).
  - Persistência append-only imutável em banco de dados (`LyricClassificationSnapshot`) com garantia de integridade tanto em PostgreSQL quanto em SQLite.
  - Estimativa prévia de custos (`--estimate-cost`) e proteção orçamentária rígida (*fail-closed* via `--max-cost-usd`).
- **Interface e Exportação (`chart_observatory.ui`, `exports`)**: Painel de visualização analítica em Streamlit e pipelines analíticos.

---

## Dados compactados

Após clonar ou atualizar os dados, execute `python scripts/sync_git_data.py restore`
antes dos pipelines. Antes de versionar dados, execute
`python scripts/sync_git_data.py pack` e `python scripts/sync_git_data.py verify`.
Consulte [o fluxo de dados compactados](docs/operations/compressed-git-data.md).

## 2. Requisitos e Instalação

- **Python**: 3.12+
- **Gerenciador de dependências**: [`uv`](https://docs.astral.sh/uv/)

```powershell
# Sincronizar o ambiente virtual e instalar dependências
uv sync
```

---

## 3. Configuração do Vertex AI com Application Default Credentials (ADC)

A classificação automática de letras utiliza a API oficial da Vertex AI via autenticação **ADC**. **Não** é permitida a utilização de chaves de API estáticas (`API_KEY`) ou credenciais versionadas no repositório.

> [!CAUTION]
> **Nunca copie credenciais, arquivos de chave de serviço (service account keys) ou tokens para o repositório.** O Google Cloud CLI armazena o token ADC de forma segura no perfil local do sistema operacional.

### Configuração Passo a Passo no Windows PowerShell:

```powershell
# 1. Definir o projeto padrão no Google Cloud CLI
gcloud config set project SEU_PROJECT_ID

# 2. Habilitar a API do Vertex AI no projeto
gcloud services enable aiplatform.googleapis.com

# 3. Realizar o login interativo via navegador para gerar o ADC
gcloud auth application-default login

# 4. Definir o projeto de quota para cobrança das operações Vertex AI
gcloud auth application-default set-quota-project SEU_PROJECT_ID
```

### Configuração de Variáveis de Ambiente

Crie ou edite o arquivo `.env` na raiz do projeto (ou configure as variáveis na sessão do PowerShell):

```powershell
$env:GOOGLE_CLOUD_PROJECT = "SEU_PROJECT_ID"
$env:GOOGLE_CLOUD_LOCATION = "global"
$env:GEMINI_MODEL = "MODEL_ID_COMPATIVEL_E_FIXO"
```

#### Parâmetros de Configuração:
- `GOOGLE_CLOUD_PROJECT`: ID do projeto Google Cloud com faturamento ativo e a API Vertex AI habilitada.
- `GOOGLE_CLOUD_LOCATION`: Região suportada pelo modelo na Vertex AI (por exemplo, `global` ou `us-central1`).
- `GEMINI_MODEL`: Identificador de versão fixo e homologado da família Gemini (ex.: `gemini-2.5-flash` ou `gemini-3.8-flash`). Não utilize aliases mutáveis ou experimentais.
- `GEMINI_THINKING_LEVEL`: Nível de raciocínio para modelos Gemini 3 (opções: `MINIMAL`, `LOW`, `MEDIUM`, `HIGH`; padrão: `MINIMAL`).

#### Tabela de Preços (Rate Card) para Estimativas Monetárias:
Para que o sistema estime custos financeiros em dólares (`--estimate-cost` / `--max-cost-usd`), defina as taxas correspondentes no `.env`:

```dotenv
GEMINI_INPUT_USD_PER_MILLION_TOKENS=0.15
GEMINI_OUTPUT_USD_PER_MILLION_TOKENS=0.60
GEMINI_THOUGHT_USD_PER_MILLION_TOKENS=0.60
GEMINI_OUTPUT_TOKEN_ALLOWANCE=8192
GEMINI_THINKING_LEVEL=LOW
```

Se qualquer taxa da tabela estiver ausente, o custo financeiro é mantido estritamente como `null` para prevenir cálculos enganosos.

---

## 4. Comandos da Linha de Comando (CLI)

O executável `chart-observatory` disponibiliza as operações do sistema.

### 4.1 Preparar o Banco de Dados

Aplique as migrações mais recentes do Alembic para garantir a criação das tabelas e dos gatilhos de imutabilidade:

```powershell
chart-observatory db upgrade
```

### 4.2 Estimativa Prévia de Custos (Segura / Não Invocativa)

Conta os tokens de entrada de até 5 letras elegíveis e calcula o limite superior de custo sem invocar a geração do Gemini:

```powershell
chart-observatory corpus classify-lyrics --limit 5 --estimate-cost
```

### 4.3 Execução Limitada de Classificação

Executa a classificação de forma estritamente controlada e idempotente:

```powershell
# Execução básica limitada
chart-observatory corpus classify-lyrics --limit 5

# Execução com proteção orçamentária máxima (aborta antes da geração se a estimativa exceder o limite)
chart-observatory corpus classify-lyrics --limit 5 --max-cost-usd 0.05

# Processar apenas letras que ainda não foram classificadas com sucesso
chart-observatory corpus classify-lyrics --limit 10 --only-unclassified

# Forçar reclassificação (gera um novo registro encadeado no histórico sem sobrescrever o anterior)
chart-observatory corpus classify-lyrics --limit 5 --force
```

### 4.4 Execução Longa, Retomável e Observável

Para a passagem inicial completa, use o executor em lotes de até 5 e com um único worker:

```powershell
docker compose up -d postgres
uv run chart-observatory db upgrade
uv run chart-observatory corpus classify-lyrics-run --batch-size 5 --workers 1
```

O executor faz uma estimativa antes da primeira geração, mostra um evento JSON por lote e
grava o mesmo histórico em
`data/derived/lyrics/gemini_classification_run.jsonl`. Cada evento contém os IDs locais,
status, tokens e custo conhecido. Letras e demais metadados contextuais nunca são escritos
no relatório nem enviados ao Gemini.

Uma falha isolada é persistida com `classification_status=error`, contabilizada como
`skipped_due_to_error` e removida da fila da passagem inicial. A execução continua com a
próxima música. O executor interrompe a fila inteira apenas para autenticação/autorização,
quota ou rate limit, memória, banco, estimativa de custo ausente/nula ou ausência de
progresso. Assim, reiniciar o mesmo comando retoma apenas os itens ainda não tratados e
não insiste automaticamente nos erros já registrados.

Use `--max-batches N` para uma janela operacional limitada. Não use `--force` na passagem
inicial; os snapshots de erro ficam preservados para uma revalidação separada e auditável.

---

## 5. Testes e Validação de Código

### 5.1 Suíte de Testes Automáticos (Sem Chamadas Externas)

Todos os testes unitários, contratuais e de integração operam com fakes e mocks e podem ser executados sem credenciais de nuvem:

```powershell
# Executa todos os testes não-live
uv run pytest -m 'not live'
```

### 5.2 Teste de Fumaça em Produção (Live Smoke Test Opcional)

Para verificar pontualmente a conectividade com o Vertex AI e o ADC sem comprometer a base de dados de produção:

```powershell
$env:CHART_OBSERVATORY_LIVE_SMOKE = "1"
uv run pytest tests/live/test_vertex_lyrics_classification_smoke.py -v
```

### 5.3 Análise Estática e Tipagem

```powershell
# Linter e regras de formatação
uv run ruff check src tests

# Verificação estrita de tipos
uv run mypy src/chart_observatory
```
# Gemini batch classification

The asynchronous, private Vertex AI path for the remaining authorized lyrics is documented
in [docs/operations/gemini-batch-lyrics.md](docs/operations/gemini-batch-lyrics.md). It uses
ADC, a human-gated canary and 100-item pilot, immutable snapshot reconciliation, and a
cumulative fail-closed ceiling of US$600. Implementation does not authorize applying the
migration or launching live jobs.
