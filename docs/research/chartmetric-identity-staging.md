# Chartmetric identity staging

These commands stage review-only identifiers offline. They do not contact Chartmetric, write the canonical catalog, promote recording identities, or establish that two platform items share lyrics.

## Stage existing local UUID bridges

From the repository root:

```powershell
chart-observatory sources identity stage-roster-uuid-bridges
```

The default command reads the selected membership roster and `data/runtime/mgd.sqlite3` in read-only mode. It writes one staging row per selected country/year/position occurrence to:

`data/runtime/recovery-run-20261125/coordinator/catalog-uuid-bridge-staging-20261125-01/`

The output carries the exact native platform ID, local platform-item ID, linked UUID, source position, and a review-only status. An identical rerun leaves the output unchanged. Different content under the same output names is rejected rather than overwritten.

## Import an authorized `get-ids` export

The official [Chartmetric Get Cross-Platform IDs endpoint](https://apidocs.chartmetric.com/reference/tag/track/get/api/track/type/id/get-ids) requires authorization. This importer accepts a previously authorized JSON response/export; it performs no authentication or network request.

The export wrapper binds each response to the native input ID that was queried:

```json
{
  "schema_version": "chartmetric-track-ids-export-v1",
  "provider": "CHARTMETRIC",
  "responses": [
    {
      "request": {"type": "spotify", "id": "sp-1"},
      "response": {
        "obj": [
          {
            "isrc": "USABC2400001",
            "spotify_ids": ["sp-1"],
            "youtube_ids": ["yt-1", "yt-2"]
          }
        ]
      }
    }
  ]
}
```

Run:

```powershell
chart-observatory sources chartmetric import-track-ids-export `
  --input-path data/runtime/chartmetric-authorized-export.json `
  --roster data/runtime/recovery-run-20261124/coordinator/selected-membership-review-roster-v10.csv
```

Only `spotify` and `youtube` request types are accepted, and every request ID must occur in the selected top-N roster. The importer retains only returned Spotify/YouTube IDs that also occur in that roster; it counts but omits returned IDs outside the selection. It rejects credential-like fields in the export and never persists the raw response body.

Null ISRCs, invalid ISRCs, missing input-ID echoes, malformed ID arrays, and conflicting ISRC claims are blocked. Null domain arrays yield no candidate for that domain. Multiple YouTube IDs remain separate review candidates; the output explicitly keeps `lyrics_equivalence_proven`, `edition_or_duration_verified`, and `promotion_allowed` false. No output is a canonical UUID link.
