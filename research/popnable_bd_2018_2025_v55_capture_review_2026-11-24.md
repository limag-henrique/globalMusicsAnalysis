# Popnable Bangladesh year-end packet — v55 capture review

**Review date:** 2026-11-24  
**Disposition:** review-only; no promotion or catalog/database changes

## v55 packet

The [v55 provider-series index](../data/runtime/supplemental-provider-snapshot-history-20261119-v55-recovery02/provider-series-index-20261119-55.json) lists `popnable-bd-top40-year-end-2018-2025-review-only` as `POPNABLE` / `BD`, with **280 ranked rows** for 2018–2023 and 2025. Its status is `review_only_web_rendered_text_no_raw_http_body`; `ranked_positions` is true. The packet manifest labels the series first-party web-rendered text, review-only, and blocked from import because current raw chart pages returned 403.

## What the first-party page captures establish

The saved rendered captures are from Popnable’s own [Bangladesh Top 40 index](https://popnable.com/bangladesh/charts/top-40) and year-specific pages. For example, the [2018 page 1](https://popnable.com/bangladesh/charts/top-40/year-2018) is titled “Top 40 Songs Bangladesh, Year-End 2018,” states the period 01/01/2018–31/12/2018, and displays ranks 1–20 with song and artist labels. Its [page 2](https://popnable.com/bangladesh/charts/top-40/year-2018?page=2) displays ranks 21–40. The saved [2025 page 1](https://popnable.com/bangladesh/charts/top-40/year-2025) and [page 2](https://popnable.com/bangladesh/charts/top-40/year-2025?page=2) show the same year-end structure and ranks 1–20 / 21–40.

These captures support that Popnable published a numbered Bangladesh Top 40 year-end chart for those editions. They are rendered text, not rank-bearing raw HTTP bodies, so they do not independently prove that the candidate transcription is byte-for-byte faithful to the publisher pages. The packet contains seven 40-row editions (2018–2023 and 2025). **2024 is excluded:** only a rendered page 1 is saved; page 2 has local retrieval-status/cross-check records, not ranked rows.

## Method and remaining uncertainty

Popnable’s first-party [About page](https://popnable.com/about) says its Tracking Bot monitors YouTube trends, views, and popularity, and that it considers regional influences and trending music. It says AI technologies have been used to analyze and rank songs globally since 2022, and identifies Top 40 Songs as a weekly, monthly, and annual chart family. The year-end page says entries are based on “most popular” songs over its stated calendar-year period, but also contains generic weekly-chart and “most streamed and viewed” wording.

The published material does not give a reproducible annual formula, weights, song-level scores, exact underlying data collection window beyond the displayed calendar dates, or tie/version handling. Its market assignment is provider-defined: the About text describes assigning an international-channel video to the artist’s country and a local-channel video to the channel’s country. BD therefore must not be interpreted as a listener-geography or Spotify/YouTube core market. The packet is a separate Popnable series.

The raw-body gap is substantive. The packet manifest records 16 ordinary GETs across both pages for 2018–2025, all HTTP 403; a repeated audit records another 16 403 challenge bodies. Those bodies contain no chart rows and cannot validate the 280 rendered-text rows. One additional shared-scheduler probe on 2026-11-24 also returned a 403 challenge, so no year’s candidate rows were upgraded.

## Lowest-cost compliant capture path and probe

The repository path is `PacedHTTP.get()` in `src/chart_observatory/lyrics/quota_acquisition.py`, passing `cooldown_path=shared_provider_scheduler_path()` (same file, helper at line 44). It takes the shared per-user scheduler lock and observes persisted domain cooldowns. `PacedHTTP` uses one attempt; redirects can be disabled. `CachedRecoveryHTTP` in `src/chart_observatory/lyrics/recovery_web.py` persists raw bytes only for HTTP 200 responses, so a small review wrapper must save `response.content` and minimal response metadata immediately after `PacedHTTP.get()` returns if the response is blocked.

Before the probe, the shared scheduler had no `popnable.com` cooldown or active lease. One GET to the 2018 page was made with one attempt, redirects disabled, and the default 0.5-second interval. It returned HTTP 403 from Cloudflare with `<title>Just a moment...</title>` and `challenge-platform`; it contained no chart rows. The response was saved without retrying, and the scheduler recorded its 15-minute domain cooldown. No further Popnable request should be made during that pause.

## Evidence hashes

SHA-256 values are for the exact files shown:

| Evidence | Bytes | SHA-256 |
|---|---:|---|
| v55 index: `data/runtime/supplemental-provider-snapshot-history-20261119-v55-recovery02/provider-series-index-20261119-55.json` | 550,162 | `50e6dbb43cd69d5d628dc763bf97cca5f52cf72e42d13b8aec2384b3411fbc0b` |
| Packet manifest: `data/derived/annual_revision/provider_series/popnable-bd-top40-year-end-2018-2025-review-only/manifest.json` | 32,796 | `3cd47a99ca8709fac9f4ebaf916e64094a5782550bce6da4d5627b376ea351bd` |
| Candidate rankings: `data/derived/annual_revision/provider_series/popnable-bd-top40-year-end-2018-2025-review-only/rankings.jsonl` | 447,532 | `7fc82a094a63e4c270a4f0d0a3a898cb9eb053e1f92359e9c391204470808be1` |
| About rendered capture: `data/derived/annual_revision/provider_series/popnable-bd-top40-year-end-2018-2025-review-only/source-snapshots/about.rendered.txt` | 11,213 | `d7f25bc87e9d8d6efae71830153ca56ac65445e3a0bace9a23720fcbc5834388` |
| 2018 page 1 rendered capture | 5,239 | `a954fb82be373a08dab4ad3a9cc6be8622bb294f0db60b7e127bb7b1ef1ab6d1` |
| 2018 page 2 rendered capture | 5,154 | `f53fcc1e4316932eb88a577903f325dc7f4b1ce1092ff7a4b2c33a84254897a1` |
| Current PacedHTTP 403 body: `data/runtime/popnable-bd-pacedhttp-probe-20261124-01/response-body.bin` | 5,515 | `8bb51370d6120b7fd9861132bee8d639b41c85b9f35a9de179470458107e892c` |
| Probe metadata: `data/runtime/popnable-bd-pacedhttp-probe-20261124-01/metadata.json` | — | `45a0850cd73bfa4844dce477e2947ab7cccf160a875e9a184a5bd2e8b2438fe6` |

No ranking row was promoted, no canonical catalog or database was modified, and no tests were run.
