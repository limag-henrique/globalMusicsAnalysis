#!/usr/bin/env python3
"""Plan Vertex JSONL shard sizes without uploading or copying request bodies."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from chart_observatory.lyrics.vertex_request_mapping import validate_vertex_memberships

DEFAULT_MAX_REQUESTS = 150_000
VERTEX_MAX_REQUESTS_PER_JOB = 200_000
VERTEX_MAX_GCS_BYTES = 1_000_000_000
DEFAULT_MAX_BYTES = 950_000_000
DEPRECATED_GENERATION_FIELDS = {"responseJsonSchema", "responseSchema", "responseMimeType"}
REQUEST_ID_PATTERN = re.compile(r"^[0-9a-f]{64}$")


def canonical_request_sha256(request: dict[str, Any]) -> str:
    encoded = json.dumps(
        request, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def embedded_request_payload(request: dict[str, Any]) -> dict[str, Any] | None:
    found: list[Any] = []
    for content in request.get("contents", []):
        if not isinstance(content, dict) or content.get("role") != "user":
            continue
        for part in content.get("parts", []):
            if not isinstance(part, dict) or not isinstance(part.get("text"), str):
                continue
            try:
                payload = json.loads(part["text"])
            except json.JSONDecodeError:
                continue
            if isinstance(payload, dict) and "request_id" in payload:
                found.append(payload)
    if len(found) != 1 or not isinstance(found[0], dict):
        return None
    request_id = found[0].get("request_id")
    if not isinstance(request_id, str) or not REQUEST_ID_PATTERN.fullmatch(request_id):
        return None
    return found[0]


def embedded_request_id(request: dict[str, Any]) -> str | None:
    payload = embedded_request_payload(request)
    return payload.get("request_id") if payload else None


def load_request_map(path: Path) -> tuple[dict[int, dict[str, Any]], dict[str, Any]]:
    mapping: dict[int, dict[str, Any]] = {}
    request_ids: set[str] = set()
    candidate_ids: set[str] = set()
    digest = hashlib.sha256()
    byte_count = 0
    with path.open("rb") as source:
        for line_number, raw in enumerate(source, 1):
            digest.update(raw)
            byte_count += len(raw)
            try:
                row = json.loads(raw)
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValueError(f"invalid request-map JSON at line {line_number}") from exc
            if not isinstance(row, dict):
                raise ValueError(f"request-map row is not an object at line {line_number}")
            try:
                row["memberships"] = validate_vertex_memberships(row.get("memberships"))
            except ValueError as exc:
                raise ValueError(
                    f"request-map memberships are invalid at line {line_number}"
                ) from exc
            request_id = row.get("request_id")
            candidate_id = row.get("candidate_id")
            index = row.get("request_index")
            request_hash = row.get("modernized_request_sha256")
            model_input_hash = row.get("model_input_sha256")
            lineage_hashes = (
                row.get("text_sha256"),
                row.get("selection_sha256"),
                row.get("verification_sha256"),
                row.get("contract_sha256"),
            )
            if (
                index != line_number
                or not isinstance(request_id, str)
                or not REQUEST_ID_PATTERN.fullmatch(request_id)
                or not isinstance(candidate_id, str)
                or not candidate_id
                or not isinstance(request_hash, str)
                or not REQUEST_ID_PATTERN.fullmatch(request_hash)
                or not isinstance(model_input_hash, str)
                or not REQUEST_ID_PATTERN.fullmatch(model_input_hash)
                or any(
                    not isinstance(value, str) or not REQUEST_ID_PATTERN.fullmatch(value)
                    for value in lineage_hashes
                )
            ):
                raise ValueError(f"request-map identity fields are invalid at line {line_number}")
            if request_id in request_ids or candidate_id in candidate_ids:
                raise ValueError(f"request-map has duplicate request or candidate identity at line {line_number}")
            mapping[line_number] = row
            request_ids.add(request_id)
            candidate_ids.add(candidate_id)
    if not mapping:
        raise ValueError("request map contains no rows")
    return mapping, {
        "path": str(path.resolve()),
        "sha256": digest.hexdigest(),
        "bytes": byte_count,
        "records": len(mapping),
        "unique_request_ids": len(request_ids),
        "unique_candidate_ids": len(candidate_ids),
    }


def verify_package_manifest(
    manifest_path: Path,
    *,
    input_sha256: str,
    input_bytes: int,
    request_map_sha256: str,
    request_map_bytes: int,
    request_count: int,
) -> dict[str, Any]:
    raw = manifest_path.read_bytes()
    expected_sidecar = manifest_path.with_name("manifest.sha256").read_text(encoding="ascii")
    expected_sha256 = expected_sidecar.split()[0] if expected_sidecar.split() else ""
    actual_sha256 = hashlib.sha256(raw).hexdigest()
    if expected_sha256 != actual_sha256:
        raise ValueError("Vertex package manifest SHA-256 sidecar does not match")
    try:
        manifest = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError("Vertex package manifest is invalid JSON") from exc
    artifacts = manifest.get("artifacts", {}) if isinstance(manifest, dict) else {}
    request_artifact = artifacts.get("vertex-requests.jsonl", {})
    mapping_artifact = artifacts.get("request-map.jsonl", {})
    if request_artifact.get("sha256") != input_sha256:
        raise ValueError("Vertex request file hash differs from its package manifest")
    if mapping_artifact.get("sha256") != request_map_sha256:
        raise ValueError("request-map hash differs from its package manifest")
    if request_artifact.get("bytes") != input_bytes:
        raise ValueError("Vertex request file size differs from its package manifest")
    if mapping_artifact.get("bytes") != request_map_bytes:
        raise ValueError("request-map size differs from its package manifest")
    if manifest.get("request_count") != request_count:
        raise ValueError("Vertex request count differs from its package manifest")
    if manifest.get("request_mapping_valid") is not True:
        raise ValueError("Vertex package manifest does not confirm request mapping")
    return {
        "path": str(manifest_path.resolve()),
        "sha256": actual_sha256,
        "verified": True,
    }


def plan_shards(
    input_path: Path,
    *,
    max_requests: int,
    max_bytes: int,
    request_map_path: Path | None = None,
    package_manifest_path: Path | None = None,
) -> dict[str, Any]:
    if max_requests < 1 or max_requests > DEFAULT_MAX_REQUESTS:
        raise ValueError(f"max_requests must be between 1 and {DEFAULT_MAX_REQUESTS}")
    if max_bytes < 1 or max_bytes >= VERTEX_MAX_GCS_BYTES:
        raise ValueError(f"max_bytes must be below the {VERTEX_MAX_GCS_BYTES}-byte GCS input limit")

    request_map: dict[int, dict[str, Any]] = {}
    request_map_info = None
    package_manifest_info = None
    if request_map_path is not None:
        request_map, request_map_info = load_request_map(request_map_path)
        if package_manifest_path is None:
            raise ValueError("--package-manifest is required with --request-map")

    digest = hashlib.sha256()
    shards: list[dict[str, int]] = []
    total_requests = 0
    total_bytes = 0
    current_requests = 0
    current_bytes = 0
    modern_contract_requests = 0
    missing_generation_config = 0
    missing_response_format = 0
    invalid_response_format = 0
    deprecated_field_requests = 0
    invalid_envelope_requests = 0
    duplicate_opaque_key_requests = 0
    duplicate_request_id_requests = 0
    missing_request_id_requests = 0
    missing_mapping_requests = 0
    mapping_mismatch_requests = 0
    mapped_request_ids = 0
    seen_keys: set[UUID] = set()
    seen_request_ids: set[str] = set()
    with input_path.open("rb") as source:
        for line_number, line in enumerate(source, 1):
            digest.update(line)
            if not line.strip():
                raise ValueError(f"blank JSONL row at line {line_number}")
            try:
                row = json.loads(line)
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValueError(f"invalid JSONL row at line {line_number}") from exc
            current_index = total_requests + 1
            if not isinstance(row, dict) or not isinstance(row.get("request"), dict):
                invalid_envelope_requests += 1
            elif set(row) == {"key", "request"}:
                try:
                    key = UUID(str(row["key"]))
                except (TypeError, ValueError):
                    invalid_envelope_requests += 1
                else:
                    if key in seen_keys:
                        duplicate_opaque_key_requests += 1
                    else:
                        seen_keys.add(key)
            elif set(row) == {"request"}:
                request_payload = embedded_request_payload(row["request"])
                request_id = request_payload.get("request_id") if request_payload else None
                if request_id is None:
                    missing_request_id_requests += 1
                    missing_mapping_requests += 1
                elif request_id in seen_request_ids:
                    duplicate_request_id_requests += 1
                else:
                    seen_request_ids.add(request_id)
                    map_row = request_map.get(current_index)
                    if map_row is None:
                        missing_mapping_requests += 1
                    elif (
                        map_row.get("request_id") != request_id
                        or map_row.get("modernized_request_sha256")
                        != canonical_request_sha256(row["request"])
                        or map_row.get("model_input_sha256")
                        != canonical_request_sha256(request_payload)
                    ):
                        mapping_mismatch_requests += 1
                    else:
                        mapped_request_ids += 1
            else:
                invalid_envelope_requests += 1
            request = row.get("request") if isinstance(row, dict) else None
            generation = request.get("generationConfig") if isinstance(request, dict) else None
            if not isinstance(generation, dict):
                missing_generation_config += 1
            else:
                if DEPRECATED_GENERATION_FIELDS & generation.keys():
                    deprecated_field_requests += 1
                formats = generation.get("responseFormat")
                if formats is None:
                    missing_response_format += 1
                elif (
                    isinstance(formats, list)
                    and len(formats) == 1
                    and isinstance(formats[0], dict)
                    and isinstance(formats[0].get("text"), dict)
                    and formats[0]["text"].get("mimeType") == "application/json"
                    and isinstance(formats[0]["text"].get("schema"), dict)
                ):
                    modern_contract_requests += 1
                else:
                    invalid_response_format += 1
            line_bytes = len(line)
            if line_bytes > max_bytes:
                raise ValueError(f"one request at line {line_number} exceeds max_bytes")
            if current_requests and (
                current_requests >= max_requests
                or current_bytes + line_bytes > max_bytes
            ):
                shards.append({"request_count": current_requests, "bytes": current_bytes})
                current_requests = 0
                current_bytes = 0
            current_requests += 1
            current_bytes += line_bytes
            total_requests += 1
            total_bytes += line_bytes
            if total_requests > DEFAULT_MAX_REQUESTS:
                raise ValueError(
                    f"input contains more than the {DEFAULT_MAX_REQUESTS}-request project cap"
                )
    if current_requests:
        shards.append({"request_count": current_requests, "bytes": current_bytes})

    extra_request_map_records = max(0, len(request_map) - mapped_request_ids)
    package_manifest_info = None
    if request_map_info is not None:
        package_manifest_info = verify_package_manifest(
            package_manifest_path,
            input_sha256=digest.hexdigest(),
            input_bytes=total_bytes,
            request_map_sha256=request_map_info["sha256"],
            request_map_bytes=request_map_info["bytes"],
            request_count=total_requests,
        )
    mapping_artifact_verified = bool(
        request_map_info
        and package_manifest_info
        and extra_request_map_records == 0
        and mapped_request_ids == request_map_info["records"]
        and mapped_request_ids == sum(1 for _ in seen_request_ids)
        and mapping_mismatch_requests == 0
    )
    has_gemini_request_envelopes = bool(seen_request_ids) or missing_request_id_requests > 0
    mapping_gate_valid = (
        mapping_artifact_verified
        if request_map_info is not None
        else not has_gemini_request_envelopes
    )

    for shard in shards:
        if shard["request_count"] > VERTEX_MAX_REQUESTS_PER_JOB:
            raise AssertionError("planned shard exceeds Vertex request-count limit")
        if shard["bytes"] >= VERTEX_MAX_GCS_BYTES:
            raise AssertionError("planned shard exceeds Vertex GCS input limit")
    return {
        "schema_version": "vertex-request-shard-plan-v1",
        "planned_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "input_path": str(input_path.resolve()),
        "input_sha256": digest.hexdigest(),
        "request_count": total_requests,
        "input_bytes": total_bytes,
        "request_contract": {
            "modern_response_format_requests": modern_contract_requests,
            "missing_generation_config_requests": missing_generation_config,
            "missing_response_format_requests": missing_response_format,
            "invalid_response_format_requests": invalid_response_format,
            "deprecated_field_requests": deprecated_field_requests,
            "invalid_envelope_requests": invalid_envelope_requests,
            "unique_opaque_keys": len(seen_keys),
            "duplicate_opaque_key_requests": duplicate_opaque_key_requests,
            "unique_request_ids": len(seen_request_ids),
            "duplicate_request_id_requests": duplicate_request_id_requests,
            "missing_request_id_requests": missing_request_id_requests,
            "mapped_request_ids": mapped_request_ids,
            "missing_mapping_requests": missing_mapping_requests,
            "mapping_mismatch_requests": mapping_mismatch_requests,
            "extra_request_map_records": extra_request_map_records,
            "request_map_sha256": request_map_info["sha256"] if request_map_info else None,
            "request_map_verified": mapping_artifact_verified,
            "valid": (
                total_requests > 0
                and modern_contract_requests == total_requests
                and missing_generation_config == 0
                and missing_response_format == 0
                and invalid_response_format == 0
                and deprecated_field_requests == 0
                and invalid_envelope_requests == 0
                and duplicate_opaque_key_requests == 0
                and duplicate_request_id_requests == 0
                and missing_request_id_requests == 0
                and missing_mapping_requests == 0
                and mapping_mismatch_requests == 0
                and mapping_gate_valid
            ),
        },
        "request_map": request_map_info,
        "package_manifest": package_manifest_info,
        "project_max_evaluations": DEFAULT_MAX_REQUESTS,
        "max_requests_per_job": min(max_requests, VERTEX_MAX_REQUESTS_PER_JOB),
        "max_bytes_per_gcs_input": max_bytes,
        "vertex_max_bytes_per_gcs_input": VERTEX_MAX_GCS_BYTES,
        "shard_count": len(shards),
        "shards": shards,
        "shards_materialized": False,
        "uploads": 0,
        "paid_calls": 0,
        "formal_vertex_ready_count": 0,
        "dispatch_allowed": False,
        "limitations": [
            "This is a byte/count plan only; it does not validate scientific approval or eligibility.",
            "The 150,000 project ceiling is distinct from ranking-position quotas.",
            "Use the independent formal Vertex-ready gate before dispatch.",
            "Deprecated or missing response fields invalidate the JSONL request contract.",
            "Gemini JSONL keeps request_id inside request content; map it to candidate IDs outside model-visible input.",
        ],
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--request-map", type=Path)
    parser.add_argument("--package-manifest", type=Path)
    parser.add_argument("--max-requests", type=int, default=DEFAULT_MAX_REQUESTS)
    parser.add_argument("--max-bytes", type=int, default=DEFAULT_MAX_BYTES)
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    plan = plan_shards(
        args.input,
        max_requests=args.max_requests,
        max_bytes=args.max_bytes,
        request_map_path=args.request_map,
        package_manifest_path=args.package_manifest,
    )
    output = args.output.resolve()
    if output.exists():
        raise FileExistsError(f"Refusing to overwrite existing plan: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "plan_path": str(output),
        "request_count": plan["request_count"],
        "input_bytes": plan["input_bytes"],
        "shard_count": plan["shard_count"],
        "shards_materialized": False,
        "formal_vertex_ready_count": 0,
        "paid_calls": 0,
    }, indent=2))
