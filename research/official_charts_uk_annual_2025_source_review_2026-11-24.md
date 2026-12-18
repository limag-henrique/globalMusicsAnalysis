# Official Charts UK End of Year Singles Chart 2025 — source review

## Source and scope

- Publisher: Official Charts Company.
- Chart: End of Year Singles Chart 2025, United Kingdom (GB).
- The official page says it is the UK's Top 100, compiled under the weekly Official Singles Chart formula, covering January through December 2025.
- Official source: <https://www.officialcharts.com/charts/end-of-year-singles-chart/>.
- The provider-series v56 index did not contain an Official Charts UK series. Existing UK Apple Music and YouTube series are separate ranking families and are not replaced by this chart.

## Capture

The source plan was frozen before capture at `data/runtime/official-charts-uk-annual-capture-20261124-01/capture-plan.json`, SHA-256 `5f4819edd42efa9b1cf5fc86616726ef01d08486d8eeea3db1561b87823c9d1e`. The plan allowed one request, no redirects, no retries, and required stopping on any non-200 response.

One request through the shared `PacedHTTP` scheduler returned HTTP 200. The trace contains one request to the planned URL, `cached=false`, and no redirect. The raw body is 909,373 bytes, SHA-256 `5303cf05d8fccb95f634aa1f75f539ecb4c8414f064cff1f1f80944469d9e94f`; the capture manifest is `71263cf27368eceb9d95867c6f60ec48db71859703216184f00a7d69e5d212bc`. The complete capture bundle and plan sidecars remain under `data/runtime/official-charts-uk-annual-capture-20261124-01/`.

## Offline rank verification

`scripts/verify_official_charts_annual_capture.py` verifies the plan, body, capture metadata, trace, sidecars, and manifest from byte snapshots. It extracts non-ad `div.chart-item` elements, reads each printed `span.chart-key` label (`Number N`), and binds it to that item's title and artist links. It does not infer rank from document order.

Result: **100 positions**, explicit rank labels 1–100, 100 unique Official Charts song slugs, and 100 unique title/artist pairs. The page declares the chart year and January–December coverage. Parser output is `data/runtime/official-charts-uk-annual-capture-20261124-01/rankings.jsonl`, SHA-256 `de55625221ec2c17d4e442ed3a470c535102eb150f15686d914f9a0739d0fb85`; its manifest is `c233e387a9e9081e31f6e9a67182f5e89d8f1a65ff849becf3c14a8bb8f81226`.

## Limits and disposition

This is a publisher-specific UK annual singles ranking and must remain a separate supplemental provider series. The source does not prove stable recording identity, lyric correctness, rights, or Vertex eligibility. No catalog, Spotify/YouTube core selection, or Vertex request set was changed. The 100 rows are a verified candidate packet pending independent audit before any canonical promotion.
