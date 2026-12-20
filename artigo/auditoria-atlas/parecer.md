# Pornografia musical? O que a explicitude revela e o que esconde sobre a objetificação

**Parecer científico e proposta de reconstrução • 20 de dezembro de 2026**

Minha recomendação é fazer do Atlas o artigo principal. A pergunta mais fértil é se uma pesquisa que parte da explicitude sexual consegue identificar a redução de mulheres a objetos e se os resultados sobrevivem à troca de leitor, modelo e unidade de contagem. O primeiro teste já revela uma tensão. Entre as 5.210 gravações sinalizadas por misoginia, 1.821 não atingem o limiar de explicitude. Entre as 11.037 explícitas, 4.400 não atingem o limiar de objetificação. A própria rubrica do projeto permite investigar ambos os pontos cegos.

## 1. O que manter e o que mudar no manuscrito

O [texto atual](../vista-evs-research/paper.tex) escolheu afeto e desilusão após explorar o catálogo. O exemplo de Heat Waves, os 276 pares, a retirada de sucessos, os gêneros e a proposta de intercâmbio escolar respondem à pergunta sobre conexão cultural. Alterar o título e conservar as estimativas produziria um erro de interpretação. Há valor em preservar essa versão como estudo autônomo.

| Parte | Decisão editorial |
|---|---|
| Título e resumo | Abrir com o limite de “pornografia musical” como categoria. Informar mercados, datas, unidade, modelo, prevalência e incerteza dos positivos. |
| Introdução | Começar pela diferença entre desejo, descrição de atos, agência e instrumentalização. Explicar por que uma letra com autonomia pode ser explícita e por que uma letra sem sexo pode desumanizar. |
| Métodos | Mostrar as quatro células abaixo antes de qualquer ranking. Separar registros, textos, presenças por mercado e streams. Identificar a análise como exploratória. |
| Resultados | Apresentar primeiro os cruzamentos com misoginia, depois a auditoria dos julgamentos e por fim a circulação. Reservar os mapas para resultados que sobrevivam a mudanças de critério. |
| Discussão | Substituir o intercâmbio escolar por uma análise qualitativa de casos difíceis, com leitores do idioma. Discutir a voz narrativa, o alvo e a possibilidade de crítica ou ironia. |
| Suplemento | Guardar os 17 indicadores e quatro blocos como comparação histórica. Dinheiro, consumo, infidelidade e sexo casual não demonstram objetificação. Recalcular cada tabela que permanecer. |

Conferi o PDF publicado de oito páginas, o suplemento de nove, a contagem de 265 palavras e a integridade do ZIP. O PDF principal no ZIP coincide com o de vista-evs-2027. O log de 16 páginas na pasta de fontes é antigo. Há oito tabelas S e onze A. A tabela S8 e os 74/78 e 21/40 do artigo tratam de amor e perda. A coluna rule=explicit em all-review-results.tsv representa a **interseção**. Os 160 itens exclusivos pendentes foram selecionados para outra pergunta. Não os apresentar como validação da nova hipótese.

## 2. O Atlas já permite um novo resultado

Reconciliei os dois indicadores marginais e o denominador dos 68 mercados com [international-atlas.csv](../../research/article/international-atlas.csv) e a interseção com [mercados.csv](../ranking-global/mercados.csv). A interseção requer o registro individual. Multiplicar percentuais do Atlas suporia independência.

A união histórica de Top 200 e Viral 50 do Spotify vai de janeiro de 2017 a 13 de março de 2022, com Viral até 2021. Há 222.102 IDs observados, 153.501 avaliados (69,11%) e 148.331 hashes distintos entre os avaliados. Cada ID entra uma única vez no total mundial e uma vez em cada mercado onde apareceu. Um lançamento alternativo pode ter outro ID. A cobertura local vai de 59,72% a 79,11%.

| Notas de 0 a 3, presença se ≥2 | IDs | Com misoginia ≥2 | % na célula |
|---|---:|---:|---:|
| Sem nenhum dos dois sinais substanciais | 140.116 | 864 | 0,62% |
| Só explicitude | 4.400 | 134 | 3,05% |
| Só objetificação | 2.348 | 957 | 40,76% |
| Explicitude e objetificação | 6.637 | 3.255 | 49,04% |

