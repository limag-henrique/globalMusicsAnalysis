# Parecer científico e editorial | 18 de dezembro de 2026

## Decisão

Usar **Where the Same Songs Travel** (research.pdf, 11 páginas) como manuscrito principal após revisão maior. Preservar **Sexual Expression, Gendered Power, and Material Status in International…** (research v1.pdf, 39 páginas) como relatório técnico e fonte do suplemento. A numeração dos PDFs é independente de V1 (classificação histórica associada ao Vertex) e V2 (Qwen local). Cada PDF contém ambas as análises.

A contribuição mais defensável é mostrar como a unidade de contagem altera a geografia aparente de um atributo classificado. A afirmação mais frágil é que os modelos medem esse atributo de maneira equivalente entre línguas, alcances e mercados. A publicação metodológica pode apresentar resultados sobre rótulos automatizados com essa ressalva explícita. Uma conclusão substantiva sobre letras exige testar o erro diferencial. Nenhuma das versões estima atitudes nacionais, exposição individual, comportamento sexual ou o universo da música mundial.

## O que aproveitar de cada texto

| Questão | Melhor fonte | Decisão |
|---|---|---|
| Qual é a pergunta científica? | Curta, pp. 1–3 | Manter a distinção entre gravação, presença em mercado e audição. Explicitar o caráter exploratório da escolha regional e do corte de dez. |
| Como o desenho pode falhar? | Curta, pp. 3–6 | Manter o contraexemplo de pesos iguais, a assimetria 10 contra 58, a análise de ausências e o teste prospectivo. |
| Como se construiu o acervo? | Longa, pp. 4–9 e 36–38 | Recuperar a sequência de filtros, versões e identificadores. Arquivar inventário operacional fora do artigo. |
| Qual é o perfil multidimensional? | Longa, pp. 9–15 e 25–34 | Disponibilizar prevalências, cobertura e sensibilidade por domínio em suplemento separado. |
| O que significam os erros? | Longa, pp. 15–21 e 35, com os exemplos da curta, pp. 4–5 | Combinar diagnósticos quantitativos com Rojo e Solita. Separar desejo, descrição explícita, agência e objetificação. |
| O que enviar à revista? | Curta, pp. 1–6, métodos ampliados | Retirar o plano de publicação da p. 10, instruções internas e referências usadas apenas para escolher revista. Trocar o ranking do apêndice por fluxograma, auditoria e sensibilidades. |

## Reconstrução independente da análise principal

1. Fixei como lista de mercados a coluna market_code de research/article/analysis-final/country-metrics.csv. Na tabela data/derived/research_quality/country-all-history-20261011-022524/unique-chart-track-market-year-source.parquet filtrei origin_platform = SPOTIFY e a lista de 68 mercados. O arquivo também contém YouTube de 2026. Retirar somente GLOBAL deixa Hong Kong no Spotify e produz outro universo.
2. Colapsei datas já agregadas por ano, anos, famílias e provedores em pares distintos chart_track_id × market_code. O recorte histórico reúne MGD e Kaggle Dhruvil Dave, Top 200 e Viral 50. Não somar as linhas brutas como audições. As 21.257.472 observações MGD de 2017 a 13/03/2022 descritas no texto representam uma série, não todo o conjunto. A tabela anual permite verificar anos, não o dia final.
3. Cruzei por chart_track_id com research/article/analysis-final/native-id-annotations.parquet. São 154.942 identificadores únicos na tabela e 153.501 com vínculo no recorte, correspondendo a 148.331 hashes de letras distintos. Identificadores diferentes podem compartilhar o mesmo texto. O relatório longo registra 159.111 documentos, 155.010 classificados, 154.995 selecionados e 154.964 faixas únicas. Documentar a passagem dessas 154.964 às 154.942 chaves nativas sem presumir a causa da diferença.
4. Confirmei os 68 denominadores totais e classificados do CSV. Há 652.121 pares, 461.447 classificados e 190.674 ausentes. São 70,76% de cobertura. Os limites extremos de 4,22% a 33,46% aplicam-se à prevalência conjunta no universo inteiro. Não limitam diretamente a proporção condicional por região.
5. Usei notas ≥2 na escala 0–3. Para cada gravação explícita contei mercados distintos, depois presenças em DK, EE, FI, IS, IE, LV, LT, NO, SE e GB contra os outros 58. A taxa é a fração das presenças explícitas que também receberam objetificação ≥2. Calculei Norte menos demais em cada faixa e depois amplo menos exclusivo, antes de arredondar.

| Alcance | Norte | Demais | Diferença em pontos percentuais |
|---|---:|---:|---:|
| Um | 672/1.218 | 3.160/5.161 | −6,06 |
| Dois a nove, conforme Tabela 1 | 939/1.477 | 6.258/10.165 | +2,01 |
| Dez ou mais | 3.123/5.271 | 13.374/25.087 | +5,94 |
| Dez ou mais, mesmas 814 gravações | 3.123/5.271 | 10.346/18.567 | +3,53 |

