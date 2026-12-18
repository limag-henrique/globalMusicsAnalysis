"""Capture a bounded list of official Apple Music annual playlists through shared PacedHTTP."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import runpy
import shutil
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from chart_observatory.lyrics.quota_acquisition import PacedHTTP, shared_provider_scheduler_path

PLAYLIST_ID_PATTERN = re.compile(r"^pl\.[a-f0-9]{32}$")
SERIES_ID_PATTERN = re.compile(r"^[A-Z0-9_]+$")
BLOCK_STATUSES = {401, 403, 429, 500, 502, 503, 504}
ITEM_SPECIFIC_PARSE_FAILURES = (
    "Playlist row ",
    "Playlist title or declared/observed track depth changed",
    "Track title differs between page representations",
    "Duplicate Apple song ID in playlist",
    "Playlist positions are incomplete",
)


def sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def json_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def stop_after_parse_failure(exc: Exception) -> bool:
    if isinstance(exc, json.JSONDecodeError):
        return True
    message = str(exc)
    if "Apple playlist structured data is missing" in message:
        return True
    return not message.startswith(ITEM_SPECIFIC_PARSE_FAILURES)


def atomic_write(path: Path, raw: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_bytes(raw)
    os.replace(temporary, path)


def validate_plan(plan: dict[str, Any]) -> list[dict[str, Any]]:
    if plan.get("schema_version") != "apple-music-annual-gap-source-plan-v1":
        raise ValueError("Unexpected Apple annual source-plan schema")
    rows = plan.get("series")
    if not isinstance(rows, list) or not rows:
        raise ValueError("Source plan must contain a nonempty series array")
    seen_ids: set[str] = set()
    seen_urls: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Source-plan entries must be JSON objects")
        series_id = row.get("series_id")
        market_code = row.get("market_code")
        market_name = row.get("market_name")
        period_year = row.get("period_year")
        expected_depth = row.get("expected_depth")
        url = row.get("url")
        parsed = urlparse(url) if isinstance(url, str) else None
        playlist_id = parsed.path.rstrip("/").split("/")[-1] if parsed else ""
        if not isinstance(series_id, str) or not SERIES_ID_PATTERN.fullmatch(series_id):
            raise ValueError(f"Invalid Apple series ID: {series_id}")
        if series_id in seen_ids:
            raise ValueError(f"Duplicate Apple series ID: {series_id}")
        if not isinstance(market_code, str) or not re.fullmatch(r"[A-Z]{2}", market_code):
            raise ValueError(f"Invalid chart market code for {series_id}")
        if not isinstance(market_name, str) or not market_name.strip():
            raise ValueError(f"Missing chart market name for {series_id}")
        if type(period_year) is not int or not 2000 <= period_year <= 2100:
            raise ValueError(f"Invalid reporting year for {series_id}")
        if type(expected_depth) is not int or not 1 <= expected_depth <= 104:
            raise ValueError(f"Invalid expected playlist depth for {series_id}")
        if (
            parsed is None
            or parsed.scheme != "https"
            or parsed.hostname != "music.apple.com"
            or not PLAYLIST_ID_PATTERN.fullmatch(playlist_id)
        ):
            raise ValueError(f"Source URL is not an official Apple playlist URL: {url}")
        if url in seen_urls:
            raise ValueError(f"Duplicate Apple playlist URL: {url}")
        seen_ids.add(series_id)
        seen_urls.add(url)
    return rows


def _load_existing_capture(
    output_dir: Path,
    *,
    series: dict[str, Any],
    plan_sha256: str,
) -> tuple[dict[str, Any], bytes, bytes]:
    manifest_bytes = (output_dir / "manifest.json").read_bytes()
    sidecar = (output_dir / "manifest.sha256").read_bytes()
    manifest_sha256 = sha256_bytes(manifest_bytes)
    sidecar_line = f"{manifest_sha256}  manifest.json".encode("ascii")
    if sidecar not in (sidecar_line + b"\n", sidecar_line + b"\r\n"):
        raise ValueError(f"Existing capture sidecar is invalid: {output_dir}")
    manifest = json.loads(manifest_bytes)
    if not isinstance(manifest, dict) or manifest.get("schema_version") != (
        "apple-music-capture-bundle-v1"
    ):
        raise ValueError(f"Existing capture manifest is invalid: {output_dir}")
    files = manifest.get("files")
    if not isinstance(files, dict) or set(files) != {"capture.json", "response-body.bin"}:
        raise ValueError(f"Existing capture file map is invalid: {output_dir}")
    capture_bytes = (output_dir / "capture.json").read_bytes()
    body = (output_dir / "response-body.bin").read_bytes()
    if sha256_bytes(capture_bytes) != files["capture.json"]:
        raise ValueError(f"Existing capture metadata checksum mismatch: {output_dir}")
    if sha256_bytes(body) != files["response-body.bin"]:
        raise ValueError(f"Existing capture body checksum mismatch: {output_dir}")
    capture = json.loads(capture_bytes)
    if (
        not isinstance(capture, dict)
        or capture.get("series_id") != series["series_id"]
        or capture.get("url") != series["url"]
        or capture.get("capture_plan_sha256") != plan_sha256
        or capture.get("body_sha256") != sha256_bytes(body)
        or capture.get("body_bytes") != len(body)
    ):
        raise ValueError(f"Existing capture does not match the frozen plan: {output_dir}")
    return capture, capture_bytes, body


def _write_capture(
    output_dir: Path,
    *,
    capture: dict[str, Any],
    body: bytes,
) -> str:
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=f".{output_dir.name}.", dir=output_dir.parent))
    try:
        capture_bytes = json_bytes(capture)
        (temporary / "capture.json").write_bytes(capture_bytes)
        (temporary / "response-body.bin").write_bytes(body)
        manifest = {
            "schema_version": "apple-music-capture-bundle-v1",
            "series_id": capture["series_id"],
            "url": capture["url"],
            "status_code": capture["status_code"],
            "files": {
                "capture.json": sha256_bytes(capture_bytes),
                "response-body.bin": sha256_bytes(body),
            },
        }
        manifest_bytes = json_bytes(manifest)
        (temporary / "manifest.json").write_bytes(manifest_bytes)
        manifest_sha256 = sha256_bytes(manifest_bytes)
        (temporary / "manifest.sha256").write_bytes(
            f"{manifest_sha256}  manifest.json\n".encode("ascii")
        )
        os.replace(temporary, output_dir)
        return manifest_sha256
    except Exception:
        shutil.rmtree(temporary, ignore_errors=True)
        raise


def capture_plan(plan_path: Path, output_root: Path, project_root: Path) -> dict[str, Any]:
    project_root = project_root.resolve()
    plan_path = plan_path.resolve(strict=True)
    output_root = output_root.resolve()
    if not plan_path.is_relative_to(project_root) or not output_root.is_relative_to(project_root):
        raise ValueError("Plan and output root must stay inside the project")
    plan_bytes = plan_path.read_bytes()
    plan = json.loads(plan_bytes)
    if not isinstance(plan, dict):
        raise ValueError("Source plan must be a JSON object")
    series_rows = validate_plan(plan)
    plan_sha256 = sha256_bytes(plan_bytes)
    output_root.mkdir(parents=True, exist_ok=True)
    saved_plan = output_root / "capture-plan.json"
    saved_sidecar = output_root / "capture-plan.sha256"
    expected_sidecar = f"{plan_sha256}  capture-plan.json\n".encode("ascii")
    if saved_plan.exists() or saved_sidecar.exists():
        if (
            not saved_plan.is_file()
            or not saved_sidecar.is_file()
            or saved_plan.read_bytes() != plan_bytes
            or saved_sidecar.read_bytes() not in (expected_sidecar, expected_sidecar[:-1] + b"\r\n")
        ):
            raise ValueError("Existing capture root is bound to a different source-plan snapshot")
    else:
        atomic_write(saved_plan, plan_bytes)
        atomic_write(saved_sidecar, expected_sidecar)

    parser_namespace = runpy.run_path(
        str(Path(__file__).with_name("parse_apple_music_playlist_capture.py"))
    )
    results: list[dict[str, Any]] = []
    summary_path = output_root / "capture-progress.json"
    stop_reason: str | None = None
    cache_root = output_root / ".paced-http-cache"

    with httpx.Client(
        timeout=httpx.Timeout(30.0),
        follow_redirects=True,
        headers={"User-Agent": "ChartObservatory/0.1 annual chart source review"},
    ) as client:
        http = PacedHTTP(
            cache_root,
            client,
            cooldown_path=shared_provider_scheduler_path(),
            interval=0.5,
            follow_redirects=True,
        )
        for series in series_rows:
            output_dir = output_root / "captures" / series["series_id"]
            error_marker = output_dir / "network-error.json"
            if error_marker.exists():
                stop_reason = f"previous_network_error:{series['series_id']}"
                results.append(json.loads(error_marker.read_bytes()))
                break

            reused = output_dir.exists()
            if reused:
                capture, capture_bytes, body = _load_existing_capture(
                    output_dir,
                    series=series,
                    plan_sha256=plan_sha256,
                )
            else:
                http.start_trace()
                started = len(http.trace)
                try:
                    response = http.get(series["url"])
                except Exception as exc:
                    record = {
                        "series_id": series["series_id"],
                        "url": series["url"],
                        "status": "network_error",
                        "error_type": type(exc).__name__,
                        "captured_at_utc": datetime.now(UTC).isoformat(),
                        "trace": http.trace[started:],
                        "capture_plan_sha256": plan_sha256,
                    }
                    atomic_write(error_marker, json_bytes(record))
                    results.append(record)
                    stop_reason = f"network_error:{series['series_id']}"
                    break
                trace = http.trace[started:]
                body = response.content
                response_history = [
                    {
                        "url": str(previous.url),
                        "status_code": previous.status_code,
                        "location": previous.headers.get("location"),
                    }
                    for previous in response.history
                ]
                capture = {
                    "schema_version": "apple-music-http-capture-v1",
                    "series_id": series["series_id"],
                    "market_code": series["market_code"],
                    "market_name": series["market_name"],
                    "period_year": series["period_year"],
                    "expected_depth": series["expected_depth"],
                    "capture_plan_sha256": plan_sha256,
                    "url": series["url"],
                    "response_url": str(response.url),
                    "redirect_history": response_history,
                    "status_code": response.status_code,
                    "content_type": response.headers.get("content-type"),
                    "location": response.headers.get("location"),
                    "captured_at_utc": datetime.now(UTC).isoformat(),
                    "body_path": "response-body.bin",
                    "body_bytes": len(body),
                    "body_sha256": sha256_bytes(body),
                    "trace": trace,
                }
                manifest_sha = _write_capture(
                    output_dir,
                    capture=capture,
                    body=body,
                )
                capture_bytes = (output_dir / "capture.json").read_bytes()
                if not any(event.get("url") == series["url"] for event in trace):
                    raise ValueError(
                        f"PacedHTTP trace omitted the requested URL: {series['series_id']}"
                    )

            status_code = capture.get("status_code")
            item: dict[str, Any] = {
                "series_id": series["series_id"],
                "market_code": series["market_code"],
                "period_year": series["period_year"],
                "url": series["url"],
                "status_code": status_code,
                "body_sha256": capture.get("body_sha256"),
                "capture_manifest_sha256": (
                    sha256_bytes((output_dir / "manifest.json").read_bytes())
                    if reused
                    else manifest_sha
                ),
                "reused": reused,
            }
            if status_code == 200:
                try:
                    rows, parsed_summary = parser_namespace["parse_capture_bytes"](
                        capture_bytes,
                        body,
                        expected_title=None,
                        market_name=series["market_name"],
                        market_code=series["market_code"],
                        period_year=series["period_year"],
                        expected_depth=series["expected_depth"],
                    )
                    item.update(
                        status="source_structure_verified",
                        playlist_title=parsed_summary["playlist_title"],
                        ranked_rows=len(rows),
                        rank_range=[rows[0]["position"], rows[-1]["position"]],
                        unique_apple_song_ids=parsed_summary["unique_apple_song_ids"],
                        missing_duration_count=parsed_summary["missing_duration_count"],
                    )
                except Exception as exc:
                    item.update(
                        status="source_parse_rejected",
                        error_type=type(exc).__name__,
                        error=str(exc),
                    )
                    if stop_after_parse_failure(exc):
                        stop_reason = f"source_parse_rejected:{series['series_id']}"
            else:
                item["status"] = f"http_{status_code}"
                if type(status_code) is int and status_code in BLOCK_STATUSES:
                    stop_reason = f"provider_block_or_failure:{status_code}:{series['series_id']}"
                elif type(status_code) is int and status_code not in {404, 410}:
                    stop_reason = f"unexpected_http_status:{status_code}:{series['series_id']}"

            results.append(item)
            atomic_write(
                summary_path,
                json_bytes(
                    {
                        "schema_version": "apple-music-capture-progress-v1",
                        "plan_sha256": plan_sha256,
                        "results": results,
                        "stop_reason": stop_reason,
                    }
                ),
            )
            if stop_reason:
                break

    complete = len(results) == len(series_rows) and all(
        item.get("status") == "source_structure_verified" for item in results
    )
    result = {
        "schema_version": "apple-music-capture-progress-v1",
        "status": "complete" if complete else "incomplete",
        "plan_path": str(plan_path),
        "plan_sha256": plan_sha256,
        "output_root": str(output_root),
        "planned_series_count": len(series_rows),
        "processed_series_count": len(results),
        "source_structure_verified_count": sum(
            item.get("status") == "source_structure_verified" for item in results
        ),
        "stop_reason": stop_reason,
        "results": results,
    }
    atomic_write(summary_path, json_bytes(result))
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--plan",
        type=Path,
        default=Path("research/apple_music_annual_gap_candidates_2026-11-24.json"),
    )
    parser.add_argument(
        "--output-root",
        type=Path,
        default=Path("data/runtime/apple-music-annual-captures-20261124-01"),
    )
    parser.add_argument("--project-root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    result = capture_plan(args.plan, args.output_root, args.project_root)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result["status"] != "complete":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
