#!/usr/bin/env python3
"""Build isolated Apple provider packets from the frozen annual-gap capture batch."""

from __future__ import annotations

import argparse
import hashlib
import json
import runpy
from pathlib import Path
from typing import Any

EXPECTED_PLAN_SHA256 = "f0220e1dc8044fa19fd0e579c544abd7ab8fd43bd0ab69bd11d079f71242c6b9"
EXPECTED_INDEX_SHA256 = "50e6dbb43cd69d5d628dc763bf97cca5f52cf72e42d13b8aec2384b3411fbc0b"
UNRANKED_2018_ERROR = "Playlist row 1 has no explicit numeric rankingText"


def sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def json_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def read_json(raw: bytes, label: str) -> dict[str, Any]:
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object in {label}")
    return value


def sidecar_matches(raw: bytes, digest: str, name: str) -> bool:
    line = f"{digest}  {name}".encode("ascii")
    return raw in (line + b"\n", line + b"\r\n")


def exact_value(actual: Any, expected: Any) -> bool:
    return type(actual) is type(expected) and actual == expected


def write_immutable(path: Path, raw: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if not path.is_file() or path.read_bytes() != raw:
            raise FileExistsError(f"Refusing to replace conflicting evidence: {path}")
        return
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_bytes(raw)
    temporary.replace(path)


def validate_capture(
    *,
    capture_root: Path,
    series: dict[str, Any],
    plan_sha256: str,
    progress_item: dict[str, Any],
    parser_tools: dict[str, Any],
) -> dict[str, Any]:
    capture_dir = capture_root / "captures" / series["series_id"]
    capture_bytes = (capture_dir / "capture.json").read_bytes()
    body_bytes = (capture_dir / "response-body.bin").read_bytes()
    capture_manifest_bytes = (capture_dir / "manifest.json").read_bytes()
    capture_sidecar_bytes = (capture_dir / "manifest.sha256").read_bytes()
    capture = read_json(capture_bytes, "capture metadata")
    capture_manifest = read_json(capture_manifest_bytes, "capture bundle manifest")
    capture_manifest_sha256 = sha256_bytes(capture_manifest_bytes)
    body_sha256 = sha256_bytes(body_bytes)

    if not sidecar_matches(capture_sidecar_bytes, capture_manifest_sha256, "manifest.json"):
        raise ValueError(f"Capture sidecar mismatch: {series['series_id']}")
    expected_files = {
        "capture.json": sha256_bytes(capture_bytes),
        "response-body.bin": body_sha256,
    }
    if (
        capture_manifest.get("schema_version") != "apple-music-capture-bundle-v1"
        or capture_manifest.get("series_id") != series["series_id"]
        or capture_manifest.get("url") != series["url"]
        or not exact_value(capture_manifest.get("status_code"), 200)
        or capture_manifest.get("files") != expected_files
        or capture.get("capture_plan_sha256") != plan_sha256
        or capture.get("body_sha256") != body_sha256
        or capture.get("url") != series["url"]
        or capture.get("series_id") != series["series_id"]
        or capture.get("market_code") != series["market_code"]
        or capture.get("market_name") != series["market_name"]
        or not exact_value(capture.get("period_year"), series["period_year"])
        or not exact_value(capture.get("expected_depth"), series["expected_depth"])
        or not exact_value(capture.get("status_code"), 200)
        or not exact_value(progress_item.get("status_code"), 200)
        or progress_item.get("capture_manifest_sha256") != capture_manifest_sha256
        or progress_item.get("body_sha256") != body_sha256
    ):
        raise ValueError(
            f"Capture metadata or hashes differ from frozen plan: {series['series_id']}"
        )

    trace = capture.get("trace")
    if not isinstance(trace, list) or len(trace) != 1 or not isinstance(trace[0], dict):
        raise ValueError(f"PacedHTTP trace missing: {series['series_id']}")
    trace_item = trace[0]
    cache_path = Path(trace_item.get("cache_path", "")).resolve()
    expected_cache_root = (capture_root / ".paced-http-cache").resolve()
    if (
        trace_item.get("url") != series["url"]
        or not exact_value(trace_item.get("status"), 200)
        or trace_item.get("body_sha256") != body_sha256
        or trace_item.get("raw_bytes_preserved") is not True
        or type(trace_item.get("cached")) is not bool
        or not cache_path.is_relative_to(expected_cache_root)
        or not cache_path.is_file()
    ):
        raise ValueError(f"PacedHTTP trace is invalid: {series['series_id']}")
    cache_bytes = cache_path.read_bytes()
    cache = read_json(cache_bytes, "PacedHTTP cache record")
    encoding = cache.get("encoding")
    if (
        type(cache.get("cache_schema_version")) is not int
        or cache.get("cache_schema_version") != 2
        or cache.get("url") != series["url"]
        or cache.get("final_url") != capture.get("response_url")
        or cache.get("body_sha256") != body_sha256
        or cache.get("content_type") != capture.get("content_type")
        or not isinstance(cache.get("body"), str)
        or not isinstance(encoding, str)
        or cache["body"].encode(encoding) != body_bytes
    ):
        raise ValueError(f"PacedHTTP cache differs from raw capture: {series['series_id']}")

    parser = parser_tools["parse_capture_bytes"]
    try:
        rows, parsed_summary = parser(
            capture_bytes,
            body_bytes,
            expected_title=None,
            market_name=series["market_name"],
            market_code=series["market_code"],
            period_year=series["period_year"],
            expected_depth=series["expected_depth"],
        )
        parse_error = None
    except ValueError as exc:
        rows, parsed_summary, parse_error = [], None, str(exc)

    expected_status = progress_item.get("status")
    if expected_status == "source_structure_verified":
        if (
            parse_error is not None
            or len(rows) != series["expected_depth"]
            or parsed_summary["positions_contiguous"] is not True
            or parsed_summary["explicit_ranking_text_count"] != series["expected_depth"]
            or progress_item.get("ranked_rows") != len(rows)
        ):
            raise ValueError(
                f"Verified capture no longer passes current parser: {series['series_id']}"
            )
    elif expected_status == "source_parse_rejected":
        if (
            series["period_year"] != 2018
            or parse_error != UNRANKED_2018_ERROR
            or progress_item.get("error") != parse_error
            or progress_item.get("error_type") != "ValueError"
        ):
            raise ValueError(f"Unexpected unranked capture rejection: {series['series_id']}")
    else:
        raise ValueError(
            f"Capture status is not eligible for this frozen batch: {series['series_id']}"
        )

    return {
        "series_id": series["series_id"],
        "market_code": series["market_code"],
        "market_name": series["market_name"],
        "period_year": series["period_year"],
        "expected_depth": series["expected_depth"],
        "status": expected_status,
        "capture_dir": capture_dir,
        "capture": capture,
        "capture_manifest_sha256": capture_manifest_sha256,
        "body_sha256": body_sha256,
        "cache_bytes": cache_bytes,
        "cache_sha256": sha256_bytes(cache_bytes),
        "rows": rows,
        "parse_error": parse_error,
    }


def build_batch(
    *,
    project_root: Path,
    plan_path: Path,
    capture_root: Path,
    index_path: Path,
    parsed_root: Path,
    provider_output_root: Path,
) -> dict[str, Any]:
    project_root = project_root.resolve()
    paths = [plan_path, capture_root, index_path, parsed_root, provider_output_root]
    resolved = [path.resolve() for path in paths]
    if not all(path.is_relative_to(project_root) for path in resolved):
        raise ValueError(
            "All Apple annual gap evidence and output paths must stay inside the project"
        )
    plan_path, capture_root, index_path, parsed_root, provider_output_root = resolved

    plan_bytes = plan_path.read_bytes()
    progress_bytes = (capture_root / "capture-progress.json").read_bytes()
    saved_plan_bytes = (capture_root / "capture-plan.json").read_bytes()
    saved_plan_sidecar = (capture_root / "capture-plan.sha256").read_bytes()
    index_bytes = index_path.read_bytes()
    plan_sha256 = sha256_bytes(plan_bytes)
    index_sha256 = sha256_bytes(index_bytes)
    if plan_sha256 != EXPECTED_PLAN_SHA256 or index_sha256 != EXPECTED_INDEX_SHA256:
        raise ValueError(
            "Frozen Apple gap plan or provider index differs from the reviewed snapshot"
        )
    if saved_plan_bytes != plan_bytes or not sidecar_matches(
        saved_plan_sidecar, plan_sha256, "capture-plan.json"
    ):
        raise ValueError("Capture run did not preserve the exact source-plan snapshot")

    plan = read_json(plan_bytes, "Apple annual gap source plan")
    index = read_json(index_bytes, "provider-series index")
    capture_tools = runpy.run_path(
        str(Path(__file__).with_name("capture_apple_music_annual_playlists.py"))
    )
    parser_tools = runpy.run_path(
        str(Path(__file__).with_name("parse_apple_music_playlist_capture.py"))
    )
    builder_tools = runpy.run_path(
        str(Path(__file__).with_name("build_apple_music_provider_series.py"))
    )
    verifier_tools = runpy.run_path(
        str(Path(__file__).with_name("verify_apple_music_provider_series.py"))
    )
    planned_series = capture_tools["validate_plan"](plan)
    progress = read_json(progress_bytes, "Apple capture progress")
    if (
        progress.get("schema_version") != "apple-music-capture-progress-v1"
        or progress.get("plan_sha256") != plan_sha256
        or not exact_value(progress.get("planned_series_count"), len(planned_series))
        or not exact_value(progress.get("processed_series_count"), len(planned_series))
        or progress.get("stop_reason") is not None
        or Path(progress.get("output_root", "")).resolve() != capture_root
    ):
        raise ValueError("Capture progress is incomplete or refers to a different source plan")
    progress_rows = progress.get("results")
    if not isinstance(progress_rows, list):
        raise ValueError("Capture progress has no result list")
    progress_by_id = {
        item.get("series_id"): item for item in progress_rows if isinstance(item, dict)
    }
    planned_ids = [item["series_id"] for item in planned_series]
    if len(progress_by_id) != len(progress_rows) or set(progress_by_id) != set(planned_ids):
        raise ValueError("Capture progress results do not uniquely cover the frozen plan")

    indexed_series = index.get("series")
    if not isinstance(indexed_series, list) or not exact_value(
        index.get("series_count"), len(indexed_series)
    ):
        raise ValueError("Provider-series index count is inconsistent with its series rows")
    indexed_ids = [row.get("series_id") for row in indexed_series if isinstance(row, dict)]
    if len(indexed_ids) != len(indexed_series) or len(set(indexed_ids)) != len(indexed_ids):
        raise ValueError("Provider-series index contains invalid or duplicate series IDs")
    overlap_ids = sorted(set(planned_ids) & set(indexed_ids))
    if overlap_ids:
        raise ValueError(
            f"Apple annual gap candidate already exists in the provider index: {overlap_ids}"
        )
    candidate_depth = sum(item["expected_depth"] for item in planned_series)
    index_snapshot_path = provider_output_root / "source-provider-series-index-v55.json"
    index_snapshot_relative = index_snapshot_path.relative_to(project_root).as_posix()
    gap_review = {
        "schema_version": "apple-music-annual-gap-review-v1",
        "source_scope": plan["source_scope"],
        "source_series_index_path": index_path.relative_to(project_root).as_posix(),
        "source_series_index_snapshot_path": index_snapshot_relative,
        "source_series_index_packet_copy": "source-capture/provider-series-index-v55.json",
        "source_series_index_sha256": index_sha256,
        "source_series_index_count": len(indexed_series),
        "source_ranked_position_memberships": index.get("ranked_position_memberships"),
        "candidate_plan_path": plan_path.relative_to(project_root).as_posix(),
        "candidate_plan_sha256": plan_sha256,
        "candidate_series_count": len(planned_series),
        "candidate_series_ids": planned_ids,
        "candidate_expected_positions": candidate_depth,
        "overlap_series_ids": overlap_ids,
        "overlap_memberships": 0,
        "index_mutation": False,
    }
    gap_review_bytes = json_bytes(gap_review)
    write_immutable(index_snapshot_path, index_bytes)

    captured: list[dict[str, Any]] = []
    for series in planned_series:
        captured.append(
            validate_capture(
                capture_root=capture_root,
                series=series,
                plan_sha256=plan_sha256,
                progress_item=progress_by_id[series["series_id"]],
                parser_tools=parser_tools,
            )
        )
    valid = [item for item in captured if item["status"] == "source_structure_verified"]
    unranked = [item for item in captured if item["status"] == "source_parse_rejected"]
    total_ranked_positions = sum(len(item["rows"]) for item in valid)
    if (
        len(planned_series) != 30
        or len(valid) != 23
        or len(unranked) != 7
        or total_ranked_positions != 2298
        or candidate_depth != 2998
    ):
        raise ValueError("Frozen annual-gap capture totals differ from the reviewed batch")

    build_packet = builder_tools["build_packet"]
    verify_packet = verifier_tools["verify_packet"]
    packets: list[dict[str, Any]] = []
    for item in valid:
        series_id = item["series_id"]
        parsed_dir = parsed_root / series_id
        output_dir = provider_output_root / series_id
        series = next(row for row in planned_series if row["series_id"] == series_id)
        if not parsed_dir.exists():
            parser_tools["write_packet"](
                item["capture_dir"],
                parsed_dir,
                project_root,
                expected_title=None,
                market_name=item["market_name"],
                market_code=item["market_code"],
                period_year=item["period_year"],
                expected_depth=item["expected_depth"],
            )
        if output_dir.exists():
            verified = verify_packet(output_dir, project_root)
        else:
            build_packet(
                item["capture_dir"],
                parsed_dir,
                output_dir,
                project_root,
                expected_title=None,
                market_name=item["market_name"],
                market_code=item["market_code"],
                period_year=item["period_year"],
                expected_depth=item["expected_depth"],
                expected_capture_manifest_sha256=item["capture_manifest_sha256"],
                capture_plan_bytes=plan_bytes,
                capture_progress_bytes=progress_bytes,
                paced_http_cache_bytes=item["cache_bytes"],
                index_gap_review_bytes=gap_review_bytes,
                index_snapshot_bytes=index_bytes,
                source_capture_relative_path=item["capture_dir"]
                .relative_to(project_root)
                .as_posix(),
                provider_series_relative_path=output_dir.relative_to(project_root).as_posix(),
            )
            verified = verify_packet(output_dir, project_root)
        expected_snapshot_links = {
            "series_id": series_id,
            "row_count": item["expected_depth"],
            "source_capture_manifest_sha256": item["capture_manifest_sha256"],
            "paced_http_cache_sha256": item["cache_sha256"],
            "source_plan_sha256": plan_sha256,
            "capture_progress_sha256": sha256_bytes(progress_bytes),
            "index_gap_review_sha256": sha256_bytes(gap_review_bytes),
        }
        if any(verified.get(key) != value for key, value in expected_snapshot_links.items()):
            raise ValueError(f"Provider packet does not match this frozen batch: {series_id}")
        packets.append(
            {
                "series_id": series_id,
                "row_count": item["expected_depth"],
                "provider_series_manifest_sha256": verified["manifest_sha256"],
                "ranking_sha256": verified["ranking_sha256"],
                "verified": True,
                "market_code": item["market_code"],
                "market_name": item["market_name"],
                "period_year": item["period_year"],
                "expected_depth": item["expected_depth"],
                "provider_packet_path": output_dir.relative_to(project_root).as_posix(),
                "source_capture_manifest_sha256": item["capture_manifest_sha256"],
                "source_body_sha256": item["body_sha256"],
                "paced_http_cache_sha256": item["cache_sha256"],
            }
        )

    unranked_records = [
        {
            "series_id": item["series_id"],
            "market_code": item["market_code"],
            "market_name": item["market_name"],
            "period_year": item["period_year"],
            "captured_playlist_depth": item["expected_depth"],
            "explicit_rank_count": 0,
            "exclusion_reason": item["parse_error"],
            "source_capture_manifest_sha256": item["capture_manifest_sha256"],
            "source_body_sha256": item["body_sha256"],
        }
        for item in unranked
    ]
    batch_summary = {
        "schema_version": "apple-music-annual-gap-build-v1",
        "candidate_plan_sha256": plan_sha256,
        "source_series_index_sha256": index_sha256,
        "source_series_index_snapshot_path": index_snapshot_relative,
        "index_gap_review_sha256": sha256_bytes(gap_review_bytes),
        "candidate_series_count": len(planned_series),
        "candidate_expected_positions": candidate_depth,
        "provider_series_packet_count": len(packets),
        "explicit_ranked_positions": total_ranked_positions,
        "unranked_review_only_count": len(unranked_records),
        "provider_packet_root": provider_output_root.relative_to(project_root).as_posix(),
        "catalog_index_mutation": False,
        "core_150k_mutation": False,
        "formal_vertex_ready": 0,
        "network_requests_during_build": 0,
        "series": packets,
        "unranked_review_only": unranked_records,
    }
    summary_path = provider_output_root / "batch-summary.json"
    summary_bytes = json_bytes(batch_summary)
    write_immutable(summary_path, summary_bytes)
    sidecar_path = provider_output_root / "batch-summary.sha256"
    write_immutable(
        sidecar_path,
        f"{sha256_bytes(summary_bytes)}  batch-summary.json\n".encode("ascii"),
    )
    return batch_summary


def main() -> None:
    project_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, default=project_root)
    parser.add_argument(
        "--plan",
        type=Path,
        default=Path("research/apple_music_annual_gap_candidates_2026-11-24.json"),
    )
    parser.add_argument(
        "--capture-root",
        type=Path,
        default=Path("data/runtime/apple-music-annual-captures-20261124-01"),
    )
    parser.add_argument(
        "--index",
        type=Path,
        default=Path("data/derived/annual_revision/provider_series/provider-series-index.json"),
    )
    parser.add_argument(
        "--parsed-root",
        type=Path,
        default=Path("data/runtime/apple-music-annual-parsed-20261124-01"),
    )
    parser.add_argument(
        "--provider-output-root",
        type=Path,
        default=Path(
            "data/derived/annual_revision/provider_series/apple-music-annual-gap-20261124-02"
        ),
    )
    args = parser.parse_args()
    root = args.project_root.resolve()

    def project_path(path: Path) -> Path:
        return path.resolve() if path.is_absolute() else (root / path).resolve()

    result = build_batch(
        project_root=root,
        plan_path=project_path(args.plan),
        capture_root=project_path(args.capture_root),
        index_path=project_path(args.index),
        parsed_root=project_path(args.parsed_root),
        provider_output_root=project_path(args.provider_output_root),
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
