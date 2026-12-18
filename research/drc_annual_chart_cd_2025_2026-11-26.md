# CD/2025 annual chart source review

**Status:** no source cleared for import; no staging rows created. This is a dated research checkpoint, not a canonical update.

## Cell and baseline

- v10 allocation: **214 positions**, `ALLOCATED`.
- v10 membership snapshot `outputs/v10-membership-list-20261125-01/cell-summary.csv`: **0 core memberships**, so **214 positions vacant**.
- Active supplemental revision: **v57**, 424 series globally; **0 CD/2025 series**. The active index, catalog, and denominator hashes all match `active-provider-series-revision-v57.json`.

## Source screening

- **Apple Music — regional, not national.** Its official “Top Songs of 2025: Sub-Saharan Africa” playlist says the end-of-year chart uses plays from **2024-11-01 through 2025-10-31** and contains **100 songs**. The territory is Sub-Saharan Africa, so it cannot establish CD ranks. [Apple Music playlist](https://music.apple.com/cd/playlist/top-songs-of-2025-sub-saharan-africa/pl.e8b8ef58eb364d1cb14f91cbde5e7b18)
- **Boomplay DRC — secondary reporting only.** Talents2Kin describes a DRC Top 5 for 2025 using the same 2024-11-01–2025-10-31 window, but the located artifact is a news article, not a Boomplay publisher capture. No directly reusable, hashable publisher body or reuse authorization was located. Excluded from staging. [Talents2Kin report](https://talents2kin.com/boomplay-rdc-voici-les-5-chansons-les-plus-ecoutees-en-2025/); [Mbote report](https://mbote.cd/a-la-une/top-5-boomplay-rdc-2025-fally-ipupa-moise-mbiye-gally-garvey-et-deborah-lukalu-dominent-lannee/)
- **YouTube DRC year-end list — secondary reporting only.** Trends.cd reports a 2025 Top 10 of YouTube views in DRC, but no official annual chart artifact, source method, reusable source body, or permission was found. Excluded. [Trends.cd report](https://www.trends.cd/youtube-2025-fally-ipupa-place-cinq-chansons-dans-le-top-10-en-rdc/)
- **Popnable route remains blocked.** Per the prior SN/2025 audit checkpoint, its route lacks an authorized, hashable primary response and has unresolved depth/method issues. I did not reopen that route or use its ranks.

## Counts

| Measure | Before | Change | After |
|---|---:|---:|---:|
| CD/2025 quota vacancies | 214 | 0 filled | 214 |
| Core memberships | 0 | 0 | 0 |
| CD/2025 series in active v57 | 0 | 0 | 0 |
| Eligible ranked rows staged | 0 | 0 | 0 |
| Lyrics discovered/imported/validated | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |
| Vertex ready/dispatched | 0 / 0 | 0 / 0 | 0 / 0 |

## Checkpoint for successor

**Blocker:** the located country-specific annual lists are secondary reporting; the official Apple list is regional. Neither supplies an authorized, hashable DRC annual ranked source. No canonical data or shared table was changed.

**First executable action:** locate a direct publisher archive for a DRC-specific annual chart; verify its territory, covered period, rank depth, methodology, and explicit reuse permission, then preserve/hash the permitted source bytes and stage only ranks up to the v10 quota of 214. If no such source is available, move to the next distinct authorized publisher on the Africa axis. Keep partial or regional lists outside the core count.
