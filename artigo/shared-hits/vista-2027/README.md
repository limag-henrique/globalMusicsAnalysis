# Common ground without consensus?
## Sexual scripts, shared hits and regional divides in 24 European music markets

O [artigo de 9 páginas](Shared_hits_VISTA_2027_atlas.pdf) inclui o [abstract de 291 palavras](abstract.txt). O nome do PDF foi mantido para preservar os links. O [manuscrito LaTeX](Shared_hits_VISTA_2027_atlas.tex) é a fonte da edição atual. O PDF antigo permanece localmente como registro e não integra o novo pacote. O LaTeX da pasta superior é de outra versão.

## Decomposição da mudança

A parcela da sobreposição geral atribuída à categoria cresceu 7,3634 pontos percentuais entre 2019 e 2020. Os dez líderes anuais contribuíram com 6,9034 pontos desse aumento. A razão calculada antes de arredondar foi 0,9375342568 (93,8%). As listas variam por ano. O resultado descreve a composição da mudança e não identifica uma causa. A Figura 2 e a Tabela 5 separam os líderes e o restante. Consulte [change.csv](change.csv) para as diferenças em frações, identificadas pelo ano final, e [decomposition.csv](decomposition.csv) para os níveis.

O script revision.py parte de components.csv. Com o arquivo local recordings.parquet, extensions.py reconstrói os resultados anuais diretamente dos streams e compara os totais com decomposition.csv. Para 2020 também executa 5.000 sorteios por tema, com o limiar 2, preservando o número de IDs por alcance. As sementes 202700, 202701 e 202702 correspondem a misoginia, agência sexual e reciprocidade. Consulte [other-themes.csv](other-themes.csv). Essa comparação exploratória não corrige por múltiplos testes.

As 30 posições anuais correspondem a 28 IDs. As duas fichas de reader-pilot estão em branco. Antes de coletar as 56 leituras, confirmar o texto integral e o hash, a fluência e o consentimento. Fornecer o mesmo texto aos dois leitores sem artista, previsão, posição ou respostas de terceiros. Usar a escala da seção 2, registrar reconhecimento e exposição e preservar as respostas anteriores à conciliação. A chave local fica fora da distribuição. Nenhum resultado dessas fichas entrou no artigo.

## Material separado · Índice por mercado

O apêndice histórico, fora do PDF da conferência, traz o índice exploratório de temas nas letras. O [recorte europeu](index-europe.csv) cobre os mesmos 24 mercados de 2019–2021 do artigo. O [ranking global](index-global.csv) cobre os 68 mercados do arquivo histórico, reunindo Top 200 e Viral 50 de janeiro de 2017 a 13 de março de 2022. A série Viral 50 termina em 2021. Cada ID conta uma vez por mercado em cada recorte. A cobertura varia entre mercados e modelos.

O cálculo preserva os 17 temas e quatro grupos do índice de ranking-global/construir.py. Cada nota de 2 ou 3 indica presença. Cada grupo vale 20 unidades, divididas igualmente entre seus temas. Para cada modelo, 100 vezes a soma de unidades dividida por 80 vezes o número de IDs avaliados dá a nota de 0 a 100. O resultado principal usa a união dos IDs avaliados, cada qual com o mesmo peso. As colunas one_id e one_id_rank contêm a nota e a posição. A coluna one_id_casual_pct aplica a mesma regra ao tema sexo casual. Entre IDs comuns, fazemos a média das duas notas quando os textos coincidem e preservamos a classificação Vertex nos demais casos. Se apenas um modelo avaliou um ID, usamos essa avaliação. Os cálculos somam as unidades Vertex, as unidades exclusivas do Qwen e metade da diferença Qwen menos Vertex nos textos idênticos. O denominador é 80 vezes o número de IDs na união. O índice mede temas nas letras e não permite inferir o comportamento da população.

A análise de sensibilidade mantém os campos combined e combined_rank para a média simples das duas notas de mercado e a posição correspondente. O campo casual_pct também usa a média por modelo. Ambas as classificações usam notas sem arredondamento. As tabelas e os CSV seguem a ordem de one_id_rank.

O modelo da Vertex AI é Gemini 3.8 Flash. Para Qwen3.5-4B-Q4_K_M, o arquivo local kworb-kaggle-20261215 fornece avaliações já realizadas. A seleção mantém posições aceitas, prioriza catalog_checkpoint e exige compatibilidade de duração e revisão automatizada aprovada para lyric_candidate. Excluímos IDs ambíguos no nível escolhido e notas inválidas. Nenhuma letra ou identificador individual está no arquivo de agregados.

O arquivo [index-audit.csv](index-audit.csv) distingue os recortes. Antes do filtro geográfico, 98 IDs tinham letras idênticas entre os modelos. Desses, 94 estavam no arquivo de 68 mercados e 19 no painel europeu. Esses números contam IDs distintos, sem somar mercados. Já as 94 decisões concordantes na auditoria completa correspondem a uma inclusão e 93 exclusões em 98 comparações. As colunas v_n e q_n indicam os denominadores por mercado e same_text conta os IDs locais com letra idêntica.

