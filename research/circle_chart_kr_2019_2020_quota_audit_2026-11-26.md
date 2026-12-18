# Circle Chart Korea 2019–2020 quota audit

Completed 2026-11-26 06:49 BRT. This batch reconciles existing primary-source packets; it does not create a new series or mutate the canonical/core catalog.

## Evidence and exact positions

The official Circle Chart Digital Chart pages identify the year-specific annual charts for 2019 and 2020. The retained first-party API bodies and the normalized ranking rows reconcile exactly for ranks 1–200 in each year: 200 distinct native song IDs, no gaps, and no rank-to-source mismatches. That covers the quota prefixes 1–153 for KR/2019 and 1–154 for KR/2020, 307 distinct country-year-position memberships total. Those rows are already present in the active v57 provider-series index as separate Circle Chart series.

The official FAQ says Digital Chart ranks weighted download, streaming, BGM, and V Coloring counts, and defines the annual window as January 1 at noon through January 1 of the following year at 11:59. This is one annual cycle, but the source window crosses the Gregorian boundary and the packets do not pin exact dates. The separate first-party depth review found no published Top-N or exhaustive-end statement. Therefore these ranks remain supplemental evidence and receive 0 new core quota positions under the current calendar-year gate. Treat the 200 API rows as the observed span; the old package manifest's `reported_depth=200` is unsupported and remains unedited. The active index stores depth as null.

Sources: [Circle Chart FAQ](https://circlechart.kr/page_community/faq.circle); [2019 annual chart](https://circlechart.kr/page_chart/onoff.circle?serviceGbn=ALL&termGbn=year&yearTime=3&targetTime=2019); [2020 annual chart](https://circlechart.kr/page_chart/onoff.circle?serviceGbn=ALL&termGbn=year&yearTime=3&targetTime=2020); [depth review](circle_chart_kr_annual_digital_published_depth_2018_2020_followup_2026-11-18.md). Local raw-body and row hashes are in the paired output packet.

## Net gain

- New core positions: 0.
- Existing active supplemental provider positions reconciled inside the quota prefixes: 307 (not a new import).
- Additional evidence on occupied core positions: 0.
- Lyrics discovered/imported/validated: 0 / 0 / 0.
- Recordings ready for local Vertex preparation: 0; paid calls: 0.

## Next action

Screen RU/2020 TopHit Top Radio Hits using the local provider history and public archival/first-party evidence, quota 267. Require an exact calendar-year window, source ranks, and source bytes; keep any admitted rows as a distinct provider-tagged series and outside the Spotify/YouTube core.
