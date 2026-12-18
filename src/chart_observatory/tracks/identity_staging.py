"""Offline, review-only identity staging for selected chart candidates.

This module never calls a provider or writes to the canonical catalog. It can
stage exact existing catalog links omitted from the selected roster and
normalize an already-authorized Chartmetric ``track/{type}/{id}/get-ids``
export for later human review.
"""

from __future__ import annotations

import csv
import hashlib
import json
import sqlite3
from collections import defaultdict
from pathlib import Path
from typing import Any

from chart_observatory.tracks.normalization import normalize_isrc

_PLATFORM_ALIASES = {
    "SPOTIFY": "SPOTIFY",
    "SPOTIFY_TRACK": "SPOTIFY",
    "YOUTUBE": "YOUTUBE",
    "YOUTUBE_VIDEO": "YOUTUBE",
    "YOUTUBE_MUSIC": "YOUTUBE",
    "NATIONAL_PUBLIC_PERFORMANCE": "NATIONAL_PUBLIC_PERFORMANCE",
}
_CHARTMETRIC_DOMAINS = {"spotify": "SPOTIFY", "youtube": "YOUTUBE"}
_CHARTMETRIC_ARRAYS = {"SPOTIFY": "spotify_ids", "YOUTUBE": "youtube_ids"}
_SECRET_KEY_PARTS = {
    "authorization",
    "accesstoken",
    "refreshtoken",
    "clientsecret",
    "apikey",
    "password",
    "secret",
    "token",
    "credential",
}


class IdentityStagingError(ValueError):
    """Raised when an identity staging input cannot be bound safely."""


def _json_bytes(value: Any) -> bytes:
    serialized = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return (serialized + "\n").encode("utf-8")


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _platform(value: str | None) -> str:
    raw = (value or "").strip().upper()
    return _PLATFORM_ALIASES.get(raw, raw)


def _candidate_key(platform: str | None, candidate_id: str | None) -> tuple[str, str]:
    raw_id = (candidate_id or "").strip()
    if ":" in raw_id:
        prefix, remainder = raw_id.split(":", 1)
        normalized_prefix = _platform(prefix)
        if normalized_prefix in {"SPOTIFY", "YOUTUBE"}:
            return normalized_prefix, remainder.strip()
    return _platform(platform), raw_id


