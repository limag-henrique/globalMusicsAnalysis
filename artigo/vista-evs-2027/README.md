# O que mudou na pesquisa para a VISTA & EVS 2027

**Título para o formulário**

How Far Does Heartbreak Travel? Northern Europe in a Study of 67 Spotify Markets

[Resumo em inglês, 256 palavras](abstract.txt) · [Artigo de 15 páginas](paper.pdf) · [Atlas interativo](atlas.html) · [Ficha de leitura independente](leitura.html) · [Versão anterior de 24 mercados](europe-24/paper.pdf)

A abertura usa a Letônia para explicar os denominadores. O número de gravações classificadas com afeto e desilusão amorosa praticamente dobrou. O restante do repertório cresceu ainda mais. Por isso a parcela das gravações caiu, embora a participação nas reproduções tenha aumentado. O contraste permite explicar em linguagem concreta o que podemos aprender sobre referências culturais comuns na Europa.

**Minha recomendação é submeter como apresentação oral.** A opção de pôster depende da disponibilidade dos autores. O [formulário](https://forms.gle/wMXT9foJt7JZFVuZ6) pede o título e o resumo separadamente. O [evento](https://www.vistavalues.eu/events/vista-general-meeting-and-evs-conference-2027/) recebe propostas até 22/12/2026 às 17h CET, 13h de Brasília. Não houve envio.

## Parecer de adequação à VISTA e à EVS

[Comparador Vertex e Qwen](models.html) · [76 perfis e denominadores](model-markets.csv) · [Concordância por tema](matched-models.csv) · [Leituras humanas](human-models.csv) · [Circulação](circulation.csv) · [Comparação com outras gravações](benchmark.csv)

**Decisão editorial.** Manter o título e a pergunta sobre referências culturais compartilhadas no resumo. O texto adota a hierarquia da primeira versão, com título centralizado, resumo, palavras-chave, seções numeradas, tabelas compactas e apêndices. O ranking de conteúdo sexual está no apêndice B porque traz uma pergunta diferente, com outro universo de músicas. O edital pede um resumo de até 300 palavras. Não colar o título no corpo do resumo.

| Critério do edital | O que a nova versão acrescenta | Risco que permanece |
|---|---|---|
| Qualidade científica, peso 2 | Nas páginas 4–6, separamos a frequência do tema da circulação das mesmas gravações. A figura 5 repete o cálculo nos sete mercados com pelo menos 350 dias observados em cada ano. | A queda passa de 7,8 a 2,3 pontos. O recorte regional e a dupla temática foram escolhidos após exploração dos dados. |
| Originalidade e relevância, peso 2 | A página 5 mostra que dois mercados com proporções semelhantes de reproduções do tema, Suécia e Reino Unido, compartilham repertórios em graus diferentes com as duas áreas externas. | Repertório comum é uma oportunidade de reconhecimento. Pertencimento exige dados de recepção. |
| Adequação das evidências, peso 2 | A página 8 separa 98 versões comparáveis dos dois acervos nacionais e dos conjuntos de pareceres humanos. | A concordância positiva é limitada. A comparação de 98 casos não valida os percentuais em todos os idiomas. Não foram utilizados microdados da EVS, opcionais segundo o edital. |
| Comparação no tempo e entre países, peso 1 | 52 mercados fixos em cinco anos, 67 no retrato de 2021 e 76 no apêndice de modelos. A figura 4 compara cada mercado do Norte com o restante de seu próprio repertório. | As fontes do apêndice cobrem anos e posições diferentes. Uma mudança de posição entre os rankings não é uma tendência histórica. |
| Implicação social, peso 1 | As páginas 6 e 9 propõem uma atividade de intercâmbio para comparar reconhecimento de uma história e reconhecimento de uma música. | A atividade é uma proposta de pesquisa. Nenhum participante foi recrutado. |

**Leitura das figuras.** As figuras 1 e 4 usam posições sobre a mesma escala e símbolos distintos. A figura 2 acompanha três denominadores. A figura 3 reparte 100% dos streams temáticos em quatro destinos. A figura 5 mostra o efeito da cobertura temporal. A figura 6 separa acordos positivos e negativos. A figura 7 mostra a parcela com objetificação dentro da explicitude, com o mesmo denominador e escala nos dois painéis.

### Por que há três universos?

1. A série diária do MGD usa 67 mercados em 2021 e o painel fixo de 52. A rota “ambos” exige que a mesma gravação apareça no ano em pelo menos um dos 14 mercados europeus fora do Norte e em pelo menos um dos 28 fora da Europa. Cada mercado do Norte tem o mesmo peso. A coluna both de circulation.csv usa como base as reproduções classificadas com a combinação. A coluna abroad de reach.csv mede outra coisa, o peso dos sucessos que saíram da região em todas as reproduções classificadas, mesmo que tenham alcançado apenas uma das áreas.
2. A reconstrução histórica do Vertex usa a união de Top 200 e Viral 50 do Spotify, 68 mercados e 153.501 identificadores. A contagem é única por mercado em toda a janela, independentemente do número de anos em que uma gravação apareceu. O índice é a média simples de quatro blocos de 5, 4, 4 e 4 dimensões. A versão atual mostra os resultados originais sem ajuste humano agregado. Os pareceres aparecem separadamente.
3. O arquivo local de Qwen3.5-4B-Q4_K_M usa Kworb e Kaggle Asaniczka, com posições aceitas de agosto de 2017 a dezembro de 2026 e cobertura intermitente. Excluímos GLOBAL, exigimos hash compatível no escopo, preferimos o catálogo e descartamos conflitos. Para candidatos, exigimos validação automatizada da fonte e duração compatível. A nova extração soma 18.343 identificadores, contra 17.826 na síntese arquivada. O cruzamento exato passa de 97 a 98. Não confundir essas versões com uma mudança de comportamento musical.

**Controles de interpretação.** No materialismo, cada modelo marcou três gravações entre as 98 e nenhuma coincidiu. A igualdade dos totais não basta para validar os rótulos. Em afeto e desilusão, 10 das 34 gravações indicadas por pelo menos um modelo foram indicadas por ambos. A verificação com 13 avaliações humanas na página 9 aplica filtros mais exigentes que a tabela de 78 e 17 pareceres da página 8.

**Reprodução adicional.** models.py requer os Parquet locais de data/runtime/kworb-kaggle-20261215 e os quatro arquivos originais em D:/Downloads usados pela primeira versão (vertex 1.json, vertex 2.csv, qwen 2.json e qwen 1.csv). O script reutiliza funções do arquivo documental e reconcilia CSV e JSON. Não publica nomes nem letras. figures.py usa os agregados para gerar figuras vetoriais, rankings e o comparador. Os três CSV de modelos e os dois de circulação são artefatos locais sujeitos às regras de exclusão do Git. O PDF e o comparador incorporam os resultados para consulta sem executar a análise.

## Conferência dos comentários da pesquisadora

| Ponto | Aplicação e limite |
|---|---|
| 1. Fontes e percurso | Página 2. A série vem do Spotify via [MGD+](https://zenodo.org/records/8086643). Retiramos GLOBAL e 1.800 duplicatas. O quadro e o fluxo distinguem entrada diária, identificador de gravação, versão textual e reprodução. O arquivo Kaggle de Dhruvil Dave também contém Top 200 e poderia duplicar observações. Viral 50, YouTube e Pro-Música ficaram fora da série. O total intermediário de letras integrais recuperadas não pode ser deduzido do número de notas. |
| 2. Métodos, siglas e indicadores | Páginas 2–4 e notas nas tabelas. O texto define as unidades onde aparecem. Não há indicadores sociais no cálculo. Abaixo registro os que saíram e por quê. |
| 3. Anos | 2017 a 2021 para a série principal, com dias faltantes registrados. A página 9 compara janeiro a 13 de março de 2021 e de 2022. Os dois inventários de 2026 e o acervo Qwen permanecem separados da série diária, sem extrapolação anual. |
| 4. Países, regiões e nórdicos | Páginas 3–6, 9, 11 e 12. A lista mundial separa territórios sem dados. Seguimos as regiões da [ONU M49](https://unstats.un.org/unsd/methodology/m49/) com a divisão comercial de Hong Kong e Taiwan em mercados separados da Ásia Oriental. Os países nórdicos presentes são Dinamarca, Finlândia, Islândia, Noruega e Suécia. A Europa setentrional inclui ainda Estônia, Irlanda, Letônia, Lituânia e Reino Unido. A escolha nasceu de um resultado anterior e é exploratória. |
| 5. Músicas e categorias | Página 7 e atlas. Entre gravações que passaram nos dois critérios em 2021, preservamos todos os empates em dias. Heat Waves liderou ou empatou em 20 mercados e Hawái em 15. A dúvida sobre quem pode falar pelos sentimentos de uma ex-parceira mostra o que se perde ao reduzir a narrativa a duas notas. O apêndice B discute “pornografia musical” e apresenta dois critérios observáveis. Desejo, descrição explícita e objetificação são dimensões separadas. |
| 6. Produção cultural | Páginas 7 e 10. Bourdieu orienta a pergunta sobre formação do gosto e seleção cultural. Peterson e Anand ajudam a situar organizações e tecnologias. Título, artista, repetição e circulação são observáveis. Gravadora, investimento, playlist e perfil de quem ouve não foram medidos no recorte. |
| 7. Público e regressões | Removemos explicações de preferência, aprovação, identidade de ouvintes e causalidade. Não substituímos regressões por análise de correspondência múltipla. As proporções são contínuas e criar faixas arbitrárias descartaria informação. A comparação usa denominadores diretos, com repartição do crescimento segundo circulação internacional. |
| 8. Letras e notas | Páginas 2 e 7–10. [Instrução histórica](prompt.txt), [contrato de resposta](contract.txt), [26 conceitos para revisão](rubrica.csv) e [pareceres elegíveis](review.csv). Há verificação parcial, sem validação positiva da combinação. |
| 9. Pesos | A gravação é a unidade principal. Dias e streams respondem a perguntas distintas. Cada mercado contribui igualmente. Ao juntar gravações dando mais influência aos catálogos grandes, o Norte vai de 12,96% a 13,48%, próximo dos 12,73% a 13,24% com mercados iguais. O índice exploratório de quatro blocos da primeira versão aparece apenas no apêndice B. |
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
- Na raiz, executar `.venv\Scripts\python.exe -X utf8 artigo/vista-evs-2027/analyse.py` com pandas, Polars, PyArrow, NumPy, SciPy, Matplotlib e pycountry. São necessários os arquivos locais de pesquisa, os dados normalizados e o histórico Git. Depois, nesta pasta, executar `tectonic paper.tex`. Conferir novamente números escritos em prosa se a base mudar. Os arquivos em europe-24 preservam a análise anterior, com a saída do script redirecionada à própria pasta.
