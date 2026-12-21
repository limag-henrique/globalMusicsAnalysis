# Relatório final da reanálise

**Título escolhido** — A handful of shared hits? Sexual explicitness and objectification across European music markets

A pergunta é quanto da circulação compartilhada de músicas classificadas por explicitude e objetificação depende de poucos sucessos. O título identifica as duas dimensões e permite discutir o resultado contrário à excepcionalidade da concentração. As outras opções consideradas foram *Sexual agency, objectification and the reach of European chart hits* e *Common songs, concentrated streams? Sexual portrayals in 24 European Spotify markets*.

## Material para a conferência

O [abstract em inglês](abstract.txt) tem 247 palavras, sem título. A [chamada oficial](https://europeanvaluesstudy.eu/joint-evs-vista-meeting-and-conference-the-values-of-connection/) limita o resumo a 300 palavras e indica 22/12/2026 às 17h CET, 13h em Brasília. Não exige envio do artigo completo. Não houve submissão. O uso de dados EVS é opcional.

- [Manuscrito de sete páginas](paper.pdf) e [fonte LaTeX](paper.tex)
- [Suplemento de quatro páginas](supplement.pdf) e [fonte](supplement.tex)
- [Dez músicas com IDs, notas e streams](tables/songs.csv) e [líderes anuais](tables/leaders.csv)
- [Quatro figuras em PDF vetorial e PNG](figures/) e [código](figures.py)
- [Rastreabilidade](tables/claims.csv), [tabelas](tables/), [parâmetros e versões](manifest.json)
- [Plano exploratório](plano.md), [auditoria e diferenças](auditoria.md) e [fontes conferidas](fontes.md)

## O que mudou

O artigo abre com The Box e Ride It. A comparação mostra por que sexo casual, agência e objetificação precisam de medidas separadas. Dos 38.579 IDs avaliados, 2.289 atingiram simultaneamente o limiar 2 de explicitude e objetificação. Entre os casos de objetificação sem explicitude, 45,7% receberam nota substancial ou central de misoginia. Entre os de explicitude sem objetificação foram 4,4%. A agência sexual apresentou o padrão inverso, 4,0% contra 41,5%. As associações vêm do mesmo classificador.

A contribuição para a conferência está na diferença entre compartilhar títulos e compartilhar a distribuição dos streams dentro da categoria. Em 2020 os mercados dividiram em média 49,6 IDs por par. Dez líderes somaram 39,45% dos streams europeus da categoria e 36,21 pontos dos 47,00% de sobreposição média. Após excluí-los e renormalizar, restaram 23,02%. Os 10,79 pontos restantes na decomposição original usam denominadores anteriores à retirada.

| Ano | Sobreposição original | Sem os dez líderes | Mercados com peso em streams acima do peso em IDs, antes e depois |
|---|---:|---:|---:|
| 2019 | 29,01% | 18,87% | 9 → 3 |
| 2020 | 47,00% | 23,02% | 20 → 4 |
| 2021 | 23,82% | 14,44% | 4 → 4 |

A concentração de 2020 está dentro da faixa de referência dos catálogos de mesmo tamanho e alcance. Isso vale para o volume e para a contribuição dos líderes à sobreposição. A Lituânia passa da 11ª à 23ª posição europeia em participação nos streams após a retirada em 2020. Veja [influence.csv](tables/influence.csv). O resultado é sensível à definição. No limiar 3, nos mesmos 253 pares com denominadores válidos, a sobreposição de 2020 sobe de 5,62% para 6,39%.

O painel harmonizado de 55 mercados e o atlas histórico de 68 têm universos distintos. A discussão do atlas ficou no suplemento. Retiramos a definição de pornografia por coocorrência, a interpretação dos rankings como propriedades nacionais e a dependência de um piloto humano. Não há evidência de recepção comum ou atitude individual. A cobertura incompleta e os 19 pares europeus de textos idênticos limitam a generalização entre classificadores.

## Reprodução local

No PowerShell, na raiz do projeto, execute o comando testado abaixo.

    .\.venv\Scripts\python.exe -B artigo\shared-hits\reproduce.py

O comando usa o acervo local e o Tectonic no PATH. O ambiente usado inclui Python 3.12, NumPy, SciPy, pandas, Polars, PyArrow, Matplotlib, Pillow e PyMuPDF. As versões de análise e hashes estão no manifesto. O Tectonic pode baixar pacotes tipográficos. A execução lê insumos restritos, grava derivados nesta pasta e uma prévia no diretório temporário. Não chama modelos. A primeira etapa refaz painéis, pareamentos e simulações. A segunda gera figuras das tabelas. A terceira gera o resumo LaTeX, as referências e a tabela de faixas, compila os PDFs e testa as estatísticas. A quarta renderiza as páginas e registra palavras fora das margens de controle.

Para recompilar somente a redação com as tabelas existentes, entre em artigo/shared-hits e execute ../../.venv/Scripts/python.exe build.py. Edite abstract.txt para mudar o resumo. Os arquivos abstract-body.tex, references.tex e examples.tex são gerados.

Os PDFs, o abstract, as figuras e os agregados não incluem letras ou identificação de leitores. Preserve localmente os arquivos de origem, as chaves, as notas individuais e os logs. Os CSV de músicas contêm títulos, artistas e IDs públicos, sem transcrições. Não publique o acervo restrito junto dos derivados.

A reprodução e os testes passaram. O Tectonic emitiu aviso do Fontconfig local, mas gerou ambos os PDFs sem estouro das caixas de texto na compilação final. A revisão visual cobriu as onze páginas. O grafo de código foi atualizado. O Graphify manteve a visualização HTML anterior por ultrapassar o limite de 5.000 nós.
