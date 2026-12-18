"""Capture a bounded Billboard Philippines annual source plan via shared PacedHTTP."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from chart_observatory.lyrics.quota_acquisition import PacedHTTP, shared_provider_scheduler_path

SERIES_ID = re.compile(r"^[A-Z0-9_]+$")
BLOCK_STATUSES = {401, 403, 429, 451}


def sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def json_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def atomic_write(path: Path, raw: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_bytes(raw)
    os.replace(temporary, path)


def validate_plan(plan: Any) -> list[dict[str, Any]]:
    if (
        not isinstance(plan, dict)
        or plan.get("schema_version") != "billboard-ph-annual-source-plan-v1"
    ):
        raise ValueError("Unexpected Billboard Philippines source-plan schema")
    rows = plan.get("series")
    if not isinstance(rows, list) or not rows:
        raise ValueError("Source plan must have at least one series")
    ids: set[str] = set()
    urls: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Every planned source series must be an object")
        series_id = row.get("series_id")
        url = row.get("url")
        parsed = urlparse(url) if isinstance(url, str) else None
        if not isinstance(series_id, str) or not SERIES_ID.fullmatch(series_id) or series_id in ids:
            raise ValueError("Source series IDs must be unique uppercase identifiers")
        if (
            parsed is None
            or parsed.scheme != "https"
            or parsed.hostname != "billboardphilippines.com"
            or parsed.query
            or parsed.fragment
            or url in urls
        ):
            raise ValueError(
                "Every source URL must be a unique canonical HTTPS Billboard Philippines URL"
            )
        if row.get("market_code") != "PH":
            raise ValueError("This bounded plan accepts only Philippine market series")
        if row.get("publisher") != "Billboard Philippines":
            raise ValueError("Source publisher must be Billboard Philippines")
        if type(row.get("period_year")) is not int or not 2000 <= row["period_year"] <= 2100:
            raise ValueError("Source year must be an integer")
        if type(row.get("expected_depth")) is not int or not 1 <= row["expected_depth"] <= 100:
            raise ValueError("Expected depth must be an integer from 1 to 100")
        if not isinstance(row.get("chart_name"), str) or not row["chart_name"].strip():
            raise ValueError("Source chart name is required")
        if not isinstance(row.get("coverage_note"), str) or not row["coverage_note"].strip():
            raise ValueError("Coverage note is required")
        ids.add(series_id)
        urls.add(url)
    return rows


def read_existing_capture(
    directory: Path, *, row: dict[str, Any], plan_sha256: str
) -> dict[str, Any]:
    capture_bytes = (directory / "capture.json").read_bytes()
    body = (directory / "response-body.bin").read_bytes()
    manifest_bytes = (directory / "manifest.json").read_bytes()
    sidecar = (directory / "manifest.sha256").read_bytes()
    manifest_sha = sha256_bytes(manifest_bytes)
    if sidecar not in (
        f"{manifest_sha}  manifest.json\n".encode(),
        f"{manifest_sha}  manifest.json\r\n".encode(),
    ):
        raise ValueError(f"Existing capture manifest sidecar does not match: {directory}")
    manifest = json.loads(manifest_bytes)
    capture = json.loads(capture_bytes)
    files = manifest.get("files") if isinstance(manifest, dict) else None
    if (
        not isinstance(files, dict)
        or files
        != {"capture.json": sha256_bytes(capture_bytes), "response-body.bin": sha256_bytes(body)}
        or manifest.get("schema_version") != "billboard-ph-capture-bundle-v1"
        or capture.get("schema_version") != "billboard-ph-http-capture-v1"
        or capture.get("series_id") != row["series_id"]
        or capture.get("requested_url") != row["url"]
        or capture.get("capture_plan_sha256") != plan_sha256
        or capture.get("body_sha256") != sha256_bytes(body)
        or capture.get("body_bytes") != len(body)
    ):
        raise ValueError(f"Existing capture does not match the pinned plan: {directory}")
    return capture


def write_capture(directory: Path, *, capture: dict[str, Any], body: bytes) -> str:
    directory.parent.mkdir(parents=True, exist_ok=True)
    if directory.exists():
        raise FileExistsError(f"Refusing to replace an existing capture directory: {directory}")
    temporary = Path(tempfile.mkdtemp(prefix=f".{directory.name}.", dir=directory.parent))
    try:
        capture_bytes = json_bytes(capture)
        (temporary / "capture.json").write_bytes(capture_bytes)
        (temporary / "response-body.bin").write_bytes(body)
        manifest = {
            "schema_version": "billboard-ph-capture-bundle-v1",
            "series_id": capture["series_id"],
            "requested_url": capture["requested_url"],
            "status_code": capture["status_code"],
            "files": {
                "capture.json": sha256_bytes(capture_bytes),
                "response-body.bin": sha256_bytes(body),
            },
        }
        manifest_bytes = json_bytes(manifest)
        (temporary / "manifest.json").write_bytes(manifest_bytes)
        manifest_sha = sha256_bytes(manifest_bytes)
        (temporary / "manifest.sha256").write_bytes(
            f"{manifest_sha}  manifest.json\n".encode("ascii")
        )
        os.replace(temporary, directory)
        return manifest_sha
    except Exception:
        shutil.rmtree(temporary, ignore_errors=True)
        raise


def capture_plan(plan_path: Path, output_root: Path, project_root: Path) -> dict[str, Any]:
    project_root = project_root.resolve(strict=True)
    plan_path = plan_path.resolve(strict=True)
    output_root = output_root.resolve()
    if not plan_path.is_relative_to(project_root) or not output_root.is_relative_to(project_root):
        raise ValueError("Plan and output root must stay inside the project")
    plan_bytes = plan_path.read_bytes()
    plan = json.loads(plan_bytes)
    rows = validate_plan(plan)
    plan_sha = sha256_bytes(plan_bytes)
    output_root.mkdir(parents=True, exist_ok=True)
    plan_snapshot = output_root / "capture-plan.json"
    plan_sidecar = output_root / "capture-plan.sha256"
    expected_sidecar = f"{plan_sha}  capture-plan.json\n".encode("ascii")
    if plan_snapshot.exists() or plan_sidecar.exists():
        if (
            not plan_snapshot.is_file()
            or not plan_sidecar.is_file()
            or plan_snapshot.read_bytes() != plan_bytes
            or plan_sidecar.read_bytes() not in (expected_sidecar, expected_sidecar[:-1] + b"\r\n")
        ):
            raise ValueError("Output root is already bound to a different source plan")
    else:
        atomic_write(plan_snapshot, plan_bytes)
        atomic_write(plan_sidecar, expected_sidecar)

    summary_path = output_root / "capture-progress.json"
    progress: list[dict[str, Any]] = []
    stop_reason: str | None = None
    cache_root = output_root / ".paced-http-cache"
    with httpx.Client(
        timeout=httpx.Timeout(30.0),
        follow_redirects=False,
        headers={"User-Agent": "ChartObservatory/0.1 annual chart source review"},
    ) as client:
        http = PacedHTTP(
            cache_root,
            client,
            cooldown_path=shared_provider_scheduler_path(),
            interval=0.5,
            follow_redirects=False,
        )
        for row in rows:
            directory = output_root / "captures" / row["series_id"]
            network_error_marker = directory / "network-error.json"
            if network_error_marker.exists():
                record = json.loads(network_error_marker.read_bytes())
                if (
                    not isinstance(record, dict)
                    or record.get("series_id") != row["series_id"]
                    or record.get("requested_url") != row["url"]
                    or record.get("capture_plan_sha256") != plan_sha
                ):
                    raise ValueError(
                        f"Existing network-error marker is not bound to the plan: {directory}"
                    )
                progress.append(record)
                stop_reason = f"previous_network_error:{row['series_id']}"
                atomic_write(
                    summary_path,
                    json_bytes(
                        {
                            "schema_version": "billboard-ph-capture-progress-v1",
                            "capture_plan_sha256": plan_sha,
                            "series": progress,
                            "stop_reason": stop_reason,
                        }
                    ),
                )
                break
            if directory.exists():
                capture = read_existing_capture(directory, row=row, plan_sha256=plan_sha)
                manifest_sha = sha256_bytes((directory / "manifest.json").read_bytes())
                record = {
                    "series_id": row["series_id"],
                    "status_code": capture["status_code"],
                    "body_sha256": capture["body_sha256"],
                    "capture_manifest_sha256": manifest_sha,
                    "reused": True,
                }
            else:
                http.start_trace()
                try:
                    response = http.get(row["url"])
                except Exception as exc:
                    error = {
                        "series_id": row["series_id"],
                        "requested_url": row["url"],
                        "status": "network_error",
                        "error_type": type(exc).__name__,
                        "captured_at_utc": datetime.now(UTC).isoformat(),
                        "pacedhttp_trace": http.trace,
                        "capture_plan_sha256": plan_sha,
                    }
                    record = error
                    atomic_write(directory / "network-error.json", json_bytes(error))
                    progress.append(record)
                    stop_reason = f"network_error:{row['series_id']}"
                    atomic_write(
                        summary_path,
                        json_bytes(
                            {
                                "schema_version": "billboard-ph-capture-progress-v1",
                                "capture_plan_sha256": plan_sha,
                                "series": progress,
                                "stop_reason": stop_reason,
                            }
                        ),
                    )
                    break
                body = response.content
                trace = http.trace
                if not any(event.get("url") == row["url"] for event in trace):
                    raise ValueError(
                        f"PacedHTTP trace omitted the requested URL: {row['series_id']}"
                    )
                capture = {
                    "schema_version": "billboard-ph-http-capture-v1",
                    "series_id": row["series_id"],
                    "publisher": row["publisher"],
                    "chart_name": row["chart_name"],
                    "market_code": row["market_code"],
                    "period_year": row["period_year"],
                    "expected_depth": row["expected_depth"],
                    "coverage_note": row["coverage_note"],
                    "capture_plan_sha256": plan_sha,
                    "requested_url": row["url"],
                    "response_url": str(response.url),
                    "redirect_history": [
                        {
                            "url": str(previous.url),
                            "status_code": previous.status_code,
                            "location": previous.headers.get("location"),
                        }
                        for previous in response.history
                    ],
                    "status_code": response.status_code,
                    "content_type": response.headers.get("content-type"),
                    "etag": response.headers.get("etag"),
                    "last_modified": response.headers.get("last-modified"),
                    "captured_at_utc": datetime.now(UTC).isoformat(),
                    "body_path": "response-body.bin",
                    "body_bytes": len(body),
                    "body_sha256": sha256_bytes(body),
                    "pacedhttp_trace": trace,
                }
                manifest_sha = write_capture(directory, capture=capture, body=body)
                record = {
                    "series_id": row["series_id"],
                    "status_code": response.status_code,
                    "body_bytes": len(body),
                    "body_sha256": sha256_bytes(body),
                    "capture_manifest_sha256": manifest_sha,
                    "reused": False,
                }
            progress.append(record)
            if record.get("status_code") != 200:
                status_code = record.get("status_code")
                status_kind = "access_block" if status_code in BLOCK_STATUSES else "http_status"
                stop_reason = f"{status_kind}:{status_code}:{row['series_id']}"
            atomic_write(
                summary_path,
                json_bytes(
                    {
                        "schema_version": "billboard-ph-capture-progress-v1",
                        "capture_plan_sha256": plan_sha,
                        "series": progress,
                        "stop_reason": stop_reason,
                    }
                ),
            )
            if stop_reason:
                break

    return {
        "capture_plan_sha256": plan_sha,
        "planned_series": len(rows),
        "captured_series": len(progress),
        "http_200_series": sum(row.get("status_code") == 200 for row in progress),
        "complete": len(progress) == len(rows)
        and all(row.get("status_code") == 200 for row in progress),
        "stop_reason": stop_reason,
        "progress": progress,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--plan",
        type=Path,
        default=Path("research/billboard_ph_annual_source_plan_2026-11-24.json"),
    )
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--project-root", type=Path, default=Path("."))
    args = parser.parse_args()
    result = capture_plan(args.plan, args.output_dir, args.project_root)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result["complete"] is not True:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
