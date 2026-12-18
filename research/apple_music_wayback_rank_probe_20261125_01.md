# Apple Music / Wayback probe — 2026-11-25

Status: isolated review staging; no active index or database mutation.

## Missing cells recovered from local project state

The local Apple annual-gap plan has 30 cells originally absent from its v55 baseline. Comparing that plan with the current active index (v57 snapshot, SHA-256 `36fa8420083d8db0d3c7f45acae117f462da1d6a68675eea583dd2a3d1be482d`) leaves 7 still absent; 23 are already present. The current missing cells are: TW/2018, PT/2018, NO/2018, FI/2018, SE/2018, DK/2018, IE/2018.

## Tested cell: Taiwan / 2018

- Official source: [Apple Music — Top 100 Songs 2018: Taiwan](https://music.apple.com/tw/playlist/top-100-songs-2018-taiwan/pl.7f72ba79fb314131b69a25872abf607d?l=en-GB)
- Local captured body: `data/runtime/apple-music-playlist-order-v59-review-20261124-01/APPLE_MUSIC_TOP_SONGS_TW_2018/source-page.html` (SHA-256 `99824619bc3f60d56a5c897fef89185980c690ab8ed3f42163a302c2ca3a2801`), retrieved 2026-11-24T09:48:54.807772+00:00.
- Declared depth: 100; observed useful ordered rows: 100 (positions 1–100).
- Unique Apple song IDs inside this staged series: 100. This stage adds 0 tracks to the 150k core selection.
- Local verifier: `verified=True`, parser replay byte-exact `True`, network requests `0`, catalog mutation `False`.
- Ordering: Apple playlist order only; 0 numeric publisher-rank rows. Numeric rank interpretation was rejected because the captured page has no `rankingText` labels.
- Period: reporting year 2018 from the playlist title; exact start/end and strict calendar-year binding remain unknown.

## Wayback result and limits

The Wayback CDX lookup URL was inaccessible through the web retrieval tool. This does not establish that no Wayback snapshot exists. I did not retry the endpoint outside the project HTTP scheduler. The accepted evidence here is the local original Apple source capture, not Wayback.

Unknown: exact reporting window, rank metric, ties/gaps, and publisher rank labels. The active provider index reports `unique_song_count_not_computed=true`; its 49,268 memberships are not a global unique-song count.

## Isolated staging

- Metadata rows: `data/runtime/apple-music-wayback-review-20261125-01/TW2018-review/rankings.jsonl`
- Review: `data/runtime/apple-music-wayback-review-20261125-01/TW2018-review/source-review.json`
- Manifest SHA-256 sidecar: `data/runtime/apple-music-wayback-review-20261125-01/TW2018-review/manifest.sha256`
- No lyrics or secrets copied; no active manifest, provider index, database, or core selection changed.
