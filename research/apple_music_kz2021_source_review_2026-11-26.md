# Apple Music Top Songs of 2021: Kazakhstan — source review

Date: 2026-11-26.

## First-party evidence

Apple’s playlist is titled “Top Songs of 2021: Kazakhstan” and describes itself as “Apple Music’s most-played songs of the year in Kazakhstan.” The first-party page reports 100 songs. The canonical local capture received HTTP 200. The parser verified 100 explicit rankingText labels from 1 to 100, 100 unique Apple song IDs, contiguous positions, and consistency between Apple’s serialized playlist and JSON-LD. Two rows have no duration; title, artist, native Apple ID, and rank remain present.

- Playlist: https://music.apple.com/us/playlist/top-songs-of-2021-kazakhstan/pl.3e5b75bae4824168b50df5779831d675
- Capture: outputs/dot-front-apple-kz2021-capture-20261126-v1/captures/APPLE_MUSIC_TOP_SONGS_KZ_2021/
- Parsed source rows: outputs/dot-front-apple-kz2021-capture-20261126-v1/parsed-positions/positions.jsonl
- Provider packet: data/derived/annual_revision/provider_series/apple-music-kz-2021-annual/
- Body SHA-256: 662fb1352f6bada7db3fee7689209f6da6e1341ca227986ed30ef9152cff7ba4
- Provider manifest SHA-256: b0e4bd180dd0090d1f3983974909088789800d23cb7af870e816adf74dce61de

## Quota and annual binding

The current local v10 baseline records KZ/2021 quota 97 with 0 listed and 97 vacant. The captured provider series has 100 source ranks. Ranks 1–97 fall within the quota; ranks 98–100 remain outside it. Apple names reporting year 2021 and says “of the year,” but the page publishes no exact start/end dates. Following the established Apple Music source review for RU/2024, these 97 ranks remain separate provider-specific evidence and do not fill strict core annual slots until day-level period binding is documented.

The active provider-series v57 index has no KZ/2021 series entry. This batch creates a hash-bound provider-specific review packet only. It does not alter the active index or merge the rows into the Spotify/YouTube selection.

## Rights and downstream gates

Apple’s [Media Services terms](https://www.apple.com/legal/internet-services/itunes/us/terms.html) restrict use of Services and Content to personal, noncommercial purposes and do not grant commercial or promotional rights. They do not provide specific authorization for third-party Vertex processing. I therefore leave processing permission pending and have not prepared a Vertex request. The existing Apple Russia 2024 review (research/apple_music_russia_2024_annual_top_songs_source_review_2026-11-24.md) documents the same unresolved exact-date boundary and separation policy.

The Apple song IDs are publisher-native identifiers, not reconciled canonical recording/edition identities. This batch acquired no lyrics, made no catalog mutation, and approved no recording for Vertex.

## Net delta

- New strict core positions: 0.
- New Apple provider-specific ranked rows: 100, of which 97 lie inside quota and 3 outside.
- Additional evidence on existing core positions: 0.
- Lyrics discovered/imported/validated: 0/0/0.
- Recordings ready for local Vertex preparation: 0.
- Vertex dispatches / paid calls: 0/0.
- Canonical core rows added or files changed: 0/0.

See outputs/dot-front-apple-kz2021-rank-batch-20261126-v1/CHECKPOINT.md for the next action and complete hash ledger.