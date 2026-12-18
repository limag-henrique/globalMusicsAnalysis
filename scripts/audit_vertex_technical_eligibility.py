#!/usr/bin/env python3
"""Fail-closed, metadata-only Vertex eligibility audit.

Reads pinned metadata artifacts only. It never opens lyric text paths, writes a
database, creates requests, or contacts Vertex. Rights and scientific approval
remain separate states; no rights approval is inferred from this audit.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = ROOT / "outputs/vertex-technical-eligibility-20261125-v1"
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

PATHS = {
    "schema26": Path("outputs/vertex-research26-metadata-only-20261125T210442Z-v1"),
    "metadata7": Path("outputs/dot-lyrics-metadata-batch-20261125T215702Z"),
    "crosswalk479": Path("outputs/dot-supplemental-crosswalk-delta-20261125T224457Z"),
    "review204": Path("outputs/vertex-readiness-remediation-20261125T212619Z-v1"),
    "rights204": Path("data/runtime/lyrics-204-rights-funnel-20261125-01"),
    "independent4": Path("data/runtime/independent-lyrics-version-validation-20261125-01"),
    "integrity6": Path("data/runtime/lyric-integrity-local-pass-20261125-01"),
    "recovery50": Path("data/runtime/offline-cache-recovery-20261124-40-supplemental-acquired-100"),
    "licensed_intake": Path("outputs/dot-licensed-batch-intake-20261125-v1"),
    "v10": Path("outputs/v10-membership-list-20261125-01"),
}


def relpath(path: Path) -> str:
    return path.resolve().relative_to(ROOT.resolve()).as_posix()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def verify_sha256sums(directory: Path, names: list[str]) -> dict[str, Any]:
    sums_path = directory / "SHA256SUMS.txt"
    entries: dict[str, str] = {}
    if not sums_path.is_file():
        return {"status": "MISSING_SUMS_FILE", "files": []}
    for line in sums_path.read_text(encoding="utf-8-sig").splitlines():
        match = re.match(r"^([0-9a-fA-F]{64})\s+\*?(.+?)\s*$", line)
        if match:
            entries[match.group(2).replace("\\", "/")] = match.group(1).lower()
    files = []
    all_ok = True
    for name in names:
        path = directory / name
        normalized_name = name.replace("\\", "/")
        package_relative_name = f"{relpath(directory).rstrip('/')}/{normalized_name}"
        expected = entries.get(normalized_name) or entries.get(package_relative_name)
        actual = sha256_file(path) if path.is_file() else None
        ok = bool(expected and actual and expected == actual)
        files.append(
            {
                "path": relpath(path),
                "sha256": actual,
                "manifest_sha256": expected,
                "verified": ok,
            }
        )
        all_ok = all_ok and ok
    return {"status": "VERIFIED" if all_ok else "FAILED", "files": files}


def verify_sidecar(path: Path) -> dict[str, Any]:
    sidecar = path.with_name(path.name + ".sha256")
    if not path.is_file() or not sidecar.is_file():
        return {
            "path": relpath(path),
            "sha256": sha256_file(path) if path.is_file() else None,
            "verified": False,
            "method": "sha256-sidecar",
        }
    content = sidecar.read_text(encoding="utf-8-sig").strip()
    expected = content.split()[0].lower() if content else None
    actual = sha256_file(path)
    return {
        "path": relpath(path),
        "sha256": actual,
        "manifest_sha256": expected,
        "verified": actual == expected,
        "method": "sha256-sidecar",
    }


def _skip_ws(raw: bytes, offset: int) -> int:
    while offset < len(raw) and raw[offset] in b" \t\r\n":
        offset += 1
    return offset


def _string_end(raw: bytes, offset: int) -> int:
    if raw[offset] != 34:
        raise ValueError("expected JSON string")
    offset += 1
    while offset < len(raw):
        if raw[offset] == 92:
            offset += 2
        elif raw[offset] == 34:
            return offset + 1
        else:
            offset += 1
    raise ValueError("unterminated JSON string")


def _value_end(raw: bytes, offset: int) -> int:
    offset = _skip_ws(raw, offset)
    if offset >= len(raw):
        raise ValueError("missing JSON value")
    first = raw[offset]
    if first == 34:
        return _string_end(raw, offset)
    if first in (123, 91):
        stack = [125 if first == 123 else 93]
        offset += 1
        while offset < len(raw) and stack:
            byte = raw[offset]
            if byte == 34:
                offset = _string_end(raw, offset)
                continue
            if byte == 123:
                stack.append(125)
            elif byte == 91:
                stack.append(93)
            elif byte in (125, 93):
                if not stack or byte != stack[-1]:
                    raise ValueError("unbalanced JSON structure")
                stack.pop()
            offset += 1
        if stack:
            raise ValueError("unterminated JSON structure")
        return offset
    while offset < len(raw) and raw[offset] not in b",}] \t\r\n":
        offset += 1
    return offset


def _project_object(
    raw: bytes,
    offset: int,
    wanted: set[str],
    raw_value_keys: set[str] | None = None,
) -> tuple[dict[str, Any], int]:
    raw_value_keys = raw_value_keys or set()
    offset = _skip_ws(raw, offset)
    if raw[offset] != 123:
        raise ValueError("expected JSON object")
    offset += 1
    result: dict[str, Any] = {}
    while True:
        offset = _skip_ws(raw, offset)
        if raw[offset] == 125:
            return result, offset + 1
        key_end = _string_end(raw, offset)
        key = json.loads(raw[offset:key_end].decode("utf-8"))
        offset = _skip_ws(raw, key_end)
        if raw[offset] != 58:
            raise ValueError("expected JSON colon")
        value_start = _skip_ws(raw, offset + 1)
        value_end = _value_end(raw, value_start)
        if key in wanted:
            if key in raw_value_keys:
                result[key] = (value_start, value_end)
            else:
                result[key] = json.loads(raw[value_start:value_end].decode("utf-8"))
        offset = _skip_ws(raw, value_end)
        if raw[offset] == 44:
            offset += 1
        elif raw[offset] != 125:
            raise ValueError("expected JSON comma or object end")


def project_top_level(path: Path, wanted: set[str], raw_value_keys: set[str]) -> dict[str, Any]:
    raw = path.read_bytes()
    offset = 3 if raw.startswith(b"\xef\xbb\xbf") else 0
    result, _ = _project_object(raw, offset, wanted, raw_value_keys)
    result["_raw_buffer"] = raw
    return result


def project_array_objects(
    raw: bytes, span: tuple[int, int], wanted: set[str], raw_value_keys: set[str] | None = None
) -> list[dict[str, Any]]:
    start, end = span
    offset = _skip_ws(raw, start)
    if raw[offset] != 91:
        raise ValueError("expected JSON array")
    offset += 1
    result = []
    while True:
        offset = _skip_ws(raw, offset)
        if offset >= end or raw[offset] == 93:
            return result
        item, offset = _project_object(raw, offset, wanted, raw_value_keys)
        result.append(item)
        offset = _skip_ws(raw, offset)
        if raw[offset] == 44:
            offset += 1
        elif raw[offset] != 93:
            raise ValueError("expected JSON comma or array end")


def load_independent_audit_metadata(path: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    # Candidate text_comparison and lyrics_sources values are skipped bytewise.
    # Only candidate IDs, approval states, and selected metadata booleans are read.
    projected = project_top_level(
        path,
        {
            "summary",
            "source_body_hash_checks",
            "extracted_text_hash_checks",
            "spotify_metadata_hash_checks",
            "candidates",
        },
        {"candidates"},
    )
    rows = project_array_objects(
        projected["_raw_buffer"],
        projected["candidates"],
        {"candidate_id", "approval", "metadata_checks"},
        {"metadata_checks"},
    )
    raw = projected["_raw_buffer"]
    for row in rows:
        span = row.get("metadata_checks")
        if span:
            metadata, _ = _project_object(
                raw,
                span[0],
                {
                    "recording_version_proven",
                    "shared_isrc_present",
                    "language_independently_validated",
                    "lyric_version_confirmed",
                    "text_hash_verified",
                },
            )
            row["metadata_checks"] = metadata
    summary = {key: value for key, value in projected.items() if key != "_raw_buffer"}
    return summary, rows


def candidate_key(candidate_id: str | None, source_id: str | None, text_hash: str | None) -> tuple[str, ...]:
    if text_hash and SHA256_RE.fullmatch(text_hash.lower()):
        return ("source-version", source_id or candidate_id or "unknown", text_hash.lower())
    return ("unversioned-candidate", candidate_id or source_id or "unknown")


def add_record(
    records: dict[tuple[str, ...], dict[str, Any]],
    *,
    source_id: str | None,
    candidate_id: str | None,
    text_hash: str | None,
    cohort: str,
) -> dict[str, Any]:
    key = candidate_key(candidate_id, source_id, text_hash)
    record = records.get(key)
    if record is None:
        record = {
            "_candidate_ids": set(),
            "_source_ids": set(),
            "_cohorts": set(),
            "_provenance_evidence": set(),
            "_integrity6": [],
            "text_sha256": text_hash.lower() if text_hash and SHA256_RE.fullmatch(text_hash.lower()) else None,
        }
        records[key] = record
    if candidate_id:
        record["_candidate_ids"].add(candidate_id)
    if source_id:
        record["_source_ids"].add(source_id)
    record["_cohorts"].add(cohort)
    return record


def _int(value: Any, fallback: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return fallback


def _has_evidence_reference(value: Any) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, dict):
        return any(value.values())
    if isinstance(value, list):
        return bool(value)
    return False


def _validated_identity(item: dict[str, Any]) -> bool:
    # Only explicit validated fields with an evidence reference can pass.
    bridge = (
        item.get("validated_recording_link") is True
        and item.get("native_map_recording_validated") is True
        and item.get("native_identity_map_exact_id_hit") is True
        and _has_evidence_reference(item.get("recording_bridge_evidence"))
    )
    isrc = (
        item.get("shared_isrc_match_validated") is True
        and item.get("shared_isrc_present") is True
        and _has_evidence_reference(item.get("isrc_evidence"))
    )
    return bridge or isrc


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    out_dir = args.output if args.output.is_absolute() else ROOT / args.output

    schema_dir = ROOT / PATHS["schema26"]
    schema_index = read_json(schema_dir / "index.json")
    schema_evidence = read_json(schema_dir / "source-gate-evidence.json")
    schema_names = ["index.json", "source-gate-evidence.json"] + [
        family["artifact"] for family in schema_index.get("families", [])
    ]
    input_integrity = {
        "research26": verify_sha256sums(schema_dir, schema_names),
        "dot_metadata_batch_7": verify_sha256sums(
            ROOT / PATHS["metadata7"],
            ["selection-manifest.json", "metadata-verdicts.json", "hash-replay.json"],
        ),
        "supplemental_crosswalk_479": verify_sha256sums(
            ROOT / PATHS["crosswalk479"],
            ["manifest.json", "cohort-crosswalk.jsonl", "new-distinct-candidate-delta.jsonl"],
        ),
        "rights_funnel_204": verify_sha256sums(
            ROOT / PATHS["rights204"], ["audit.json", "manifest.json"]
        ),
        "independent_version_audit_4": verify_sha256sums(
            ROOT / PATHS["independent4"], ["audit.json", "manifest.json"]
        ),
        "local_integrity_audit_6": verify_sha256sums(
            ROOT / PATHS["integrity6"], ["audit.json", "manifest.json"]
        ),
        "licensed_intake": verify_sha256sums(
            ROOT / PATHS["licensed_intake"], ["manifest.json"]
        ),
    }
    recovery_dir = ROOT / PATHS["recovery50"]
    input_integrity["offline_recovery_50"] = {
        "status": "VERIFIED",
        "files": [
            verify_sidecar(recovery_dir / "selection.json"),
            verify_sidecar(recovery_dir / "integrity-audit.json"),
        ],
    }
    input_integrity["offline_recovery_50"]["status"] = (
        "VERIFIED"
        if all(entry["verified"] for entry in input_integrity["offline_recovery_50"]["files"])
        else "FAILED"
    )

    v10_dir = ROOT / PATHS["v10"]
    v10_export = read_json(v10_dir / "export-manifest.json")
    membership_meta = v10_export.get("files", {}).get("memberships-v10.csv", {})
    membership_path = v10_dir / "memberships-v10.csv"
    membership_hash = sha256_file(membership_path)
    v10_manifest_ok = (
        membership_meta.get("sha256") == membership_hash
        and membership_meta.get("bytes") == membership_path.stat().st_size
        and v10_export.get("validation", {}).get("all_listed_artifact_hashes_verified") is True
    )
    input_integrity["v10_memberships"] = {
        "status": "VERIFIED" if v10_manifest_ok else "FAILED",
        "files": [
            {
                "path": relpath(membership_path),
                "sha256": membership_hash,
                "manifest_sha256": membership_meta.get("sha256"),
                "bytes": membership_path.stat().st_size,
                "verified": v10_manifest_ok,
            }
        ],
    }

    review_dir = ROOT / PATHS["review204"]
    queue_path = review_dir / "remediation-queue.csv"
    checkpoint_path = review_dir / "checkpoint.md"
    queue_snapshot_hash = sha256_file(queue_path)
    with queue_path.open(encoding="utf-8-sig", newline="") as source:
        queue_rows = list(csv.DictReader(source))
    checkpoint_text = checkpoint_path.read_text(encoding="utf-8-sig")
    checkpoint_scope_ok = (
        "204 exact-UUID review-only records" in checkpoint_text
        and "not a Vertex request package, approval, or dispatch authorization" in checkpoint_text
    )
    review_set_ok = (
        len(queue_rows) == 204
        and len({row.get("candidate_id") for row in queue_rows}) == 204
        and all(row.get("binding_status") == "BOUND_EXACT_REVIEW_ONLY" for row in queue_rows)
        and checkpoint_scope_ok
    )
    input_integrity["review_only_204"] = {
        "status": "SCOPE_AND_ROWS_VERIFIED" if review_set_ok else "FAILED",
        "method": "checkpoint_scope_plus_row_count_and_unique_exact_review_bindings",
        "files": [
            {
                "path": relpath(queue_path),
                "sha256": queue_snapshot_hash,
                "manifest_sha256": None,
                "verified": review_set_ok,
            }
        ],
    }
    all_inputs_ok = all(
        value["status"] in {"VERIFIED", "SCOPE_AND_ROWS_VERIFIED"}
        for value in input_integrity.values()
    )

    family_fields: list[str] = []
    family_checks = []
    for family in schema_index.get("families", []):
        package = read_json(schema_dir / family["artifact"])
        fields = package.get("fields", [])
        names = [
            field.get("name", field.get("field")) if isinstance(field, dict) else field
            for field in fields
        ]
        family_fields.extend(name for name in names if isinstance(name, str))
        family_checks.append(
            {
                "family": family.get("family"),
                "artifact": family.get("artifact"),
                "declared_fields": family.get("field_count"),
                "observed_fields": len(names),
            }
        )
    schema26_ok = (
        schema_index.get("field_count") == 26
        and schema_index.get("family_count") == 6
        and len(family_checks) == 6
        and len(family_fields) == 26
        and len(set(family_fields)) == 26
        and all(entry["declared_fields"] == entry["observed_fields"] for entry in family_checks)
    )

    with membership_path.open(encoding="utf-8-sig", newline="") as source:
        membership_rows = list(csv.DictReader(source))
    memberships_by_id: dict[str, list[dict[str, Any]]] = defaultdict(list)
    eligible_by_id: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in membership_rows:
        candidate_id = row.get("candidate_id", "")
        memberships_by_id[candidate_id].append(row)
        year = _int(row.get("year"), -1)
        position = _int(row.get("position"), -1)
        quota = _int(row.get("quota_main"), -1)
        if (
            year <= 2025
            and row.get("selection_status") == "CALENDAR_ELIGIBLE"
            and row.get("coverage_status") == "COMPLETE"
            and 0 < position <= quota
        ):
            eligible_by_id[candidate_id].append(row)

    # Exact repeated source ID + text hash pairs merge. A provisional cross-source
    # identity link never merges different source IDs or proves recording identity.
    records: dict[tuple[str, ...], dict[str, Any]] = {}
    batch_dir = ROOT / PATHS["metadata7"]
    selection7 = read_json(batch_dir / "selection-manifest.json").get("selected", [])
    replay7 = {
        item.get("song_id"): item
        for item in read_json(batch_dir / "hash-replay.json").get("items", [])
    }
    verdict7 = {
        item.get("song_id"): item
        for item in read_json(batch_dir / "metadata-verdicts.json").get("items", [])
    }
    for item in selection7:
        source_id = item.get("song_id") or item.get("candidate_id")
        candidate_id = item.get("candidate_id")
        record = add_record(
            records,
            source_id=source_id,
            candidate_id=candidate_id,
            text_hash=item.get("text_sha256"),
            cohort="dot_metadata_batch_7",
        )
        replay = replay7.get(source_id, {})
        verdict = verdict7.get(source_id, {})
        if (
            replay.get("all_three_hashes_match") is True
            and replay.get("source_replay_exact") is True
            and SHA256_RE.fullmatch(str(item.get("text_sha256", "")).lower())
        ):
            record["_provenance_evidence"].add("stored_audit_replay_three_hash_match")
        record["_identity_pass"] = (
            verdict.get("recording_identity") == "VALIDATED_RECORDING_EDITION"
            and _has_evidence_reference(verdict.get("evidence"))
        )
        record["_version_language_pass"] = (
            verdict.get("edition_version") == "CONFIRMED"
            and verdict.get("language_independently_validated") is True
        )
        record["_explicit_vertex_rights"] = (
            verdict.get("rights_status") == "EXPLICIT_VERTEX_GRANT"
            and _has_evidence_reference(verdict.get("rights_evidence"))
        )
        record["_payload_schema_valid"] = (
            verdict.get("candidate_payload_schema_valid") is True
            and verdict.get("payload_schema_version") == schema_index.get("contract_version")
        )
        record["_scientific_approval"] = verdict.get("scientific_approval") is True
        record["_selection_position"] = {
            "country": item.get("country"),
            "year": _int(item.get("year"), -1),
            "position": _int(item.get("position"), -1),
        }

    crosswalk_path = ROOT / PATHS["crosswalk479"] / "cohort-crosswalk.jsonl"
    crosswalk_rows = [
        json.loads(line)
        for line in crosswalk_path.read_text(encoding="utf-8-sig").splitlines()
        if line.strip()
    ]
    crosswalk_membership_claims = 0
    crosswalk_membership_claims_verified = 0
    for item in crosswalk_rows:
        source_id = item.get("song_id")
        candidate_id = item.get("matched_canonical_id") or source_id
        text_hash = item.get("text_sha256")
        record = add_record(
            records,
            source_id=source_id,
            candidate_id=candidate_id,
            text_hash=text_hash,
            cohort="supplemental_crosswalk_479",
        )
        native = item.get("native_version_identity") or {}
        rights = item.get("rights") or {}
        if item.get("source_replay_exact") is True and item.get("stored_text_hash_matches_audit") is True:
            if SHA256_RE.fullmatch(str(text_hash or "").lower()):
                record["_provenance_evidence"].add("source_chain_exact_and_stored_hash_matches_audit")
        record["_identity_pass"] = _validated_identity(native)
        record["_version_language_pass"] = (
            item.get("language_independently_validated") is True
            and item.get("recording_transcription_proven") is True
            and item.get("lyric_version_confirmed") is True
        )
        record["_explicit_vertex_rights"] = (
            rights.get("explicit_text_import_grant_found") is True
            and rights.get("vertex_processing_allowed") is True
            and _has_evidence_reference(rights.get("grant_id") or rights.get("evidence_sha256"))
        )
        record["_payload_schema_valid"] = (
            item.get("candidate_payload_schema_valid") is True
            and item.get("payload_schema_version") == schema_index.get("contract_version")
        )
        record["_scientific_approval"] = item.get("scientific_approval") is True
        for claim in item.get("v10_exact_memberships") or []:
            crosswalk_membership_claims += 1
            claimed_id = claim.get("candidate_id")
            exact = any(
                row.get("candidate_id") == claimed_id
                and row.get("country_code") == claim.get("country")
                and _int(row.get("year"), -1) == _int(claim.get("year"), -2)
                and _int(row.get("position"), -1) == _int(claim.get("position"), -2)
                for row in memberships_by_id.get(claimed_id, [])
            )
            if exact:
                crosswalk_membership_claims_verified += 1

    recovery_dir = ROOT / PATHS["recovery50"]
    recovery_json = read_json(recovery_dir / "selection.json")
    recovery_rows = recovery_json.get("selected", [])
    recovery_integrity = read_json(recovery_dir / "integrity-audit.json")
    for item in recovery_rows:
        source_id = item.get("song_id")
        candidate_id = item.get("matched_canonical_id") or source_id
        record = add_record(
            records,
            source_id=source_id,
            candidate_id=candidate_id,
            text_hash=item.get("text_sha256"),
            cohort="offline_recovery_50",
        )
        if item.get("source_replay_status") == "source_chain_matched" and SHA256_RE.fullmatch(
            str(item.get("text_sha256", "")).lower()
        ):
            record["_provenance_evidence"].add("offline_recovery_source_chain_hash_audit")
        record["_identity_pass"] = (
            item.get("recording_identity_validated") is True
            and _has_evidence_reference(item.get("recording_identity_evidence"))
        )
        record["_version_language_pass"] = (
            item.get("lyric_version_confirmed") is True
            and item.get("language_independently_validated") is True
        )
        record["_explicit_vertex_rights"] = (
            item.get("explicit_text_import_grant_found") is True
            and item.get("vertex_processing_allowed") is True
            and _has_evidence_reference(item.get("grant_id") or item.get("rights_evidence_sha256"))
        )
        record["_payload_schema_valid"] = (
            item.get("candidate_payload_schema_valid") is True
            and item.get("payload_schema_version") == schema_index.get("contract_version")
        )
        record["_scientific_approval"] = item.get("scientific_approval") is True

    review_by_candidate: dict[str, dict[str, Any]] = {}
    for row in queue_rows:
        candidate_id = row.get("candidate_id")
        record = add_record(
            records,
            source_id=candidate_id,
            candidate_id=candidate_id,
            text_hash=None,
            cohort="review_only_uuid_bound_204",
        )
        review_by_candidate[candidate_id] = row
        record["_canonical_uuid"] = row.get("canonical_uuid")
        record["_uuid_binding_status"] = row.get("binding_status")
        record["_stored_text_hash_status"] = row.get("stored_text_hash_status")
        record["_strict_edition_gate"] = row.get("strict_edition_gate")
        record["_rights_proof_status"] = row.get("rights_proof_status")
        record["_identity_link_kind"] = "EXACT_UUID_REVIEW_ONLY"
        record["_identity_pass"] = (
            row.get("binding_status") == "BOUND_VALIDATED_RECORDING_EDITION"
            and row.get("strict_edition_gate") == "passed"
            and _has_evidence_reference(row.get("binding_evidence"))
        )
        record["_version_language_pass"] = (
            row.get("strict_edition_gate") == "passed"
            and row.get("language_independently_validated") == "passed"
        )
        record["_text_hash_provenance_pass"] = (
            row.get("stored_text_hash_status") == "verified_exact_source_hash"
            and row.get("source_provenance_status") == "verified_exact"
        )
        record["_explicit_vertex_rights"] = (
            row.get("rights_proof_status") == "explicit_vertex_grant"
            and _has_evidence_reference(row.get("rights_evidence"))
        )
        record["_payload_schema_valid"] = (
            row.get("candidate_payload_schema_valid") == "true"
            and row.get("payload_schema_version") == schema_index.get("contract_version")
        )
        record["_scientific_approval"] = row.get("scientific_validation_status") == "approved"

    independent_path = ROOT / PATHS["independent4"] / "audit.json"
    independent_summary, independent_rows = load_independent_audit_metadata(independent_path)
    for item in independent_rows:
        candidate_id = item.get("candidate_id")
        record = add_record(
            records,
            source_id=candidate_id,
            candidate_id=candidate_id,
            text_hash=None,
            cohort="independent_version_audit_4",
        )
        approval = item.get("approval") or {}
        metadata = item.get("metadata_checks") or {}
        record["_identity_version_status"] = approval.get("identity_version")
        record["_identity_pass"] = (
            metadata.get("recording_version_proven") is True
            and (
                metadata.get("shared_isrc_present") is True
                or metadata.get("validated_recording_link") is True
            )
        )
        record["_version_language_pass"] = (
            metadata.get("lyric_version_confirmed") is True
            and metadata.get("language_independently_validated") is True
        )
        record["_explicit_vertex_rights"] = (
            approval.get("explicit_vertex_rights") is True
            and _has_evidence_reference(approval.get("rights_evidence"))
        )
        record["_payload_schema_valid"] = approval.get("candidate_payload_schema_valid") is True
        record["_scientific_approval"] = approval.get("scientific_approval") is True
        if metadata.get("text_hash_verified") is True:
            record["_provenance_evidence"].add("candidate_specific_text_hash_audit")

    integrity_path = ROOT / PATHS["integrity6"] / "audit.json"
    integrity_audit = read_json(integrity_path)
    integrity_rows = integrity_audit.get("candidate_rows", [])
    linked_integrity6 = 0
    for item in integrity_rows:
        candidate_id = "SPOTIFY:" + str(item.get("spotify_id", "")).removeprefix("SPOTIFY:")
        record = records.get(("unversioned-candidate", candidate_id))
        if record is not None:
            linked_integrity6 += 1
            record["_cohorts"].add("local_integrity_pass_subset_6")
            record["_integrity6"].append(
                {
                    "status": item.get("status"),
                    "native_id_uuid_binding": item.get("native_id_uuid_binding"),
                    "identity_validated": item.get("identity_validated"),
                    "stored_text_hash_present": item.get("stored_text_hash_present"),
                }
            )
            record["_identity_link_kind"] = "EXACT_UUID_REVIEW_ONLY"

    rights_audit = read_json(ROOT / PATHS["rights204"] / "audit.json")
    licensed_manifest = read_json(ROOT / PATHS["licensed_intake"] / "manifest.json")
    crosswalk_manifest = read_json(ROOT / PATHS["crosswalk479"] / "manifest.json")
    batch_replay = read_json(batch_dir / "hash-replay.json")
    delta_path = ROOT / PATHS["crosswalk479"] / "new-distinct-candidate-delta.jsonl"
    delta_rows = sum(1 for line in delta_path.read_text(encoding="utf-8-sig").splitlines() if line.strip())

    failure_counts: Counter[str] = Counter()
    stage_counts: Counter[str] = Counter()
    decisions: list[dict[str, Any]] = []
    for key, record in sorted(records.items(), key=lambda pair: pair[0]):
        candidate_ids = sorted(record["_candidate_ids"])
        candidate_id = candidate_ids[0] if len(candidate_ids) == 1 else None
        source_ids = sorted(record["_source_ids"])
        quota_rows = eligible_by_id.get(candidate_id, []) if candidate_id else []
        quota_positions = [
            {
                "country": row.get("country_code"),
                "year": _int(row.get("year"), -1),
                "position": _int(row.get("position"), -1),
                "quota": _int(row.get("quota_main"), -1),
            }
            for row in quota_rows
        ]
        selected_position_exact = None
        if "_selection_position" in record and candidate_id:
            selected = record["_selection_position"]
            selected_position_exact = any(
                row.get("country_code") == selected["country"]
                and _int(row.get("year"), -1) == selected["year"]
                and _int(row.get("position"), -1) == selected["position"]
                for row in quota_rows
            )

        provenance_pass = bool(record["_provenance_evidence"]) or record.get(
            "_text_hash_provenance_pass"
        ) is True
        identity_pass = record.get("_identity_pass") is True
        version_language_pass = record.get("_version_language_pass") is True
        rights_pass = record.get("_explicit_vertex_rights") is True
        payload_pass = (
            schema26_ok
            and schema_index.get("formal_payload_rows", 0) > 0
            and record.get("_payload_schema_valid") is True
        )
        mechanical_pass = bool(
            quota_positions
            and identity_pass
            and version_language_pass
            and provenance_pass
            and payload_pass
        )
        technical_pass = mechanical_pass and rights_pass
        scientific_pass = record.get("_scientific_approval") is True

        codes = []
        if not quota_positions:
            codes.append("V10_NO_CLOSED_YEAR_IN_QUOTA_POSITION")
        if not identity_pass:
            codes.append("RECORDING_EDITION_IDENTITY_UNPROVEN")
        if not version_language_pass:
            codes.append("LYRIC_VERSION_LANGUAGE_UNCONFIRMED")
        if not provenance_pass:
            codes.append("TEXT_INTEGRITY_PROVENANCE_NOT_VERIFIED")
        if not rights_pass:
            codes.append("EXPLICIT_VERTEX_PROCESSING_RIGHTS_NOT_PROVEN")
        if not payload_pass:
            codes.append("VERTEX_PAYLOAD_ABSENT_OR_UNVALIDATED")
        if not scientific_pass:
            codes.append("SCIENTIFIC_APPROVAL_NOT_GRANTED")
        if not all_inputs_ok:
            codes.append("SOURCE_ARTIFACT_INTEGRITY_CHECK_FAILED")
        if len(candidate_ids) != 1:
            codes.append("CANDIDATE_ID_MAPPING_AMBIGUOUS")
        failure_counts.update(codes)
        stage_counts["records_total"] += 1
        stage_counts["quota_position_pass"] += bool(quota_positions)
        stage_counts["recording_edition_identity_pass"] += identity_pass
        stage_counts["version_language_pass"] += version_language_pass
        stage_counts["text_integrity_provenance_pass"] += provenance_pass
        stage_counts["explicit_vertex_rights_pass"] += rights_pass
        stage_counts["candidate_payload_valid_pass"] += payload_pass
        stage_counts["mechanical_gate_pass"] += mechanical_pass
        stage_counts["technical_eligibility_pass"] += technical_pass
        stage_counts["scientific_approval_pass"] += scientific_pass
        stage_counts["paid_execution_submitted"] += 0

        decisions.append(
            {
                "decision_id": hashlib.sha256("|".join(key).encode("utf-8")).hexdigest(),
                "candidate_id": candidate_id,
                "candidate_id_claims": candidate_ids,
                "source_record_ids": source_ids,
                "text_sha256": record.get("text_sha256"),
                "cohorts": sorted(record["_cohorts"]),
                "evidence_artifacts": sorted(record["_cohorts"]),
                "v10_quota_position": {
                    "status": "PASS" if quota_positions else "FAIL",
                    "year_cutoff": 2025,
                    "eligible_position_count": len(quota_positions),
                    "eligible_positions": sorted(
                        quota_positions,
                        key=lambda value: (value["year"], value["country"], value["position"]),
                    ),
                    "selected_position_exact": selected_position_exact,
                },
                "recording_edition_identity": "PASS" if identity_pass else "NOT_PROVEN",
                "lyric_version_language": "PASS" if version_language_pass else "NOT_CONFIRMED",
                "text_integrity_provenance": {
                    "status": "PASS" if provenance_pass else "NOT_PROVEN",
                    "evidence": sorted(record["_provenance_evidence"]),
                },
                "explicit_vertex_rights": "PASS" if rights_pass else "NOT_PROVEN",
                "candidate_payload_schema": "PASS" if payload_pass else "ABSENT_NOT_VALIDATED",
                "mechanical_gate": "PASS" if mechanical_pass else "FAIL",
                "technical_eligibility": "ELIGIBLE" if technical_pass else "NOT_ELIGIBLE",
                "rights_approval": "PROVEN" if rights_pass else "NOT_PROVEN",
                "scientific_approval": "APPROVED" if scientific_pass else "NOT_PROVEN",
                "paid_execution": "NOT_SUBMITTED",
                "failure_codes": codes,
                "review_binding_status": record.get("_uuid_binding_status"),
                "canonical_uuid_review_link": record.get("_canonical_uuid"),
                "stored_text_hash_status": record.get("_stored_text_hash_status"),
                "strict_edition_gate_source_status": record.get("_strict_edition_gate"),
                "rights_proof_source_status": record.get("_rights_proof_status"),
                "independent_identity_version_status": record.get("_identity_version_status"),
                "local_integrity_audit": record.get("_integrity6", []),
            }
        )

    raw_rows = {
        "review_only_uuid_bound_204": len(queue_rows),
        "dot_metadata_batch_7": len(selection7),
        "supplemental_crosswalk_479": len(crosswalk_rows),
        "offline_recovery_50": len(recovery_rows),
        "independent_version_audit_4": len(independent_rows),
        "local_integrity_pass_subset_6": len(integrity_rows),
    }
    unique_counts_by_cohort = {
        cohort: sum(cohort in item["cohorts"] for item in decisions)
        for cohort in raw_rows
    }
    membership_candidate_groups = {
        "review_only_uuid_bound_204": {row.get("candidate_id") for row in queue_rows},
        "dot_metadata_batch_7": {item.get("candidate_id") for item in selection7},
        "supplemental_crosswalk_479": {
            item.get("matched_canonical_id") or item.get("song_id") for item in crosswalk_rows
        },
        "offline_recovery_50": {
            item.get("matched_canonical_id") or item.get("song_id") for item in recovery_rows
        },
        "independent_version_audit_4": {item.get("candidate_id") for item in independent_rows},
    }

    def eligible_position_tuples(candidate_ids: set[str | None]) -> set[tuple[str, str, int, int]]:
        return {
            (candidate_id, row.get("country_code", ""), _int(row.get("year"), -1), _int(row.get("position"), -1))
            for candidate_id in candidate_ids
            if candidate_id
            for row in eligible_by_id.get(candidate_id, [])
        }

    v10_position_reconciliation = {}
    for cohort, candidate_ids in membership_candidate_groups.items():
        position_tuples = eligible_position_tuples(candidate_ids)
        eligible_ids = {item[0] for item in position_tuples}
        v10_position_reconciliation[cohort] = {
            "distinct_candidate_ids": len({candidate_id for candidate_id in candidate_ids if candidate_id}),
            "candidate_ids_with_eligible_positions": len(eligible_ids),
            "unique_closed_year_in_quota_position_tuples": len(position_tuples),
        }
    all_candidate_ids = {
        candidate_id
        for candidate_ids in membership_candidate_groups.values()
        for candidate_id in candidate_ids
        if candidate_id
    }
    v10_position_reconciliation["deduplicated_union"] = {
        "distinct_candidate_ids": len(all_candidate_ids),
        "candidate_ids_with_eligible_positions": len(
            {item[0] for item in eligible_position_tuples(all_candidate_ids)}
        ),
        "unique_closed_year_in_quota_position_tuples": len(
            eligible_position_tuples(all_candidate_ids)
        ),
        "note": "Position tuples are counts of ranking memberships, not candidate evaluations or approvals.",
    }
    crosswalk_eligible_membership_claims = sum(
        claim.get("within_full_year_allocation") is True
        and any(
            row.get("candidate_id") == claim.get("candidate_id")
            and row.get("country_code") == claim.get("country")
            and _int(row.get("year"), -1) == _int(claim.get("year"), -2)
            and _int(row.get("position"), -1) == _int(claim.get("position"), -2)
            and row.get("selection_status") == "CALENDAR_ELIGIBLE"
            and row.get("coverage_status") == "COMPLETE"
            and _int(row.get("year"), 9999) <= 2025
            and 0 < _int(row.get("position"), 0) <= _int(row.get("quota_main"), -1)
            for row in memberships_by_id.get(claim.get("candidate_id"), [])
        )
        for item in crosswalk_rows
        for claim in item.get("v10_exact_memberships") or []
    )
    report = {
        "schema_version": "vertex-technical-eligibility-audit-v1",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "run_mode": "local_metadata_only_fail_closed",
        "axis_status": "BLOCKED_AWAITING_NEW_AUTHORIZED_EVIDENCE",
        "blocking_artifacts": [
            {
                "path": relpath(ROOT / PATHS["licensed_intake"] / "manifest.json"),
                "verified_finding": "newly_licensed_batches=0; rights_proven_in_local_204_uuid_funnel=0",
            },
            {
                "path": relpath(ROOT / PATHS["rights204"] / "audit.json"),
                "verified_finding": "rights_profiles=0; rights_grants=0; strict_edition_gate_pass=0",
            },
            {
                "path": relpath(delta_path),
                "verified_finding": f"new_distinct_candidate_rows={delta_rows}",
            },
            {
                "path": relpath(schema_dir / "index.json"),
                "verified_finding": (
                    f"formal_request_rows={schema_index.get('formal_request_rows')}; "
                    f"formal_payload_rows={schema_index.get('formal_payload_rows')}"
                ),
            },
        ],
        "new_inputs_required": [
            "Item-specific rights-holder permission covering text use and Vertex processing.",
            "An exact ISRC match or human-validated native recording/edition bridge with evidence.",
            "Confirmed lyric version and language, bound to exact source provenance and text hash under the granted use.",
            "A per-item frozen request payload validated in the existing research request schema.",
            "For records without a quota match, a closed-year v10 membership inside quota_main.",
        ],
        "policy": {
            "closed_year_cutoff": 2025,
            "quota_position": (
                "year <= 2025, selection_status == CALENDAR_ELIGIBLE, "
                "coverage_status == COMPLETE, and 0 < position <= quota_main"
            ),
            "recording_edition_identity": (
                "requires a validated ISRC match or a validated native recording bridge "
                "with an evidence reference; UUID binding, title/artist compatibility, "
                "duration, or a platform ID alone do not pass"
            ),
            "version_language": "requires item-specific confirmation of lyric version and language",
            "text_integrity_provenance": (
                "requires an exact source-chain/hash audit bound to this candidate/version"
            ),
            "rights": (
                "requires an explicit item-specific grant covering the requested use and "
                "Vertex processing; absence is NOT_PROVEN, never authorization"
            ),
            "payload": (
                "requires an existing per-candidate payload validated in the current "
                "research request schema; no payload is synthesized from lyric text"
            ),
            "mechanical_gate": (
                "PASS only when quota, recording/edition identity, version/language, "
                "text integrity/provenance, and candidate payload all pass"
            ),
            "technical_eligibility": (
                "ELIGIBLE only when mechanical_gate passes and explicit Vertex rights pass"
            ),
            "scientific_approval": "independent state; never inferred by this audit",
            "paid_execution": "not performed by this audit",
        },
        "scope": {
            "raw_evidence_rows": sum(raw_rows.values()),
            "unique_candidate_version_decisions": len(decisions),
            "candidate_version_key": (
                "exact source record ID + exact text SHA-256; records without an exposed "
                "version hash are candidate-level unresolved records"
            ),
            "raw_rows_by_cohort": raw_rows,
            "unique_decisions_by_cohort": unique_counts_by_cohort,
            "deduplication": {
                "recovery50_exact_source_id_hash_pairs_overlapping_crosswalk479": sum(
                    "offline_recovery_50" in item["cohorts"]
                    and "supplemental_crosswalk_479" in item["cohorts"]
                    for item in decisions
                ),
                "integrity6_rows_linked_to_review204": linked_integrity6,
                "new_distinct_candidate_delta_rows": delta_rows,
            },
        },
        "stages": {
            "input_artifacts_integrity_pass": sum(
                value["status"] in {"VERIFIED", "SCOPE_AND_ROWS_VERIFIED"}
                for value in input_integrity.values()
            ),
            "input_artifacts_integrity_total": len(input_integrity),
            "schema26_inventory_valid": schema26_ok,
            "candidate_payload_rows_available": schema_index.get("formal_payload_rows", 0),
            "candidate_payload_schema_valid": stage_counts["candidate_payload_valid_pass"],
            "candidate_version_records": stage_counts["records_total"],
            "v10_closed_year_in_quota_position_pass": stage_counts["quota_position_pass"],
            "recording_edition_identity_pass": stage_counts["recording_edition_identity_pass"],
            "version_language_pass": stage_counts["version_language_pass"],
            "text_integrity_provenance_pass": stage_counts["text_integrity_provenance_pass"],
            "explicit_vertex_rights_pass": stage_counts["explicit_vertex_rights_pass"],
            "mechanical_gate_pass": stage_counts["mechanical_gate_pass"],
            "mechanical_gate_fail": stage_counts["records_total"] - stage_counts["mechanical_gate_pass"],
            "technical_eligibility_pass": stage_counts["technical_eligibility_pass"],
            "technical_eligibility_not_granted": (
                stage_counts["records_total"] - stage_counts["technical_eligibility_pass"]
            ),
            "explicit_vertex_rights_not_proven": (
                stage_counts["records_total"] - stage_counts["explicit_vertex_rights_pass"]
            ),
            "scientific_approval_not_proven": (
                stage_counts["records_total"] - stage_counts["scientific_approval_pass"]
            ),
            "scientific_approval_pass": stage_counts["scientific_approval_pass"],
            "paid_execution_submitted": stage_counts["paid_execution_submitted"],
        },
        "failure_code_counts": dict(sorted(failure_counts.items())),
        "reused_26_field_package": {
            "path": relpath(schema_dir),
            "contract_version": schema_index.get("contract_version"),
            "field_count": schema_index.get("field_count"),
            "family_count": schema_index.get("family_count"),
            "schema_inventory_valid": schema26_ok,
            "families": family_checks,
            "records_admitted": schema_index.get("records_admitted"),
            "formal_request_rows": schema_index.get("formal_request_rows"),
            "vertex_calls": schema_index.get("vertex_calls"),
            "lyric_text_read": schema_index.get("lyric_text_read"),
            "source_gate_evidence_blocks": len(schema_evidence.get("source_blocks", [])),
        },
        "source_evidence_counts": {
            "rights_profiles_in_consulted_snapshot": rights_audit.get("rights_snapshot", {}).get(
                "rights_profiles"
            ),
            "rights_grants_in_consulted_snapshot": rights_audit.get("rights_snapshot", {}).get(
                "rights_grants"
            ),
            "target_lyric_documents_in_consulted_snapshot": rights_audit.get(
                "rights_snapshot", {}
            ).get("target_lyric_documents"),
            "strict_edition_gate_pass_204": rights_audit.get("counts", {}).get(
                "strict_edition_gate_pass"
            ),
            "independent_audit_candidates": independent_summary.get("summary", {}).get(
                "candidate_count"
            ),
            "independent_audit_identity_version_proven": independent_summary.get(
                "summary", {}
            ).get("identity_version_proven_count"),
            "independent_audit_scientific_approval": independent_summary.get(
                "summary", {}
            ).get("scientific_approval_count"),
            "independent_audit_source_body_hash_checks": independent_summary.get(
                "source_body_hash_checks"
            ),
            "independent_audit_extracted_text_hash_checks": independent_summary.get(
                "extracted_text_hash_checks"
            ),
            "independent_audit_spotify_metadata_hash_checks": independent_summary.get(
                "spotify_metadata_hash_checks"
            ),
            "recovery50_selection_counts": recovery_json.get("counts"),
            "recovery50_integrity_audit_all_checks_passed": recovery_integrity.get(
                "all_checks_passed"
            ),
            "recovery50_integrity_audit_candidate_count": recovery_integrity.get(
                "candidate_count"
            ),
            "local_integrity6_outcome_counts": integrity_audit.get("outcome_counts"),
            "review204_version_evidence_class_counts": dict(
                sorted(Counter(row.get("version_evidence_class") for row in queue_rows).items())
            ),
            "crosswalk479_source_replay_exact_rows": sum(
                item.get("source_replay_exact") is True for item in crosswalk_rows
            ),
            "crosswalk479_claimed_v10_memberships": crosswalk_membership_claims,
            "crosswalk479_claimed_v10_memberships_verified": crosswalk_membership_claims_verified,
            "crosswalk479_verified_closed_year_in_quota_membership_claims": (
                crosswalk_eligible_membership_claims
            ),
            "metadata7_three_hash_replay_passes": batch_replay.get("counts", {}).get(
                "stored_equals_audit_equals_local"
            ),
            "licensed_batch_intake_new_batches": licensed_manifest.get("counts", {}).get(
                "newly_licensed_batches"
            ),
            "licensed_intake_rights_proven_in_204_funnel": licensed_manifest.get("counts", {}).get(
                "rights_proven_in_local_204_uuid_funnel"
            ),
            "independent_audit_hash_counts_are_aggregate_only": True,
        },
        "v10_position_reconciliation": v10_position_reconciliation,
        "v10_snapshot": {
            "path": relpath(membership_path),
            "sha256": membership_hash,
            "membership_rows": len(membership_rows),
            "distinct_candidate_ids": len(memberships_by_id),
            "closed_year_cutoff": 2025,
            "closed_year_calendar_complete_in_quota_positions": sum(
                len(value) for value in eligible_by_id.values()
            ),
            "export_validation": v10_export.get("validation"),
        },
        "input_integrity": input_integrity,
        "side_effects": {
            "lyric_bodies_read": False,
            "lyric_text_copied": False,
            "canonical_database_writes": 0,
            "vertex_calls": 0,
            "paid_calls": 0,
            "uploads": 0,
            "rights_approval_signed": False,
        },
    }

    out_dir.mkdir(parents=True, exist_ok=True)
    decisions_path = out_dir / "decisions.jsonl"
    with decisions_path.open("w", encoding="utf-8", newline="\n") as output:
        for item in decisions:
            output.write(json.dumps(item, ensure_ascii=False, sort_keys=True) + "\n")
    eligible_path = out_dir / "technically-eligible.jsonl"
    eligible = [item for item in decisions if item["technical_eligibility"] == "ELIGIBLE"]
    with eligible_path.open("w", encoding="utf-8", newline="\n") as output:
        for item in eligible:
            output.write(json.dumps(item, ensure_ascii=False, sort_keys=True) + "\n")
    report_path = out_dir / "report.json"
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    readme_path = out_dir / "README.md"
    readme_path.write_text(
        "# Vertex technical eligibility audit\n\n"
        "Metadata-only, fail-closed local gate. The 26-field package is referenced "
        "in place and was not duplicated. This package contains no lyric bodies, "
        "Vertex payloads, rights-holder approvals, scientific approvals, or dispatches.\n\n"
        f"- Candidate/version decision rows: {len(decisions)}\n"
        f"- Closed-year in-quota position matches: {stage_counts['quota_position_pass']}\n"
        f"- Mechanical gate passes: {stage_counts['mechanical_gate_pass']}\n"
        f"- Technically eligible: {stage_counts['technical_eligibility_pass']}\n"
        f"- Explicit Vertex rights proven: {stage_counts['explicit_vertex_rights_pass']}\n"
        f"- Scientific approvals: {stage_counts['scientific_approval_pass']}\n"
        f"- Paid submissions: {stage_counts['paid_execution_submitted']}\n\n"
        "Axis status: BLOCKED_AWAITING_NEW_AUTHORIZED_EVIDENCE. Required new evidence "
        "is listed in report.json; this package does not repeat source discovery.\n\n"
        "See report.json for criteria, source hashes, stage counts, and rejection "
        "codes; decisions.jsonl contains metadata-only per-candidate results. "
        "technically-eligible.jsonl is empty when no record passes.\n",
        encoding="utf-8",
    )
    sum_paths = [report_path, decisions_path, eligible_path, readme_path]
    sums = "".join(f"{sha256_file(path)}  {path.name}\n" for path in sum_paths)
    (out_dir / "SHA256SUMS.txt").write_text(sums, encoding="utf-8")

    print(
        json.dumps(
            {
                "output": relpath(out_dir),
                "raw_evidence_rows": report["scope"]["raw_evidence_rows"],
                "unique_decision_rows": len(decisions),
                "quota_position_pass": stage_counts["quota_position_pass"],
                "text_integrity_provenance_pass": stage_counts[
                    "text_integrity_provenance_pass"
                ],
                "mechanical_gate_pass": stage_counts["mechanical_gate_pass"],
                "technical_eligibility_pass": stage_counts["technical_eligibility_pass"],
                "rights_proven": stage_counts["explicit_vertex_rights_pass"],
                "scientific_approval": stage_counts["scientific_approval_pass"],
                "paid_execution": stage_counts["paid_execution_submitted"],
                "input_artifact_integrity": {
                    key: value["status"] for key, value in input_integrity.items()
                },
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return 0 if all_inputs_ok and schema26_ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