**O contraste decisivo está na terceira linha.** Mesmo sem explicitude substancial, quatro em dez faixas sinalizadas por objetificação também foram sinalizadas por misoginia. Investigar esse grupo ao lado das 4.400 explícitas sem objetificação é mais informativo do que selecionar somente extremos do ranking. A regra dupla deixa de fora 1.955/5.210 sinais de misoginia (37,52%). Dos 6.637 duplos positivos, 1.046 também receberam nota alta de agência sexual. As dimensões podem se referir a pessoas ou episódios diferentes na mesma letra. Todas vêm da mesma classificação automatizada e podem compartilhar erros. Estas associações internas não validam o instrumento.

**Sensibilidade.** Exigir ao menos 1, 2 ou 3 em ambas as notas produz 18.835, 6.637 ou 569 casos. O Brasil ocupa o 38º, 41º ou 15º lugar. No corte principal são 418/7.186, contra 704/5.867 na Romênia. As posições descrevem repertórios classificados, sem medir moralidade, nacionalidade ou consumo total. No Brasil, se nenhum ou todos os 2.433 IDs ausentes fossem positivos, a proporção nos 9.619 observados iria de 4,35% a 29,64%. São limites extremos de identificação. Antes de destacar posições, repetir com calendário comum, apenas Top 200, cobertura mínima predefinida e ponderação por disponibilidade de letra. Mostrar a distribuição das posições por cenário.

Há 162 hashes com variação de alguma das duas notas entre IDs e 17 com mudança da decisão dupla. Examinar metadados e proveniência desses casos. Repetir por hash com limites inferior e superior para conflitos. Uma nota armazenada por ID não equivale a várias avaliações independentes da mesma letra.

## 3. O que os avaliadores realmente permitem dizer

Interpretei “Q1” como Qwen3.5-4B-Q4_K_M, o modelo registrado. Vertex AI é a plataforma. O manuscrito identifica Gemini 3.8 Flash, taxonomia 1 e prompt 2. As notas foram recuperadas, sem nova inferência. A comparação direta usa 98 IDs com 98 hashes idênticos entre modelos. O acervo Qwen elegível contém 18.343 IDs e tem seleção própria. Comparar taxas brutas de acervos diferentes confundiria repertório com classificador.

**Dispersão na escala ordinal.** Cada célula abaixo apresenta o desvio padrão amostral da diferença das notas pareadas. A última coluna mostra as decisões divergentes na regra dupla. A unidade muda a cada linha.

| Comparação | Pares | DP explicitude | DP objetificação | DP misoginia | Divergências duplas |
|---|---:|---:|---:|---:|---:|
| Gemini − Qwen | 98 | 0,476 | 0,487 | 0,359 | 4 |
| Gemini − leitor | 78 | 0,693 | 0,712 | 0,481 | 9 |
| Qwen − leitor | 40 | 0,747 | 1,145 | 1,114 | 9 |
| Leitor − leitor na seleção Vertex | 43 | 0,801 | 0,924 | 0,662 | 9 |
| Leitor − leitor na seleção Qwen | 10 | 0,316 | 0 | 0,316 | 0 |

Para explicitude, os DPs individuais de Gemini e Qwen são 0,382 e 0,639. A diferença média Gemini menos Qwen é −0,143. Para objetificação são 0,310 e 0,544, com diferença média −0,102. O DP das diferenças mede a dispersão das discordâncias considerando a covariação. Subtrair dois DPs não faz isso. A distância entre categorias é uma convenção descritiva. Complementar com matrizes 4 × 4, erro absoluto e kappa ponderado. Em pares humanos a ordem por código é convencional, por isso evitar interpretar o sinal como tendência de um leitor típico.

**O paradoxo dos 95,9%.** Gemini e Qwen concordam em 94/98 decisões duplas. São 93 negativos e um positivo compartilhado. Os quatro desacordos são positivos apenas para Qwen. A concordância positiva é 2 × 1 / (1 + 5) = 33,3%. Não é sensibilidade contra um padrão-ouro. A retirada exploratória de 13 vetores Qwen constantes nas 26 dimensões mantém o único positivo comum e os quatro desacordos. Vetores constantes podem ser legítimos.

