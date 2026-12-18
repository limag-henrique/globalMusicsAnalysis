"""Build an offline, review-only Vertex package from exact UUID bindings.

The builder validates the complete source package and request map, rechecks each
selected candidate against an immutable SQLite identity snapshot, and copies the
selected request lines byte for byte. It never opens a provider or database
service and never authorizes Vertex readiness or dispatch.

Example::

    python scripts/build_vertex_uuid_bound_partial_package.py \
      --source-package data/runtime/vertex-response-format-20261123-03 \
      --request-map data/runtime/vertex-response-format-20261123-03/request-map.jsonl \
      --uuid-overlay data/runtime/vertex-uuid-binding-review-20261124-01/uuid-binding-review.jsonl \
      --identity-sqlite data/runtime/mgd.sqlite3 \
      --output-dir data/runtime/vertex-partial-review-only-20261124-02
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from plan_vertex_request_shards import (
    canonical_request_sha256,
    embedded_request_payload,
    load_request_map,
    plan_shards,
)

MAX_EVALUATIONS = 150_000
MAX_INPUT_BYTES = 950_000_000
REQUEST_ID_PATTERN = re.compile(r"^[0-9a-f]{64}$")
BOUND_STATUS = "BOUND_EXACT_REVIEW_ONLY"
UNBOUND_STATUS = "UNBOUND_NO_EXACT_UUID_LINK"
AMBIGUOUS_STATUS = "AMBIGUOUS_EXACT_MATCHES_FAIL_CLOSED"


class PackageBuildError(ValueError):
    """Raised when an input package cannot be safely bound and subsetted."""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise PackageBuildError(message)


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _json_bytes(value: dict[str, Any]) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def _read_json(path: Path, message: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PackageBuildError(message) from exc
    if not isinstance(value, dict):
        raise PackageBuildError(message)
    return value


def _load_package_inputs(
    source_package: Path,
    request_map_path: Path,
) -> tuple[dict[str, Any], dict[int, dict[str, Any]], dict[str, Any]]:
    _require(source_package.is_dir(), "source package directory is missing")
    package_manifest_path = source_package / "manifest.json"
    package_sidecar_path = source_package / "manifest.sha256"
    package_report_path = source_package / "report.json"
    request_path = source_package / "vertex-requests.jsonl"

    try:
        manifest_raw = package_manifest_path.read_bytes()
        sidecar_parts = package_sidecar_path.read_text(encoding="ascii").split()
    except OSError as exc:
        raise PackageBuildError("source package manifest or sidecar is missing") from exc
    manifest_sha256 = _sha256_bytes(manifest_raw)
    _require(
        bool(sidecar_parts) and sidecar_parts[0] == manifest_sha256,
        "source package manifest sidecar does not match",
    )
    try:
        package_manifest = json.loads(manifest_raw)
    except json.JSONDecodeError as exc:
        raise PackageBuildError("source package manifest is invalid JSON") from exc
    _require(isinstance(package_manifest, dict), "source package manifest is invalid")
    _require(request_path.is_file(), "source Vertex request file is missing")
    _require(request_map_path.is_file(), "source request map is missing")

    artifacts = package_manifest.get("artifacts", {})
    request_artifact = artifacts.get("vertex-requests.jsonl", {})
    map_artifact = artifacts.get("request-map.jsonl", {})
    report_artifact = artifacts.get("report.json", {})
    _require(
        package_manifest.get("request_mapping_valid") is True,
        "source package does not declare a valid request mapping",
    )
    _require(
        request_path.stat().st_size == request_artifact.get("bytes"),
        "source request byte count differs from the package manifest",
    )
    _require(
        request_map_path.stat().st_size == map_artifact.get("bytes"),
        "source request-map byte count differs from the package manifest",
    )
    _require(package_report_path.is_file(), "source package report is missing")
    _require(
        package_report_path.stat().st_size == report_artifact.get("bytes")
        and _sha256_file(package_report_path) == report_artifact.get("sha256"),
        "source package report hash differs from the package manifest",
    )
    package_report = _read_json(package_report_path, "source package report is invalid")
    _require(
        package_report.get("request_mapping_valid") is True,
        "source package report does not confirm request mapping",
    )

    try:
        request_map, map_info = load_request_map(request_map_path)
    except (OSError, ValueError) as exc:
        raise PackageBuildError("source request map failed structural validation") from exc
    _require(
        map_info["sha256"] == map_artifact.get("sha256")
        and map_info["bytes"] == map_artifact.get("bytes"),
        "source request-map hash differs from the package manifest",
    )
    _require(
        package_manifest.get("request_count") == map_info["records"]
        and package_report.get("request_count") == map_info["records"],
        "source request count differs across package artifacts",
    )
    return package_manifest, request_map, map_info


def _load_overlay(
    overlay_path: Path,
    overlay_manifest_path: Path,
    *,
    source_map_sha256: str,
    identity_sha256: str,
    source_map: dict[int, dict[str, Any]],
) -> tuple[dict[str, dict[str, Any]], dict[str, Any], str, int]:
    _require(overlay_path.is_file(), "UUID binding overlay is missing")
    overlay_manifest = _read_json(
        overlay_manifest_path, "UUID binding overlay manifest is missing or invalid"
    )
    overlay_sha256 = _sha256_file(overlay_path)
    artifact = overlay_manifest.get("artifact", {})
    _require(
        artifact.get("sha256") == overlay_sha256
        and artifact.get("bytes") == overlay_path.stat().st_size,
        "UUID binding overlay hash differs from its manifest",
    )
    _require(
        artifact.get("path") == overlay_path.name,
        "UUID binding overlay manifest names a different artifact",
    )
    inputs = overlay_manifest.get("inputs", {})
    request_map_input = inputs.get("request_map", {})
    identity_input = inputs.get("canonical_identity_snapshot", {})
    _require(
        request_map_input.get("sha256") == source_map_sha256,
        "UUID binding overlay was built from a different request map",
    )
    _require(
        identity_input.get("sha256") == identity_sha256,
        "UUID binding overlay was built from a different identity snapshot",
    )

    source_by_request = {row["request_id"]: row for row in source_map.values()}
    overlay_by_request: dict[str, dict[str, Any]] = {}
    seen_candidates: set[str] = set()
    seen_uuids: set[UUID] = set()
    bound_count = 0
    unbound_count = 0
    ambiguous_count = 0
    overlay_record_count = 0
    try:
        with overlay_path.open("r", encoding="utf-8") as source:
            for line in source:
                overlay_record_count += 1
                row = json.loads(line)
                _require(isinstance(row, dict), "UUID binding overlay row is invalid")
                request_id = row.get("request_id")
                candidate_id = row.get("candidate_id")
                status = row.get("binding_status")
                _require(
                    isinstance(request_id, str)
                    and REQUEST_ID_PATTERN.fullmatch(request_id) is not None
                    and isinstance(candidate_id, str)
                    and bool(candidate_id),
                    "UUID binding overlay identity is invalid",
                )
                _require(
                    request_id not in overlay_by_request and candidate_id not in seen_candidates,
                    "UUID binding overlay contains duplicate identities",
                )
                source_row = source_by_request.get(request_id)
                _require(
                    source_row is not None and source_row.get("candidate_id") == candidate_id,
                    "UUID binding overlay identity differs from the request map",
                )
                if status == BOUND_STATUS:
                    canonical_id = row.get("canonical_track_id")
                    _require(
                        isinstance(canonical_id, str),
                        "bound overlay row has no canonical UUID",
                    )
                    try:
                        canonical_uuid = UUID(canonical_id)
                    except (TypeError, ValueError) as exc:
                        raise PackageBuildError(
                            "bound overlay row contains an invalid canonical UUID"
                        ) from exc
                    _require(
                        canonical_uuid not in seen_uuids,
                        "multiple candidates bind to the same canonical UUID",
                    )
                    seen_uuids.add(canonical_uuid)
                    bound_count += 1
                elif status == UNBOUND_STATUS:
                    _require(
                        row.get("canonical_track_id") is None,
                        "unbound overlay row unexpectedly contains a UUID",
                    )
                    unbound_count += 1
                elif status == AMBIGUOUS_STATUS:
                    _require(
                        row.get("canonical_track_id") is None,
                        "ambiguous overlay row unexpectedly contains a UUID",
                    )
                    ambiguous_count += 1
                else:
                    raise PackageBuildError("UUID binding overlay has an unknown status")
                overlay_by_request[request_id] = row
                seen_candidates.add(candidate_id)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PackageBuildError("UUID binding overlay could not be parsed") from exc

    _require(bool(overlay_by_request), "UUID binding overlay contains no rows")
    _require(
        overlay_record_count == artifact.get("records"),
        "UUID binding overlay record count differs from its manifest",
    )
    declared_counts = overlay_manifest.get("counts", {})
    if "request_pairs" in declared_counts:
        _require(
            declared_counts["request_pairs"] == len(overlay_by_request),
            "UUID binding overlay count differs from its manifest",
        )
    if "bound_to_unique_canonical_uuid" in declared_counts:
        _require(
            declared_counts["bound_to_unique_canonical_uuid"] == bound_count,
            "UUID binding overlay bound count differs from its manifest",
        )
    if "unbound" in declared_counts:
        _require(
            declared_counts["unbound"] == unbound_count,
            "UUID binding overlay unbound count differs from its manifest",
        )
    if "ambiguous_fail_closed" in declared_counts:
        _require(
            declared_counts["ambiguous_fail_closed"] == ambiguous_count,
            "UUID binding overlay ambiguous count differs from its manifest",
        )
    _require(bound_count > 0, "UUID binding overlay has no exact unique bindings")
    _require(bound_count <= MAX_EVALUATIONS, "selected request count exceeds the project cap")
    _require(
        len(seen_uuids) == bound_count,
        "bound request rows do not resolve to distinct canonical UUIDs",
    )
    return overlay_by_request, overlay_manifest, overlay_sha256, bound_count


def _verify_identity_snapshot(
    identity_sqlite: Path,
    overlay: dict[str, dict[str, Any]],
) -> tuple[str, dict[str, list[tuple[str, str | None]]], int]:
    _require(not identity_sqlite.is_symlink(), "identity SQLite snapshot cannot be a symlink")
    _require(identity_sqlite.is_file(), "identity SQLite snapshot is missing")
    sidecars = [
        identity_sqlite.with_name(identity_sqlite.name + suffix)
        for suffix in ("-wal", "-shm", "-journal")
    ]
    _require(
        not any(sidecar.exists() or sidecar.is_symlink() for sidecar in sidecars),
        "identity SQLite snapshot has WAL/SHM/journal sidecars; freeze a consistent snapshot first",
    )
    identity_sha256 = _sha256_file(identity_sqlite)
    uri = identity_sqlite.resolve().as_uri() + "?mode=ro&immutable=1"
    try:
        connection = sqlite3.connect(uri, uri=True)
    except sqlite3.Error as exc:
        raise PackageBuildError("identity SQLite snapshot could not be opened read-only") from exc
    try:
        canonical_ids = {row[0] for row in connection.execute("SELECT id FROM canonical_tracks")}
        exact_items: dict[str, list[tuple[str, str | None]]] = {}
        for platform_code, native_id, item_id, canonical_track_id in connection.execute(
            """
            SELECT p.platform_code, p.native_id, p.id, l.canonical_track_id
            FROM platform_items AS p
            LEFT JOIN platform_item_track_links AS l ON l.platform_item_id = p.id
            """
        ):
            key = f"{platform_code}:{native_id}"
            exact_items.setdefault(key, []).append((item_id, canonical_track_id))
    except sqlite3.Error as exc:
        raise PackageBuildError(
            "identity SQLite lacks the required canonical track-link schema"
        ) from exc
    finally:
        connection.close()

    bound_rows = [row for row in overlay.values() if row["binding_status"] == BOUND_STATUS]
    for binding in bound_rows:
        candidate_id = binding["candidate_id"]
        _require(":" in candidate_id, "bound candidate ID has no platform namespace")
        rows = exact_items.get(candidate_id, [])
        _require(
            len(rows) == 1 and rows[0][1] is not None,
            "bound candidate does not have exactly one linked catalog row",
        )
        canonical_track_id = rows[0][1]
        _require(
            canonical_track_id == binding["canonical_track_id"],
            "overlay UUID differs from the exact SQLite link",
        )
        _require(
            canonical_track_id in canonical_ids,
            "SQLite link points to a missing canonical track",
        )
        try:
            UUID(canonical_track_id)
        except (TypeError, ValueError) as exc:
            raise PackageBuildError("SQLite canonical track ID is not a UUID") from exc
    _require(
        _sha256_file(identity_sqlite) == identity_sha256,
        "identity SQLite snapshot changed during UUID verification",
    )
    _require(
        not any(sidecar.exists() or sidecar.is_symlink() for sidecar in sidecars),
        "identity SQLite acquired WAL/SHM/journal sidecars during UUID verification",
    )
    return identity_sha256, exact_items, len(canonical_ids)


def _verify_generation_config(request: dict[str, Any]) -> None:
    generation = request.get("generationConfig")
    _require(isinstance(generation, dict), "source request has no generation config")
    _require(
        not ({"responseJsonSchema", "responseSchema", "responseMimeType"} & generation.keys()),
        "source request uses deprecated response-format fields",
    )
    formats = generation.get("responseFormat")
    _require(
        isinstance(formats, list)
        and len(formats) == 1
        and isinstance(formats[0], dict)
        and isinstance(formats[0].get("text"), dict)
        and formats[0]["text"].get("mimeType") == "application/json"
        and isinstance(formats[0]["text"].get("schema"), dict),
        "source request response format is invalid",
    )


def build_package(
    *,
    source_package: Path,
    request_map_path: Path,
    uuid_overlay_path: Path,
    identity_sqlite: Path,
    output_dir: Path,
    uuid_overlay_manifest_path: Path | None = None,
) -> dict[str, Any]:
    root = Path(__file__).resolve().parents[1]
    runtime_root = (root / "data/runtime").resolve()
    source_package = source_package.resolve()
    request_map_path = request_map_path.resolve()
    uuid_overlay_path = uuid_overlay_path.resolve()
    identity_sqlite = identity_sqlite.resolve()
    output_dir = output_dir.resolve()
    overlay_manifest_path = (
        uuid_overlay_manifest_path.resolve()
        if uuid_overlay_manifest_path is not None
        else uuid_overlay_path.parent / "manifest.json"
    )

    _require(
        output_dir.is_relative_to(runtime_root),
        "output directory must be under data/runtime",
    )
    _require(output_dir.parent.is_dir(), "output parent directory must already exist")
    _require(not output_dir.exists(), "refusing to overwrite an existing output directory")

    package_manifest, source_map, map_info = _load_package_inputs(source_package, request_map_path)
    package_manifest_path = source_package / "manifest.json"
    package_report_path = source_package / "report.json"
    source_request_path = source_package / "vertex-requests.jsonl"
    package_manifest_sha256 = _sha256_file(package_manifest_path)
    package_report_sha256 = _sha256_file(package_report_path)
    package_manifest_sidecar_sha256 = _sha256_file(source_package / "manifest.sha256")

    identity_sha256 = _sha256_file(identity_sqlite)
    overlay, overlay_manifest, overlay_sha256, selected_count = _load_overlay(
        uuid_overlay_path,
        overlay_manifest_path,
        source_map_sha256=map_info["sha256"],
        identity_sha256=identity_sha256,
        source_map=source_map,
    )
    verified_identity_sha256, _, canonical_track_count = _verify_identity_snapshot(
        identity_sqlite, overlay
    )
    _require(
        identity_sha256 == verified_identity_sha256,
        "identity SQLite snapshot changed while opening",
    )
    _require(selected_count <= canonical_track_count, "selected UUID count exceeds catalog")

    source_map_by_request = {row["request_id"]: row for row in source_map.values()}
    selected_by_request = {
        request_id: row
        for request_id, row in overlay.items()
        if row["binding_status"] == BOUND_STATUS
    }
    _require(
        all(request_id in source_map_by_request for request_id in selected_by_request),
        "a bound overlay request is missing from the source map",
    )
    source_unbound_count = sum(row["binding_status"] == UNBOUND_STATUS for row in overlay.values())
    source_ambiguous_count = sum(
        row["binding_status"] == AMBIGUOUS_STATUS for row in overlay.values()
    )

    _require(source_request_path.is_file(), "source Vertex request file is missing")
    source_digest = hashlib.sha256()
    source_bytes = 0
    source_request_count = 0
    seen_request_ids: set[str] = set()
    selected_request_ids: set[str] = set()
    selected_uuids: set[UUID] = set()
    output_request_digest = hashlib.sha256()
    output_map_digest = hashlib.sha256()
    output_request_bytes = 0
    output_map_bytes = 0
    package_manifest_output: dict[str, Any]

    with tempfile.TemporaryDirectory(
        prefix=f".{output_dir.name}.pending-", dir=output_dir.parent
    ) as staging_name:
        staging = Path(staging_name)
        staged_requests = staging / "vertex-requests.jsonl"
        staged_map = staging / "request-map.jsonl"
        with (
            source_request_path.open("rb") as source,
            staged_requests.open("xb") as request_output,
            staged_map.open("xb") as map_output,
        ):
            for raw_line in source:
                source_request_count += 1
                source_digest.update(raw_line)
                source_bytes += len(raw_line)
                _require(bool(raw_line.strip()), "source request contains a blank line")
                try:
                    envelope = json.loads(raw_line)
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise PackageBuildError("source request JSON is invalid") from exc
                _require(
                    isinstance(envelope, dict)
                    and set(envelope) == {"request"}
                    and isinstance(envelope.get("request"), dict),
                    "source request envelope is invalid",
                )
                request = envelope["request"]
                payload = embedded_request_payload(request)
                _require(payload is not None, "source request ID is missing or ambiguous")
                request_id = payload.get("request_id")
                _require(
                    isinstance(request_id, str)
                    and REQUEST_ID_PATTERN.fullmatch(request_id) is not None,
                    "source request ID is invalid",
                )
                _require(request_id not in seen_request_ids, "source request ID is duplicated")
                seen_request_ids.add(request_id)

                source_index = source_request_count
                map_row = source_map.get(source_index)
                _require(map_row is not None, "source request map row is missing")
                _require(
                    map_row.get("request_id") == request_id,
                    "source request ID differs from the map",
                )
                _require(
                    map_row.get("modernized_request_sha256") == canonical_request_sha256(request),
                    "source request hash differs from the map",
                )
                _require(
                    map_row.get("model_input_sha256") == canonical_request_sha256(payload),
                    "source model input hash differs from the map",
                )
                _verify_generation_config(request)

                binding = selected_by_request.get(request_id)
                if binding is None:
                    continue
                _require(
                    binding["candidate_id"] == map_row.get("candidate_id"),
                    "bound candidate ID differs from the source request map",
                )
                canonical_track_id = binding["canonical_track_id"]
                canonical_uuid = UUID(canonical_track_id)
                _require(
                    canonical_uuid not in selected_uuids,
                    "selected candidates contain a duplicate canonical UUID",
                )
                selected_uuids.add(canonical_uuid)
                selected_request_ids.add(request_id)

                request_output.write(raw_line)
                output_request_digest.update(raw_line)
                output_request_bytes += len(raw_line)

                output_row = dict(map_row)
                output_row["source_request_index"] = source_index
                output_row["request_index"] = len(selected_request_ids)
                existing_uuid = output_row.get("canonical_track_id")
                _require(
                    existing_uuid in (None, canonical_track_id),
                    "source request map contains a conflicting canonical UUID",
                )
                output_row.update(
                    canonical_track_id=canonical_track_id,
                    uuid_binding_status=BOUND_STATUS,
                    uuid_binding_source_path=str(identity_sqlite),
                    uuid_binding_source_sha256=identity_sha256,
                    uuid_binding_method=(
                        "exact platform_items.platform_code/native_id -> "
                        "platform_item_track_links.canonical_track_id"
                    ),
                )
                encoded_map_row = (
                    json.dumps(
                        output_row,
                        ensure_ascii=False,
                        sort_keys=True,
                        separators=(",", ":"),
                    )
                    + "\n"
                ).encode("utf-8")
                map_output.write(encoded_map_row)
                output_map_digest.update(encoded_map_row)
                output_map_bytes += len(encoded_map_row)

        _require(
            source_request_count == map_info["records"],
            "source request count differs from the source request map",
        )
        _require(
            source_bytes == package_manifest["artifacts"]["vertex-requests.jsonl"]["bytes"]
            and source_digest.hexdigest()
            == package_manifest["artifacts"]["vertex-requests.jsonl"]["sha256"],
            "source Vertex request hash differs from the package manifest",
        )
        _require(
            selected_request_ids == set(selected_by_request),
            "one or more bound overlay requests are missing from the source JSONL",
        )
        _require(
            len(selected_request_ids) == selected_count and len(selected_uuids) == selected_count,
            "selected request or UUID count differs from the overlay",
        )
        _require(
            map_info["sha256"] == _sha256_file(request_map_path),
            "source request map changed during package creation",
        )
        _require(
            package_manifest_sha256 == _sha256_file(package_manifest_path)
            and package_report_sha256 == _sha256_file(package_report_path)
            and package_manifest_sidecar_sha256 == _sha256_file(source_package / "manifest.sha256"),
            "source package metadata changed during package creation",
        )
        _require(
            identity_sha256 == _sha256_file(identity_sqlite),
            "identity SQLite snapshot changed during package creation",
        )
        _require(
            overlay_sha256 == _sha256_file(uuid_overlay_path)
            and _sha256_file(overlay_manifest_path) == _sha256_bytes(_json_bytes(overlay_manifest)),
            "UUID binding overlay changed during package creation",
        )

        created_at = datetime.now(UTC).isoformat()
        report = {
            "schema_version": "vertex-partial-review-only-report-v1",
            "created_at_utc": created_at,
            "scope": "offline partial package for exact UUID bindings; review-only",
            "source_request_count": source_request_count,
            "selected_request_count": selected_count,
            "selected_candidate_count": selected_count,
            "distinct_canonical_uuid_count": len(selected_uuids),
            "source_unbound_count": source_unbound_count,
            "source_ambiguous_count": source_ambiguous_count,
            "evaluation_count": selected_count,
            "evaluation_count_semantics": (
                "selected request candidates; no Vertex evaluations were run"
            ),
            "evaluation_cap": MAX_EVALUATIONS,
            "within_evaluation_cap": selected_count <= MAX_EVALUATIONS,
            "formal_vertex_ready": 0,
            "formal_vertex_ready_count": 0,
            "dispatch_allowed": False,
            "scientific_approval": False,
            "audio_transcription_equivalence_proven": False,
            "rights_model_cloud_and_shared_ledger_gates": (
                "not established by this review-only package"
            ),
            "request_payload_rows_examined": source_request_count,
            "request_payload_rows_copied_unchanged": selected_count,
            "request_content_printed": False,
            "postgresql_connections": 0,
            "network_requests": 0,
            "vertex_calls": 0,
            "gcs_uploads": 0,
            "database_mutations": 0,
            "code_or_queue_mutations": 0,
        }
        report_raw = _json_bytes(report)
        (staging / "report.json").write_bytes(report_raw)

        output_artifacts = {
            "vertex-requests.jsonl": {
                "sha256": output_request_digest.hexdigest(),
                "bytes": output_request_bytes,
            },
            "request-map.jsonl": {
                "sha256": output_map_digest.hexdigest(),
                "bytes": output_map_bytes,
            },
            "report.json": {
                "sha256": _sha256_bytes(report_raw),
                "bytes": len(report_raw),
            },
        }
        package_manifest_output = {
            "schema_version": "vertex-partial-review-only-package-v1",
            "created_at_utc": created_at,
            "review_only": True,
            "scope": (
                "UUIDs remain in the sidecar request map, outside model-visible request bodies"
            ),
            "inputs": {
                "source_vertex_requests": {
                    "path": str(source_request_path),
                    "sha256": source_digest.hexdigest(),
                    "bytes": source_bytes,
                    "records": source_request_count,
                },
                "source_request_map": {
                    "path": str(request_map_path),
                    "sha256": map_info["sha256"],
                    "bytes": map_info["bytes"],
                    "records": map_info["records"],
                },
                "source_package_manifest": {
                    "path": str(package_manifest_path),
                    "sha256": package_manifest_sha256,
                    "sidecar_sha256": package_manifest_sidecar_sha256,
                },
                "source_package_report": {
                    "path": str(package_report_path),
                    "sha256": package_report_sha256,
                },
                "uuid_binding_overlay": {
                    "path": str(uuid_overlay_path),
                    "sha256": overlay_sha256,
                },
                "uuid_binding_overlay_manifest": {
                    "path": str(overlay_manifest_path),
                    "sha256": _sha256_file(overlay_manifest_path),
                },
                "canonical_identity_snapshot": {
                    "path": str(identity_sqlite),
                    "sha256": identity_sha256,
                    "canonical_track_count": canonical_track_count,
                    "tables": [
                        "canonical_tracks.id",
                        "platform_items.platform_code",
                        "platform_items.native_id",
                        "platform_item_track_links.platform_item_id",
                        "platform_item_track_links.canonical_track_id",
                    ],
                },
            },
            "selection": {
                "rule": (
                    "include only BOUND_EXACT_REVIEW_ONLY rows with exact request_id and "
                    "candidate_id matches in the source request map"
                ),
                "selected_request_ids": len(selected_request_ids),
                "selected_candidate_ids": selected_count,
                "distinct_canonical_uuids": len(selected_uuids),
                "source_unbound_count": source_unbound_count,
                "source_ambiguous_count": source_ambiguous_count,
                "fuzzy_matching": False,
                "zero_or_multiple_exact_matches_fail_closed": True,
            },
            "counts": {
                "request_count": selected_count,
                "evaluation_count": selected_count,
                "evaluation_cap": MAX_EVALUATIONS,
                "within_cap": selected_count <= MAX_EVALUATIONS,
                "formal_vertex_ready_count": 0,
                "dispatch_allowed": False,
            },
            "artifacts": output_artifacts,
            "request_count": selected_count,
            "request_mapping_valid": True,
            "formal_vertex_ready": 0,
            "formal_vertex_ready_count": 0,
            "dispatch_allowed": False,
            "paid_calls": 0,
            "uploads": 0,
            "gcs_uploads": 0,
            "vertex_calls": 0,
            "limitations": [
                "This package is not formal Vertex readiness or dispatch authorization.",
                (
                    "Only exact UUID-bound candidates are included; unbound source candidates "
                    "remain excluded."
                ),
                (
                    "Rights, scientific approval, audio identity, durable ledger and cloud "
                    "prerequisites remain separate gates."
                ),
            ],
        }
        manifest_raw = _json_bytes(package_manifest_output)
        (staging / "manifest.json").write_bytes(manifest_raw)
        sidecar_raw = (_sha256_bytes(manifest_raw) + "  manifest.json\n").encode("ascii")
        (staging / "manifest.sha256").write_bytes(sidecar_raw)

        try:
            plan = plan_shards(
                staged_requests,
                max_requests=MAX_EVALUATIONS,
                max_bytes=MAX_INPUT_BYTES,
                request_map_path=staged_map,
                package_manifest_path=staging / "manifest.json",
            )
        except (OSError, ValueError) as exc:
            raise PackageBuildError(
                "generated package failed planner integrity validation"
            ) from exc
        _require(
            plan["request_contract"]["valid"] is True
            and plan["request_contract"]["request_map_verified"] is True
            and plan["request_count"] == selected_count
            and plan["request_contract"]["mapped_request_ids"] == selected_count
            and plan["formal_vertex_ready_count"] == 0
            and plan["dispatch_allowed"] is False
            and plan["shards_materialized"] is False,
            "generated package failed planner integrity validation",
        )

        _require(not output_dir.exists(), "refusing to overwrite an existing output directory")
        staging.rename(output_dir)

    return {
        "output_dir": str(output_dir),
        "source_request_count": source_request_count,
        "selected_count": selected_count,
        "distinct_canonical_uuids": len(selected_uuids),
        "formal_vertex_ready_count": 0,
        "dispatch_allowed": False,
        "shard_count": 1,
        "output_artifacts": output_artifacts,
        "source_hashes": {
            "request_map": map_info["sha256"],
            "source_vertex_requests": source_digest.hexdigest(),
            "source_package_manifest": package_manifest_sha256,
            "uuid_overlay": overlay_sha256,
            "identity_sqlite": identity_sha256,
        },
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-package", required=True, type=Path)
    parser.add_argument("--request-map", required=True, type=Path)
    parser.add_argument("--uuid-overlay", required=True, type=Path)
    parser.add_argument("--uuid-overlay-manifest", type=Path)
    parser.add_argument("--identity-sqlite", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        result = build_package(
            source_package=args.source_package,
            request_map_path=args.request_map,
            uuid_overlay_path=args.uuid_overlay,
            uuid_overlay_manifest_path=args.uuid_overlay_manifest,
            identity_sqlite=args.identity_sqlite,
            output_dir=args.output_dir,
        )
    except PackageBuildError as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False))
        return 2
    except OSError:
        print(json.dumps({"error": "package build failed; source inputs were left unchanged"}))
        return 2
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
