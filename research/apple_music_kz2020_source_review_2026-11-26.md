# Apple Music Top 100 Kazakhstan 2020 — source review

Date: 2026-11-26.

## First-party evidence

The Apple Music KZ page is titled “Топ-100 Казахстана: 2020,” and the English localization of the same playlist ID calls it “Top Songs of 2020: Kazakstan.” The page reports 100 songs. The local capture returned HTTP 200. The canonical parser verified all 100 explicit rankingText labels, contiguous ranks 1–100, and 100 unique Apple song IDs. No durations were missing.

- Russian first-party page: https://music.apple.com/kz/playlist/%D1%82%D0%BE%D0%BF-100-%D0%BA%D0%B0%D0%B7%D0%B0%D1%85%D1%81%D1%82%D0%B0%D0%BD%D0%B0-2020/pl.426bfd09ec69462d8e954fe8f66cb37b?l=ru
- English localized page: https://music.apple.com/us/playlist/top-songs-of-2020-kazakstan/pl.426bfd09ec69462d8e954fe8f66cb37b
- Capture: outputs/dot-front-apple-kz2020-capture-20261126-v1/captures/APPLE_MUSIC_TOP_SONGS_KZ_2020/
- Parsed rows: outputs/dot-front-apple-kz2020-capture-20261126-v1/parsed-positions/positions.jsonl
- Provider packet: data/derived/annual_revision/provider_series/apple-music-kz-2020-annual/
- Body SHA-256: 11ee9ed0c2dd7bbc0b72ede29f5f0b00b8bd2950b2b1bbc9461fbbe82d20b310
- Provider manifest SHA-256: abc9607a87a735ffc44ac0e4307db8d5f68eb5dda4e57867d3e03866b5f81ae3

## Quota and period

The v10 baseline records KZ/2020 quota 97, listed 0, vacant 97. Ranks 1–97 fall within the quota; ranks 98–100 remain outside it. Apple’s title identifies a 2020 Kazakhstan list, but the capture does not provide exact start/end dates, play counts, or tie rules. These rows remain a separate Apple provider series and do not fill strict core annual positions.

The current active provider-series v57 index did not contain this series. The batch creates a hash-bound provider packet only; it does not mutate the active index or merge into the Spotify/YouTube selection.

## Rights and identity gates

Apple’s [Media Services terms](https://www.apple.com/legal/internet-services/itunes/us/terms.html) restrict use of Services and Content to personal, noncommercial purposes and do not grant commercial or promotional rights. They do not provide specific authorization for external Vertex processing. Processing permission remains pending; no Vertex request was created. The Apple song IDs also remain unreconciled to canonical recording/edition identities.

This ranking-only batch acquired no lyrics and made no catalog mutation. It approves no recording for Vertex.

## Net delta

- New strict core positions: 0.
- New Apple provider-specific ranked rows: 100, of which 97 lie inside quota and 3 outside.
- Cumulative Apple KZ 2020–2021 rows: 200, with 194 quota-prefix positions.
- Additional evidence on existing core positions: 0.
- Lyrics discovered/imported/validated: 0/0/0.
- Recordings ready for local Vertex preparation: 0.
- Vertex dispatches / paid calls: 0/0.
- Canonical core rows added or files changed: 0/0.

See outputs/dot-front-apple-kz2020-rank-batch-20261126-v1/CHECKPOINT.md for the next action.