# Shared Songs, Shared Stories? Cultural Commonality across 24 European Music Markets

[Resumo em inglês, 265 palavras](abstract.txt) · [Artigo de oito páginas](../vista-evs-2027/paper.pdf) · [Fonte LaTeX](paper.tex) · [Ficha de leitura independente](leitura.html)

O [formulário](https://forms.gle/wMXT9foJt7JZFVuZ6) recebe título e resumo em campos separados. Consulte o [edital](https://www.vistavalues.eu/events/vista-general-meeting-and-evs-conference-2027/). Não houve envio.

## Auditoria completa e atlas visual

[Pacote de reprodução em pasta independente](replication-vista.zip) · [Mapa de calor](distances24.pdf) · [Matriz de 24 mercados](atlas24.pdf)

[Suplemento de nove páginas](supplement-selection.pdf) · [118 pareceres atuais](review-register.tsv) · [Resultados por avaliador](all-review-results.tsv) · [Atlas de 24 mercados](europe-atlas.tsv) · [Permutações por alcance](reach-permutations.tsv)

Os sete leitores forneceram 118 pareceres vigentes em 77 textos. A tabela S8 apresenta todos os leitores. A tabela A10 detalha apenas a interseção de oito IDs entre os dez itens lidos por R1 e R2 e os líderes europeus. Em [all-reviews.tsv](all-reviews.tsv), current indica a versão vigente. As 47 versões superadas não somam votos. A opção --exports de [all_readers.py](all_readers.py) confere as quatro duplas CSV/JSON e exige o arquivo histórico local. O cálculo habitual usa apenas as notas sem nomes.

A nova amostra de 160 faixas exclusivas ainda não foi avaliada. Entregue separadamente cópias de [ficha 1](exclusive-reader-1.tsv) e [ficha 2](exclusive-reader-2.tsv). Preserve os originais em branco, pois o script os regenera. Não compartilhe a chave exclusive-key.tsv nem os arquivos de notas com os leitores antes da entrega. Confirme a versão e o hash, usando a mesma letra autorizada em ambas as leituras. A escala de 0 a 3 significa ausência, incidência, presença substancial e centralidade. Mantenha dúvidas registradas antes da adjudicação e estime cada mercado usando os pesos dos estratos.

A [listagem global de explicitude e objetificação](../ranking-global/ranking.html) é uma entrega separada e usa a união de Top 200 e Viral 50.

## Reprodução da versão de submissão

Nesta pasta, execute os comandos abaixo com NumPy, pandas, SciPy, PyArrow e Tectonic. O script requer também Matplotlib e gera [a dispersão](exclusion.pdf) e [os 276 pares](exclusion-2021.tsv). O [suplemento](supplement-selection.pdf) usa o histograma selection.pdf e pode ser recompilado com `tectonic supplement-selection.tex`. O script lê apenas [o arquivo de gravações](recordings.parquet). As tabelas do artigo são transcritas, portanto confira os números se alterar a base. A auditoria histórica dos modelos é separada e usa models.py.

~~~powershell
../../.venv/Scripts/python.exe conference.py
../../.venv/Scripts/python.exe audit_readers.py
../../.venv/Scripts/python.exe all_readers.py
../../.venv/Scripts/python.exe reach_permutations.py
../../.venv/Scripts/python.exe visual_article.py
tectonic supplement-selection.tex
tectonic paper.tex --outdir ../vista-evs-2027
~~~

- [Experimentos](conference.py) e [resultados anuais](conference-results.tsv). T indica afeto e desilusão e R indica as demais gravações avaliadas. As medidas de sobreposição estão em porcentagem e as distâncias em pontos percentuais. shared_ids e union_ids são as médias da interseção e da união por par. before e after medem a distância mediana antes e depois da exclusão no limiar 2. Os sufixos 1 e 3 indicam os limiares alternativos. As colunas top10_ informam os percentis da participação das dez líderes na sobreposição nos mesmos sorteios de tamanho e alcance. O gerador NumPy usa o ano como semente.
- [Combinações de temas](conference-topics.tsv) com pelo menos mil gravações no ano. A diferença compara cada combinação ao próprio complemento.
- [Dez líderes por ano e grupo](conference-hits.tsv). As duas últimas colunas são frações de 0 a 1 relativas às reproduções e à contribuição absoluta para a sobreposição. A seção 7 incorpora as duas leituras de dezembro e separa a concordância entre fontes do impacto sobre o resultado.
- [Notas sem nomes e sem textos livres](audit-scores.tsv), [concordância e correlações](audit-agreement.tsv), [cenários de substituição](audit-scenarios.tsv) e [código](audit_readers.py). A1 e A2 correspondem a R1 e R2. A coluna subset indica o número de músicas. A análise de dez faixas compara Qwen e os dois avaliadores. Oito IDs coincidem com os do Vertex e sete têm identidade confirmada pelos dois leitores. Os hashes do Vertex diferem nos oito casos. Valores ausentes não são zeros.
- A opção `--exports D:/Downloads` de audit_readers.py reconstrói as notas a partir dos quatro arquivos de 19 e 20 de dezembro de 2026 e do arquivo histórico de classificações. A reprodução padrão usa a tabela sem nomes. As 16 resoluções variam os quatro casos discordantes em ordem de ID. O controle com sete IDs conserva o rótulo Vertex em Heat Waves.
- [Atlas do estudo amplo](atlas.html) e [versão histórica](../historical/vista-evs-drafts/europe-24/paper.pdf).

## Histórico da versão anterior de 16 páginas

A numeração de páginas e os apêndices abaixo pertencem à versão anterior. Os CSV citados são saídas locais dos scripts de pesquisa.

[Comparador Vertex e Qwen](models.html) · 76 perfis e denominadores (model-markets.csv) · Concordância por tema (matched-models.csv) · Leituras humanas (human-models.csv) · Comparações anuais (pairwise.csv) · Casos e referências (selected.csv)

**Decisão editorial.** Manter o título e a pergunta sobre referências culturais compartilhadas no resumo. O texto adota a hierarquia da primeira versão, com título centralizado, resumo, palavras-chave, seções numeradas, tabelas compactas e apêndices. O ranking de conteúdo sexual está no apêndice B porque traz uma pergunta diferente, com outro universo de músicas. O edital pede um resumo de até 300 palavras. Não colar o título no corpo do resumo.

| Critério do edital | O que a nova versão acrescenta | Risco que permanece |
|---|---|---|
| Qualidade científica, peso 2 | A página 5 explica a sobreposição de reproduções. A página 10 repete o cálculo por identificadores, usando Jaccard. | A escolha dos seis casos e dos temas foi exploratória. |
| Originalidade e relevância, peso 2 | Em 2021, os Países Baixos e a Romênia têm frequências quase iguais de afeto e desilusão, mas compartilham apenas 70 das 264 gravações distintas que contêm os dois temas. | A circulação não mede diretamente pertencimento ou valores pessoais. |
| Adequação das evidências, peso 2 | A página 9 separa 98 versões comparáveis dos dois acervos nacionais e dos conjuntos de pareceres humanos. | A concordância positiva é limitada. A comparação de 98 casos não valida os percentuais em todos os idiomas. Não foram utilizados microdados da EVS, opcionais segundo o edital. |
| Comparação no tempo e entre países, peso 1 | O painel europeu cobre 2019–2021 com os mesmos 24 mercados. Os seis casos geram 15 pares e o conjunto europeu, 276. | O painel internacional de 2017–2021 usa outra composição. |
| Implicação social, peso 1 | A página 10 propõe comparar como ouvintes interpretam duas histórias de perda. | A experiência de escuta ainda não foi realizada. |

**Leitura das figuras.** A primeira situa os continentes. A segunda compara afeto romântico e materialismo nos dois acervos. A terceira mostra os 15 pares entre os seis casos. A quarta acompanha os contrastes propostos no anexo. A quinta situa os seis casos no painel europeu. A sexta situa os seis casos entre os 134.596 grupos possíveis. A sétima verifica concordância entre modelos. A oitava mostra explicitude e objetificação nos seis países.

### Por que há três universos?

1. O arquivo MGD contém 67 mercados em 2021. O painel mundial de cinco anos conserva 52. Para comparar a Romênia, que não tem 2017 e cobre apenas 293 dias de 2018, usamos 2019–2021, pelo menos 350 dias, 300 gravações avaliadas e cobertura de 50% em cada ano. São 24 mercados europeus, com a Romênia no lugar da Estônia em relação ao grupo de cinco anos. A Bélgica integra o painel europeu, mas não a seleção de seis. O Brasil não integra a média europeia.
2. A reconstrução histórica do Vertex usa a união de Top 200 e Viral 50 do Spotify, 68 mercados e 153.501 identificadores. A contagem é única por mercado em toda a janela, independentemente do número de anos em que uma gravação apareceu. O índice é a média simples de quatro blocos de 5, 4, 4 e 4 dimensões. A versão atual mostra os resultados originais sem ajuste humano agregado. Os pareceres aparecem separadamente.
3. O arquivo local de Qwen3.5-4B-Q4_K_M usa Kworb e Kaggle Asaniczka, com posições aceitas de agosto de 2017 a dezembro de 2026 e cobertura intermitente. Excluímos GLOBAL, exigimos hash compatível no escopo, preferimos o catálogo e descartamos conflitos. Para candidatos, exigimos validação automatizada da fonte e duração compatível. A nova extração soma 18.343 identificadores, contra 17.826 na síntese arquivada. O cruzamento exato passa de 97 a 98. Não confundir essas versões com uma mudança de comportamento musical.

**Controles de interpretação.** No materialismo, cada modelo marcou três gravações entre as 98 e nenhuma coincidiu. A igualdade dos totais não basta para validar os rótulos. Em afeto e desilusão, 10 das 34 gravações indicadas por pelo menos um modelo foram indicadas por ambos. A verificação com 13 avaliações humanas na página 10 aplica filtros mais exigentes que a tabela de 78 e 17 pareceres da página 9.

**Reprodução adicional.** models.py requer os Parquet locais de data/runtime/kworb-kaggle-20261215 e os quatro arquivos originais em D:/Downloads usados pela primeira versão (vertex 1.json, vertex 2.csv, qwen 2.json e qwen 1.csv). O script reutiliza funções do arquivo documental e reconcilia CSV e JSON. Não publica nomes nem letras. figures.py usa os agregados para gerar figuras vetoriais, rankings e o comparador. Os três CSV de modelos e os dois de circulação são artefatos locais sujeitos às regras de exclusão do Git. O PDF e o comparador incorporam os resultados para consulta sem executar a análise.

## Conferência dos comentários da pesquisadora

| Ponto | Aplicação e limite |
|---|---|
| 1. Fontes e percurso | Página 2. A série vem do Spotify via [MGD+](https://zenodo.org/records/8086643). Retiramos GLOBAL e 1.800 duplicatas. O quadro e o fluxo distinguem entrada diária, identificador de gravação, versão textual e reprodução. O arquivo Kaggle de Dhruvil Dave também contém Top 200 e poderia duplicar observações. Viral 50, YouTube e Pro-Música ficaram fora da série. O total intermediário de letras integrais recuperadas não pode ser deduzido do número de notas. |
| 2. Métodos, siglas e indicadores | Páginas 2–4 e notas nas tabelas. O texto define as unidades onde aparecem. Não há indicadores sociais no cálculo. Abaixo registro os que saíram e por quê. |
| 3. Anos | 2019–2021 para as comparações europeias. O painel internacional conserva 2017–2021. A página 10 compara janelas até 13 de março em 2021 e 2022. Os dados de 2026 ficam separados. |
| 4. Países e regiões | A geografia segue a [ONU M49](https://unstats.un.org/unsd/methodology/m49/) com Hong Kong e Taiwan como mercados separados da Ásia Oriental. Os seis países aparecem na [EVS 2017](https://europeanvaluesstudy.eu/surveys/surveys-evs/evs-2017/). A Bélgica está ausente nessa onda. Nenhuma resposta individual da EVS foi usada. |
| 5. Músicas e categorias | Página 8 e atlas. Entre gravações que passaram nos dois critérios em 2021, preservamos todos os empates em dias. Heat Waves liderou ou empatou em 20 mercados e Hawái em 15. A dúvida sobre quem pode falar pelos sentimentos de uma ex-parceira mostra o que se perde ao reduzir a narrativa a duas notas. O apêndice B discute “pornografia musical” e apresenta dois critérios observáveis. Desejo, descrição explícita e objetificação são dimensões separadas. |
| 6. Produção cultural | Páginas 8 e 11. Bourdieu orienta a pergunta sobre formação do gosto e seleção cultural. Peterson e Anand ajudam a situar organizações e tecnologias. Título, artista, repetição e circulação são observáveis. Gravadora, investimento, playlist e perfil de quem ouve não foram medidos no recorte. |
| 7. Público e regressões | Removemos explicações de preferência, aprovação, identidade de ouvintes e causalidade. Não substituímos regressões por análise de correspondência múltipla. As proporções são contínuas e criar faixas arbitrárias descartaria informação. A comparação usa denominadores diretos, com repartição do crescimento segundo circulação internacional. |
| 8. Letras e notas | Páginas 2 e 8–11. [Instrução histórica](prompt.txt), [contrato de resposta](contract.txt), 26 conceitos para revisão (rubrica.csv) e pareceres elegíveis (review.csv). Há verificação parcial, sem validação positiva da combinação. |
| 9. Pesos | Cada mercado tem o mesmo peso nas médias temáticas e cada par tem o mesmo peso no cálculo da sobreposição. O índice de quatro blocos aparece no apêndice B. |
| Acesso da pesquisadora | O atlas pode ser aberto localmente em português. A ficha de avaliação permite registrar 26 decisões sem mostrar notas do modelo e exportar o resultado sem a letra. A pessoa que prepara a amostra deve fornecer versões autorizadas e sem identificação. A ficha não garante cegamento se o avaliador já consultou o atlas. |

## O que a comparação internacional sustenta

Em 2021, a sobreposição de reproduções entre os Países Baixos e a Bélgica foi de 55,4% para todas as gravações e de 62,3% para aquelas com afeto e desilusão. Com a Romênia, os números foram 32,6% e 38,9%. Cada medida divide as reproduções pelo total do grupo correspondente em cada mercado e soma a menor participação de cada gravação.

O relatório anterior usava um painel pré-selecionado de 51 mercados. Ao partir diretamente da fonte e reaplicar o mínimo de 300 gravações classificadas e 50% de cobertura em cada um dos cinco anos, Hong Kong também se qualifica. O painel fica com 52. A África entra no retrato de 2021 com três mercados. Nenhum deles cobre os cinco anos com os critérios definidos.

A cobertura média dos seis mercados passou de 73,9% para 78,0%. Incluindo todas as gravações sem nota como negativas ou positivas, os limites são 9,7% a 35,8% em 2019 e 11,3% a 33,3% em 2021. Os intervalos se sobrepõem. A mudança observada não identifica a direção no catálogo completo.

## Suplemento metodológico

**Regras de classificação.** A base de 11/10/2026 identifica Gemini 3.8 Flash, taxonomia lyrics-classification-v1 e prompt lyrics-classification-prompt-v2. Recuperamos o modelo de instrução e o contrato do histórico Git 4d9d3682. A linha de idioma era opcional. Não há prova da requisição integral, temperatura ou completude de cada letra. O arquivo de revisão usa notas explicativas do protocolo posterior lyrics-rubric-v2-draft1. Essas orientações não foram retroativamente atribuídas ao modelo antigo. Nenhuma nova inferência foi contratada.

**Exemplo de leitura.** Uma letra que não menciona vínculo amoroso recebe 0 para afeto. Uma lembrança passageira pode receber 1. Uma estrofe em que o narrador descreve o vínculo de forma substancial pode receber 2. Se o vínculo organiza a narrativa inteira, 3. Para desilusão, procurar sofrimento pela perda de uma relação. Luto, saudade ou conflito isolados não garantem o enquadramento amoroso. O escore é ordinal. Duas notas 2 satisfazem a regra, enquanto 3 e 1 não satisfazem. Materialismo exige prioridade atribuída à riqueza. Mostrar um bem, mencionar dinheiro e usar riqueza como sinal de prestígio recebem códigos próprios.

**Qualidade humana.** Dos 78 pareceres históricos sobre 47 gravações, 13 têm identidade confirmada, ausência declarada de exposição anterior à resposta e vínculo por identificador e hash. Em todos, o menor dos dois escores ficou abaixo de 2 para pessoa e modelo. A concordância negativa em 13 casos não estima sensibilidade. Para uma auditoria nova, sortear positivos e negativos por língua e alcance, verificar a versão integral, obter duas leituras independentes antes de resolver divergências e calcular o erro conjunto. A ficha nova aceita “?” para casos incertos. Ela não substitui essa coleta.

**Indicadores retirados.** O artigo amplo examinava materialismo e Gini de renda (40 mercados), misoginia e índice de desigualdade de gênero (50), violência e logaritmo da taxa de homicídios (47). Os três modelos ajustados tiveram intervalos que incluíam zero. O índice de desigualdade de gênero do Programa das Nações Unidas para o Desenvolvimento e o índice de instituições sociais e gênero da Organização para a Cooperação e Desenvolvimento Econômico medem aspectos diferentes. Homicídio de vítima mulher, feminicídio por motivação de gênero e morte por parceiro ou familiar também distinguem sexo da vítima, motivação e vínculo. Nenhuma dessas medidas sustenta uma conclusão desta versão.

## O plano operacional antigo e sua aplicabilidade

O trecho final do anexo descreve outra campanha de coleta. Esta entrega revisa o artigo com as classificações disponíveis. A tabela distingue as verificações aplicáveis das que exigem uma campanha nova.

| Itens do plano | Situação |
|---|---|
| 1–4. Universo, inventário, calendário e plataformas | A fonte histórica vai até 13/03/2022. O inventário anual local v10 de 15/10/2026 registra 7.742 posições Spotify em 71 mercados, nenhum marcado como pronto para classificação. A captura da interface de vídeos do YouTube de 08/09/2026 contém 3.037 entradas em 111 mercados. São fontes distintas. Não interpolamos 2023–2025. |
| 5. Oitenta músicas e reservas | A análise preserva todas as gravações classificadas. Nas células com dados, a Nicarágua teve 56 em 2017 e 72 em 2018. Isso não comprova integridade textual das demais. Em 2026, 37 mercados atingem 80 posições selecionadas, sem certificação das letras. |
| 6–8. Identidade, letras e reaproveitamento | Um identificador por mercado e ano. Versões com outros identificadores podem continuar separadas. O hash auxilia a auditoria e não prova integridade. Não houve busca nova de letras nem validação dos oito incidentes do fluxo antigo. |
| 9–10. Rubrica e piloto | Instruções, contrato, ficha e auditoria histórica disponíveis. O piloto independente com positivos ainda precisa de pessoas fluentes e versões autorizadas. |
| 11–12. Custo e automação | Sem campanha de processamento pago. O teto histórico de US$ 180 não é orçamento desta revisão. A execução local lê apenas os arquivos existentes. |
| 13–14. Rankings e conclusão | Os rankings são por tema, ano e mercado no Spotify. Cobertura e faltas estão visíveis. Não há base para declarar concluído o painel de 80 letras válidas por país, plataforma e ano ou comparar uma classificação corrigida inexistente. |

## Arquivos e reprodução

- world.csv (world.csv) lista 249 países e territórios da ISO 3166-1 e marca os ausentes. geography.csv (geography.csv) identifica os 67 observados. Ausência de dados não significa presença temática zero.
- markets.csv (markets.csv) inclui dias, totais, cobertura, taxas e testes por ano. winter.csv (winter.csv) limita as datas a 1º de janeiro–13 de março e exclui 29 de fevereiro. regions.csv (regions.csv) mantém a composição territorial fixa. pairwise.csv (pairwise.csv) traz 900 observações anuais de pares, incluindo 72 com o Brasil. Os prefixos theme e rest distinguem a dupla temática das demais gravações classificadas. Sem prefixo, o cálculo inclui também as gravações sem nota.
- topics.csv (topics.csv) traz contagens e rankings pelos 26 temas e pela combinação. leaders.csv (leaders.csv) separa presença diária de intensidade. Em empates, o critério de dias usa identificador crescente. O de intensidade ordena nota, dias e identificador. Para a dupla, as duas notas aparecem em colunas próprias. cases.csv (cases.csv) preserva todos os empates por dias da dupla.
- [recordings.parquet](recordings.parquet) permite conferir identificadores, títulos, artistas, posições, notas e presença anual, sem letras. Versões com título divergente usam a primeira grafia em ordem alfabética para o mesmo identificador. annual-2026.csv (annual-2026.csv) e youtube-2026.csv (youtube-2026.csv) são inventários.
- Na raiz, executar `.venv\Scripts\python.exe -X utf8 artigo/vista-evs-research/analyse.py` com pandas, Polars, PyArrow, NumPy, SciPy, Matplotlib e pycountry. São necessários os arquivos locais de pesquisa, os dados normalizados e o histórico Git. Depois, nesta pasta, executar `tectonic paper.tex --outdir ../vista-evs-2027`. Conferir novamente números escritos em prosa se a base mudar. Os arquivos em ../historical/vista-evs-drafts/europe-24 preservam a análise anterior, com a saída do script redirecionada à própria pasta.
