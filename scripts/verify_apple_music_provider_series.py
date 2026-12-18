#!/usr/bin/env python3
"""Verify a self-contained Apple Music provider-series packet from one file snapshot."""

from __future__ import annotations

import argparse
import hashlib
import json
import runpy
import tempfile
from pathlib import Path
from typing import Any


def sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def json_object(raw: bytes, label: str) -> dict[str, Any]:
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object in {label}")
    return value


def sidecar_matches(raw: bytes, digest: str, name: str) -> bool:
    line = f"{digest}  {name}".encode("ascii")
    return raw in (line + b"\n", line + b"\r\n")


def read_tree(root: Path) -> dict[str, bytes]:
    snapshot: dict[str, bytes] = {}
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise ValueError(f"Packet contains a symlink: {path}")
        if path.is_file():
            snapshot[path.relative_to(root).as_posix()] = path.read_bytes()
        elif not path.is_dir():
            raise ValueError(f"Packet contains a non-regular file: {path}")
    return snapshot


def write_snapshot(root: Path, files: dict[str, bytes], prefix: str) -> None:
    for relative, content in files.items():
        if not relative.startswith(prefix):
            continue
        relative_path = relative.removeprefix(prefix)
        target = root / relative_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)


def verify_packet(packet_dir: Path, project_root: Path) -> dict[str, Any]:
    project_root = project_root.resolve()
    packet_dir = packet_dir.resolve(strict=True)
    if not packet_dir.is_relative_to(project_root):
        raise ValueError("Provider-series packet must remain inside the project")
    actual_files = read_tree(packet_dir)
    if not {"manifest.json", "manifest.sha256"}.issubset(actual_files):
        raise ValueError("Provider-series manifest or checksum sidecar is missing")

    manifest_bytes = actual_files["manifest.json"]
    manifest = json_object(manifest_bytes, "provider-series manifest")
    ordering_semantics = manifest.get("ordering_semantics", "published_rank")
    if ordering_semantics not in {"published_rank", "playlist_order"}:
        raise ValueError("Provider-series manifest has unsupported ordering semantics")
    expected_evidence_status = (
        "primary_source_verified"
        if ordering_semantics == "published_rank"
        else "playlist_order_only"
    )
    if (
        manifest.get("schema_version") != "annual-provider-series-v1"
        or manifest.get("provider_code") != "APPLE_MUSIC"
        or manifest.get("evidence_status") != expected_evidence_status
        or manifest.get("catalog_mutation") is not False
        or type(manifest.get("formal_vertex_ready")) is not int
        or manifest.get("formal_vertex_ready") != 0
    ):
        raise ValueError("Provider-series manifest has an unexpected schema or approval state")
    if manifest.get("packet_relative_path") != packet_dir.relative_to(project_root).as_posix():
        raise ValueError("Provider-series packet path differs from its stored provenance")
    manifest_sha256 = sha256_bytes(manifest_bytes)
    if not sidecar_matches(actual_files["manifest.sha256"], manifest_sha256, "manifest.json"):
        raise ValueError("Provider-series manifest checksum sidecar is invalid")

    artifact_section = manifest.get("artifacts")
    artifact_records = artifact_section.get("files") if isinstance(artifact_section, dict) else None
    if not isinstance(artifact_records, dict) or not artifact_records:
        raise ValueError("Provider-series manifest has no artifact checksum map")
    expected_paths = set(artifact_records) | {"manifest.json", "manifest.sha256"}
    if set(actual_files) != expected_paths:
        raise ValueError("Packet files differ from the complete artifact map")
    for relative, record in artifact_records.items():
        if (
            not isinstance(relative, str)
            or Path(relative).is_absolute()
            or ".." in Path(relative).parts
            or not isinstance(record, dict)
            or set(record) != {"sha256", "bytes"}
        ):
            raise ValueError("Packet artifact map contains an invalid path or record")
        raw = actual_files[relative]
        if (
            record.get("sha256") != sha256_bytes(raw)
            or type(record.get("bytes")) is not int
            or record["bytes"] != len(raw)
        ):
            raise ValueError(f"Packet artifact checksum or byte count differs: {relative}")

    ranking_bytes = actual_files.get("rankings.jsonl")
    if ranking_bytes is None or manifest.get("ranking_sha256") != sha256_bytes(ranking_bytes):
        raise ValueError("Provider ranking file is missing or its manifest hash differs")
    ranking_rows = [json.loads(line) for line in ranking_bytes.splitlines()]
    series_rows = manifest.get("series")
    if not isinstance(series_rows, list) or len(series_rows) != 1:
        raise ValueError("Provider manifest must contain exactly one annual series")
    series = series_rows[0]
    depth = series.get("reported_depth")
    if type(depth) is not int or len(ranking_rows) != depth:
        raise ValueError("Provider ranking row count differs from the declared depth")
    if [row.get("position") for row in ranking_rows] != list(range(1, depth + 1)):
        raise ValueError("Provider ranking positions are not contiguous from one")
    song_ids = [row.get("apple_music_song_id") for row in ranking_rows]
    if any(not isinstance(value, str) for value in song_ids) or len(set(song_ids)) != depth:
        raise ValueError("Provider ranking song IDs are missing or duplicated")
    if ordering_semantics == "published_rank":
        ordering_counts_match = (
            manifest.get("ranked_entry_count") == depth
            and manifest.get("playlist_order_entry_count", 0) == 0
            and series.get("ordering_semantics", "published_rank") == "published_rank"
            and series.get("observed_ranked_entries") == depth
            and series.get("observed_playlist_order_entries", 0) == 0
            and series.get("positions") == list(range(1, depth + 1))
            and series.get("playlist_order_indices", []) == []
            and all(
                type(row.get("published_rank")) is int
                and row.get("published_rank") == row.get("position")
                and row.get("ordering_semantics", "published_rank") == "published_rank"
                and row.get("evidence_status") == "published_ranking"
                for row in ranking_rows
            )
        )
    else:
        ordering_counts_match = (
            manifest.get("ranked_entry_count") == 0
            and manifest.get("playlist_order_entry_count") == depth
            and series.get("ordering_semantics") == "playlist_order"
            and series.get("observed_ranked_entries") == 0
            and series.get("observed_playlist_order_entries") == depth
            and series.get("positions") == []
            and series.get("playlist_order_indices") == list(range(1, depth + 1))
            and series.get("ties_or_gaps_as_published") is None
            and all(
                type(row.get("published_rank")) is str
                and row.get("published_rank") == f"playlist_order:{row.get('position')}"
                and row.get("ordering_semantics") == "playlist_order"
                and row.get("evidence_status") == "playlist_order_only"
                for row in ranking_rows
            )
        )
    if (
        not ordering_counts_match
        or series.get("period_start") is not None
        or series.get("period_end") is not None
        or series.get("strict_calendar_year_binding") is not False
    ):
        raise ValueError("Provider series depth or period fields are inconsistent")

    required = {
        "source-capture/capture.json",
        "source-capture/response-body.bin",
        "source-capture/manifest.json",
        "source-capture/manifest.sha256",
        "source-capture/paced-http-cache.json",
        "source-parse/positions.jsonl",
        "source-parse/audit-summary.json",
        "source-parse/manifest.json",
        "source-parse/manifest.sha256",
        "source-page.html",
        "build-summary.json",
    }
    if not required.issubset(actual_files):
        raise ValueError("Source or parser evidence is missing")

    capture = json_object(actual_files["source-capture/capture.json"], "capture metadata")
    market_code = manifest.get("chart_market_code")
    reporting_year = manifest.get("reporting_year")
    expected_series_id = f"APPLE_MUSIC_TOP_SONGS_{market_code}_{reporting_year}"
    if (
        manifest.get("series_id") != expected_series_id
        or (
            capture.get("series_id") is not None
            and manifest.get("series_id") != capture.get("series_id")
        )
        or manifest.get("source_capture_manifest_sha256")
        != sha256_bytes(actual_files["source-capture/manifest.json"])
        or manifest.get("paced_http_cache_sha256")
        != sha256_bytes(actual_files["source-capture/paced-http-cache.json"])
        or manifest.get("source_parse_manifest_sha256")
        != sha256_bytes(actual_files["source-parse/manifest.json"])
    ):
        raise ValueError("Provider manifest provenance hashes do not match packet snapshots")

    plan_bytes = None
    progress_bytes = None
    gap_review_bytes = None
    index_snapshot_bytes = None
    has_gap_provenance = manifest.get("source_plan_sha256") is not None
    gap_paths = {
        "source-capture/capture-plan.json",
        "source-capture/capture-progress.json",
        "source-capture/index-gap-review.json",
        "source-capture/provider-series-index-v55.json",
    }
    if has_gap_provenance:
        if not gap_paths.issubset(actual_files):
            raise ValueError(
                "Annual-gap provider packet is missing its portable evidence snapshots"
            )
        plan_bytes = actual_files["source-capture/capture-plan.json"]
        progress_bytes = actual_files["source-capture/capture-progress.json"]
        gap_review_bytes = actual_files["source-capture/index-gap-review.json"]
        index_snapshot_bytes = actual_files["source-capture/provider-series-index-v55.json"]
        if (
            manifest.get("source_plan_sha256") != sha256_bytes(plan_bytes)
            or manifest.get("capture_progress_sha256") != sha256_bytes(progress_bytes)
            or manifest.get("index_gap_review_sha256") != sha256_bytes(gap_review_bytes)
            or manifest.get("source_series_index_sha256") != sha256_bytes(index_snapshot_bytes)
        ):
            raise ValueError("Annual-gap provenance hashes differ from portable snapshots")
        plan = json_object(plan_bytes, "capture source plan")
        capture_tools = runpy.run_path(
            str(Path(__file__).with_name("capture_apple_music_annual_playlists.py"))
        )
        planned_rows = capture_tools["validate_plan"](plan)
        planned_ids = [row["series_id"] for row in planned_rows]
        gap_review = json_object(gap_review_bytes, "index gap review")
        if gap_review.get(
            "source_series_index_packet_copy"
        ) != "source-capture/provider-series-index-v55.json" or gap_review.get(
            "source_series_index_sha256"
        ) != sha256_bytes(index_snapshot_bytes):
            raise ValueError("Index gap review does not match its embedded index snapshot")
        source_index = json_object(index_snapshot_bytes, "captured provider-series index")
        indexed_rows = source_index.get("series")
        if (
            not isinstance(indexed_rows, list)
            or type(source_index.get("series_count")) is not int
            or source_index["series_count"] != len(indexed_rows)
        ):
            raise ValueError("Captured provider-series index has no series list")
        indexed_ids = [row.get("series_id") for row in indexed_rows if isinstance(row, dict)]
        index_path_text = gap_review.get("source_series_index_snapshot_path")
        if (
            len(indexed_ids) != len(indexed_rows)
            or len(set(indexed_ids)) != len(indexed_ids)
            or sorted(set(planned_ids) & set(indexed_ids)) != []
            or not isinstance(index_path_text, str)
            or Path(index_path_text).is_absolute()
            or ".." in Path(index_path_text).parts
            or gap_review.get("candidate_plan_sha256") != sha256_bytes(plan_bytes)
            or gap_review.get("candidate_series_ids") != planned_ids
            or gap_review.get("overlap_series_ids") != []
            or gap_review.get("overlap_memberships") != 0
            or gap_review.get("index_mutation") is not False
            or type(gap_review.get("candidate_series_count")) is not int
            or gap_review["candidate_series_count"] != len(planned_ids)
            or type(gap_review.get("candidate_expected_positions")) is not int
            or gap_review["candidate_expected_positions"]
            != sum(row["expected_depth"] for row in planned_rows)
            or type(gap_review.get("source_series_index_count")) is not int
            or gap_review["source_series_index_count"] != len(indexed_rows)
            or gap_review.get("source_ranked_position_memberships")
            != source_index.get("ranked_position_memberships")
        ):
            raise ValueError("Captured provider index does not prove the planned series were gaps")
    elif any(path in actual_files for path in gap_paths) or any(
        manifest.get(key) is not None
        for key in (
            "capture_progress_sha256",
            "index_gap_review_sha256",
            "source_series_index_sha256",
        )
    ):
        raise ValueError("Packet has partial annual-gap provenance")

    builder = runpy.run_path(str(Path(__file__).with_name("build_apple_music_provider_series.py")))
    build_packet = builder["build_packet"]
    capture_bytes = actual_files["source-capture/capture.json"]
    body_bytes = actual_files["source-capture/response-body.bin"]
    capture_manifest_bytes = actual_files["source-capture/manifest.json"]
    capture_sidecar_bytes = actual_files["source-capture/manifest.sha256"]
    cache_bytes = actual_files["source-capture/paced-http-cache.json"]
    parsed_summary = json_object(
        actual_files["source-parse/audit-summary.json"], "source parser summary"
    )
    market_name = (
        manifest.get("market_name")
        or parsed_summary.get("expected_market_name")
        or capture.get("market_name")
    )
    if not isinstance(market_name, str) or not market_name:
        raise ValueError("Provider market name is missing from source evidence")
    parsed_files = {
        key.removeprefix("source-parse/"): value
        for key, value in actual_files.items()
        if key.startswith("source-parse/")
    }

    temporary_root = project_root / "tmp"
    temporary_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="apple-provider-verify-", dir=temporary_root) as tmp:
        scratch = Path(tmp)
        capture_dir = scratch / "capture"
        parsed_dir = scratch / "parsed"
        capture_dir.mkdir()
        parsed_dir.mkdir()
        for name, raw in (
            ("capture.json", capture_bytes),
            ("response-body.bin", body_bytes),
            ("manifest.json", capture_manifest_bytes),
            ("manifest.sha256", capture_sidecar_bytes),
        ):
            (capture_dir / name).write_bytes(raw)
        for name, raw in parsed_files.items():
            target = parsed_dir / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
        rebuilt = scratch / "rebuilt"
        build_result = build_packet(
            capture_dir,
            parsed_dir,
            rebuilt,
            project_root,
            expected_title=manifest.get("playlist_title"),
            market_name=market_name,
            market_code=manifest["chart_market_code"],
            period_year=manifest["reporting_year"],
            expected_depth=depth,
            ordering_semantics=ordering_semantics,
            expected_capture_manifest_sha256=manifest["source_capture_manifest_sha256"],
            capture_plan_bytes=plan_bytes,
            capture_progress_bytes=progress_bytes,
            paced_http_cache_bytes=cache_bytes,
            index_gap_review_bytes=gap_review_bytes,
            index_snapshot_bytes=index_snapshot_bytes,
            source_capture_relative_path=manifest["source_capture_bundle_path"],
            provider_series_relative_path=manifest["packet_relative_path"],
        )
        rebuilt_files = read_tree(rebuilt)
        rebuilt_files["manifest.sha256"] = (rebuilt / "manifest.sha256").read_bytes()
        if rebuilt_files != actual_files:
            raise ValueError("Packet differs byte-for-byte from current parser/build replay")

    return {
        "series_id": manifest["series_id"],
        "row_count": depth,
        "ordering_semantics": ordering_semantics,
        "numeric_ranked_entry_count": (
            depth if ordering_semantics == "published_rank" else 0
        ),
        "playlist_order_entry_count": (
            depth if ordering_semantics == "playlist_order" else 0
        ),
        "manifest_sha256": manifest_sha256,
        "ranking_sha256": sha256_bytes(ranking_bytes),
        "source_capture_manifest_sha256": manifest["source_capture_manifest_sha256"],
        "paced_http_cache_sha256": manifest["paced_http_cache_sha256"],
        "source_plan_sha256": manifest["source_plan_sha256"],
        "capture_progress_sha256": manifest["capture_progress_sha256"],
        "index_gap_review_sha256": manifest["index_gap_review_sha256"],
        "source_series_index_sha256": manifest.get("source_series_index_sha256"),
        "artifact_file_count": len(artifact_records),
        "parser_replay_byte_exact": True,
        "network_requests": 0,
        "formal_vertex_ready": 0,
        "verified": True,
        **build_result,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--packet-dir", type=Path, required=True)
    parser.add_argument("--project-root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    print(
        json.dumps(verify_packet(args.packet_dir, args.project_root), ensure_ascii=False, indent=2)
    )


if __name__ == "__main__":
    main()