O contraste de **11,99 p.p.** está correto. As 1.226 gravações amplas concentram 30.358 das 48.379 presenças explícitas. Das 1.226, 412 circulam apenas fora do Norte. Ao removê-las, a diferença cai 2,41 pontos. Os 3,53 restantes decorrem dos pesos geográficos entre títulos comuns. Com um voto por gravação compartilhada em cada lado, o resultado é zero por identidade matemática. Isso esclarece o estimando, sem demonstrar influência causal da distribuição. O pico do Norte ocorre na faixa intermediária.

6. Repeti o cálculo dando peso igual a cada mercado. As diferenças tornam-se +0,99 e +6,16 p.p. O contraste permanece positivo em +5,17, mas a inversão desaparece. A resposta muda porque a média de proporções dá a um mercado pequeno o mesmo peso de um grande. Mostrar denominadores e avaliar estabilização de taxas pequenas.
7. Ordenei IDs e mercados, com geradores NumPy independentes de semente 20261218. Em 1.000 sorteios de dez mercados externos sem reposição por sorteio, recalculando o alcance, reproduzi 788 inversões e 956 contrastes positivos. Mediana 7,62 e faixa central de 95% de −0,78 a 13,92. Em 2.000 réplicas com peso Poisson(1) por gravação explícita, reproduzi 8,37 a 15,70. O primeiro teste varia a composição dos mercados. O segundo fixa mercados e rótulos. Não representam a mesma incerteza. Falta agrupar também por artista ou texto e propagar erro de classificação.

## Testes adicionais desta auditoria

Recalculei o alcance dentro de cada recorte, mantendo os limiares e os dez mercados do Norte. Resultados em pontos percentuais, com contrastes calculados sem arredondamento intermediário.

| Recorte | Mercados | Um | Dez ou mais | Contraste | Compartilhadas, diferença |
|---|---:|---:|---:|---:|---:|
| Histórico combinado | 68 | −6,06 | +5,94 | 11,99 | 3,53 |
| Top 200 | 67 | −11,15 | +7,28 | 18,43 | 2,86 |
| Viral 50 | 68 | −1,68 | +4,48 | 6,16 | 3,34 |
| Viral 50 nos mesmos mercados do Top 200 | 67 | −1,97 | +4,43 | 6,41 | 3,35 |
| Combinado incluindo HK | 69 | −6,11 | +5,96 | 12,07 | 3,58 |

O contraste varia quase três vezes mesmo com mercados comuns. A maior divergência está na faixa exclusiva. A diferença entre gravações compartilhadas é mais estável, embora cada recorte selecione outros títulos. Isso favorece colocar a decomposição no centro do artigo. Comparar períodos, profundidades e idiomas comuns antes de atribuir a diferença à família da parada. HK tem 10.887 pares históricos, 6.937 classificados. Explicar por que ficou fora da lista histórica. Na tabela, ausência de estimativa elegível não equivale a ausência de dados.

## A validação que mais importa

Os quatro arquivos de D:/Downloads (vertex 1.json, vertex 2.csv, qwen 1.csv e qwen 2.json) coincidem por SHA-256 com o apêndice G. JSON e CSV são formatos da mesma avaliação de cada instrumento. Nos CSV agrupei as duas dimensões pelo ID do parecer e apliquei ≥2 separadamente a humano e IA.

| Conjunto | Pareceres | Explícitos humano / IA | Ambos dizem explícito | Objetificação humano / IA dentro desse último grupo |
|---|---:|---:|---:|---:|
| Vertex total | 78 | 38 / 26 | 26 | 18 / 25 |
| Vertex sem consulta prévia declarada | 48 | 23 / 13 | 13 | 6 / 12 |
| Qwen sem consulta prévia declarada | 17 | 5 / 10 | 5 | 2 / 5 |

Nos 48 pareceres sem consulta prévia sobre 41 gravações, a taxa condicional usando as duas decisões humanas é 8/23 (34,8%). Usando ambas as decisões do Vertex, é 12/13 (92,3%). Mesmo fixando os 13 casos elegíveis pelos dois critérios, há seis discordâncias de objetificação. A diferença pode envolver tanto a entrada no denominador quanto a decisão sobre o numerador. São pareceres de conveniência, alguns repetidos e possivelmente sobre textos incompletos. Não extrapolar essas taxas, corrigir o corpus com elas ou concluir que o contraste regional é espúrio. Falta saber se o erro varia por alcance e língua.

Reproduzi erros absolutos médios de 0,309 e 1,346 nas 26 dimensões. No Qwen, viés médio de +1,274 e 11 de 17 vetores constantes. O relatório registra 16 pareceres de um único avaliador. No Vertex, 30 de 78 pareceres tiveram consulta prévia. Não comparar instrumentos como experimento pareado. As sete revisões aproveitadas no ajuste histórico fornecem 182 decisões temáticas, sem demonstrar estabilidade populacional. O filtro de avisos em português pode perder truncamentos. Em Solita houve alerta de abertura ausente. Um hash igual garante os mesmos bytes, inclusive se incompletos.

