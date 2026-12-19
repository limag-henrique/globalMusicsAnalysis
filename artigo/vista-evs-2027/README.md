# O que mudou na pesquisa para a VISTA & EVS 2027

**Título para o formulário**

How Far Does Heartbreak Travel? Northern Europe in a Study of 67 Spotify Markets

[Resumo em inglês, 270 palavras](abstract.txt) · [Artigo de nove páginas](paper.pdf) · [Atlas interativo](atlas.html) · [Ficha de leitura independente](leitura.html) · [Versão anterior de 24 mercados](europe-24/paper.pdf)

A história começa na Letônia. O número de gravações classificadas com afeto e desilusão amorosa praticamente dobrou. O restante do repertório cresceu ainda mais. Por isso a parcela das gravações caiu, embora a participação nas reproduções tenha aumentado. O contraste permite explicar em linguagem concreta o que podemos aprender sobre referências culturais comuns na Europa.

**Minha recomendação é submeter como apresentação oral.** A opção de pôster depende da disponibilidade dos autores. O [formulário](https://forms.gle/wMXT9foJt7JZFVuZ6) pede o título e o resumo separadamente. O [evento](https://www.vistavalues.eu/events/vista-general-meeting-and-evs-conference-2027/) recebe propostas até 22/12/2026 às 17h CET, 13h de Brasília. Não houve envio.

## Conferência dos comentários da pesquisadora

| Ponto | Aplicação e limite |
|---|---|
| 1. Fontes e percurso | Página 2. A série vem do Spotify via [MGD+](https://zenodo.org/records/8086643). Retiramos GLOBAL e 1.800 duplicatas. O quadro e o fluxo distinguem entrada diária, identificador de gravação, versão textual e reprodução. O arquivo Kaggle de Dhruvil Dave também contém Top 200 e poderia duplicar observações. Viral 50, YouTube e Pro-Música ficaram fora da série. O total intermediário de letras integrais recuperadas não pode ser deduzido do número de notas. |
| 2. Métodos, siglas e indicadores | Páginas 2–4 e notas nas tabelas. O texto define as unidades onde aparecem. Não há indicadores sociais no cálculo. Abaixo registro os que saíram e por quê. |
| 3. Anos | 2017 a 2021 para a série principal, com dias faltantes registrados. A página 6 compara janeiro a 13 de março de 2021 e de 2022. Os dados de 2026 ficam em dois inventários independentes, sem extrapolação anual. |
| 4. Países, regiões e nórdicos | Páginas 3, 4, 6, 8 e 9. A lista mundial separa territórios sem dados. Seguimos as regiões da [ONU M49](https://unstats.un.org/unsd/methodology/m49/) com a divisão comercial de Hong Kong e Taiwan em mercados separados da Ásia Oriental. Os países nórdicos presentes são Dinamarca, Finlândia, Islândia, Noruega e Suécia. A Europa setentrional inclui ainda Estônia, Irlanda, Letônia, Lituânia e Reino Unido. A escolha nasceu de um resultado anterior e é exploratória. |
| 5. Músicas e categorias | Página 5 e atlas. Entre gravações que passaram nos dois critérios em 2021, preservamos todos os empates em dias. Heat Waves liderou ou empatou em 20 mercados e Hawái em 15. A dúvida sobre quem pode falar pelos sentimentos de uma ex-parceira mostra o que se perde ao reduzir a narrativa a duas notas. A expressão “pornografia musical” ficou fora. Desejo, descrição explícita e objetificação são dimensões separadas. |
| 6. Produção cultural | Páginas 5 e 7. Bourdieu orienta a pergunta sobre formação do gosto e seleção cultural. Peterson e Anand ajudam a situar organizações e tecnologias. Título, artista, repetição e circulação são observáveis. Gravadora, investimento, playlist e perfil de quem ouve não foram medidos no recorte. |
| 7. Público e regressões | Removemos explicações de preferência, aprovação, identidade de ouvintes e causalidade. Não substituímos regressões por análise de correspondência múltipla. As proporções são contínuas e criar faixas arbitrárias descartaria informação. A comparação usa denominadores diretos, com repartição do crescimento segundo circulação internacional. |
| 8. Letras e notas | Páginas 2, 5–7. [Instrução histórica](prompt.txt), [contrato de resposta](contract.txt), [26 conceitos para revisão](rubrica.csv) e [pareceres elegíveis](review.csv). Há verificação parcial, sem validação positiva da combinação. |
| 9. Pesos | A gravação é a unidade principal. Dias e streams respondem a perguntas distintas. Cada mercado contribui igualmente. Ao juntar gravações dando mais influência aos catálogos grandes, o Norte vai de 12,96% a 13,48%, próximo dos 12,73% a 13,24% com mercados iguais. Não se somam temas em um índice moral. |
| Acesso da pesquisadora | O atlas pode ser aberto localmente em português. A ficha de avaliação permite registrar 26 decisões sem mostrar notas do modelo e exportar o resultado sem a letra. A pessoa que prepara a amostra deve fornecer versões autorizadas e sem identificação. A ficha não garante cegamento se o avaliador já consultou o atlas. |

## O que a comparação internacional sustenta

No painel de 52 mercados, 10 estão no norte europeu. A média da região para a dupla temática subiu 0,51 ponto percentual por gravação, 4,07 pontos por aparição diária e 5,53 pontos por reprodução. As gravações que também apareceram fora do Norte explicam aritmeticamente 3,78 desses 5,53 pontos, ou 68,2%. Não sabemos a direção da circulação. Em 39 dos outros 42 mercados também houve aumento por reprodução. A repetição ultrapassa a fronteira regional.

O relatório anterior usava um painel pré-selecionado de 51 mercados. Ao partir diretamente da fonte e reaplicar o mínimo de 300 gravações classificadas e 50% de cobertura em cada um dos cinco anos, Hong Kong também se qualifica. O painel fica com 52. A África entra no retrato de 2021 com três mercados. Nenhum deles cobre os cinco anos com os critérios definidos.

As médias têm limites. A partir da cobertura de gravações do Norte, a atribuição extrema de todas as ausências a um lado ou a outro produz 9,1% a 38,1% em 2017 e 9,9% a 35,2% em 2021. O sentido da mudança no universo completo permanece incerto. Aumentar o corte de 2 para 3 nas duas notas reduz a proporção observada para 1,62% e 1,74%. Com corte 1, chega a 30,12% e 31,01%.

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

- [world.csv](world.csv) lista 249 países e territórios da ISO 3166-1 e marca os ausentes. [geography.csv](geography.csv) identifica os 67 observados. Ausência de dados não significa presença temática zero.
- [markets.csv](markets.csv) inclui dias, totais, cobertura, taxas e testes por ano. [winter.csv](winter.csv) limita as datas a 1º de janeiro–13 de março e exclui 29 de fevereiro. [regions.csv](regions.csv) mantém a composição territorial fixa. [reach.csv](reach.csv) informa a participação de gravações com circulação externa na coluna abroad.
- [topics.csv](topics.csv) traz contagens e rankings pelos 26 temas e pela combinação. [leaders.csv](leaders.csv) separa presença diária de intensidade. Em empates, o critério de dias usa identificador crescente. O de intensidade ordena nota, dias e identificador. Para a dupla, as duas notas aparecem em colunas próprias. [cases.csv](cases.csv) preserva todos os empates por dias da dupla.
- [recordings.parquet](recordings.parquet) permite conferir identificadores, títulos, artistas, posições, notas e presença anual, sem letras. Versões com título divergente usam a primeira grafia em ordem alfabética para o mesmo identificador. [annual-2026.csv](annual-2026.csv) e [youtube-2026.csv](youtube-2026.csv) são inventários.
- Na raiz, executar `.venv\Scripts\python.exe -X utf8 artigo/vista-evs-2027/analyse.py` com pandas, Polars, PyArrow, NumPy e pycountry. São necessários os arquivos locais de pesquisa, os dados normalizados e o histórico Git. Depois, nesta pasta, executar `tectonic paper.tex`. Conferir novamente números escritos em prosa se a base mudar. Os arquivos em europe-24 preservam a análise anterior, com a saída do script redirecionada à própria pasta.
