# Pornografia musical global?

Abra [o ranking interativo](ranking.html) diretamente no navegador. O arquivo inclui os dados e não exige servidor. As únicas consultas externas são links opcionais para as faixas no Spotify.

O primeiro recorte aplica o limiar 2 às dimensões de explicitude sexual e objetificação simultaneamente. Use o seletor para comparar essa regra com cada dimensão isolada ou com o índice de quatro blocos do artigo original. A lista de gravações contém as 6.637 que satisfazem a regra dupla e é ordenada pelo número de mercados em que cada ID aparece. O filtro de país preserva a medida internacional de alcance.

## Escopo

As 153.501 gravações avaliadas no conjunto histórico de 68 mercados vêm da união de Top 200 e Viral 50 do Spotify, com duplicatas removidas por mercado e período. A janela agregada inclui janeiro de 2017 até 13 de março de 2022. Viral 50 termina em 2021. As linhas anuais não devem ser somadas para obter os valores agregados. O período 0 representa toda a janela. A participação nas paradas não representa nacionalidade, preferência individual ou consumo integral de um país.

- [Indicadores por mercado e período](mercados.csv) inclui denominadores, contagens, quatro blocos e posições. dual é a interseção, explicit é a explicitude e object é a objetificação. Os percentuais usam todos os IDs avaliados daquele mercado e período.
- [Gravações e alcance](faixas.csv) contém as duas notas, a identificação e os códigos de mercado agrupados por ano. A nota é histórica e acompanha o ID. Não há letras.
- [Validação pelos sete leitores](../vista-evs-research/all-review-results.tsv) usa a coluna rule igual a explicit na análise do critério duplo. As linhas all e strict distinguem o conjunto completo da seleção com identidade confirmada, texto correspondente e sem exposição declarada à IA. Não há validação representativa por país.

## Reprodução

Com pandas, NumPy e Polars instalados, execute nesta pasta python -c "import construir; construir.render()" para recriar o HTML usando os dois CSV. A reconstrução dos CSV com python construir.py requer o arquivo histórico de classificações, o mapa de presença por mercado e as observações normalizadas do MGD+ e Kaggle Dhruvil Dave no repositório local. Os totais são conferidos com os indicadores originais do artigo.
