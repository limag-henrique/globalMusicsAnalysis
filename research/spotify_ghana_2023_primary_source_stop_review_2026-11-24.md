# Spotify Ghana 2023 primary-source review

**Review date:** 2026-11-24  
**Disposition:** review-only; no import

## Finding

**0 positions verified.** Keep Ghana (`GH`) 2023 target positions **1–121 unresolved**. Spotify’s first-party Wrapped Mapped article establishes a 2023 local-market window, but the saved map source does not let this review bind its `Top Songs in Ghana` label to a particular numbered song block. Do not infer that binding from block order. The stop rule is to record the blocker and leave positions unresolved.

The pending audit record reports quota 121, pending range `[1, 121]`, zero observed memberships, and `NO_VERIFIED_ANNUAL_SOURCE` at `data/runtime/ranking-coverage-audit-20261123-01/pending-country-years.jsonl`. No rows were recovered in this review; absent extracted rows are not chart gaps.

## First-party sources checked

- Spotify’s [Wrapped Mapped: Top Songs Streamed Around the World](https://newsroom.spotify.com/2023-11-29/wrapped-top-songs-worldwide-map/) says the 2023 map highlights local streaming trends and top songs that, “since January 1,” soundtracked 2023. This establishes the annual reporting year and start date; the article does not state an exact end cutoff.
- The linked [Spotify interactive map asset](https://newsroom.spotify.com/wp-content/themes/ftr/assets/animations/wrapped2023/WRAPPEDMAPPEDV8/WRAPPEDMAPPEDV8.html) contains a `Top Songs in Ghana` label and numbered song-list blocks. In the saved static page and its generated scene script, the Ghana label and song blocks are separate; this review did not establish which block is Ghana’s. The map’s explicit market label is not enough to attribute rows.
- The official [Spotify Charts Ghana yearly route](https://charts.spotify.com/charts/view/regional-gh-yearly/2023-01-01) was fetched once. Its response was only the generic client shell (`Spotify Charts - Spotify Charts are made by fans`), with no Ghana chart metadata or rows in the returned HTML. No rank can be verified from that response.

## Position accounting

| Item | Review result |
|---|---|
| Market / year | Ghana (`GH`) / 2023 |
| Queue target range | 1–121 |
| Verified numeric positions | 0 |
| Still unresolved | 1–121 |
| Missing recovered rows | None; no rows were recovered |
| Import / assignment | None; review-only |

The map contains numbered blocks, but neither their Ghana attribution nor the Ghana-specific published depth was confirmed. No ranks, ties, metric values, or missing positions are inferred.

## Saved first-party evidence

Captured 2026-11-24 from Spotify-owned hosts. SHA-256 hashes are for the saved response bodies:

| Evidence | Bytes | SHA-256 |
|---|---:|---|
| `data/runtime/ranking-coverage-audit-20261123-01/research-packets/spotify-gh-2023/source-snapshots/spotify-wrapped-mapped-2023.html` | 29,895 | `e2cf3e19c9464b67c3285728b8be6f1831bd6399bf97608c2aea0f65a20a6b88` |
| `data/runtime/ranking-coverage-audit-20261123-01/research-packets/spotify-gh-2023/source-snapshots/wrappedmappedv8_hype_generated_script.js` | 11,824,012 | `cd9525dd31166599c7ea4ab4c9bc3151b81c90693cd83bea8cc8287e4ecfc0f0` |
| `data/runtime/ranking-coverage-audit-20261123-01/research-packets/spotify-gh-2023/source-snapshots/spotify-charts-gh-yearly-2023.html` | 8,245 | `1981d389abbcfb35dfdc91c0c1d2a20e00f6e7a9fdc215e9d397cc625b4f9a41` |

The catalog and database were not modified, and no source-position assignments or ranking rows were created.