**Sete pessoas, 118 pareceres vigentes, 3.068 notas.** São 47 itens Vertex e 30 Qwen codificados por arquivo. Os 47 registros anteriores não votam. Na seleção Vertex há 43 pares de leitores sobre apenas 20 textos, 20 pares da mesma dupla R5–R7. Em 25/43 as notas de objetificação diferem e em 9/43 muda a classificação dupla. Na seleção Qwen dois leitores compartilham dez textos e ambos rejeitam os dez na regra dupla. A concordância positiva aí é indefinida. Esses resultados impedem tanto a afirmação de unanimidade humana quanto a de que os humanos divergem tanto quanto os modelos.

**Alerta para a conclusão sobre mulheres.** No limiar 2 de misoginia, os leitores sinalizaram 7 dos 78 pareceres Vertex e o modelo nenhum. Nenhum desses sete sinais humanos permanece nos 13 pareceres que passam pelo filtro estrito. Nos 40 pareceres Qwen, foram 2 positivos humanos, 11 automatizados e só 1 em comum. Um mesmo texto pode contar em mais de um parecer. Examinar esses desacordos no idioma original antes de usar misoginia como evidência de validade ou de comparar mercados. Os números não estimam erros populacionais.

A concordância positiva modelo–humano é 80,0% na seleção Vertex e 30,8% na Qwen. Houve exposição prévia em 30 pareceres Vertex. Com identidade confirmada e sem exposição declarada, restam 13 e 36 pareceres, com 12 e 29 decisões iguais, respectivamente. Nenhum par humano Vertex sobre o mesmo item permanece nesse filtro. Os oito sucessos do trabalho europeu têm versões textuais diferentes entre Vertex e os leitores. Não há base para declarar um modelo superior ou atribuir todo desacordo à interpretação.

## 4. O achado europeu que merece ficar

Reapliquei a regra dupla aos 38.579 IDs avaliados do painel original, encontrando 2.289 casos. Em cada mercado e ano comparei a fração dos IDs classificados com a fração dos streams desses mesmos IDs atribuída aos positivos. Removi depois do numerador e do denominador os dez IDs positivos com mais streams somados nos 24 mercados de cada ano.

| Ano | Mercados com participação maior nos streams | Parcela dos streams positivos dos dez líderes | Mercados após remoção |
|---|---:|---:|---:|
| 2019 | 9/24 | 22,0% | 3/24 |
| 2020 | 20/24 | 39,5% | 4/24 |
| 2021 | 4/24 | 22,5% | 4/24 |

É uma análise de influência. Selecionar os maiores sucessos positivos favorece a queda. Para investigar se ela é excepcional, repetir retirando dez sucessos de grupos de controle com prevalência, alcance geográfico e período comparáveis. Auditar individualmente os líderes e trocar uma classificação por vez. Não atribuir o pico à pandemia, à recomendação ou às atitudes dos ouvintes.

## 5. Como incorporar 2026 e medir a representação das mulheres