## O atlas e a evolução histórica

O índice usa 17 das 26 dimensões em quatro blocos de 25%. Cada dimensão sexual pesa 5%, cada uma dos demais blocos pesa 6,25%. O Brasil passa de 17º no bloco sexual a 48º no composto histórico (7,28). Isso mostra o efeito da definição. Não há base para chamar a ordenação de promiscuidade, moralidade ou gosto nacional. Publicar perfis por dimensão, tamanhos, cobertura, incerteza e variações de peso.

A longa, p. 13, traz informação ausente da curta. No painel de 55 mercados de 2017 a 2021, as referências a dinheiro sobem 4,50 p.p., a explicitude 3,59 e as armas 3,53. São mudanças de composição com rótulos fixos. Só oito mercados passam pelo filtro mais rigoroso de 70% de cobertura descrito na p. 14. Gênero e época de lançamento são decomposições alternativas. Não somar suas parcelas. O CSV focused-models confirma que as associações ajustadas de materialismo, misoginia e violência têm intervalos que incluem zero e p de Holm ≥0,60. Evitar explicações nacionais causais.

## Controle da versão local

Os hashes históricos dos dois Parquet centrais, country-metrics.csv, change-summary.csv e focused-models.csv conferem com a p. 38. Os dois Parquet em data/runtime/kworb-kaggle-20261215, o script e o modelo TeX atualmente em artigo/archive-documentary divergem dos hashes documentados. Isso indica versões diferentes, sem provar corrupção. Os totais por provedor das paradas V2 conferem, mas a longa declara 17.729 gravações e a curta 17.826. O Brasil tem 705 e 707 faixas, respectivamente. As diferenças afetam até posições, como a República Dominicana, 6ª e 5ª.

Reconstrução independente nos arquivos atuais rankings-analysis.parquet e model-scores.parquet. Filtrei accepted_position, excluí GLOBAL, selecionei Qwen3.5-4B-Q4_K_M e exigi hash do catálogo ou candidato correspondente. Para candidato exigi passed e duration_compatible. Deduplicatei ID, hash, notas JSON e escopo, priorizei catalog_checkpoint sobre lyric_candidate e descartei IDs com múltiplos resultados distintos no escopo preferido. Obtive 18.010 IDs únicos aceitos e 97 conflitos, em 76 mercados com 41.191 pares. Essa reconstrução não recupera nenhuma das duas versões. Arquivos mutáveis e diferenças de implementação são hipóteses. Não escolher um total por recência. Congelar as entradas, guardar consultas, perfis e listas de exclusões e reconciliar por ID antes de publicar V2. Os 97 conflitos e as 97 edições comuns aos modelos são contagens de operações diferentes.

## Ordem de trabalho antes da submissão

1. Congelar lista de mercados e motivos de inclusão, hashes, versões de modelo, rubrica e consultas. Explicar HK, distinguir famílias e registrar perdas por mercado, língua e alcance. Disponibilizar material reprodutível permitido, sem letras restritas ou identidade dos revisores.
2. Publicar a tabela por família e testar uma janela anual completa com profundidade comum. Recalcular alcance após cada filtro. Estimar sensibilidades por idioma, artista, hash e cobertura. Distinguir presença, persistência e streams.
3. Pré-registrar um teste em período novo. Usar as 600 edições propostas na curta como piloto estratificado, incluindo negativos previstos, línguas pouco cobertas e diferentes alcances. Selecionar cada texto compartilhado uma vez e preservar probabilidades amostrais. Verificar gravação, versão limpa ou explícita, início e fim da letra.
4. Obter duas leituras fluentes independentes e cegas ao mercado e à IA. Medir concordância antes de arbitragem por terceiro. Separar presença, centralidade, personagem e agência. Estimar matriz conjunta dos quatro estados de explicitude e objetificação por estrato. Recalcular tamanho amostral para cinco pontos e propagar os erros. Se a conclusão não resistir, restringir o artigo à sensibilidade das medidas.
5. Retirar V2 até reconciliação. Revisar a Figura 1 da curta, cuja legenda lateral repete “All memberships”, e identificar visualmente os dois alcances. Expandir siglas, completar referências, declarar consentimento, supervisão ética, financiamento, conflitos, autoria e disponibilidade dos dados. Manter estratégia editorial em documento interno.

**Escopo.** Parecer baseado nos dois PDFs, dados locais e recomputações descritas. As demais tabelas históricas são resultados relatados pelos autores. Não houve nova inferência, validação humana independente, auditoria integral de cada coleta original, revisão externa de originalidade ou confirmação das regras atuais de periódicos.
