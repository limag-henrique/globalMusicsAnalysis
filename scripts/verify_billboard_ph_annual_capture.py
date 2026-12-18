"""Verify Billboard Philippines capture bundles from one byte snapshot per artifact."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
from typing import Any

from capture_billboard_ph_annual_rankings import validate_plan


def read_bytes(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Required evidence file is missing: {path}")
    return path.read_bytes()


def sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def json_object(raw: bytes, label: str) -> dict[str, Any]:
    value = json.loads(raw.decode("utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a JSON object")
    return value


def sidecar_matches(raw: bytes, digest: str, filename: str) -> bool:
    accepted = {
        f"{digest}  {filename}\n".encode("ascii"),
        f"{digest}  {filename}\r\n".encode("ascii"),
    }
    return raw in accepted


def exact_plan_value(actual: Any, planned: Any) -> bool:
    return type(actual) is type(planned) and actual == planned


def verify_capture_root(root: Path) -> dict[str, Any]:
    unresolved_root = Path(os.path.abspath(root))
    if any(path.is_symlink() for path in (unresolved_root, *unresolved_root.parents)):
        raise ValueError("Capture root or one of its parents is a symbolic link")
    root = unresolved_root.resolve(strict=True)
    plan_bytes = read_bytes(root / "capture-plan.json")
    plan_sidecar = read_bytes(root / "capture-plan.sha256")
    plan_sha = sha256_bytes(plan_bytes)
    if not sidecar_matches(plan_sidecar, plan_sha, "capture-plan.json"):
        raise ValueError("Capture-plan sidecar does not match its bytes")
    plan = json_object(plan_bytes, "capture plan")
    rows = validate_plan(plan)

    progress_bytes = read_bytes(root / "capture-progress.json")
    progress = json_object(progress_bytes, "capture progress")
    records = progress.get("series")
    if (
        progress.get("schema_version") != "billboard-ph-capture-progress-v1"
        or progress.get("capture_plan_sha256") != plan_sha
        or not isinstance(records, list)
        or len(records) > len(rows)
    ):
        raise ValueError("Capture progress does not match the frozen plan")
    captures_root = root / "captures"
    if captures_root.is_symlink() or not captures_root.is_dir():
        raise ValueError("Capture root does not contain its captures directory")

    results: list[dict[str, Any]] = []
    for index, record in enumerate(records):
        if not isinstance(record, dict):
            raise ValueError("Capture progress entries must be objects")
        source = rows[index]
        if record.get("series_id") != source["series_id"]:
            raise ValueError("Capture progress is not the exact plan prefix")
        if record.get("status") == "network_error":
            error_dir = captures_root / source["series_id"]
            if error_dir.is_symlink() or not error_dir.is_dir():
                raise ValueError("Network error evidence directory is missing or a symbolic link")
            marker_path = error_dir / "network-error.json"
            marker_bytes = read_bytes(marker_path)
            marker = json_object(marker_bytes, "network error marker")
            if (
                marker.get("series_id") != source["series_id"]
                or marker.get("requested_url") != source["url"]
                or marker.get("capture_plan_sha256") != plan_sha
            ):
                raise ValueError("Network error marker is not bound to the current plan")
            if any(path.is_symlink() for path in error_dir.iterdir()) or {
                path.name for path in error_dir.iterdir()
            } != {"network-error.json"}:
                raise ValueError("Network error directory contains unlisted artifacts")
            results.append({"series_id": source["series_id"], "status": "network_error"})
            continue

        capture_dir = captures_root / source["series_id"]
        if capture_dir.is_symlink() or not capture_dir.is_dir():
            raise ValueError(
                f"Capture directory is missing or a symbolic link: {source['series_id']}"
            )
        capture_entries = list(capture_dir.iterdir())
        if (
            any(path.is_symlink() for path in capture_entries)
            or any(not path.is_file() for path in capture_entries)
            or {path.name for path in capture_entries}
            != {"capture.json", "response-body.bin", "manifest.json", "manifest.sha256"}
        ):
            raise ValueError(f"Capture directory has unlisted artifacts: {source['series_id']}")
        capture_bytes = read_bytes(capture_dir / "capture.json")
        body = read_bytes(capture_dir / "response-body.bin")
        manifest_bytes = read_bytes(capture_dir / "manifest.json")
        manifest_sidecar = read_bytes(capture_dir / "manifest.sha256")
        capture = json_object(capture_bytes, "capture metadata")
        manifest = json_object(manifest_bytes, "capture manifest")
        manifest_sha = sha256_bytes(manifest_bytes)
        body_sha = sha256_bytes(body)
        if not sidecar_matches(manifest_sidecar, manifest_sha, "manifest.json"):
            raise ValueError(f"Capture manifest sidecar mismatch: {source['series_id']}")
        expected_files = {
            "capture.json": sha256_bytes(capture_bytes),
            "response-body.bin": body_sha,
        }
        status = capture.get("status_code")
        trace = capture.get("pacedhttp_trace")
        if (
            manifest.get("schema_version") != "billboard-ph-capture-bundle-v1"
            or manifest.get("series_id") != source["series_id"]
            or manifest.get("requested_url") != source["url"]
            or type(manifest.get("status_code")) is not int
            or manifest.get("status_code") != status
            or manifest.get("files") != expected_files
            or record.get("capture_manifest_sha256") != manifest_sha
            or type(record.get("status_code")) is not int
            or type(status) is not int
            or status != record.get("status_code")
            or capture.get("schema_version") != "billboard-ph-http-capture-v1"
            or capture.get("series_id") != source["series_id"]
            or capture.get("requested_url") != source["url"]
            or not all(
                exact_plan_value(capture.get(field), source.get(field))
                for field in (
                    "publisher",
                    "chart_name",
                    "market_code",
                    "period_year",
                    "expected_depth",
                    "coverage_note",
                )
            )
            or capture.get("capture_plan_sha256") != plan_sha
            or capture.get("response_url") != source["url"]
            or capture.get("redirect_history") != []
            or capture.get("body_path") != "response-body.bin"
            or type(capture.get("body_bytes")) is not int
            or capture["body_bytes"] != len(body)
            or capture.get("body_sha256") != body_sha
            or record.get("body_sha256") != body_sha
            or not isinstance(trace, list)
            or len(trace) != 1
            or trace[0].get("url") != source["url"]
            or type(trace[0].get("status")) is not int
            or trace[0].get("status") != status
        ):
            raise ValueError(
                f"Capture bundle failed byte/hash/source validation: {source['series_id']}"
            )

        result = {
            "series_id": source["series_id"],
            "status_code": status,
            "body_bytes": len(body),
            "body_sha256": body_sha,
            "capture_manifest_sha256": manifest_sha,
            "transport_trace_events": len(trace),
        }
        if status == 403 and b"ki-cf-botcl=1" in body:
            result["classification"] = "http_403_anti_bot_challenge"
            result["rank_positions_verified"] = 0
        elif status == 200:
            result["classification"] = "http_200_capture_requires_offline_parser"
            result["rank_positions_verified"] = 0
        else:
            result["classification"] = "non_200_source_response"
            result["rank_positions_verified"] = 0
        results.append(result)

    expected_capture_dirs = {row["series_id"] for row in records}
    actual_capture_dirs = {path.name for path in captures_root.iterdir() if path.is_dir()}
    actual_capture_files = {path.name for path in captures_root.iterdir() if path.is_file()}
    if (
        actual_capture_dirs != expected_capture_dirs
        or actual_capture_files
        or any(path.is_symlink() for path in captures_root.iterdir())
    ):
        raise ValueError("Capture directory contains missing or unlisted source artifacts")
    for result in results:
        capture_dir = captures_root / result["series_id"]
        if result.get("status") == "network_error":
            expected_files = {"network-error.json"}
        else:
            expected_files = {
                "capture.json",
                "response-body.bin",
                "manifest.json",
                "manifest.sha256",
            }
        entries = list(capture_dir.iterdir())
        if (
            any(path.is_symlink() for path in entries)
            or any(not path.is_file() for path in entries)
            or {path.name for path in entries} != expected_files
        ):
            raise ValueError(f"Capture directory has unlisted artifacts: {result['series_id']}")

    statuses = [row.get("status_code") for row in results]
    if any(status != 200 for status in statuses[:-1]):
        raise ValueError("Capture proceeded after an earlier non-200 source response")
    complete = len(results) == len(rows) and all(status == 200 for status in statuses)
    stop_reason = progress.get("stop_reason")
    if complete and stop_reason is not None:
        raise ValueError("Complete capture progress unexpectedly declares a stop reason")
    if not complete and not stop_reason:
        raise ValueError("Incomplete capture progress must explain why capture stopped")
    if (
        results
        and type(results[-1].get("status_code")) is int
        and results[-1]["status_code"] in {401, 403, 429, 451}
    ):
        expected = f"access_block:{results[-1]['status_code']}:{results[-1]['series_id']}"
        if stop_reason not in {
            expected,
            f"http_status:{results[-1]['status_code']}:{results[-1]['series_id']}",
        }:
            raise ValueError("Access-block stop reason does not match the captured response")

    return {
        "capture_bundle_integrity_verified": True,
        "capture_plan_sha256": plan_sha,
        "planned_series": len(rows),
        "captured_series": len(results),
        "complete": complete,
        "positions_verified": 0,
        "stop_reason": stop_reason,
        "series": results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture-dir", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(verify_capture_root(args.capture_dir), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
