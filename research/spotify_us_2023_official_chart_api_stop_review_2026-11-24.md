# Spotify US/2023 official chart API stop review (2026-11-24)

## Result

No ranked positions were verified. The existing US/2023 population still has 360 selected Spotify rows at ranks 1–360, but those rows are not authenticated by Spotify's annual chart source. The single unauthenticated first-party API request returned HTTP 401 with an empty body. The capture is preserved and the source investigation stopped; no retry, browser fallback, alternate endpoint, or credential flow was used.

## First-party route evidence

The public route `https://charts.spotify.com/charts/view/regional-us-yearly/2023` was previously captured once. Its saved HTML SHA-256 is `1981d389abbcfb35dfdc91c0c1d2a20e00f6e7a9fdc215e9d397cc625b4f9a41`. It references Spotify's route-specific frontend chunk on `mrkt-web.scdn.co`.

That one chunk was captured through the shared `PacedHTTP` scheduler, with redirects disabled and one attempt. Its capture plan SHA-256 is `a062f57ea05304b3951950b69c95571f26d3aaf9f317f60798d9cc1676afc347`; body SHA-256 is `8c1dec3303232e94fbdbd49b2f575d2a9613f804844dcd1289c91fe7fb19dd2a`; bundle manifest SHA-256 is `d45c59a5090fb19122c4e113cf94a4f818717253089e82cb2adee234163cdf4c`.

Offline inspection of that exact JavaScript bundle found the official charts frontend's request base `https://charts-spotify-com-service.spotify.com/auth/v0/charts/` and route binding `${alias}/${date}`. The public route binds these values to `regional-us-yearly` and `2023`; no endpoint enumeration was used.

## Frozen request and response

Before the API request, the sole URL and one-attempt policy were frozen in `data/runtime/spotify-us-2023-primary-chart-api-20261124-01/capture-plan.json`, SHA-256 `d1a3c74020e26145ca6c7f341ec3d6b3d8614387fb4ad3abf35b518c93c21b17`. The planned endpoint was `https://charts-spotify-com-service.spotify.com/auth/v0/charts/regional-us-yearly/2023`.

The shared `PacedHTTP` scheduler recorded one request event and HTTP 401. The response body was empty (SHA-256 `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`); the capture manifest SHA-256 is `a23b7f263216e46a8ced1ebe09bfda4547d755b70880278f8d0e4f5f398a893d`. The progress receipt sets `stop_reason` to `http_status:401`. No catalog, selection, or Vertex data was changed.

## Evidence paths

- Frozen one-request plan and response bundle: `data/runtime/spotify-us-2023-primary-chart-api-20261124-01/`
- Captured first-party route chunk and plan: `data/runtime/spotify-us-2023-route-script-probe-20261124-01/`
- Earlier route-shell assessment: `spotify_us_2023_primary_source_review_2026-11-24.md`

The next valid step requires an authorized, first-party source response that explicitly supplies track identities and ranks for US/2023. The current 401 response supports no rank assignment.