A partir de index-inputs.csv, execute python country_index.py para gerar os dois rankings e as tabelas ou python atlas.py para reconstruir todo o artigo. Para refazer os agregados a partir dos arquivos locais originais, execute python index_inputs.py antes de atlas.py. Essa etapa requer Polars e acesso aos arquivos históricos fora do pacote. As tabelas publicadas não dependem de chamadas a serviços externos.

## Correções finais

- A seção 2.4 distingue as 48 leituras sem exposição declarada do subconjunto de 13 com identidade confirmada. Neste último, houve dois acordos positivos, dez negativos e um positivo exclusivo do Gemini.
- O painel tem ao menos 350 dias em cada mercado de 2019 a 2021. Em 2022 há 72 dias por mercado. A data 11/10/2026 identifica a extração congelada, não uma data uniforme de avaliação. O registro individual de classificação existe em 32 das 78 leituras, entre 27/09 e 11/10 de 2026. As datas individuais de todo o painel não estavam disponíveis no arquivo de análise e o serviço local de banco de dados não respondeu à consulta.
- A série mensal de 2020 atinge o máximo de 17,6% em julho. O percentual conjunto de janeiro e fevereiro, 15,7%, evidencia uma alta anterior às restrições generalizadas. A Itália já tinha restrições locais em fevereiro, conforme [Bosa e colaboradores](https://doi.org/10.1017/S1744133121000141). A comparação não atribui a alta à pandemia. As parcelas usam o denominador de cada período, sem médias simples dos meses.
- O novo capítulo 6 separa denominador completo, mapa residual, matriz e atlas. O percentual de agência de 20,1% na Espanha e as taxas de misoginia de 1,1% na Espanha e 17,1% na Romênia usam todos os IDs avaliados. Entre os IDs simultaneamente explícitos e objetificantes, a agência aparece em 47 de 93 na Espanha e em 12 de 221 na Romênia.
- A análise de cobertura é conservadora para a sobreposição do repertório total em cada ano observado. A direção do viés por categoria não pode ser identificada. O abstract termina com a aplicação à pesquisa de recepção e à educação midiática e não promete uma etapa EVS.

## Decisões após o parecer

- A pergunta passou a ser em que medida referências culturais comuns podem coexistir com divergências sobre intimidade e autonomia. O artigo distingue circulação, reconhecimento e concordância. O conceito de objeto de fronteira é uma hipótese interpretativa. Não há observação de interações entre ouvintes. A definição de coesão segue [Chan, To e Chan](https://doi.org/10.1007/s11205-005-2118-1) e Schiefer e van der Noll.
- A Figura 2 compara a estabilidade relativa da sobreposição geral com a mudança de sua composição. A Figura 7 mantém os perfis de mercado. A seção 2.3 identifica a similaridade de Bray-Curtis para vetores normalizados e a dependência entre pares. As análises são descritivas. Não há regressão, teste causal nem comparação de valores pessoais.
- Na seção 5, 5.000 sorteios por ano, com semente igual ao ano e líderes recalculados por catálogo, reproduziram a referência da Figura 4. Em 2020 os 77,04% ficam entre 50,49% e 81,74%. A concentração é compatível com outros catálogos de alcance e tamanho semelhantes. A simulação não identifica a causa nem demonstra equivalência.
- Na seção 6.2, a distância absoluta entre médias muda de 11,96 para 12,05 pontos. A razão entre as médias passa de 1,27 a 1,60. A retenção de 57,3% e 45,6% é calculada dividindo a média posterior pela anterior em cada grupo. A retirada usa os mesmos dez IDs europeus em todos os mercados. Os 67 pares internos e 209 entre regiões recebem pesos iguais dentro de cada grupo.
- A comparação temporal usa o [contexto da pandemia](https://www.who.int/europe/emergencies/situations/covid-19) e os registros diários existentes. No primeiro bimestre de 2020 a categoria já representava 15,7% da sobreposição geral. Em março–maio foram 14,1%, em junho–agosto 16,4% e em setembro–dezembro 9,0%. As janelas diferem em duração e não identificam restrições locais. Não inferimos efeitos de confinamentos, redes sociais ou morte de artistas.
- Na Tabela 3, nove de dez IDs listam primeiro um artista ligado à cena dos EUA. São seis artistas diferentes nesses nove créditos. Pop Smoke aparece três vezes e Travis Scott duas. As fontes biográficas de cada crédito estão em [credits.csv](credits.csv). A regra usa a trajetória documentada do primeiro nome, sem inferir cidadania, idioma, origem dos demais participantes ou do repertório europeu em geral. TKN tem ROSALÍA à frente e participação de Travis Scott. A discussão considera [Achterberg e colaboradores](https://doi.org/10.1177/0002764211398081) e [Way e colaboradores](https://doi.org/10.1609/icwsm.v14i1.7336).
- A implicação prática é uma possibilidade para a educação midiática. Ficam de fora afirmações sobre composição demográfica jovem ou urbana, mecanismos de recomendação, violência e atitudes nacionais que os charts não identificam.

## Validade e cobertura

O arquivo original de avaliações permitiu verificar os 78 hashes, as 26 pontuações de cada registro e os identificadores gemini-3.8-flash, lyrics-classification-v1 e lyrics-classification-prompt-v2 contra o arquivo usado no artigo. A coincidência dos hashes não certifica que a letra represente a edição ouvida. As 78 leituras abrangem 47 textos e não são independentes.

| Recorte histórico | Leituras | Positivos do leitor | Positivos Gemini | Ambos positivos | Só Gemini | Ambos negativos |
|---|---:|---:|---:|---:|---:|---:|
| Completo | 78 | 20 | 25 | 18 | 7 | 51 |
| Sem exposição declarada | 48 | 8 | 12 | 6 | 6 | 34 |
| Identidade confirmada e sem exposição declarada | 13 | 2 | 3 | 2 | 1 | 10 |

A concordância positiva completa é 80%, mas cai a 60% na segunda linha. A terceira se apoia em só dois positivos comuns. Mantivemos contagens e ressalvas no artigo. As 30 leituras com exposição e a seleção dos itens tornam inadequado apresentar 90% de sensibilidade como desempenho independente. O recorte de 17 leituras Qwen citado no parecer difere do registro corrente de 40. Não o usamos para comparar modelos. A comparação de 98 textos usa o mesmo ID e hash nos dois modelos. Não atribuímos motivação moral às divergências.

Não encontramos uma variável comparável de idioma da letra nas observações avaliadas e sem nota. Os registros MGD+, as tabelas de músicas e artistas e o arquivo de classificações não fornecem essa cobertura. O país da parada não substitui o idioma. A seção 3.3 compara as distribuições reais com e sem nota e a distribuição conjunta. Em 2020 a sobreposição foi 32,2%, 37,8% e 33,8%, respectivamente. Isso não corrige seletividade temática. Não há microdados EVS com pesos e documentação verificados nesta análise. Não foram feitas novas avaliações, inferências ou submissões.

## Reprodução

Para compilar apenas o manuscrito, na pasta deste README execute o comando abaixo com Tectonic. Os arquivos de tabelas, resumo, referências e gráficos estão incluídos.

    tectonic Shared_hits_VISTA_2027_atlas.tex

Para regenerar tudo, após extrair o ZIP, execute na raiz com Python 3.12, pandas, NumPy, Matplotlib, PyMuPDF e Tectonic no PATH

    python -B artigo/shared-hits/vista-2027/atlas.py

O programa gera as sete figuras e as cinco tabelas principais a partir dos agregados e compila as 9 páginas diretamente em LaTeX. Edite o corpo no arquivo principal .tex, o resumo em abstract.txt e a bibliografia em bibliography.txt. Edite o apêndice em index-appendix.tex. Os outros arquivos .tex são gerados. A base cartográfica é [Natural Earth](https://www.naturalearthdata.com/downloads/50m-cultural-vectors/50m-admin-0-countries-2/), escala 1:50m e projeção azimutal equivalente de Lambert. O script verify.py testa as estatísticas, a cobertura, os créditos e os recortes históricos. article.py confere a ordem de leitura da página 2, os links bibliográficos, o número de páginas e o texto do resumo. As imagens de revisão são geradas em tmp.

Para reconstruir também os agregados a partir das fontes locais, na pasta deste README, antes de executar atlas.py, use PyArrow e Polars além das dependências anteriores.

    python -B decompose.py
    python -B benchmark.py
    python -B checks.py "D:/Downloads/vertex 1.json"

A opção sem caminho em checks.py refaz apenas os cálculos de cobertura e períodos. Os arquivos de origem restritos, inclusive o export individual dos leitores, ficam fora do ZIP.

| Arquivo | Conteúdo |
|---|---|
| components.csv e decomposition.csv | Mínimos por par e razões de médias anuais. rated usa todas as faixas avaliadas. joint_full e leaders_full restringem as contribuições mantendo esse denominador. joint e leaders_joint normalizam dentro da categoria. |
| periods.csv | Subperíodos por ano com denominadores e dez líderes próprios. A fração temática é a coluna category_fraction. |
| coverage-check.csv | Sobreposição em cada universo e parcela do volume em IDs que aparecem em um único mercado do painel no ano. |
| matched.csv | Fração observada e quantis 2,5%, 50% e 97,5% da referência por alcance. |
| regions.csv e atlas.csv | Médias de pares e perfis por mercado. A média de cada mercado usa 23 parceiros. |
| readings.csv e credits.csv | Totais anônimos e fontes biográficas dos primeiros créditos. |
| monthly.csv e periods.csv | Janelas mensais e agrupadas, com novas parcelas calculadas em cada janela. |
| dates.json e window.csv | Data da extração, intervalo dos registros verificáveis e cobertura em dias por ano. |
| profiles-check.csv | Contagens por dimensão nos dois denominadores da seção 6.4. |
| sensitivity.csv | Comparação em pares definidos antes e depois, com líderes recalculados. |