def _int_or_text(value: str | None) -> int | str | None:
    raw = (value or "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        return raw


def _load_selected_memberships(
    roster_path: Path,
) -> tuple[dict[tuple[str, str], dict[str, Any]], int, str]:
    required = {
        "selection_scope",
        "country",
        "year",
        "platform",
        "position",
        "candidate_id",
        "canonical_recording_uuid",
    }
    selected: dict[tuple[str, str], dict[str, Any]] = {}
    row_count = 0
    with roster_path.open("r", encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        fields = set(reader.fieldnames or ())
        missing = required - fields
        if missing:
            raise IdentityStagingError(
                "selected roster lacks required columns: " + ", ".join(sorted(missing))
            )
        for row in reader:
            row_count += 1
            raw_id = (row.get("candidate_id") or "").strip()
            raw_platform = (row.get("platform") or "").strip()
            if not raw_id or not raw_platform:
                continue
            key = _candidate_key(raw_platform, raw_id)
            entry = selected.setdefault(
                key,
                {"raw_ids": set(), "roster_uuids": set(), "memberships": []},
            )
            entry["raw_ids"].add(raw_id)
            roster_uuid = (row.get("canonical_recording_uuid") or "").strip()
            if roster_uuid:
                entry["roster_uuids"].add(roster_uuid)
            entry["memberships"].append(
                {
                    "selection_scope": (row.get("selection_scope") or "").strip() or None,
                    "country": (row.get("country") or "").strip() or None,
                    "year": _int_or_text(row.get("year")),
                    "position": _int_or_text(row.get("position")),
                    "platform": _platform(raw_platform),
                    "candidate_id": raw_id,
                }
            )

    fingerprint_rows = []
    for (platform, native_id), entry in sorted(selected.items()):
        fingerprint_rows.append(
            {
                "platform": platform,
                "native_id": native_id,
                "roster_uuids": sorted(entry["roster_uuids"]),
                "memberships": sorted(
                    entry["memberships"],
                    key=lambda item: (
                        str(item["selection_scope"]),
                        str(item["country"]),
                        str(item["year"]),
                        str(item["position"]),
                        item["candidate_id"],
                    ),
                ),
            }
        )
    fingerprint = _sha256_bytes(_json_bytes(fingerprint_rows))
    return selected, row_count, fingerprint


def _write_idempotent_bundle(output_dir: Path, files: dict[str, bytes]) -> bool:
    """Write missing outputs; reject a same-name artifact with different bytes."""
    output_dir.mkdir(parents=True, exist_ok=True)
    destinations = {name: output_dir / name for name in files}
    for name, destination in destinations.items():
        if destination.exists() and destination.read_bytes() != files[name]:
            raise FileExistsError(f"refusing to replace different staging artifact: {destination}")

    wrote = False
    for name, destination in destinations.items():
        if destination.exists():
            continue
        temporary = destination.with_name(destination.name + ".tmp")
        if temporary.exists():
            raise FileExistsError(f"stale staging temporary exists: {temporary}")
        temporary.write_bytes(files[name])
        temporary.replace(destination)
        wrote = True
    return wrote


def stage_catalog_uuid_bridges(
    roster_path: Path,
    catalog_path: Path,
    output_dir: Path,
) -> dict[str, Any]:
    """Stage exact local item→UUID links missing from the selected roster.

    Each output line is one selected country/year/position occurrence. These
    records are explicitly unpromoted and do not certify recording identity.
    """
    selected, roster_rows, selection_fingerprint = _load_selected_memberships(roster_path)
    catalog_uri = catalog_path.resolve().as_uri() + "?mode=ro"
    connection = sqlite3.connect(catalog_uri, uri=True)
    try:
        rows = connection.execute(
            """SELECT p.platform_code, p.native_id, p.id, l.canonical_track_id
               FROM platform_items AS p
               JOIN platform_item_track_links AS l ON l.platform_item_id = p.id"""
        )
        catalog_links: dict[tuple[str, str], set[tuple[str, str]]] = defaultdict(set)
        for platform, native_id, platform_item_id, canonical_track_id in rows:
            catalog_links[_candidate_key(str(platform), str(native_id))].add(
                (str(platform_item_id), str(canonical_track_id))
            )
    finally:
        connection.close()

    records: list[dict[str, Any]] = []
    absent_ids: set[tuple[str, str]] = set()
    conflicts = 0
    roster_uuid_present = 0
    for key, entry in selected.items():
        links = catalog_links.get(key, set())
        if not links:
            continue
        if len(links) != 1:
            conflicts += 1
            continue
        platform_item_id, canonical_uuid = next(iter(links))
        roster_uuids = entry["roster_uuids"]
        if roster_uuids:
            roster_uuid_present += 1
            if roster_uuids != {canonical_uuid}:
                conflicts += 1
            continue
        absent_ids.add(key)
        for membership in entry["memberships"]:
            stable = {
                "platform": key[0],
                "native_id": key[1],
                "canonical_track_uuid": canonical_uuid,
                "selection_scope": membership["selection_scope"],
                "country": membership["country"],
                "year": membership["year"],
                "position": membership["position"],
            }
            record = {
                **stable,
                "candidate_id": membership["candidate_id"],
                "platform_item_id": platform_item_id,
                "bridge_key": _sha256_bytes(_json_bytes(stable)),
                "status": "REVIEW_ONLY_UNPROMOTED",
                "source_evidence": (
                    "exact platform_items.native_id to "
                    "platform_item_track_links.canonical_track_id"
                ),
                "roster_uuid_state": "ABSENT",
                "recording_identity_approved": False,
                "lyrics_equivalence_proven": False,
                "promotion_allowed": False,
            }
            records.append(record)

    records.sort(
        key=lambda row: (
            row["platform"],
            row["native_id"],
            str(row["country"]),
            str(row["year"]),
            str(row["position"]),
            str(row["selection_scope"]),
        )
    )
    jsonl = b"".join(_json_bytes(record) for record in records)
    summary = {
        "schema_version": "catalog-uuid-bridge-review-v1",
        "selection_source": roster_path.as_posix(),
        "selection_fingerprint": selection_fingerprint,
        "catalog_source": catalog_path.as_posix(),
        "catalog_sha256": _sha256_file(catalog_path),
        "roster_rows_streamed": roster_rows,
        "selected_distinct_ids": len(selected),
        "exact_catalog_ids_missing_roster_uuid": len(absent_ids),
        "bridged_position_occurrences": len(records),
        "position_occurrences_by_platform": dict(
            sorted(
                (platform, sum(1 for row in records if row["platform"] == platform))
                for platform in {row["platform"] for row in records}
            )
        ),
        "ids_with_existing_roster_uuid": roster_uuid_present,
        "catalog_or_roster_link_conflicts": conflicts,
        "recording_identity_approved": 0,
        "core_catalog_modified": False,
        "status": "REVIEW_ONLY_UNPROMOTED",
        "bridge_jsonl_sha256": _sha256_bytes(jsonl),
    }
    manifest = _json_bytes(summary)
    wrote = _write_idempotent_bundle(
        output_dir,
        {"bridge-occurrences.jsonl": jsonl, "manifest.json": manifest},
    )
    return {
        **summary,
        "output_dir": output_dir.as_posix(),
        "write_status": "WRITTEN" if wrote else "UNCHANGED",
    }


def _reject_secret_fields(value: Any) -> None:
    if isinstance(value, dict):
        for key, nested in value.items():
            normalized = "".join(
                character for character in str(key).casefold() if character.isalnum()
            )
            if any(part in normalized for part in _SECRET_KEY_PARTS):
                raise IdentityStagingError(
                    "Chartmetric export contains credential-like fields; remove them before import"
                )
            _reject_secret_fields(nested)
    elif isinstance(value, list):
        for nested in value:
            _reject_secret_fields(nested)


def _export_responses(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        raise IdentityStagingError("Chartmetric export must be a JSON object")
    provider = payload.get("provider")
    if provider is not None and str(provider).upper() != "CHARTMETRIC":
        raise IdentityStagingError("export provider must be CHARTMETRIC")
    version = payload.get("schema_version")
    if version is not None and version != "chartmetric-track-ids-export-v1":
        raise IdentityStagingError("unsupported Chartmetric export schema_version")
    if isinstance(payload.get("responses"), list):
        responses = payload["responses"]
    elif isinstance(payload.get("request"), dict) and isinstance(payload.get("response"), dict):
        responses = [payload]
    else:
        raise IdentityStagingError("export must contain request/response or a responses array")
    if not responses:
        raise IdentityStagingError("export contains no responses")
    if not all(isinstance(response, dict) for response in responses):
        raise IdentityStagingError("each exported response entry must be an object")
    return responses


def _domain_ids(value: Any, field: str) -> set[str]:
    if value is None:
        return set()
    if not isinstance(value, list) or any(
        not isinstance(item, str) or not item.strip() for item in value
    ):
        raise IdentityStagingError(f"Chartmetric field {field} must be a string array or null")
    return {item.strip() for item in value}


def _parse_export_entry(
    entry: dict[str, Any],
    selected: dict[tuple[str, str], dict[str, Any]],
) -> dict[str, Any]:
    request = entry.get("request")
    response = entry.get("response")
    if not isinstance(request, dict) or not isinstance(response, dict):
        raise IdentityStagingError("each response entry needs request and response objects")
    request_type = str(request.get("type", "")).casefold().strip()
    if request_type not in _CHARTMETRIC_DOMAINS:
        raise IdentityStagingError("only selected Spotify or YouTube IDs can be imported")
    raw_id = request.get("id")
    if not isinstance(raw_id, str) or not raw_id.strip():
        raise IdentityStagingError("request.id must be a non-empty native ID")
    platform = _CHARTMETRIC_DOMAINS[request_type]
    key = _candidate_key(platform, raw_id)
    if key not in selected:
        raise IdentityStagingError(
            "Chartmetric request ID is not present in the selected top-N roster"
        )
    if key[0] != platform:
        raise IdentityStagingError("request.type does not match the selected roster platform")
    response_bytes = _json_bytes(response)
    obj = response.get("obj")
    if not isinstance(obj, list):
        raise IdentityStagingError("Chartmetric response obj must be an array")
    parsed_rows: list[dict[str, Any]] = []
    reasons: set[str] = set()
    if not obj:
        reasons.add("NO_RESULTS")
    for row in obj:
        if not isinstance(row, dict):
            reasons.add("MALFORMED_RESULT_ROW")
            continue
        try:
            raw_spotify_ids = row.get("spotify_ids")
            raw_youtube_ids = row.get("youtube_ids")
            spotify_ids = _domain_ids(raw_spotify_ids, "spotify_ids")
            youtube_ids = _domain_ids(raw_youtube_ids, "youtube_ids")
        except IdentityStagingError:
            reasons.add("MALFORMED_ID_ARRAY")
            continue
        echo_ids = spotify_ids if platform == "SPOTIFY" else youtube_ids
        if key[1] not in echo_ids:
            reasons.add("INPUT_ID_NOT_ECHOED")
        raw_isrc = row.get("isrc")
        normalized_isrc: str | None = None
        if raw_isrc is None:
            reasons.add("NULL_ISRC")
        elif not isinstance(raw_isrc, str):
            reasons.add("INVALID_ISRC_TYPE")
        else:
            try:
                normalized_isrc = normalize_isrc(raw_isrc)
            except ValueError:
                reasons.add("INVALID_ISRC")
        parsed_rows.append(
            {
                "isrc": normalized_isrc,
                "spotify_ids": spotify_ids,
                "youtube_ids": youtube_ids,
                "null_domain_fields": sorted(
                    field
                    for field, raw_value in (
                        ("spotify_ids", raw_spotify_ids),
                        ("youtube_ids", raw_youtube_ids),
                    )
                    if raw_value is None
                ),
            }
        )
    isrcs = {row["isrc"] for row in parsed_rows if row["isrc"]}
    if len(isrcs) > 1:
        reasons.add("MULTIPLE_ISRC_FOR_INPUT")
    return {
        "input_key": key,
        "input_platform": platform,
        "input_id": key[1],
        "request_type": request_type,
        "memberships": selected[key]["memberships"],
        "response_sha256": _sha256_bytes(response_bytes),
        "response_rows": len(obj),
        "parsed_rows": parsed_rows,
        "reasons": reasons,
        "isrcs": isrcs,
    }


def import_chartmetric_track_ids_export(
    input_path: Path,
    roster_path: Path,
    output_root: Path,
) -> dict[str, Any]:
    """Normalize an already-authorized Chartmetric export into review staging.

    The function performs no network calls and never writes to the catalog.
    Only returned IDs that also occur in the selected roster are retained.
    """
    raw_input = input_path.read_bytes()
    try:
        payload = json.loads(raw_input)
    except json.JSONDecodeError as error:
        raise IdentityStagingError("Chartmetric export is not valid JSON") from error
    _reject_secret_fields(payload)
    entries = _export_responses(payload)
    selected, roster_rows, selection_fingerprint = _load_selected_memberships(roster_path)
    parsed = [_parse_export_entry(entry, selected) for entry in entries]

    input_isrcs: dict[tuple[str, str], set[str]] = defaultdict(set)
    for result in parsed:
        input_isrcs[result["input_key"]].update(result["isrcs"])
    isrc_conflict_inputs = {key for key, values in input_isrcs.items() if len(values) > 1}

    candidate_isrcs: dict[tuple[str, str], set[str]] = defaultdict(set)
    for result in parsed:
        if result["reasons"] or result["input_key"] in isrc_conflict_inputs:
            continue
        if len(result["isrcs"]) != 1:
            continue
        isrc = next(iter(result["isrcs"]))
        candidate_isrcs[result["input_key"]].add(isrc)
        for row in result["parsed_rows"]:
            for candidate_id in row["spotify_ids"]:
                key = ("SPOTIFY", candidate_id)
                if key in selected:
                    candidate_isrcs[key].add(isrc)
            for candidate_id in row["youtube_ids"]:
                key = ("YOUTUBE", candidate_id)
                if key in selected:
                    candidate_isrcs[key].add(isrc)
    conflicting_candidate_ids = {key for key, values in candidate_isrcs.items() if len(values) > 1}

    output_records: list[dict[str, Any]] = []
    blocked_records = 0
    null_isrc_records = 0
    input_conflict_records = 0
    candidate_conflict_records = 0
    unselected_returned_ids = 0
    for result in parsed:
        key = result["input_key"]
        reasons = set(result["reasons"])
        returned_selected_keys = set()
        for parsed_row in result["parsed_rows"]:
            returned_selected_keys.update(
                ("SPOTIFY", value)
                for value in parsed_row["spotify_ids"]
                if ("SPOTIFY", value) in selected
            )
            returned_selected_keys.update(
                ("YOUTUBE", value)
                for value in parsed_row["youtube_ids"]
                if ("YOUTUBE", value) in selected
            )
        if key in isrc_conflict_inputs:
            reasons.add("SELECTED_INPUT_HAS_CONFLICTING_ISRC_VALUES")
            input_conflict_records += 1
        if returned_selected_keys & conflicting_candidate_ids:
            reasons.add("RETURNED_SELECTED_ID_HAS_CONFLICTING_ISRC_VALUES")
            candidate_conflict_records += 1

        isrc_values = result["isrcs"]
        if "NULL_ISRC" in reasons:
            null_isrc_records += 1
        if not reasons and len(isrc_values) == 1:
            isrc = next(iter(isrc_values))
            spotify_ids = set()
            youtube_ids = set()
            all_spotify: set[str] = set()
            all_youtube: set[str] = set()
            null_domain_fields: set[str] = set()
            for row in result["parsed_rows"]:
                all_spotify.update(row["spotify_ids"])
                all_youtube.update(row["youtube_ids"])
                null_domain_fields.update(row["null_domain_fields"])
            spotify_ids = {value for value in all_spotify if ("SPOTIFY", value) in selected}
            youtube_ids = {value for value in all_youtube if ("YOUTUBE", value) in selected}
            unselected_returned_ids += len(all_spotify - spotify_ids) + len(
                all_youtube - youtube_ids
            )
            groups = defaultdict(list)
            for platform, values in (("SPOTIFY", spotify_ids), ("YOUTUBE", youtube_ids)):
                for value in values:
                    groups[platform].append(
                        {
                            "id": value,
                            "membership_occurrences": len(
                                selected[(platform, value)]["memberships"]
                            ),
                            "memberships": sorted(
                                selected[(platform, value)]["memberships"],
                                key=lambda item: (
                                    str(item["country"]),
                                    str(item["year"]),
                                    str(item["position"]),
                                ),
                            ),
                        }
                    )
            output_records.append(
                {
                    "source": "CHARTMETRIC_TRACK_GET_IDS",
                    "source_endpoint": "/api/track/{type}/{id}/get-ids",
                    "input_platform": result["input_platform"],
                    "input_id": result["input_id"],
                    "input_membership_occurrences": len(result["memberships"]),
                    "input_memberships": result["memberships"],
                    "isrc": isrc,
                    "selected_candidate_ids": {
                        "SPOTIFY": sorted(spotify_ids),
                        "YOUTUBE": sorted(youtube_ids),
                    },
                    "null_domain_fields": sorted(null_domain_fields),
                    "selected_candidate_memberships": {
                        platform: sorted(values, key=lambda item: item["id"])
                        for platform, values in sorted(groups.items())
                    },
                    "unselected_returned_id_count": len(all_spotify - spotify_ids)
                    + len(all_youtube - youtube_ids),
                    "multiple_selected_youtube_ids": len(youtube_ids) > 1,
                    "lyrics_equivalence_proven": False,
                    "edition_or_duration_verified": False,
                    "recording_identity_approved": False,
                    "promotion_allowed": False,
                    "status": "REVIEW_ONLY_CROSSWALK",
                    "response_sha256": result["response_sha256"],
                }
            )
        else:
            blocked_records += 1
            output_records.append(
                {
                    "source": "CHARTMETRIC_TRACK_GET_IDS",
                    "input_platform": result["input_platform"],
                    "input_id": result["input_id"],
                    "input_membership_occurrences": len(result["memberships"]),
                    "input_memberships": result["memberships"],
                    "response_rows": result["response_rows"],
                    "response_sha256": result["response_sha256"],
                    "status": "BLOCKED",
                    "block_reasons": sorted(reasons or {"NO_UNIQUE_ISRC"}),
                    "recording_identity_approved": False,
                    "promotion_allowed": False,
                }
            )

    output_records.sort(
        key=lambda row: (
            row["input_platform"],
            row["input_id"],
            row.get("isrc") or "",
            row["response_sha256"],
        )
    )
    jsonl = b"".join(_json_bytes(row) for row in output_records)
    export_sha256 = _sha256_bytes(raw_input)
    content_key = _sha256_bytes((export_sha256 + selection_fingerprint).encode("ascii"))[:16]
    output_dir = output_root / f"chartmetric-track-ids-{content_key}"
    summary = {
        "schema_version": "chartmetric-track-id-review-v1",
        "input_export_sha256": export_sha256,
        "selection_fingerprint": selection_fingerprint,
        "selection_source": roster_path.as_posix(),
        "input_source": input_path.name,
        "roster_rows_streamed": roster_rows,
        "request_count": len(parsed),
        "review_only_records": sum(
            row["status"] == "REVIEW_ONLY_CROSSWALK" for row in output_records
        ),
        "blocked_records": blocked_records,
        "null_isrc_records": null_isrc_records,
        "conflicting_input_isrc_records": input_conflict_records,
        "conflicting_selected_id_records": candidate_conflict_records,
        "unselected_returned_id_count": unselected_returned_ids,
        "new_canonical_links": 0,
        "recording_identity_approved": 0,
        "lyrics_equivalence_proven": 0,
        "vertex_ready": 0,
        "network_calls": 0,
        "canonical_catalog_modified": False,
        "records_sha256": _sha256_bytes(jsonl),
    }
    manifest = _json_bytes(summary)
    wrote = _write_idempotent_bundle(
        output_dir,
        {"review-only-mappings.jsonl": jsonl, "manifest.json": manifest},
    )
    return {
        **summary,
        "output_dir": output_dir.as_posix(),
        "write_status": "WRITTEN" if wrote else "UNCHANGED",
    }
