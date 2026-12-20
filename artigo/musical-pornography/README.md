# Musical Pornography?

The full article is paper.pdf. Pages 1–7 appear in europe.pdf. The separately extracted appendices preserve the original page numbers and figure numbering. Cite them together. The two earlier manuscripts remain separate.

## Build

The included vector figures suffice for tectonic paper.tex. To redraw them run python figures.py with matplotlib, pandas and numpy. Run python package.py with pypdf and pandas after typesetting to check the pages, split the PDF and build materials.zip.

The full analysis needs the local PromiscuidadeMusical archive. In artigo/musical-pornography run python prepare.py using the project environment (numpy, pandas, pyarrow, polars, scipy). It reuses the pairing logic of artigo/auditoria-atlas/auditar.py, archive-documentary/reproduce_analysis.py, the ranking-global aggregates, the original research/article annotations, the runtime and derived data archives and vista-evs-research inputs. It regenerates the three blank forms and private-key.csv. Keep completed reviews elsewhere. No model calls. The distribution contains aggregate data, no raw lyric texts, private key, individual reviews or full source archives.

## Reading the data

- groups.csv uses cell 0 for neither, 1 for explicitness only, 2 for objectification only and 3 for both. mis and agency are counts within each cell.
- panel.csv gives pooled ID and stream percentages. europa.csv gives annual fractions and counts. leaders.csv lists the ten yearly leaders and their individual stream fractions within the category.
- concentration.csv reports counts of markets before and after removal and pooled top-ten percentages. Seed 20261220. The reference population includes all rated IDs. Reassigning labels within exact reach groups preserves catalogue size and reach counts. The simulated bands describe this benchmark, not sampling uncertainty.
- world.csv contains all three percentage ranks and the historical index. Coverage is a fraction. names.csv gives the market labels.
- comparacoes.csv reports sample deviations, means, counts and agreement. V denotes Gemini on Vertex AI. H pairs use increasing reader codes. uncertainty.csv reports Spearman correlations and 5,000 item bootstrap draws per comparison and dimension with seed 240. Undefined ratios are excluded.
- The three blank forms require separately managed access to the same frozen text for each code. The pending study is described in Appendix B. Each code appears exactly once per reader. No human pilot result is implied.

