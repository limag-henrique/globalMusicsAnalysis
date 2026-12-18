# Spotify US/2023 annual chart: primary-source stop review (2026-11-24)

## Result

The v10 population allocates **360 expected positions** to US/2023. Its `combined.jsonl` contains 360 distinct US/2023 Spotify candidates at positions 1–360, all labelled `KAGGLE_GONZALOPEZGIL_V151`. The current canonical catalog also contains 360 US/2023 Spotify membership rows at ranks 1–360. These establish the selected quota and current row coverage; they do **not** establish that the rows reproduce Spotify's official annual chart.

**First-party verification: 0 positions.** Keep the expected range 1–360 separate from observed source depth. The inspected Spotify route returned only a generic application shell; this does not establish that Spotify has no annual chart or that the chart has zero rows.

## Local population and catalog evidence

- Population source: [`allocation.csv`](../data/derived/annual_revision/population-total-150k-2018-2026-20261116-v10-archives/allocation.csv), SHA-256 `70e911f7e60020a908ff1553acca4224724d327e408137d2403d4430e42e1122`. The US/2023 allocation row says quota `360` (previous quota `270`).
- Candidate list: [`combined.jsonl`](../data/derived/annual_revision/population-total-150k-2018-2026-20261116-v10-archives/combined.jsonl), SHA-256 `d4acf7c52d8507a0a4e3e1a2f9e7f64d2393c898d1a84b0192212ad170a591ff`; selection manifest SHA-256 `aa179f77532f3f27d507e9d0dbc3b238e09c007f5bd31899801302485dba3785`. A complete metadata-only scan found 360 US/2023 Spotify rows, 360 distinct candidates, positions 1–360, and provider `KAGGLE_GONZALOPEZGIL_V151` on all 360 rows.
- Read-only immutable catalog check at `data/runtime/final-pipeline/catalog.sqlite` (SHA-256 `e8fd97b3ba71f3732d2c40c63d365e0a0b360f2c4a0e435bf265f8b0c9432558`) found 360 memberships for this population scope, ranks 1–360, and `PRAGMA quick_check=ok`. No database was modified. Membership presence does not authenticate the underlying rank source.

## One first-party route capture

Requested `https://charts.spotify.com/charts/view/regional-us-yearly/2023` once on 2026-11-24. Spotify returned HTTP 200, `text/html; charset=utf-8`, 8,245 bytes. The captured response is [`spotify_us_2023_chart_route_response_20261124.html`](spotify_us_2023_chart_route_response_20261124.html), SHA-256 `1981d389abbcfb35dfdc91c0c1d2a20e00f6e7a9fdc215e9d397cc625b4f9a41`.

The saved HTML has no table/tr/td rows, no `2023` text, no `rank` JSON fields, no Spotify track URI/`trackId`/`songId` markers, and no embedded chart-data marker. Its visible title/description are generic Spotify Charts shell text and it references static frontend scripts. No script or secondary endpoint was fetched; there was no retry, catalog change, or position assignment from this response.

## Next evidence needed

A first-party Spotify capture or publication must explicitly bind the US market and the annual period to the ranked track identities (or an authoritative Spotify endpoint that returns that mapping). If a future capture establishes fewer than 360 entries, preserve the observed depth and leave the rest pending; do not pad from the Kaggle population. Until then, retain the existing candidate rows as unverified and do not promote this slice as a primary-source-verified Spotify annual chart.
