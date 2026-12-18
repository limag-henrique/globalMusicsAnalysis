"""Verify and parse a frozen Official Charts UK annual singles capture offline."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

EXPECTED_PLAN = {
    "series_id": "UK_OFFICIAL_CHARTS_END_OF_YEAR_SINGLES_2025",
    "publisher": "Official Charts Company",
    "provider_code": "OFFICIAL_CHARTS_UK",
    "chart_name": "Official Charts End of Year Singles Chart",
    "market_code": "GB",
    "period_year": 2025,
    "period_start": "2025-01-01",
    "period_end": "2025-12-31",
    "expected_depth": 100,
    "url": "https://www.officialcharts.com/charts/end-of-year-singles-chart/",
}


def sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def json_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def jsonl_bytes(rows: list[dict[str, Any]]) -> bytes:
    return b"".join(
        (json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode(
            "utf-8"
        )
        for row in rows
    )


def read_evidence(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Required evidence file is missing or a symlink: {path}")
    return path.read_bytes()


def parse_json_object(raw: bytes, label: str) -> dict[str, Any]:
    value = json.loads(raw.decode("utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a JSON object")
    return value


def sidecar_matches(raw: bytes, digest: str, filename: str) -> bool:
    return raw in {
        f"{digest}  {filename}\n".encode("ascii"),
        f"{digest}  {filename}\r\n".encode("ascii"),
    }


def verify_plan(root: Path) -> tuple[dict[str, Any], bytes, str]:
    plan_bytes = read_evidence(root / "capture-plan.json")
    sidecar = read_evidence(root / "capture-plan.sha256")
    plan_sha = sha256_bytes(plan_bytes)
    if not sidecar_matches(sidecar, plan_sha, "capture-plan.json"):
        raise ValueError("Capture-plan sidecar does not match its bytes")
    plan = parse_json_object(plan_bytes, "capture plan")
    for key, expected in EXPECTED_PLAN.items():
        if type(plan.get(key)) is not type(expected) or plan[key] != expected:
            raise ValueError(f"Capture plan does not match the bounded series: {key}")
    if plan.get("schema_version") != "official-charts-annual-capture-plan-v1":
        raise ValueError("Unexpected source-plan schema")
    if plan.get("transport_policy") != {
        "client": "shared PacedHTTP",
        "max_requests": 1,
        "follow_redirects": False,
        "retries": 0,
        "stop_on_non_200": True,
    }:
        raise ValueError("Frozen transport policy changed")
    if urlparse(plan["url"]).hostname != "www.officialcharts.com":
        raise ValueError("Source URL is outside the official publisher domain")
    return plan, plan_bytes, plan_sha


def verify_bundle(
    root: Path, plan: dict[str, Any], plan_sha: str
) -> tuple[bytes, dict[str, Any], str]:
    capture_bytes = read_evidence(root / "capture.json")
    body = read_evidence(root / "response-body.bin")
    manifest_bytes = read_evidence(root / "manifest.json")
    manifest_sidecar = read_evidence(root / "manifest.sha256")
    progress_bytes = read_evidence(root / "capture-progress.json")
    capture = parse_json_object(capture_bytes, "capture metadata")
    manifest = parse_json_object(manifest_bytes, "capture manifest")
    progress = parse_json_object(progress_bytes, "capture progress")
    manifest_sha = sha256_bytes(manifest_bytes)
    body_sha = sha256_bytes(body)
    capture_sha = sha256_bytes(capture_bytes)
    if not sidecar_matches(manifest_sidecar, manifest_sha, "manifest.json"):
        raise ValueError("Capture-manifest sidecar does not match its bytes")
    if (
        manifest.get("schema_version") != "official-charts-capture-bundle-v1"
        or manifest.get("series_id") != plan["series_id"]
        or manifest.get("requested_url") != plan["url"]
        or type(manifest.get("status_code")) is not int
        or manifest["status_code"] != 200
        or manifest.get("files") != {"capture.json": capture_sha, "response-body.bin": body_sha}
    ):
        raise ValueError("Capture manifest does not bind the response bytes")
    trace = capture.get("pacedhttp_trace")
    if (
        capture.get("schema_version") != "official-charts-http-capture-v1"
        or capture.get("series_id") != plan["series_id"]
        or capture.get("requested_url") != plan["url"]
        or capture.get("response_url") != plan["url"]
        or capture.get("redirect_history") != []
        or capture.get("status_code") != 200
        or capture.get("body_path") != "response-body.bin"
        or type(capture.get("body_bytes")) is not int
        or capture["body_bytes"] != len(body)
        or capture.get("body_sha256") != body_sha
        or capture.get("capture_plan_sha256") != plan_sha
        or not isinstance(trace, list)
        or len(trace) != 1
        or trace[0].get("url") != plan["url"]
        or type(trace[0].get("status")) is not int
        or trace[0]["status"] != 200
        or progress.get("schema_version") != "official-charts-capture-progress-v1"
        or progress.get("capture_plan_sha256") != plan_sha
        or progress.get("series")
        != [
            {
                "series_id": plan["series_id"],
                "status_code": 200,
                "body_bytes": len(body),
                "body_sha256": body_sha,
                "manifest_sha256": manifest_sha,
                "transport_trace_events": 1,
            }
        ]
        or progress.get("stop_reason") is not None
    ):
        raise ValueError("Capture metadata, progress, or transport trace do not match")
    return body, manifest, manifest_sha


def parse_rankings(body: bytes, plan: dict[str, Any]) -> tuple[list[dict[str, Any]], str]:
    soup = BeautifulSoup(body, "html.parser")
    page_title = soup.title.get_text(" ", strip=True) if soup.title else ""
    page_text = soup.get_text(" ", strip=True)
    if page_title != "End of Year Singles Chart | Official Charts":
        raise ValueError(f"Unexpected official page title: {page_title!r}")
    for expected_text in (
        "End of Year Singles Chart 2025",
        "The UK's Top 100 biggest singles of the year",
        "covering the period from January to December",
    ):
        if expected_text not in page_text:
            raise ValueError(f"Official page is missing its scope statement: {expected_text}")

    items = [
        item for item in soup.select("div.chart-item") if "chart-ad" not in item.get("class", [])
    ]
    if len(items) != plan["expected_depth"]:
        raise ValueError(f"Expected exactly 100 non-ad chart items; found {len(items)}")
    rows: list[dict[str, Any]] = []
    for item in items:
        rank_node = item.select_one("span.chart-key")
        title_node = item.select_one("a.chart-name")
        artist_node = item.select_one("a.chart-artist")
        if rank_node is None or title_node is None or artist_node is None:
            raise ValueError("A chart item lacks its explicit rank, title, or artist")
        rank_label = rank_node.get_text(" ", strip=True)
        match = re.fullmatch(r"Number ([1-9][0-9]{0,2})", rank_label)
        if match is None:
            raise ValueError(f"Unexpected explicit rank label: {rank_label!r}")
        movement_node = title_node.select_one(".movement-icon")
        movement = movement_node.get_text(" ", strip=True) if movement_node else None
        if movement_node:
            movement_node.decompose()
        title = title_node.get_text(" ", strip=True)
        artist = artist_node.get_text(" ", strip=True)
        title_path = title_node.get("href")
        artist_path = artist_node.get("href")
        if (
            not title
            or not artist
            or not isinstance(title_path, str)
            or not title_path.startswith("/songs/")
            or not isinstance(artist_path, str)
            or not artist_path.startswith("/artist/")
        ):
            raise ValueError(f"A chart item has invalid title/artist metadata at {rank_label}")
        rows.append(
            {
                "series_id": plan["series_id"],
                "provider_code": plan["provider_code"],
                "chart_family": plan["chart_name"],
                "chart_category": "annual_singles",
                "chart_market_code": plan["market_code"],
                "publisher_country_code": "GB",
                "reporting_year": plan["period_year"],
                "period_start": plan["period_start"],
                "period_end": plan["period_end"],
                "rank": int(match.group(1)),
                "position": int(match.group(1)),
                "source_rank_label": rank_label,
                "published_rank": rank_label,
                "title": title,
                "artist": artist,
                "artist_credit": artist,
                "provider_track_url": urljoin(plan["url"], title_path),
                "provider_artist_url": urljoin(plan["url"], artist_path),
                "movement_label": movement,
                "native_metric": (
                    "Official Charts says this annual ranking uses the weekly Official Singles "
                    "Chart formula; no numeric score is published in the captured source."
                ),
                "score": None,
                "source_url": plan["url"],
                "source_sha256": sha256_bytes(body),
            }
        )
    ranks = [row["rank"] for row in rows]
    if ranks != list(range(1, plan["expected_depth"] + 1)):
        raise ValueError("Explicit chart-rank labels are not the complete 1–100 sequence")
    if len({row["provider_track_url"] for row in rows}) != len(rows):
        raise ValueError("Provider track URLs are not unique")
    if len({(row["title"].casefold(), row["artist"].casefold()) for row in rows}) != len(rows):
        raise ValueError("Title/artist pairs are not unique")
    return rows, page_title


def atomic_write(path: Path, raw: bytes) -> None:
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_bytes(raw)
    os.replace(temporary, path)


def verify_and_parse(root: Path) -> dict[str, Any]:
    root = Path(os.path.abspath(root))
    if any(part.is_symlink() for part in (root, *root.parents)):
        raise ValueError("Capture root or one of its parents is a symbolic link")
    if not root.is_dir():
        raise ValueError(f"Capture directory does not exist: {root}")
    plan, plan_bytes, plan_sha = verify_plan(root)
    body, capture_manifest, capture_manifest_sha = verify_bundle(root, plan, plan_sha)
    rows, page_title = parse_rankings(body, plan)
    rankings_raw = jsonl_bytes(rows)
    body_sha = sha256_bytes(body)
    report = {
        "schema_version": "official-charts-annual-rankings-verification-v1",
        "series_id": plan["series_id"],
        "publisher": plan["publisher"],
        "market_code": plan["market_code"],
        "period_year": plan["period_year"],
        "period_start": plan["period_start"],
        "period_end": plan["period_end"],
        "page_title": page_title,
        "expected_depth": plan["expected_depth"],
        "positions_verified": len(rows),
        "explicit_numeric_rank_labels_verified": True,
        "rank_sequence": [rows[0]["rank"], rows[-1]["rank"]],
        "unique_provider_track_urls": len({row["provider_track_url"] for row in rows}),
        "capture_plan_sha256": plan_sha,
        "capture_manifest_sha256": capture_manifest_sha,
        "response_body_sha256": body_sha,
        "source_replay_proves_recording_identity": False,
        "core_selection_changed": False,
        "vertex_ready": False,
    }
    parser_bytes = Path(__file__).read_bytes()
    report_raw = json_bytes(report)
    files = {
        "rankings.jsonl": sha256_bytes(rankings_raw),
        "rankings-verification.json": sha256_bytes(report_raw),
    }
    manifest = {
        "schema_version": "official-charts-annual-rankings-manifest-v1",
        "series_id": plan["series_id"],
        "source_capture_manifest_sha256": capture_manifest_sha,
        "source_capture_status_code": capture_manifest["status_code"],
        "source_capture_plan_sha256": plan_sha,
        "parser_sha256": sha256_bytes(parser_bytes),
        "files": files,
    }
    manifest_raw = json_bytes(manifest)
    manifest_sha = sha256_bytes(manifest_raw)
    destinations = (
        "rankings.jsonl",
        "rankings-verification.json",
        "rankings-manifest.json",
        "rankings-manifest.sha256",
    )
    expected_outputs = (
        ("rankings.jsonl", rankings_raw),
        ("rankings-verification.json", report_raw),
        ("rankings-manifest.json", manifest_raw),
        ("rankings-manifest.sha256", f"{manifest_sha}  rankings-manifest.json\n".encode("ascii")),
    )
    present = [name for name in destinations if (root / name).exists()]
    if present:
        if set(present) != set(destinations):
            raise ValueError("Only part of the parsed evidence set exists")
        for name, expected in expected_outputs:
            if read_evidence(root / name) != expected:
                raise ValueError(f"Existing parsed evidence does not replay byte-for-byte: {name}")
    else:
        for name, raw in expected_outputs:
            atomic_write(root / name, raw)
    return {
        **report,
        "rankings_sha256": files["rankings.jsonl"],
        "rankings_manifest_sha256": manifest_sha,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture-dir", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(verify_and_parse(args.capture_dir), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
