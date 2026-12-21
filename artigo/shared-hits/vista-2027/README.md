# A handful of shared hits? • edição com atlas e decomposição

O artigo final é Shared_hits_VISTA_2027_atlas.pdf. O arquivo abstract.txt tem 285 palavras, conferidas por separação em espaços e por correspondência com o texto extraído do PDF. A montagem usa como base source.pdf, cópia da edição de seis páginas recebida. O arquivo paper.tex na pasta superior do repositório pertence a uma versão anterior.

## Revisão

A introdução e a conclusão articulam a concentração dentro da categoria, o peso no repertório completo e a persistência regional. A Tabela 5 explicita o denominador. O dado húngaro de streams foi corrigido para 9,6%. O percentual de IDs é 8,0%.

- Figura 5, página 6. Mapa da média de sobreposição de cada mercado com os outros 23 após retirar os líderes. Contornos [Natural Earth 1:50m](https://www.naturalearthdata.com/downloads/50m-cultural-vectors/50m-admin-0-countries-2/) de domínio público, recortados e simplificados a 0,035 grau em outlines.json. A projeção é azimutal equivalente de Lambert.
- Figura 6, página 7. Matriz composta de 24 por 24, com escala de 0 a 85%, máximo de 83,5%. A metade superior mostra a categoria completa e a inferior os mesmos pares após retirada e renormalização. As barras mostram a cobertura em streams. A ordem é por região e código.
- Figura 7, página 8. Atlas com escala de 0 a 35%. As três primeiras colunas representam perfis individuais, as três seguintes a prevalência anual do filtro conjunto entre IDs avaliados. As últimas mostram a participação nos streams e a sobreposição residual.

## Cálculo

components.csv registra 276 pares por ano. Para cada ID, em cada mercado, a fração de streams usa todos os títulos avaliados ou apenas a categoria. Para cada par, somamos os mínimos das duas frações por ID. rated é a soma usando todos os títulos avaliados. joint_full e leaders_full usam a mesma normalização, somando só as contribuições dos IDs da categoria ou de seus dez líderes. joint e leaders_joint restringem a normalização ao volume da categoria.

decomposition.csv contém as médias anuais de rated e as razões entre médias de joint_full/rated, leaders_full/rated e leaders_joint/joint. As barras indicam divisão depois da média, não médias de razões individuais. Os dez líderes são os mesmos nas duas decomposições. Seus valores já integram os da categoria. Nenhuma parcela é diretamente uma fração do total de streams ou uma medida de recepção.

regions.csv agrega pares uma única vez, por ano e grupo. Em 2020 são 67 pares intrarregionais e 209 inter-regionais. A diferença entre médias passa de 11,96 para 12,05 pontos percentuais. O agrupamento descritivo não isola efeitos de idioma, distribuição ou distância. atlas.csv registra as medidas por mercado.

## Reprodução

Após extrair o ZIP, na raiz, com Python 3.12, pandas, NumPy, Matplotlib e PyMuPDF instalados, execute

    python -B artigo/shared-hits/vista-2027/atlas.py

O script importa revision.py, usa components.csv, outlines.json, abstract.txt, source.pdf, ../tables/markets.csv, ../tables/pairs.csv e ../../vista-evs-research/europe-geo.csv. Recria o artigo de nove páginas, três figuras em PDF e PNG, a Tabela 5 e os CSV derivados. O teste confere os números, o abstract, a manutenção das páginas 2 a 5 e os links das referências. A pasta tmp recebe prévias das páginas alteradas.

Para gerar novamente components.csv desde os microdados, antes do comando acima execute no repositório local

    python -B artigo/shared-hits/vista-2027/decompose.py

Essa etapa adicional requer PyArrow, o arquivo local artigo/vista-evs-research/recordings.parquet e ../tables/leaders.csv. O ZIP contém as contribuições agregadas e os líderes, sem o arquivo de microdados. As simulações da Figura 4 e os resultados históricos de concordância permanecem os da versão recebida. O pacote reproduz a revisão e as Figuras 5 a 7, sem gerar novas classificações.
