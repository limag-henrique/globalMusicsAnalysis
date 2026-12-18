#!/usr/bin/env python3
"""Build a hash-bound, separate Apple Music provider-series packet from a verified capture."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import runpy
import shutil
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

ORDERING_SEMANTICS = {"published_rank", "playlist_order"}


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_json_bytes(raw: bytes, description: str) -> dict[str, Any]:
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object: {description}")
    return value


def sidecar_matches(raw: bytes, digest: str, filename: str) -> bool:
    line = f"{digest}  {filename}".encode("ascii")
    return raw in (line + b"\n", line + b"\r\n")


def exact_value(actual: Any, expected: Any) -> bool:
    """Compare JSON values without Python's bool/int equality coercion."""
    return type(actual) is type(expected) and actual == expected


def json_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def build_packet(
    capture_dir: Path,
    parsed_dir: Path,
    output_dir: Path,
    project_root: Path,
    *,
    expected_title: str | None = "Top Songs of 2024: Russia",
    market_name: str = "Russia",
    market_code: str = "RU",
    period_year: int = 2024,
    expected_depth: int = 100,
    ordering_semantics: str = "published_rank",
    expected_capture_manifest_sha256: str | None = None,
    capture_plan_bytes: bytes | None = None,
    capture_progress_bytes: bytes | None = None,
    paced_http_cache_bytes: bytes | None = None,
    index_gap_review_bytes: bytes | None = None,
    index_snapshot_bytes: bytes | None = None,
    source_capture_relative_path: str | None = None,
    provider_series_relative_path: str | None = None,
) -> dict[str, Any]:
    if ordering_semantics not in ORDERING_SEMANTICS:
        raise ValueError(f"Unsupported Apple playlist ordering semantics: {ordering_semantics!r}")
    project_root = project_root.resolve()
    capture_dir, parsed_dir, output_dir = (
        capture_dir.resolve(),
        parsed_dir.resolve(),
        output_dir.resolve(),
    )
    if not all(path.is_relative_to(project_root) for path in (capture_dir, parsed_dir, output_dir)):
        raise ValueError("Capture, parsed packet, and output paths must stay in the project")
    if output_dir.exists():
        raise FileExistsError(f"Refusing to overwrite provider-series packet: {output_dir}")
    series_id = f"APPLE_MUSIC_TOP_SONGS_{market_code}_{period_year}"
    source_capture_relative_path = (
        source_capture_relative_path or capture_dir.relative_to(project_root).as_posix()
    )
    provider_series_relative_path = (
        provider_series_relative_path or output_dir.relative_to(project_root).as_posix()
    )
    if (
        Path(source_capture_relative_path).is_absolute()
        or ".." in Path(source_capture_relative_path).parts
    ):
        raise ValueError("Source capture path must be project-relative")
    if (
        Path(provider_series_relative_path).is_absolute()
        or ".." in Path(provider_series_relative_path).parts
    ):
        raise ValueError("Provider packet path must be project-relative")
    provenance_values = (
        capture_plan_bytes,
        capture_progress_bytes,
        index_gap_review_bytes,
        index_snapshot_bytes,
    )
    if not all(value is None for value in provenance_values) and not all(
        value is not None for value in provenance_values
    ):
        raise ValueError(
            "Annual-gap plan, progress, gap review, and index snapshot must be supplied together"
        )

    capture_path = capture_dir / "capture.json"
    raw_page_path = capture_dir / "response-body.bin"
    capture_manifest_path = capture_dir / "manifest.json"
    capture_sidecar_path = capture_dir / "manifest.sha256"
    parsed_manifest_path = parsed_dir / "manifest.json"
    parsed_sidecar_path = parsed_dir / "manifest.sha256"
    positions_path = parsed_dir / "positions.jsonl"
    summary_path = parsed_dir / "audit-summary.json"
    capture_bytes = capture_path.read_bytes()
    manifest_exists = capture_manifest_path.is_file()
    sidecar_exists = capture_sidecar_path.is_file()
    if manifest_exists != sidecar_exists:
        raise ValueError("Capture bundle manifest and sidecar must be supplied together")
    capture_manifest_bytes = capture_manifest_path.read_bytes() if manifest_exists else None
    capture_sidecar_bytes = capture_sidecar_path.read_bytes() if sidecar_exists else None
    parsed_manifest_bytes = parsed_manifest_path.read_bytes()
    parsed_sidecar_bytes = parsed_sidecar_path.read_bytes()
    parsed_summary_bytes = summary_path.read_bytes()
    capture = read_json_bytes(capture_bytes, str(capture_path))
    summary = read_json_bytes(parsed_summary_bytes, str(summary_path))
    raw_page = raw_page_path.read_bytes()
    raw_sha = sha256_bytes(raw_page)
    positions_bytes = positions_path.read_bytes()

    if capture_manifest_bytes is None:
        capture_manifest_bytes = json_bytes(
            {
                "schema_version": "apple-music-derived-capture-bundle-v1",
                "series_id": series_id,
                "url": capture.get("url"),
                "status_code": capture.get("status_code"),
                "capture_metadata_was_legacy": True,
                "files": {
                    "capture.json": sha256_bytes(capture_bytes),
                    "response-body.bin": raw_sha,
                },
            }
        )
        capture_sidecar_bytes = f"{sha256_bytes(capture_manifest_bytes)}  manifest.json\n".encode(
            "ascii"
        )
    capture_manifest = read_json_bytes(capture_manifest_bytes, str(capture_manifest_path))

    capture_manifest_sha256 = sha256_bytes(capture_manifest_bytes)
    if expected_capture_manifest_sha256 is not None and (
        capture_manifest_sha256 != expected_capture_manifest_sha256
    ):
        raise ValueError("Capture manifest differs from the hash-bound capture progress record")
    if not sidecar_matches(capture_sidecar_bytes, capture_manifest_sha256, "manifest.json"):
        raise ValueError("Capture manifest checksum sidecar is missing or invalid")
    capture_files = capture_manifest.get("files")
    if not isinstance(capture_files, dict) or set(capture_files) != {
        "capture.json",
        "response-body.bin",
    }:
        raise ValueError("Capture manifest must bind capture.json and response-body.bin")
    manifest_schema = capture_manifest.get("schema_version")
    if (
        manifest_schema
        not in {
            "apple-music-capture-bundle-v1",
            "apple-music-derived-capture-bundle-v1",
        }
        or (
            manifest_schema == "apple-music-derived-capture-bundle-v1"
            and capture_manifest.get("capture_metadata_was_legacy") is not True
        )
        or capture_manifest.get("series_id") != series_id
        or capture_manifest.get("url") != capture.get("url")
        or not exact_value(capture_manifest.get("status_code"), capture.get("status_code"))
        or capture_files.get("capture.json") != sha256_bytes(capture_bytes)
        or capture_files.get("response-body.bin") != raw_sha
    ):
        raise ValueError("Capture manifest does not match its byte snapshots")
    required_capture_fields = (
        ("status_code", 200),
        ("body_path", "response-body.bin"),
        ("body_bytes", len(raw_page)),
        ("body_sha256", raw_sha),
    )
    is_legacy_capture = capture.get("schema_version") is None
    if not is_legacy_capture:
        required_capture_fields = (
            ("schema_version", "apple-music-http-capture-v1"),
            ("series_id", series_id),
            ("market_code", market_code),
            ("market_name", market_name),
            ("period_year", period_year),
            ("expected_depth", expected_depth),
            *required_capture_fields,
        )
    elif manifest_schema != "apple-music-derived-capture-bundle-v1":
        raise ValueError("Legacy capture must use a clearly marked derived bundle manifest")
    elif "series_id" in capture and not exact_value(capture.get("series_id"), series_id):
        raise ValueError("Legacy capture series_id differs from the requested source series")
    for key, expected in required_capture_fields:
        if not exact_value(capture.get(key), expected):
            raise ValueError(f"Capture metadata field {key} differs from the source series")
    source_url = capture.get("url")
    response_url = capture.get("response_url") or source_url
    for value in (source_url, response_url):
        parsed_url = urlparse(value) if isinstance(value, str) else None
        if (
            parsed_url is None
            or parsed_url.scheme != "https"
            or parsed_url.hostname != "music.apple.com"
        ):
            raise ValueError("Captured request and final response must be official Apple URLs")
    captured_at_utc = capture.get("captured_at_utc")
    if not isinstance(captured_at_utc, str) or not captured_at_utc:
        raise ValueError("Capture timestamp is missing")
    if (capture_plan_bytes is None) != (capture_progress_bytes is None):
        raise ValueError("Capture plan and progress snapshots must be supplied together")
    additional_artifacts: dict[str, bytes] = {}
    plan_sha256: str | None = None
    progress_sha256: str | None = None
    progress_item: dict[str, Any] | None = None
    if capture_plan_bytes is not None and capture_progress_bytes is not None:
        plan_sha256 = sha256_bytes(capture_plan_bytes)
        if capture.get("capture_plan_sha256") != plan_sha256:
            raise ValueError("Captured response is not bound to this exact source plan")
        source_plan = read_json_bytes(capture_plan_bytes, "capture source plan")
        plan_series = source_plan.get("series")
        if not isinstance(plan_series, list):
            raise ValueError("Capture source plan has no series list")
        plan_matches = [
            item
            for item in plan_series
            if isinstance(item, dict) and item.get("series_id") == series_id
        ]
        if len(plan_matches) != 1:
            raise ValueError("Capture source plan must contain exactly one matching series")
        plan_item = plan_matches[0]
        if any(
            not exact_value(plan_item.get(key), value)
            for key, value in (
                ("series_id", series_id),
                ("url", source_url),
                ("market_code", market_code),
                ("market_name", market_name),
                ("period_year", period_year),
                ("expected_depth", expected_depth),
            )
        ):
            raise ValueError("Capture plan series metadata does not match build arguments")
        progress = read_json_bytes(capture_progress_bytes, "capture progress")
        progress_sha256 = sha256_bytes(capture_progress_bytes)
        if progress.get("schema_version") != "apple-music-capture-progress-v1" or (
            progress.get("plan_sha256") != plan_sha256
        ):
            raise ValueError("Capture progress is not bound to the source plan")
        progress_rows = progress.get("results")
        if not isinstance(progress_rows, list):
            raise ValueError("Capture progress has no results list")
        progress_matches = [
            item
            for item in progress_rows
            if isinstance(item, dict) and item.get("series_id") == series_id
        ]
        if len(progress_matches) != 1:
            raise ValueError("Capture progress must contain exactly one matching series")
        progress_item = progress_matches[0]
        if ordering_semantics == "published_rank":
            progress_status_matches = (
                progress_item.get("status") == "source_structure_verified"
                and exact_value(progress_item.get("ranked_rows"), expected_depth)
            )
        else:
            progress_status_matches = (
                progress_item.get("status") == "source_parse_rejected"
                and progress_item.get("error_type") == "ValueError"
                and progress_item.get("error")
                == "Playlist row 1 has no explicit numeric rankingText"
            )
        if (
            not isinstance(progress_item, dict)
            or not progress_status_matches
            or progress_item.get("capture_manifest_sha256") != capture_manifest_sha256
            or progress_item.get("body_sha256") != raw_sha
            or not exact_value(progress_item.get("status_code"), 200)
            or not exact_value(progress_item.get("market_code"), market_code)
            or not exact_value(progress_item.get("period_year"), period_year)
            or not exact_value(progress_item.get("url"), source_url)
        ):
            raise ValueError("Capture progress does not attest this verified source series")
        progress_root = progress.get("output_root")
        if not isinstance(progress_root, str) or not Path(progress_root).is_absolute():
            raise ValueError("Capture progress does not record an absolute capture root")
        canonical_capture_relative = (
            Path(progress_root).resolve().relative_to(project_root).as_posix()
            + f"/captures/{series_id}"
        )
        if source_capture_relative_path != canonical_capture_relative:
            raise ValueError("Provider packet source-capture path differs from capture progress")
        additional_artifacts = {
            "source-capture/capture-plan.json": capture_plan_bytes,
            "source-capture/capture-progress.json": capture_progress_bytes,
        }
    elif capture_plan_bytes is not None or capture_progress_bytes is not None:
        raise ValueError("Capture plan and progress snapshots must be supplied together")

    if index_gap_review_bytes is not None:
        if capture_plan_bytes is None or index_snapshot_bytes is None:
            raise ValueError("Index gap review requires both the plan and index snapshots")
        gap_review = read_json_bytes(index_gap_review_bytes, "index gap review")
        index_snapshot = read_json_bytes(index_snapshot_bytes, "provider-series index snapshot")
        index_rows = index_snapshot.get("series")
        if not isinstance(index_rows, list):
            raise ValueError("Provider-series index snapshot has no series list")
        index_ids = [row.get("series_id") for row in index_rows if isinstance(row, dict)]
        candidate_ids = [item.get("series_id") for item in plan_series if isinstance(item, dict)]
        overlap_ids = sorted(set(candidate_ids) & set(index_ids))
        if (
            gap_review.get("schema_version") != "apple-music-annual-gap-review-v1"
            or gap_review.get("candidate_plan_sha256") != plan_sha256
            or gap_review.get("source_series_index_sha256") != sha256_bytes(index_snapshot_bytes)
            or not exact_value(gap_review.get("candidate_series_count"), len(plan_series))
            or gap_review.get("candidate_series_ids") != candidate_ids
            or gap_review.get("source_series_index_packet_copy")
            != "source-capture/provider-series-index-v55.json"
            or gap_review.get("overlap_series_ids") != overlap_ids
            or overlap_ids
            or len(index_ids) != len(index_rows)
        ):
            raise ValueError("Index gap review does not attest the selected source series")
        additional_artifacts["source-capture/index-gap-review.json"] = index_gap_review_bytes
        additional_artifacts["source-capture/provider-series-index-v55.json"] = index_snapshot_bytes
    elif index_snapshot_bytes is not None:
        raise ValueError("Provider-series index snapshot requires its gap-review record")

    if capture.get("body_sha256") != raw_sha:
        raise ValueError("Raw Apple page does not match its HTTP capture record")

    capture_trace = capture.get("trace")
    if (
        not isinstance(capture_trace, list)
        or len(capture_trace) != 1
        or not isinstance(capture_trace[0], dict)
    ):
        raise ValueError("Capture must contain exactly one PacedHTTP request trace")
    trace_item = capture_trace[0]
    if (
        trace_item.get("url") != source_url
        or not exact_value(trace_item.get("status"), 200)
        or trace_item.get("body_sha256") != raw_sha
        or trace_item.get("raw_bytes_preserved") is not True
        or type(trace_item.get("cached")) is not bool
        or not isinstance(trace_item.get("cache_path"), str)
    ):
        raise ValueError("PacedHTTP trace does not attest the captured Apple response")
    cache_path = Path(trace_item["cache_path"]).resolve()
    if cache_path.suffix.casefold() != ".json":
        raise ValueError("PacedHTTP cache trace does not reference a JSON response record")
    if capture_plan_bytes is not None:
        expected_cache_root = Path(progress["output_root"]).resolve() / ".paced-http-cache"
        if not cache_path.is_relative_to(expected_cache_root):
            raise ValueError("PacedHTTP cache record is outside the captured run's cache")
    elif not any(
        parent.name in {".paced-http-cache", "http-cache"} for parent in cache_path.parents
    ):
        raise ValueError("PacedHTTP cache record is outside a recognized response cache")
    if paced_http_cache_bytes is None:
        cache_path = cache_path.resolve(strict=True)
        if not cache_path.is_file():
            raise ValueError("PacedHTTP response cache record is missing")
        paced_http_cache_bytes = cache_path.read_bytes()
    cache_record = read_json_bytes(paced_http_cache_bytes, "PacedHTTP response cache record")
    cache_body = cache_record.get("body")
    cache_encoding = cache_record.get("encoding")
    cache_content_type = cache_record.get("content_type")
    if (
        not isinstance(cache_body, str)
        or not isinstance(cache_encoding, str)
        or not cache_encoding
        or type(cache_record.get("cache_schema_version")) is not int
        or cache_record.get("cache_schema_version") != 2
        or cache_record.get("url") != source_url
        or cache_record.get("final_url") != response_url
        or cache_record.get("body_sha256") != raw_sha
        or not isinstance(cache_content_type, str)
        or (
            capture.get("content_type") is not None
            and cache_content_type != capture.get("content_type")
        )
        or cache_body.encode(cache_encoding) != raw_page
    ):
        raise ValueError("PacedHTTP cache record does not match the captured response bytes")
    if not isinstance(captured_at_utc, str) or not captured_at_utc:
        captured_at_utc = cache_record.get("retrieved_at")
    if not isinstance(captured_at_utc, str) or not captured_at_utc:
        raise ValueError("Neither capture metadata nor PacedHTTP cache records retrieval time")
    additional_artifacts["source-capture/paced-http-cache.json"] = paced_http_cache_bytes

    # Re-derive the parsed records directly from the captured source. A local
    # manifest and its sidecar alone cannot prove that IDs and ranks came from
    # Apple's page if both parsed rows and manifest were replaced together.
    parser_namespace = runpy.run_path(
        str(Path(__file__).with_name("parse_apple_music_playlist_capture.py"))
    )
    source_rows, source_summary = parser_namespace["parse_capture_bytes"](
        capture_bytes,
        raw_page,
        expected_title=expected_title,
        market_name=market_name,
        market_code=market_code,
        period_year=period_year,
        expected_depth=expected_depth,
        ordering_semantics=ordering_semantics,
    )
    expected_positions_bytes = "".join(
        json.dumps(row, ensure_ascii=False) + "\n" for row in source_rows
    ).encode("utf-8")
    if positions_bytes != expected_positions_bytes:
        raise ValueError("Parsed ranking rows differ from the current raw-page parser output")
    expected_summary = {
        **source_summary,
        "positions_jsonl_sha256": sha256_bytes(positions_bytes),
    }
    if parsed_summary_bytes != json_bytes(expected_summary):
        raise ValueError("Parsed audit summary differs from the current raw-page parser output")

    expected_manifest = {
        "schema_version": "apple-music-playlist-source-manifest-v1",
        "input_capture_manifest": source_capture_relative_path + "/capture.json",
        "input_capture_manifest_sha256": sha256_bytes(capture_bytes),
        "input_raw_page": source_capture_relative_path + "/response-body.bin",
        "input_raw_page_sha256": raw_sha,
        "positions_jsonl_sha256": sha256_bytes(positions_bytes),
        "audit_summary_sha256": sha256_bytes(parsed_summary_bytes),
        "row_count": len(source_rows),
        "position_min": source_rows[0]["position"],
        "position_max": source_rows[-1]["position"],
        "no_catalog_mutation": True,
        "no_vertex_submission": True,
    }
    expected_parsed_manifest_bytes = json_bytes(expected_manifest)
    if parsed_manifest_bytes != expected_parsed_manifest_bytes:
        raise ValueError("Parsed manifest does not match the source-derived packet metadata")
    if not sidecar_matches(
        parsed_sidecar_bytes, sha256_bytes(parsed_manifest_bytes), "manifest.json"
    ):
        raise ValueError("Parsed manifest checksum sidecar is missing or invalid")
    if (
        summary.get("playlist_title") != source_summary.get("playlist_title")
        or summary.get("expected_market_name") != market_name
        or summary.get("expected_market_code") != market_code
        or summary.get("period_year") != period_year
        or summary.get("expected_track_count") != expected_depth
    ):
        raise ValueError("Parsed summary does not match expected Apple playlist metadata")
    if summary.get("period_start") is not None or summary.get("period_end") is not None:
        raise ValueError("Exact day-level annual bounds must remain unknown for this source")

    positions = source_rows
    expected_positions = list(range(1, expected_depth + 1))
    if (
        len(positions) != expected_depth
        or [row.get("position") for row in positions] != expected_positions
    ):
        raise ValueError("Expected a complete source-ordered playlist at the declared depth")
    if ordering_semantics == "published_rank":
        if (
            source_summary.get("explicit_ranking_text_count") != expected_depth
            or any(
                row.get("published_rank_label") != str(row.get("position"))
                or row.get("rank_evidence_field") != "rankingText"
                for row in positions
            )
        ):
            raise ValueError("Published-rank mode requires exact explicit rankingText evidence")
    elif (
        source_summary.get("ordering_semantics") != "playlist_order"
        or source_summary.get("explicit_ranking_text_count") != 0
        or source_summary.get("observed_playlist_order_entries") != expected_depth
        or any(
            row.get("published_rank") != f"playlist_order:{row.get('position')}"
            or row.get("rank_evidence_field") is not None
            for row in positions
        )
    ):
        raise ValueError("Playlist-order mode must not contain publisher numeric rank evidence")
    song_ids = [row.get("apple_song_id") for row in positions]
    if len(set(song_ids)) != expected_depth or any(
        not isinstance(song_id, str) for song_id in song_ids
    ):
        raise ValueError("Apple song IDs must be present and unique")
    if any(
        row.get("source_capture_sha256") != raw_sha
        or row.get("chart_market") != market_code
        or row.get("period_year") != period_year
        or row.get("provider") != "APPLE_MUSIC"
        or row.get("scientifically_verified") is not False
        or row.get("classification_ready") is not False
        for row in positions
    ):
        raise ValueError("Parsed rows contain inconsistent source, market, or approval data")

    source_relative = provider_series_relative_path + "/source-page.html"
    source_url = summary["capture_url"]
    retrieved_at = source_summary["captured_at_utc"] or captured_at_utc
    if ordering_semantics == "published_rank":
        ranking_basis = (
            "Apple's serialized playlist page supplies explicit rankingText labels "
            f"1–{expected_depth}, "
            "cross-checked against JSON-LD titles and Apple song IDs. Exact day-level "
            "measurement bounds, plays, and tie rules are not published."
        )
        transcription_method = (
            "Extracted from Apple's explicit rankingText labels and cross-checked "
            "against JSON-LD playlist titles and song IDs."
        )
    else:
        ranking_basis = (
            "Apple's captured Top N page exposes an ordered playlist sequence but no "
            "rankingText labels. The numeric position field is only the one-based storage "
            "ordinal; published_rank is playlist_order:<n>, not a numeric publisher rank. "
            "The playlist title and JSON-LD declare the list depth, while exact calendar "
            "bounds, plays, and tie rules remain unknown."
        )
        transcription_method = (
            "Copied the captured Apple serialized playlist order and cross-checked every "
            "title and Apple song ID against JSON-LD; no numeric rank was inferred."
        )
    period_label = f"Apple Music annual {source_summary['playlist_title']}"
    ranking_rows = []
    for row in positions:
        ranking_row = {
                "album_title": None,
                "apple_music_song_id": row["apple_song_id"],
                "apple_music_song_url": row["apple_song_url"],
                "artist_credit": row["artist_credit"],
                "chart_category": "all_songs",
                "chart_category_native": None,
                "chart_family": "Top Songs",
                "chart_family_native": None,
                "chart_market_code": market_code,
                "duration_ms": row.get("duration_ms"),
                "evidence_status": (
                    "published_ranking"
                    if ordering_semantics == "published_rank"
                    else "playlist_order_only"
                ),
                "merged_into_150k_spotify_youtube_selection": False,
                "native_id_namespace": "apple_music_song_id",
                "native_metric": None,
                "native_song_id": row["apple_song_id"],
                "period_end": None,
                "period_label": period_label,
                "period_start": None,
                "position": row["position"],
                "provider_code": "APPLE_MUSIC",
                "provider_name": "Apple Music",
                "published_rank": (
                    row["position"]
                    if ordering_semantics == "published_rank"
                    else row["published_rank"]
                ),
                "publisher_country_code": "US",
                "ranking_basis": ranking_basis,
                "reporting_year": period_year,
                "score": None,
                "series_id": series_id,
                "source_artifact": source_relative,
                "source_asset_url": source_url,
                "source_reference": (
                    f"Apple Music playlist page: {source_summary['playlist_title']}"
                ),
                "source_retrieved_at_utc": retrieved_at,
                "source_sha256": raw_sha,
                "source_url": source_url,
                "title": row["title"],
                "transcription_method": transcription_method,
            }
        if ordering_semantics == "playlist_order":
            ranking_row["ordering_semantics"] = "playlist_order"
        ranking_rows.append(ranking_row)

    ranking_bytes = b"".join(
        (json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        for row in ranking_rows
    )
    positions_list = expected_positions
    summary_record = {
        "schema_version": "apple-music-provider-series-build-v1",
        "series_id": series_id,
        "row_count": len(ranking_rows),
        "position_min": ranking_rows[0]["position"],
        "position_max": ranking_rows[-1]["position"],
        "unique_song_ids": len(set(song_ids)),
        "missing_duration_count": summary["missing_duration_count"],
        "reported_depth": expected_depth,
        "exact_period_bounds_known": False,
        "catalog_mutation": False,
        "formal_vertex_ready": 0,
        "network_requests_during_build": 0,
        "source_capture_manifest_sha256": capture_manifest_sha256,
        "source_body_sha256": raw_sha,
        "paced_http_cache_sha256": sha256_bytes(paced_http_cache_bytes),
        "source_parse_manifest_sha256": sha256_bytes(parsed_manifest_bytes),
        "source_plan_sha256": plan_sha256,
        "capture_progress_sha256": progress_sha256,
        "index_gap_review_sha256": (
            sha256_bytes(index_gap_review_bytes) if index_gap_review_bytes is not None else None
        ),
        "source_series_index_sha256": (
            sha256_bytes(index_snapshot_bytes) if index_snapshot_bytes is not None else None
        ),
    }
    if ordering_semantics == "playlist_order":
        summary_record.update(
            {
                "ordering_semantics": "playlist_order",
                "numeric_ranked_entry_count": 0,
                "playlist_order_entry_count": expected_depth,
            }
        )
    build_summary_bytes = json_bytes(summary_record)
    packet_artifacts: dict[str, bytes] = {
        "source-page.html": raw_page,
        "rankings.jsonl": ranking_bytes,
        "build-summary.json": build_summary_bytes,
        "source-capture/capture.json": capture_bytes,
        "source-capture/response-body.bin": raw_page,
        "source-capture/manifest.json": capture_manifest_bytes,
        "source-capture/manifest.sha256": capture_sidecar_bytes,
        "source-capture/paced-http-cache.json": paced_http_cache_bytes,
        "source-parse/positions.jsonl": positions_bytes,
        "source-parse/audit-summary.json": parsed_summary_bytes,
        "source-parse/manifest.json": parsed_manifest_bytes,
        "source-parse/manifest.sha256": parsed_sidecar_bytes,
    }
    packet_artifacts.update(additional_artifacts)
    artifact_records = {
        path: {"sha256": sha256_bytes(content), "bytes": len(content)}
        for path, content in sorted(packet_artifacts.items())
    }
    if ordering_semantics == "published_rank":
        series_record = {
            "series_id": series_id,
            "chart_category": "all_songs",
            "reported_depth": expected_depth,
            "observed_ranked_entries": len(positions),
            "positions": positions_list,
            "ties_or_gaps_as_published": [],
            "ranking_file": "rankings.jsonl",
            "ranking_basis": ranking_basis,
            "score_values_published": False,
            "period_label": period_label,
            "period_start": None,
            "period_end": None,
            "source_artifact": "source-page.html",
            "source_url": source_url,
            "strict_calendar_year_binding": False,
        }
    else:
        series_record = {
            "series_id": series_id,
            "chart_category": "all_songs",
            "reported_depth": expected_depth,
            "ordering_semantics": "playlist_order",
            "observed_ranked_entries": 0,
            "observed_playlist_order_entries": len(positions),
            "positions": [],
            "playlist_order_indices": positions_list,
            "ties_or_gaps_as_published": None,
            "ranking_file": "rankings.jsonl",
            "ranking_basis": ranking_basis,
            "score_values_published": False,
            "period_label": period_label,
            "period_start": None,
            "period_end": None,
            "source_artifact": "source-page.html",
            "source_url": source_url,
            "strict_calendar_year_binding": False,
        }
    manifest = {
        "schema_version": "annual-provider-series-v1",
        "provider_code": "APPLE_MUSIC",
        "provider_name": "Apple Music",
        "publisher_country_code": "US",
        "chart_family": "Top Songs",
        "chart_market_code": market_code,
        "market_scope_basis": (
            f"The Apple playlist title explicitly names {market_name}; the storefront route used "
            "to retrieve the page is not used as market evidence."
        ),
        "market_coverage_note": (
            f"Apple Music provider-defined annual playlist for {market_name}, {period_year}; "
            "kept separate from Spotify, YouTube, and the strict core annual selection."
        ),
        "reporting_year": period_year,
        "series_id": series_id,
        "playlist_title": source_summary["playlist_title"],
        "packet_relative_path": provider_series_relative_path,
        "source_capture_bundle_path": source_capture_relative_path,
        "source_capture_manifest_sha256": capture_manifest_sha256,
        "paced_http_cache_sha256": sha256_bytes(paced_http_cache_bytes),
        "source_parse_manifest_sha256": sha256_bytes(parsed_manifest_bytes),
        "source_plan_sha256": plan_sha256,
        "capture_progress_sha256": progress_sha256,
        "index_gap_review_sha256": (
            sha256_bytes(index_gap_review_bytes) if index_gap_review_bytes is not None else None
        ),
        "source_series_index_sha256": (
            sha256_bytes(index_snapshot_bytes) if index_snapshot_bytes is not None else None
        ),
        "source_type": "official_platform_playlist_page",
        "evidence_status": (
            "primary_source_verified"
            if ordering_semantics == "published_rank"
            else "playlist_order_only"
        ),
        "series": [series_record],
        "ranked_entry_count": expected_depth if ordering_semantics == "published_rank" else 0,
        "catalog_mutation": False,
        "formal_vertex_ready": 0,
        "annual_aggregation_note": (
            f"Apple labels this playlist {source_summary['playlist_title']}. "
            + (
                "This packet preserves playlist order only; it assigns no numeric publisher "
                "ranks. "
                if ordering_semantics == "playlist_order"
                else ""
            )
            + "Exact day-level bounds, raw play counts, and tie rules are not stated in the captured page."
        ),
        "source_artifacts": [
            {
                "local_path": "source-page.html",
                "url": source_url,
                "sha256": raw_sha,
                "bytes": len(raw_page),
                "retrieved_at_utc": retrieved_at,
                "role": "official_source_playlist_page",
            }
        ],
        "selection_policy": (
            "Keep this Apple Music provider series separate; do not merge it into the "
            "Spotify/YouTube selection or infer strict calendar-year coverage."
            + (
                " The stored position is a one-based list-order ordinal; published_rank uses "
                "the playlist_order:<n> string and is not a numeric publisher rank."
                if ordering_semantics == "playlist_order"
                else ""
            )
        ),
        "retrieved_at_utc": retrieved_at,
        "ranking_file": "rankings.jsonl",
        "ranking_sha256": sha256_bytes(ranking_bytes),
        "artifacts": {"files": artifact_records},
    }
    if ordering_semantics == "playlist_order":
        manifest.update(
            {
                "ordering_semantics": "playlist_order",
                "playlist_order_entry_count": expected_depth,
            }
        )
    manifest_bytes = json_bytes(manifest)

    output_dir.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=f".{output_dir.name}.", dir=output_dir.parent))
    try:
        for relative_path, content in packet_artifacts.items():
            target = temporary / relative_path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        (temporary / "manifest.json").write_bytes(manifest_bytes)
        (temporary / "manifest.sha256").write_text(
            f"{sha256_bytes(manifest_bytes)}  manifest.json\n", encoding="ascii"
        )
        os.replace(temporary, output_dir)
    except Exception:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    return {
        **summary_record,
        "provider_series_manifest_sha256": sha256_bytes(manifest_bytes),
        "ranking_sha256": sha256_bytes(ranking_bytes),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture-dir", type=Path, required=True)
    parser.add_argument("--parsed-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--project-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--expected-title")
    parser.add_argument("--market-name", default="Russia")
    parser.add_argument("--market-code", default="RU")
    parser.add_argument("--period-year", type=int, default=2024)
    parser.add_argument("--expected-depth", type=int, default=100)
    parser.add_argument(
        "--ordering-semantics",
        choices=sorted(ORDERING_SEMANTICS),
        default="published_rank",
    )
    parser.add_argument("--expected-capture-manifest-sha256")
    parser.add_argument("--capture-plan", type=Path)
    parser.add_argument("--capture-progress", type=Path)
    parser.add_argument("--paced-http-cache", type=Path)
    parser.add_argument("--index-gap-review", type=Path)
    parser.add_argument("--source-series-index-snapshot", type=Path)
    parser.add_argument("--source-capture-relative-path")
    parser.add_argument("--provider-series-relative-path")
    args = parser.parse_args()
    project_root = args.project_root.resolve()

    def read_optional_snapshot(path: Path | None) -> bytes | None:
        if path is None:
            return None
        path = path.resolve(strict=True)
        if not path.is_relative_to(project_root) or not path.is_file():
            raise ValueError("Optional evidence snapshots must be files inside the project")
        return path.read_bytes()

    if (args.capture_plan is None) != (args.capture_progress is None):
        raise ValueError("--capture-plan and --capture-progress must be supplied together")
    print(
        json.dumps(
            build_packet(
                args.capture_dir,
                args.parsed_dir,
                args.output_dir,
                project_root,
                expected_title=args.expected_title,
                market_name=args.market_name,
                market_code=args.market_code,
                period_year=args.period_year,
                expected_depth=args.expected_depth,
                ordering_semantics=args.ordering_semantics,
                expected_capture_manifest_sha256=args.expected_capture_manifest_sha256,
                capture_plan_bytes=read_optional_snapshot(args.capture_plan),
                capture_progress_bytes=read_optional_snapshot(args.capture_progress),
                paced_http_cache_bytes=read_optional_snapshot(args.paced_http_cache),
                index_gap_review_bytes=read_optional_snapshot(args.index_gap_review),
                index_snapshot_bytes=read_optional_snapshot(args.source_series_index_snapshot),
                source_capture_relative_path=args.source_capture_relative_path,
                provider_series_relative_path=args.provider_series_relative_path,
            ),
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
