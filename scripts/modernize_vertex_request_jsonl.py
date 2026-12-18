#!/usr/bin/env python3
"""Modernize a frozen Gemini Vertex JSONL package and bind it to private jobs."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from chart_observatory.lyrics.vertex_request_mapping import validate_vertex_memberships

ROOT = Path(__file__).resolve().parents[1]
MAX_REQUESTS = 150_000
MAX_INPUT_BYTES = 950_000_000
LEGACY_FIELDS = {"responseJsonSchema", "responseSchema", "responseMimeType"}
REQUEST_ID_PATTERN = re.compile(r"^[0-9a-f]{64}$")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_sha256(value: Any) -> str:
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def extract_request_payload(request: dict[str, Any], line_number: int) -> dict[str, Any]:
    matches: list[dict[str, Any]] = []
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
                matches.append(payload)
    if (
        len(matches) != 1
        or not isinstance(matches[0].get("request_id"), str)
        or not REQUEST_ID_PATTERN.fullmatch(matches[0]["request_id"])
        or not isinstance(matches[0].get("segments"), list)
        or not matches[0]["segments"]
    ):
        raise ValueError(f"request must contain exactly one SHA-256 request_id at line {line_number}")
    segment_ids = set()
    for segment in matches[0]["segments"]:
        if (
            not isinstance(segment, dict)
            or not isinstance(segment.get("id"), str)
            or not segment["id"]
            or not isinstance(segment.get("text"), str)
            or segment["id"] in segment_ids
        ):
            raise ValueError(f"request has invalid or duplicate segment metadata at line {line_number}")
        segment_ids.add(segment["id"])
    return matches[0]


def load_private_jobs(path: Path) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    if not path.is_file():
        raise FileNotFoundError(f"private automatic-preparation jobs file is required: {path}")
    digest_before = {"sha256": sha256_file(path), "bytes": path.stat().st_size}
    by_request: dict[str, dict[str, Any]] = {}
    candidate_ids: set[str] = set()
    with path.open("r", encoding="utf-8") as source:
        for line_number, line in enumerate(source, 1):
            if not line.strip():
                raise ValueError(f"blank private job row at line {line_number}")
            try:
                job = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"invalid private job JSON at line {line_number}") from exc
            request_id = job.get("request_id") if isinstance(job, dict) else None
            candidate_id = job.get("candidate_id") if isinstance(job, dict) else None
            if not isinstance(request_id, str) or not REQUEST_ID_PATTERN.fullmatch(request_id):
                raise ValueError(f"invalid private job request_id at line {line_number}")
            if not isinstance(candidate_id, str) or not candidate_id:
                raise ValueError(f"missing private job candidate_id at line {line_number}")
            if request_id in by_request or candidate_id in candidate_ids:
                raise ValueError(f"duplicate request or candidate identity in private jobs at line {line_number}")
            memberships = job.get("memberships")
            try:
                safe_memberships = validate_vertex_memberships(memberships)
            except ValueError as exc:
                raise ValueError(
                    f"private job has unsafe or invalid ranking memberships at line {line_number}"
                ) from exc
            by_request[request_id] = {
                "request_id": request_id,
                "candidate_id": candidate_id,
                "text_sha256": job.get("text_sha256"),
                "selection_sha256": job.get("selection_sha256"),
                "verification_sha256": job.get("verification_sha256"),
                "contract_sha256": job.get("contract_sha256"),
                "configured_model": job.get("configured_model"),
                "configured_location": job.get("configured_location"),
                "memberships": safe_memberships,
            }
            candidate_ids.add(candidate_id)
    if not by_request:
        raise ValueError("private jobs file contains no requests")
    digest_after = {"sha256": sha256_file(path), "bytes": path.stat().st_size}
    if digest_before != digest_after:
        raise RuntimeError("private jobs file changed while being read")
    return by_request, {"path": str(path.resolve()), **digest_before}


def modernize_requests(
    input_path: Path,
    output_dir: Path,
    *,
    jobs_path: Path | None = None,
    project_root: Path = ROOT,
) -> dict[str, Any]:
    input_path = input_path.resolve()
    output_dir = output_dir.resolve()
    jobs_path = (jobs_path or input_path.parent / "jobs.private.jsonl").resolve()
    runtime_root = (project_root / "data/runtime").resolve()
    if not output_dir.is_relative_to(runtime_root):
        raise ValueError("output directory must remain under data/runtime")
    if not input_path.is_file():
        raise FileNotFoundError(input_path)
    if output_dir.exists():
        raise FileExistsError(f"Refusing to overwrite existing output: {output_dir}")

    private_jobs, jobs_info = load_private_jobs(jobs_path)
    before = {"sha256": sha256_file(input_path), "bytes": input_path.stat().st_size}
    staging_dir = output_dir.with_name(output_dir.name + ".pending-" + uuid4().hex)
    staging_dir.mkdir(parents=True)
    output_path = staging_dir / "vertex-requests.jsonl"
    temporary_path = staging_dir / "vertex-requests.jsonl.part"
    mapping_path = staging_dir / "request-map.jsonl"
    output_digest = hashlib.sha256()
    mapping_digest = hashlib.sha256()
    output_bytes = 0
    mapping_bytes = 0
    request_count = 0
    used_request_ids: set[str] = set()
    used_candidate_ids: set[str] = set()
    try:
        with (
            input_path.open("rb") as source,
            temporary_path.open("xb") as destination,
            mapping_path.open("xb") as mapping,
        ):
            for line_number, line in enumerate(source, 1):
                if not line.strip():
                    raise ValueError(f"blank Gemini request row at line {line_number}")
                try:
                    row = json.loads(line)
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise ValueError(f"invalid JSONL row at line {line_number}") from exc
                if not isinstance(row, dict) or set(row) != {"request"} or not isinstance(row.get("request"), dict):
                    raise ValueError(f"expected Gemini {{\"request\": ...}} envelope at line {line_number}")
                request = row["request"]
                request_payload = extract_request_payload(request, line_number)
                request_id = request_payload["request_id"]
                job = private_jobs.get(request_id)
                if job is None:
                    raise ValueError(f"no private preparation job matches request_id at line {line_number}")
                if request_id in used_request_ids or job["candidate_id"] in used_candidate_ids:
                    raise ValueError(f"duplicate request or candidate identity at line {line_number}")
                generation = request.get("generationConfig")
                if not isinstance(generation, dict):
                    raise ValueError(f"missing generationConfig at line {line_number}")
                if "responseFormat" in generation:
                    raise ValueError(f"request is already modernized at line {line_number}")
                if "responseJsonSchema" in generation and "responseSchema" in generation:
                    raise ValueError(f"ambiguous legacy schema at line {line_number}")
                if generation.get("responseMimeType") != "application/json":
                    raise ValueError(f"legacy request is not in JSON mode at line {line_number}")
                schema = generation.get("responseJsonSchema", generation.get("responseSchema"))
                if not isinstance(schema, dict) or not schema:
                    raise ValueError(f"missing response schema at line {line_number}")

                source_request_sha256 = canonical_sha256(request)
                for field in LEGACY_FIELDS:
                    generation.pop(field, None)
                generation["responseFormat"] = [
                    {"text": {"mimeType": "application/json", "schema": schema}}
                ]
                encoded = json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
                destination.write(encoded)
                output_digest.update(encoded)
                output_bytes += len(encoded)
                modernized_request_sha256 = canonical_sha256(request)
                mapping_row = {
                    "request_index": request_count + 1,
                    **job,
                    "model_input_sha256": canonical_sha256(request_payload),
                    "source_request_sha256": source_request_sha256,
                    "modernized_request_sha256": modernized_request_sha256,
                }
                mapping_encoded = json.dumps(
                    mapping_row, ensure_ascii=False, sort_keys=True, separators=(",", ":")
                ).encode("utf-8") + b"\n"
                mapping.write(mapping_encoded)
                mapping_digest.update(mapping_encoded)
                mapping_bytes += len(mapping_encoded)
                request_count += 1
                used_request_ids.add(request_id)
                used_candidate_ids.add(job["candidate_id"])
                if request_count > MAX_REQUESTS:
                    raise ValueError(f"input exceeds the {MAX_REQUESTS}-request project cap")

        if request_count == 0:
            raise ValueError("input contains no requests")
        if used_request_ids != set(private_jobs):
            raise ValueError("private jobs and Gemini requests do not match one-to-one")
        if output_bytes > MAX_INPUT_BYTES:
            raise ValueError(f"modernized request file exceeds the {MAX_INPUT_BYTES}-byte planning target")
        after = {"sha256": sha256_file(input_path), "bytes": input_path.stat().st_size}
        if before != after:
            raise RuntimeError("source package changed during modernization")
        if sha256_file(jobs_path) != jobs_info["sha256"]:
            raise RuntimeError("private jobs file changed during modernization")

        temporary_path.replace(output_path)
        output_info = {
            "path": str(output_dir / "vertex-requests.jsonl"),
            "sha256": output_digest.hexdigest(),
            "bytes": output_bytes,
        }
        mapping_info = {
            "path": str(output_dir / "request-map.jsonl"),
            "sha256": mapping_digest.hexdigest(),
            "bytes": mapping_bytes,
            "records": request_count,
            "unique_request_ids": len(used_request_ids),
            "unique_candidate_ids": len(used_candidate_ids),
        }
        report = {
            "schema_version": "vertex-response-format-modernization-v2",
            "created_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "source": {"path": str(input_path), **before},
            "source_private_jobs": jobs_info,
            "output": output_info,
            "request_mapping": mapping_info,
            "request_count": request_count,
            "contract": "Gemini batch JSONL request wrapper with generationConfig.responseFormat[0].text",
            "legacy_response_fields_remaining": 0,
            "request_mapping_valid": True,
            "formal_vertex_ready": 0,
            "scientific_approval": False,
            "audio_transcription_equivalence_proven": False,
            "model_revision_resolution_required": True,
            "dispatch_allowed": False,
            "uploads": 0,
            "paid_calls": 0,
            "limitations": [
                "The request map contains identifiers, hashes, and chart memberships, never lyric text.",
                "Each embedded request_id is matched one-to-one to the private preparation job and candidate.",
                "The response-format conversion and request map do not establish scientific approval or Vertex eligibility.",
                "The frozen source package must be rebuilt from current audits before any dispatch decision.",
            ],
        }
        report_path = staging_dir / "report.json"
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        manifest = {
            "schema_version": "vertex-response-format-modernization-manifest-v2",
            "source": {"path": str(input_path), **before},
            "source_private_jobs": jobs_info,
            "artifacts": {
                "vertex-requests.jsonl": {"sha256": output_info["sha256"], "bytes": output_bytes},
                "request-map.jsonl": {"sha256": mapping_info["sha256"], "bytes": mapping_bytes},
                "report.json": {"sha256": sha256_file(report_path), "bytes": report_path.stat().st_size},
            },
            "request_count": request_count,
            "request_mapping_valid": True,
            "uploads": 0,
            "paid_calls": 0,
        }
        manifest_path = staging_dir / "manifest.json"
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (staging_dir / "manifest.sha256").write_text(
            sha256_file(manifest_path) + "  manifest.json\n", encoding="ascii"
        )
        staging_dir.rename(output_dir)
        return report
    except Exception:
        shutil.rmtree(staging_dir, ignore_errors=True)
        raise


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--jobs", type=Path, help="Private jobs JSONL; defaults to jobs.private.jsonl beside input")
    parser.add_argument("--output-dir", type=Path, required=True)
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    print(json.dumps(
        modernize_requests(args.input, args.output_dir, jobs_path=args.jobs),
        ensure_ascii=False,
        indent=2,
    ))
