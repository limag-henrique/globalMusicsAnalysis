# Apple Music 2018 playlist-order candidate review

This offline, review-only candidate packages the seven saved Apple Music annual playlists for Taiwan, Portugal, Norway, Finland, Sweden, Denmark, and Ireland. Each capture contains 100 tracks. In every page, the JSON-LD `MusicPlaylist` and Apple's serialized playlist data agree on all 100 song IDs and their order; neither representation supplies `rankingText` labels.

The candidate therefore records no numeric publisher ranks. In each `rankings.jsonl` row, `position` is a storage ordinal and `published_rank` is the string `playlist_order:<n>`. The packet and candidate use `ordering_semantics=playlist_order` and `evidence_status=playlist_order_only`; numeric ranked-entry counts are zero. The `Top 100` title and JSON-LD `numTracks=100` support a reported list depth of 100, not numeric rank labels. Exact start/end dates and strict calendar-year binding remain unknown.

## Candidate

- Review-only package: [`data/runtime/apple-music-playlist-order-v59-review-20261124-01`](../data/runtime/apple-music-playlist-order-v59-review-20261124-01/)
- Candidate manifest SHA-256: `ee66b9cbf8abd3e43de40c425c29e115fd50c12d317d9718c19bf8fc6cef94fc`
- Candidate receipt SHA-256: `42da52fc5447096e03c49e1d900e62e6dc43e1a9e7e0f39e82afffedbcb18e3b`
- Active v57 index snapshot SHA-256: `36fa8420083d8db0d3c7f45acae117f462da1d6a68675eea583dd2a3d1be482d`; all seven IDs were absent from this snapshot when the candidate was built.
- Result: 7 series, 700 playlist-order rows, 0 numeric-ranked rows, 0 imports, 0 Vertex submissions, and no active catalog mutation.

| Market | Series ID | Rows | Captured body SHA-256 | Packet manifest SHA-256 |
|---|---|---:|---|---|
| Taiwan | `APPLE_MUSIC_TOP_SONGS_TW_2018` | 100 | `99824619bc3f60d56a5c897fef89185980c690ab8ed3f42163a302c2ca3a2801` | `53170ac475e22f218565ebf291f762e80d0d1b97ece7de02c153226e1b6e71be` |
| Portugal | `APPLE_MUSIC_TOP_SONGS_PT_2018` | 100 | `ffb0dcd37b4a30463eab829ad74ca1b8006ca758825e5c91d1d55a8639aa26a7` | `9faf84a91f6bc4b5f001a9e579ea1ad65d8cd0e749e33337b5fdaf3f6b548061` |
| Norway | `APPLE_MUSIC_TOP_SONGS_NO_2018` | 100 | `bc317d90427960dcbad36f8a08fc4053e923ca51be889f6cd3cfe182ea0ba7f7` | `ea081a03b001094ffaf988d19fb6baac386669d0d15bf8727dd33583503371f0` |
| Finland | `APPLE_MUSIC_TOP_SONGS_FI_2018` | 100 | `59501fee96a92aa4d95f859277c399ae93e3ade28e9019f0d90f90b0bfb5388d` | `2b6b9f5dc06fd87ce111f1c8f26b7e38485e4ebb83dc53c8cdf1c14803e81305` |
| Sweden | `APPLE_MUSIC_TOP_SONGS_SE_2018` | 100 | `8ba574f6193c6d93fae938570abfabaec4d5fad34b2ea276418d51670f129c44` | `f7e3cfb1eecb59fa0bb9e9597e61b6b53b62cbfb10b1909944576e22b104eca5` |
| Denmark | `APPLE_MUSIC_TOP_SONGS_DK_2018` | 100 | `16e90f551ec6608df260603dad51bb263a0e82ff9e46078977647d1e7a3fc8b7` | `44c90e18ff83e20254f113936cb2e755139a59d91c84cad3bca2a28c52522fad` |
| Ireland | `APPLE_MUSIC_TOP_SONGS_IE_2018` | 100 | `12dcce25843fb3ce0b31d33b72c93efb2656df41c3a71895ab9da7238bdbdbef` | `961140bab3bc5c95f04527aa718539609e253b3aed06b1d140ee7d5a389e508c` |

Every packet contains the original `capture.json`, response body, capture manifest and checksum, PacedHTTP cache record, capture plan/progress, parser output, and the historical v55 gap evidence used when this capture run was assembled. The candidate root also preserves the active v57 index and revision marker. Its receipt hashes every candidate artifact. Offline verification replayed the parser and builder byte-for-byte for all seven packets, confirmed the capture files were copied unchanged, and checked that each row's `published_rank` is a string ordinal.

The generic catalog import path counts integer `position` values as ranked memberships. This review candidate must remain outside that path unless downstream schema and import policy explicitly support ordinal-only series without counting them as numeric ranks. It is not eligible for the core Spotify/YouTube selection or Vertex evaluation.
