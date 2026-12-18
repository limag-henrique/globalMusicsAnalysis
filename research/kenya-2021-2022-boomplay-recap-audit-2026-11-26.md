# KE/2021 and KE/2022 — annual source check

Research date: 2026-11-26
Result: no new positions admitted. The Apple Music Kenya route was not repeated; its prior checkpoint was used to scope these two cells. No 2026 data was considered.

## Frozen v10 cells

Input: `outputs/dot-corpus-baseline-20261125T204957Z/v10-country-year-gaps.csv` (SHA-256 `B28D978509D6248E5BB77879B5757498ECA8986965354C680A06F0FE6E24A00C`).

| Cell | Quota | Listed | Vacant | Core delta |
|---|---:|---:|---:|---:|
| KE/2021 | 154 | 0 | 154 | 0 |
| KE/2022 | 154 | 0 | 154 | 0 |

## Existing Apple checkpoint reused

`research/apple_music_kenya_tanzania_annual_top_songs_2020-2025_2026-11-17.md` (SHA-256 `E1693A8B0F0BB9AD7BE312B9821403B5E720DDA1DCB4964FB17413F7A86BB5DE`) records 100-song Kenya lists for both years. For KE/2021 it states that exact period dates are absent. For KE/2022 it records Apple's stated period as 2021-11-01 through 2022-10-31. Thus neither list proves a Jan-Dec annual series. The earlier KE/2020 playlist is covered separately in `outputs/dot-front-year-end-source-screen-20261126-v1/CHECKPOINT.md` (SHA-256 `4F570936D522595680A00AF1A9670EC5BC9561990CBD7C994E7426295885B5C7`).

## Distinct route checked: Boomplay Recap

### KE/2021

The official [Boomplay Recap 2021 video](https://www.youtube.com/watch?v=U7YHkppqmkI) describes an individual user's music journey and points to an in-app personalized recap; it does not expose a complete country-level annual ranked export. A secondary industry report says the 2021 multi-country wrap-up was calculated from 2020-11-01 through 2021-10-31, which is outside the requested calendar year. This secondary report was used only to reject the route, not as ingestible evidence: https://www.musicinafrica.net/magazine/boomplay-2021-wrap-highlights-tomorrows-african-popstars/.

### KE/2022

The first-party [Boomplay Recap Kenya 2022 shortlink](https://boom.lnk.to/BoomplayRecapKE2022) has no readable dataset or documentation in the public reader. It does not provide period dates, complete song-rank depth, method, or a local-reuse grant. A secondary article describes country-level recap categories and links the complete list back to the app; its directly opened page returned 403, so no alternate access was attempted: https://www.the-star.co.ke/news/2022-12-16-boomplay-recap-2022-otile-brown-nadia-mukami-bahati-and-mercy-masika-among-top-artists.

### Qualification outcome

| Cell | Territory | Exact full-year window | Ranked tracks/depth | Method | Explicit local reuse | Result |
|---|---|---|---|---|---|---|
| KE/2021 | Personal recap is first-party; aggregate country export not exposed | No; secondary coverage reports 2020-11-01–2021-10-31 | No complete primary track list | No primary annual chart method | Not found | Reject |
| KE/2022 | Shortlink identifies Kenya in its title | No primary dates | No complete public list | No primary chart method | Not found | Reject |

No track titles or ranks were copied from the secondary pages. No playlist order was treated as rank. This closes the Boomplay route for these cells.

## Separate counters

| Cell | Core positions admitted | Lyrics imported/validated | New Vertex technical approvals |
|---|---:|---:|---:|
| KE/2021 | 0 | 0 | 0 |
| KE/2022 | 0 | 0 | 0 |

No canonical data or quota allocation changed.

## Input needed to reopen

A publisher-authorized export or capture for each year separately that states Kenya as the listening market, covers exactly 01/01–12/31 of that year, provides the complete ranked track list and depth, documents the ranking metric, and explicitly permits local reuse. Without that material, do not repeat the Apple or Boomplay searches for these same cells.
