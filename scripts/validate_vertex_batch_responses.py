#!/usr/bin/env python3
"""Join and validate Google Vertex Gemini batch outputs without storing lyric text."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

try:
    from plan_vertex_request_shards import (
        canonical_request_sha256,
        embedded_request_payload,
        load_request_map,
        plan_shards,
    )
except ModuleNotFoundError:
    from scripts.plan_vertex_request_shards import (
        canonical_request_sha256,
        embedded_request_payload,
        load_request_map,
        plan_shards,
    )

from chart_observatory.lyrics.research_contract import ResearchAssessment
from chart_observatory.lyrics.review_protocol import TOPICS

ROOT = Path(__file__).resolve().parents[1]
MAX_REQUESTS = 150_000
MAX_INPUT_BYTES = 950_000_000


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def hash_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def expand_response_paths(paths: list[Path]) -> list[Path]:
    expanded = []
    for path in paths:
        resolved = path.resolve()
        if resolved.is_dir():
            expanded.extend(sorted(item for item in resolved.glob("*.jsonl") if item.is_file()))
        elif resolved.is_file():
            expanded.append(resolved)
        else:
            raise FileNotFoundError(resolved)
    unique = list(dict.fromkeys(expanded))
    if not unique:
        raise ValueError("no Vertex JSONL response files were found")
    return unique


def load_input_bindings(
    input_path: Path,
    request_map_path: Path,
    package_manifest_path: Path,
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    plan = plan_shards(
        input_path,
        max_requests=MAX_REQUESTS,
        max_bytes=MAX_INPUT_BYTES,
        request_map_path=request_map_path,
        package_manifest_path=package_manifest_path,
    )
    if not plan["request_contract"]["valid"]:
        raise ValueError("frozen Vertex input package failed request and mapping validation")
    map_by_index, map_info = load_request_map(request_map_path)
    if map_info["sha256"] != plan["request_contract"]["request_map_sha256"]:
        raise RuntimeError("request map changed during response validation")
    expected: dict[str, dict[str, Any]] = {}
    digest = hashlib.sha256()
    with input_path.open("rb") as source:
        for line_number, raw in enumerate(source, 1):
            digest.update(raw)
            try:
                row = json.loads(raw)
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValueError(f"invalid frozen request JSON at line {line_number}") from exc
            if not isinstance(row, dict) or set(row) != {"request"}:
                raise ValueError(f"invalid Gemini request envelope at line {line_number}")
            payload = embedded_request_payload(row["request"])
            mapping = map_by_index.get(line_number)
            if payload is None or mapping is None:
                raise ValueError(f"frozen request cannot be joined to its map at line {line_number}")
            request_id = payload["request_id"]
            segments = payload.get("segments")
            if (
                mapping.get("request_id") != request_id
                or mapping.get("modernized_request_sha256")
                != canonical_request_sha256(row["request"])
                or mapping.get("model_input_sha256") != canonical_request_sha256(payload)
                or not isinstance(segments, list)
            ):
                raise ValueError(f"frozen request differs from its verified map at line {line_number}")
            segment_ids = set()
            for segment in segments:
                if (
                    not isinstance(segment, dict)
                    or not isinstance(segment.get("id"), str)
                    or not segment["id"]
                    or not isinstance(segment.get("text"), str)
                    or segment["id"] in segment_ids
                ):
                    raise ValueError(f"invalid segment identity in frozen request at line {line_number}")
                segment_ids.add(segment["id"])
            if request_id in expected:
                raise ValueError("duplicate request_id in frozen Vertex input")
            expected[request_id] = {**mapping, "segment_ids": segment_ids}
    if digest.hexdigest() != plan["input_sha256"] or len(expected) != plan["request_count"]:
        raise RuntimeError("frozen Vertex input changed during response validation")
    return expected, {
        "input_sha256": plan["input_sha256"],
        "request_map_sha256": map_info["sha256"],
        "package_manifest_sha256": plan["package_manifest"]["sha256"],
        "request_count": len(expected),
    }


def assessment_record(
    output: dict[str, Any],
    expected: dict[str, Any],
    request_id: str,
) -> tuple[dict[str, Any], str]:
    status = output.get("status")
    response = output.get("response")
    base = {
        "request_id": request_id,
        "candidate_id": expected["candidate_id"],
        "text_sha256": expected["text_sha256"],
        "memberships": expected["memberships"],
        "model_version": response.get("modelVersion") if isinstance(response, dict) else None,
        "scientific_approval": False,
    }
    if not isinstance(status, str) or status:
        return {
            **base,
            "provider_status": "error",
            "assessment_status": "not_returned",
            "provider_status_sha256": hash_text(status) if isinstance(status, str) else None,
        }, "provider_error"
    if not isinstance(response, dict):
        return {
            **base,
            "provider_status": "success",
            "assessment_status": "invalid",
            "validation_error_class": "missing_response_object",
        }, "invalid_assessment"
    candidates = response.get("candidates")
    if not isinstance(candidates, list) or len(candidates) != 1:
        return {
            **base,
            "provider_status": "success",
            "assessment_status": "invalid",
            "response_sha256": canonical_request_sha256(response),
            "validation_error_class": "expected_one_candidate",
        }, "invalid_assessment"
    content = candidates[0].get("content") if isinstance(candidates[0], dict) else None
    parts = content.get("parts") if isinstance(content, dict) else None
    response_text = "".join(
        part["text"]
        for part in parts or []
        if isinstance(part, dict) and isinstance(part.get("text"), str)
    )
    if not response_text:
        return {
            **base,
            "provider_status": "success",
            "assessment_status": "invalid",
            "response_sha256": canonical_request_sha256(response),
            "validation_error_class": "missing_model_text",
        }, "invalid_assessment"
    response_hash = hash_text(response_text)
    try:
        raw = json.loads(response_text)
        assessment = ResearchAssessment.model_validate(raw)
        if assessment.request_id != request_id:
            raise ValueError("response request_id does not match frozen input")
        for topic, result in assessment.topics.items():
            if len(set(result.evidence_segments)) != len(result.evidence_segments):
                raise ValueError("topic contains duplicate evidence segments")
            if set(result.evidence_segments) - expected["segment_ids"]:
                raise ValueError("topic cites a segment outside the frozen request")
            if result.score > 0 and not result.evidence_segments:
                raise ValueError("positive topic score has no evidence segment")
        if assessment.status == "classified" and set(assessment.topics) != set(TOPICS):
            raise ValueError("classified response omits required topics")
    except (json.JSONDecodeError, TypeError, ValueError) as exc:
        return {
            **base,
            "provider_status": "success",
            "assessment_status": "invalid",
            "response_sha256": response_hash,
            "validation_error_class": type(exc).__name__,
        }, "invalid_assessment"

    record = {
        **base,
        "provider_status": "success",
        "assessment_status": "valid",
        "response_sha256": response_hash,
        "contract_version": assessment.contract_version,
        "classification_status": assessment.status,
        "topic_scores": {topic: item.score for topic, item in assessment.topics.items()},
        "evidence_segment_ids": {
            topic: item.evidence_segments for topic, item in assessment.topics.items()
        },
    }
    return record, "valid_assessment"


def validate_vertex_outputs(
    input_path: Path,
    request_map_path: Path,
    package_manifest_path: Path,
    response_paths: list[Path],
    output_dir: Path,
    *,
    project_root: Path = ROOT,
) -> dict[str, Any]:
    input_path = input_path.resolve()
    request_map_path = request_map_path.resolve()
    package_manifest_path = package_manifest_path.resolve()
    output_dir = output_dir.resolve()
    runtime_root = (project_root / "data/runtime").resolve()
    if not output_dir.is_relative_to(runtime_root):
        raise ValueError("output directory must remain under data/runtime")
    if output_dir.exists():
        raise FileExistsError(f"Refusing to overwrite existing results: {output_dir}")
    responses = expand_response_paths(response_paths)
    expected, frozen_info = load_input_bindings(
        input_path, request_map_path, package_manifest_path
    )
    staging_dir = output_dir.with_name(output_dir.name + ".pending-" + uuid4().hex)
    staging_dir.mkdir(parents=True)
    records_path = staging_dir / "validated-results.jsonl"
    record_digest = hashlib.sha256()
    record_bytes = 0
    record_count = 0
    counts = {
        "valid_assessments": 0,
        "provider_errors": 0,
        "invalid_assessments": 0,
        "unknown_request_ids": 0,
        "missing_request_ids": 0,
        "duplicate_response_request_ids": 0,
    }
    seen: set[str] = set()
    response_file_info = []
    try:
        with records_path.open("xb") as destination:
            for response_path in responses:
                file_digest = hashlib.sha256()
                file_bytes = 0
                row_count = 0
                with response_path.open("rb") as source:
                    for line_number, raw_line in enumerate(source, 1):
                        file_digest.update(raw_line)
                        file_bytes += len(raw_line)
                        row_count += 1
                        try:
                            output = json.loads(raw_line)
                        except (UnicodeDecodeError, json.JSONDecodeError):
                            counts["missing_request_ids"] += 1
                            result_row = {
                                "response_file": response_path.name,
                                "response_line": line_number,
                                "assessment_status": "invalid",
                                "validation_error_class": "invalid_json",
                                "scientific_approval": False,
                            }
                            category = "invalid_assessment"
                        else:
                            echoed_request = output.get("request") if isinstance(output, dict) else None
                            payload = (
                                embedded_request_payload(echoed_request)
                                if isinstance(echoed_request, dict)
                                else None
                            )
                            request_id = payload.get("request_id") if payload else None
                            if request_id is None:
                                counts["missing_request_ids"] += 1
                                result_row = {
                                    "response_file": response_path.name,
                                    "response_line": line_number,
                                    "assessment_status": "invalid",
                                    "validation_error_class": "missing_echoed_request_id",
                                    "scientific_approval": False,
                                }
                                category = "invalid_assessment"
                            elif request_id not in expected:
                                counts["unknown_request_ids"] += 1
                                result_row = {
                                    "response_file": response_path.name,
                                    "response_line": line_number,
                                    "request_id": request_id,
                                    "assessment_status": "unmapped",
                                    "validation_error_class": "unknown_request_id",
                                    "scientific_approval": False,
                                }
                                category = "unknown_request"
                            elif request_id in seen:
                                counts["duplicate_response_request_ids"] += 1
                                result_row = {
                                    "response_file": response_path.name,
                                    "response_line": line_number,
                                    "request_id": request_id,
                                    "candidate_id": expected[request_id]["candidate_id"],
                                    "assessment_status": "duplicate",
                                    "validation_error_class": "duplicate_response_request_id",
                                    "scientific_approval": False,
                                }
                                category = "duplicate_response"
                            else:
                                seen.add(request_id)
                                if (
                                    canonical_request_sha256(payload)
                                    != expected[request_id]["model_input_sha256"]
                                ):
                                    result_row = {
                                        "response_file": response_path.name,
                                        "response_line": line_number,
                                        "request_id": request_id,
                                        "candidate_id": expected[request_id]["candidate_id"],
                                        "assessment_status": "invalid",
                                        "validation_error_class": "echoed_model_input_mismatch",
                                        "scientific_approval": False,
                                    }
                                    category = "invalid_assessment"
                                elif (
                                    canonical_request_sha256(echoed_request)
                                    != expected[request_id]["modernized_request_sha256"]
                                ):
                                    result_row = {
                                        "response_file": response_path.name,
                                        "response_line": line_number,
                                        "request_id": request_id,
                                        "candidate_id": expected[request_id]["candidate_id"],
                                        "assessment_status": "invalid",
                                        "validation_error_class": "echoed_request_mismatch",
                                        "scientific_approval": False,
                                    }
                                    category = "invalid_assessment"
                                else:
                                    result_row, category = assessment_record(
                                        output, expected[request_id], request_id
                                    )
                                    result_row.update(
                                        response_file=response_path.name,
                                        response_line=line_number,
                                    )
                        counts_key = {
                            "valid_assessment": "valid_assessments",
                            "provider_error": "provider_errors",
                            "invalid_assessment": "invalid_assessments",
                        }.get(category)
                        if counts_key:
                            counts[counts_key] += 1
                        encoded = json.dumps(
                            result_row, ensure_ascii=False, sort_keys=True, separators=(",", ":")
                        ).encode("utf-8") + b"\n"
                        destination.write(encoded)
                        record_digest.update(encoded)
                        record_bytes += len(encoded)
                        record_count += 1
                response_file_info.append({
                    "path": str(response_path),
                    "sha256": file_digest.hexdigest(),
                    "bytes": file_bytes,
                    "records": row_count,
                })
            destination.flush()

        counts["missing_output_requests"] = len(set(expected) - seen)
        complete = (
            counts["valid_assessments"] == len(expected)
            and counts["provider_errors"] == 0
            and counts["invalid_assessments"] == 0
            and counts["unknown_request_ids"] == 0
            and counts["missing_request_ids"] == 0
            and counts["duplicate_response_request_ids"] == 0
            and counts["missing_output_requests"] == 0
        )
        report = {
            "schema_version": "vertex-batch-response-validation-v1",
            "validated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "frozen_package": frozen_info,
            "response_files": response_file_info,
            "input_request_count": len(expected),
            "output_record_count": record_count,
            "counts": counts,
            "all_responses_valid": complete,
            "scientific_approval": False,
            "uploads": 0,
            "paid_calls": 0,
            "result_artifact": {
                "path": str(output_dir / "validated-results.jsonl"),
                "sha256": record_digest.hexdigest(),
                "bytes": record_bytes,
            },
            "limitations": [
                "The echoed request_id and model-input hash are checked against the frozen private map.",
                "Scores are emitted only for schema-valid assessments with evidence segment IDs from the frozen request.",
                "This response validator does not grant scientific approval or change canonical lyrics.",
                "Provider error text and model justifications are not copied into the result ledger.",
            ],
        }
        report_path = staging_dir / "report.json"
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        manifest = {
            "schema_version": "vertex-batch-response-validation-manifest-v1",
            "frozen_package": frozen_info,
            "response_files": response_file_info,
            "artifacts": {
                "validated-results.jsonl": {
                    "sha256": record_digest.hexdigest(),
                    "bytes": record_bytes,
                },
                "report.json": {
                    "sha256": sha256_file(report_path),
                    "bytes": report_path.stat().st_size,
                },
            },
            "all_responses_valid": complete,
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
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--request-map", required=True, type=Path)
    parser.add_argument("--package-manifest", required=True, type=Path)
    parser.add_argument("--response", required=True, action="append", type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    result = validate_vertex_outputs(
        args.input,
        args.request_map,
        args.package_manifest,
        args.response,
        args.output_dir,
    )
    print(json.dumps({
        "output_dir": str(args.output_dir.resolve()),
        "input_request_count": result["input_request_count"],
        "output_record_count": result["output_record_count"],
        "counts": result["counts"],
        "all_responses_valid": result["all_responses_valid"],
        "uploads": 0,
        "paid_calls": 0,
    }, ensure_ascii=False, indent=2))