1. **Preservar a base histórica e congelar uma réplica contemporânea.** No arquivo local de posições aceitas de 2026, o recorte semanal Kworb de 10 de dezembro tem 73 mercados, 14.600 posições e 7.544 IDs. Há correspondência por ID com a seleção Qwen em 73,33% das posições. O diário de 13 de dezembro cobre 72 mercados em um único dia. Não somar as duas fontes. Validar hash, versão e idioma antes de atribuir notas. Para comparar anos, obter semanas equivalentes, usar a mesma parada e o mesmo protocolo nos dois períodos. Uma semana não representa 2026.
2. **Acrescentar uma unidade narrativa.** Além da letra inteira, marcar trecho, voz, alvo feminino explícito, masculino, múltiplo, outro ou indeterminado, evidência textual, redução a corpo ou função, uso como troféu, possibilidade de escolha, reciprocidade e enquadramento como endosso, crítica, citação ou ambiguidade. Marcar se o ato sexual e a redução dizem respeito ao mesmo alvo na mesma situação. Não inferir gênero pela voz do cantor. Uma denúncia de abuso pode narrar objetificação sem defendê-la.
3. **Separar dois desfechos.** O primário para a pergunta sobre mulheres deve ser objetificação de alvo feminino identificável, com ou sem sexo explícito. Relatar a taxa sobre todas as letras e, separadamente, sobre as que mencionam alvo feminino. O secundário exige descrição sexual explícita vinculada àquela objetificação. Cruzar com explicit_sexual_act e explicit_sexual_anatomy. Se usar “pornografia musical”, declarar que é uma hipótese interpretativa sobre a letra e delimitar o que falta para demonstrar intenção de excitar, recepção e contexto audiovisual.
4. **Criar uma amostra comum.** Como piloto, sortear 40 hashes por célula da tabela, balanceando idiomas quando possível. Incluir negativos e, em estrato separado, sucessos de alta influência. Registrar probabilidades e ponderar para estimar prevalência. Três leitores fluentes por texto, independentes e cegos aos modelos, artistas e posições, dariam 480 leituras no piloto. Aplicar ambos os modelos ao mesmo texto congelado. Preservar respostas individuais antes da adjudicação. Calcular o tamanho definitivo pela precisão desejada entre positivos de cada idioma. A alocação de 160 é proposta nova.
5. **Quantificar incerteza.** Publicar o alfa ordinal de Krippendorff por dimensão, concordâncias positiva e negativa, tabelas pareadas e intervalos por reamostragem de textos dentro de estratos, mantendo todos os seus leitores e mercados juntos. Comparar diferenças de erro entre modelos nos mesmos itens. Repetir privilegiando cada texto igualmente. Separar erro amostral, variação dos juízes, cobertura e escolhas de limiar. Não inferir atitudes nacionais de dados de parada.
6. **Pré-registrar a réplica.** Fixar exclusões, variantes, idiomas, pesos e comparações antes da leitura. Divulgar escores e identificadores permitidos, sem redistribuir letras. Documentar consentimento, exposição a conteúdo sensível, dispensa ou aprovação ética aplicável e proteção dos leitores.

## 6. Posicionamento e submissão

A distinção entre sexo degradante e não degradante já aparece em [Primack et al.](https://doi.org/10.1016/j.amepre.2008.11.011). A análise de [377.808 letras em inglês](https://link.springer.com/article/10.1140/epjds/s13688-023-00384-8) mostra por que tamanho sozinho não sustenta ineditismo. Os trabalhos [MiSonGyny 2025](https://ceur-ws.org/Vol-4098/MiSonGyny2025_paper9.pdf) e [2026](https://ceur-ws.org/Vol-4273/MiSonGyny2026_paper1.pdf) já distinguem sexualização, violência e ódio em espanhol. A contribuição defensável aqui é ligar representação, circulação transnacional e desacordo sobre os mesmos textos, mostrando quando mudar o julgamento muda a conclusão cultural.

Para a [VISTA–EVS](https://www.vistavalues.eu/events/vista-general-meeting-and-evs-conference-2027/), o tema é conexão, coesão e pertencimento nas sociedades europeias. O prazo anunciado é 22 de dezembro de 2026 às 17h CET. Usaria o recorte europeu de circulação e perguntaria se compartilhar canções equivale a compartilhar interpretações sobre relações de gênero. O trabalho mede o repertório disponível. A interpretação dos públicos ainda exigiria pesquisa de recepção. Não há necessidade de sacrificar a pergunta mundial para caber nesse evento.

**Sequência de figuras para o artigo mundial** — fluxo de cobertura, quatro células com misoginia, distribuição dos desacordos nos mesmos textos, posições sob limiares alternativos e influência dos sucessos europeus. Deixar a matriz de 276 pares no estudo de conexão. O [resumo proposto](abstract-global.md) contém apenas resultados já calculados.

## Reprodução local

Na raiz, executar `.venv/Scripts/python -X utf8 artigo/auditoria-atlas/auditar.py`. São necessários os Parquet locais do projeto e os arquivos do Atlas e do estudo europeu. O script lê os dados existentes, sem API. Gera [comparações](comparacoes.csv), [mercados](mercados.csv) e [painel europeu](europa.csv). O [registro da execução](log.txt) também contém diagnósticos de cobertura, concentração e consistência. Em comparacoes.csv, n conta pares, sd_delta usa n−1, exact conta notas iguais, positive mede 2 × ambos / soma dos positivos e o campo vazio indica denominador zero. As linhas dual usam 0 e 1.


