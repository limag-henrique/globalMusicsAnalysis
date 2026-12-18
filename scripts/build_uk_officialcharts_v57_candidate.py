"""Build an isolated v57 supplemental provider candidate from Official Charts UK 2025."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import runpy
import shutil
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from chart_observatory.supplemental_series import import_verified_provider_series

PARENT_INDEX_SHA256 = "90c07b3f67a94cff2acf4737cdf55ffcea5caa0b1f22db230ca7655224b74546"
PARENT_CATALOG_SHA256 = "a2cbfaad821b63b865206ada2f1d97f89f8c0f15d04c424c44b394a6209893bf"
PARENT_DENOMINATORS_SHA256 = "6f875c723e01e1e459420eb60b7ec3d384110eac4c70a6064e4cec6df8bf6ff6"
SERIES_ID = "UK_OFFICIAL_CHARTS_END_OF_YEAR_SINGLES_2025"
PACKET_NAME = "packet"
CANDIDATE_NAME = "provider-series-v57-candidate-officialcharts-uk-2025-20261124-r3"
SOURCE_CAPTURE_REL = Path("data/runtime/official-charts-uk-annual-capture-20261124-01")
SOURCE_NOTE_REL = Path("research/official_charts_uk_annual_2025_source_review_2026-11-24.md")
PARSER_REL = Path("scripts/verify_official_charts_annual_capture.py")


def sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def json_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def atomic_write(path: Path, raw: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_bytes(raw)
    os.replace(temporary, path)


def copy_file(source: Path, destination: Path) -> None:
    if source.is_symlink() or not source.is_file():
        raise ValueError(f"Required source artifact is missing or a symlink: {source}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, destination)


def table_count(conn: sqlite3.Connection, table: str) -> int:
    return int(conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0])


def merge_additions(
    parent_catalog: Path, additions_catalog: Path, candidate_catalog: Path
) -> tuple[dict[str, int], int]:
    copy_file(parent_catalog, candidate_catalog)
    parent = sqlite3.connect(parent_catalog)
    additions = sqlite3.connect(additions_catalog)
    candidate = sqlite3.connect(candidate_catalog)
    try:
        if parent.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError("Parent supplemental catalog failed quick_check")
        if additions.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError("Isolated packet import failed quick_check")
        counts = {
            table: table_count(additions, table)
            for table in ("supplemental_series", "supplemental_songs", "supplemental_memberships")
        }
        if counts != {
            "supplemental_series": 1,
            "supplemental_songs": 100,
            "supplemental_memberships": 100,
        }:
            raise ValueError(f"Unexpected isolated import counts: {counts}")
        candidate.execute("PRAGMA foreign_keys=ON")
        candidate.execute("ATTACH DATABASE ? AS additions", (str(additions_catalog.resolve()),))
        collisions = {
            "supplemental_series": candidate.execute(
                "SELECT count(*) FROM main.supplemental_series m "
                "JOIN additions.supplemental_series a USING(series_id)"
            ).fetchone()[0],
            "supplemental_songs": candidate.execute(
                "SELECT count(*) FROM main.supplemental_songs m "
                "JOIN additions.supplemental_songs a USING(song_id)"
            ).fetchone()[0],
            "supplemental_memberships": candidate.execute(
                "SELECT count(*) FROM main.supplemental_memberships m "
                "JOIN additions.supplemental_memberships a USING(membership_id)"
            ).fetchone()[0],
        }
        if collisions["supplemental_series"] or collisions["supplemental_memberships"]:
            raise ValueError(f"Series or membership identity collision with v56: {collisions}")
        song_collisions = candidate.execute(
            "SELECT a.song_id,a.title,a.artist_credit,a.native_song_id,a.version_tags_json,"
            "a.featured_artists_json,m.title,m.artist_credit,m.native_song_id,"
            "m.version_tags_json,m.featured_artists_json "
            "FROM additions.supplemental_songs a "
            "JOIN main.supplemental_songs m USING(song_id)"
        ).fetchall()

        def normalized(value: str) -> str:
            return " ".join((value or "").strip().casefold().split())

        for row in song_collisions:
            if (
                not row[0].startswith("SUPP:")
                or normalized(row[1]) != normalized(row[6])
                or normalized(row[2]) != normalized(row[7])
                or row[3] != row[8]
                or json.loads(row[4]) != json.loads(row[9])
                or json.loads(row[5]) != json.loads(row[10])
            ):
                raise ValueError(f"Supplemental normalized identity conflicts with v56: {row[0]}")
        candidate.execute("BEGIN IMMEDIATE")
        candidate.execute(
            "INSERT OR IGNORE INTO main.supplemental_songs "
            "SELECT * FROM additions.supplemental_songs ORDER BY rowid"
        )
        for table in ("supplemental_series", "supplemental_memberships"):
            candidate.execute(
                f"INSERT INTO main.{table} SELECT * FROM additions.{table} ORDER BY rowid"
            )
        candidate.commit()
        candidate.execute("DETACH DATABASE additions")
        candidate_counts = {
            table: table_count(candidate, table)
            for table in ("supplemental_series", "supplemental_songs", "supplemental_memberships")
        }
        expected_counts = {
            **counts,
            "supplemental_songs": counts["supplemental_songs"] - len(song_collisions),
        }
        if any(candidate_counts[k] != table_count(parent, k) + expected_counts[k] for k in counts):
            raise ValueError(
                f"Candidate table totals do not equal parent plus delta: {candidate_counts}"
            )
        if candidate.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError("Candidate supplemental catalog failed quick_check")
        if candidate.execute("PRAGMA foreign_key_check").fetchall():
            raise ValueError("Candidate supplemental catalog has foreign-key violations")
        return candidate_counts, len(song_collisions)
    finally:
        candidate.close()
        additions.close()
        parent.close()


def build_candidate(project_root: Path) -> dict[str, Any]:
    project_root = project_root.resolve()
    provider_root = project_root / "data/derived/annual_revision/provider_series"
    source_root = project_root / SOURCE_CAPTURE_REL
    candidate_root = provider_root / "revisions" / CANDIDATE_NAME
    if candidate_root.exists():
        if (
            candidate_root.is_symlink()
            or not candidate_root.is_dir()
            or any(candidate_root.iterdir())
        ):
            raise ValueError(
                f"Candidate output already exists; refusing to overwrite: {candidate_root}"
            )
    else:
        candidate_root.mkdir(parents=True)

    parent_files = {
        "provider-series-index.json": provider_root / "provider-series-index.json",
        "supplemental-catalog.sqlite": provider_root / "supplemental-catalog.sqlite",
        "supplemental-denominators.json": provider_root / "supplemental-denominators.json",
    }
    parent_hashes = {name: sha256_file(path) for name, path in parent_files.items()}
    expected_parent = {
        "provider-series-index.json": PARENT_INDEX_SHA256,
        "supplemental-catalog.sqlite": PARENT_CATALOG_SHA256,
        "supplemental-denominators.json": PARENT_DENOMINATORS_SHA256,
    }
    if parent_hashes != expected_parent:
        raise ValueError(
            f"Active v56 changed since the source candidate was planned: {parent_hashes}"
        )

    parent_snapshot = candidate_root / "parent-v56"
    for name, source in parent_files.items():
        copy_file(source, parent_snapshot / name)
    if {name: sha256_file(parent_snapshot / name) for name in parent_files} != parent_hashes:
        raise ValueError("Pinned parent snapshot copy did not match active v56")

    packet_root = candidate_root / PACKET_NAME
    packet_root.mkdir()
    capture_root = packet_root / "source-capture"
    capture_root.mkdir()
    for name in (
        "capture-plan.json",
        "capture-plan.sha256",
        "capture.json",
        "response-body.bin",
        "manifest.json",
        "manifest.sha256",
        "capture-progress.json",
    ):
        copy_file(source_root / name, capture_root / name)
    cache_source = source_root / ".paced-http-cache"
    if cache_source.is_symlink() or not cache_source.is_dir():
        raise ValueError("PacedHTTP cache evidence is missing or a symlink")
    shutil.copytree(cache_source, capture_root / ".paced-http-cache")
    parser_source = project_root / PARSER_REL
    copy_file(parser_source, packet_root / parser_source.name)
    source_note = project_root / SOURCE_NOTE_REL
    copy_file(source_note, packet_root / "source-review.md")

    parser_namespace = runpy.run_path(
        str(packet_root / parser_source.name), run_name="candidate_parser"
    )
    parse_result = parser_namespace["verify_and_parse"](capture_root)
    rankings_path = packet_root / "rankings.jsonl"
    copy_file(capture_root / "rankings.jsonl", rankings_path)
    rankings_sha = sha256_file(rankings_path)
    if rankings_sha != parse_result["rankings_sha256"] or parse_result["positions_verified"] != 100:
        raise ValueError("Candidate packet rankings do not match the offline parser output")

    plan = json.loads((capture_root / "capture-plan.json").read_text(encoding="utf-8"))
    artifact_paths = [
        "source-capture/capture-plan.json",
        "source-capture/capture-plan.sha256",
        "source-capture/capture.json",
        "source-capture/response-body.bin",
        "source-capture/manifest.json",
        "source-capture/manifest.sha256",
        "source-capture/capture-progress.json",
        "source-capture/rankings.jsonl",
        "source-capture/rankings-verification.json",
        "source-capture/rankings-manifest.json",
        "source-capture/rankings-manifest.sha256",
        parser_source.name,
        "rankings.jsonl",
        "source-review.md",
    ]
    cache_files = sorted((capture_root / ".paced-http-cache").glob("*"))
    if len(cache_files) != 1 or not cache_files[0].is_file() or cache_files[0].is_symlink():
        raise ValueError("Expected exactly one preserved PacedHTTP cache record")
    artifact_paths.append(f"source-capture/.paced-http-cache/{cache_files[0].name}")
    source_artifacts = [
        {"local_path": name, "sha256": sha256_file(packet_root / name)} for name in artifact_paths
    ]
    metric_statement = (
        "Official Charts states that the annual ranking uses the weekly Official Singles Chart "
        "formula; the captured page publishes no numeric score."
    )
    series = {
        "series_id": SERIES_ID,
        "provider_code": plan["provider_code"],
        "provider_name": plan["publisher"],
        "chart_family": plan["chart_name"],
        "chart_category": "annual_singles",
        "publisher_country_code": "GB",
        "chart_market_code": "GB",
        "reporting_year": 2025,
        "period_start": "2025-01-01",
        "period_end": "2025-12-31",
        "reported_depth": 100,
        "observed_ranked_entries": 100,
        "missing_positions": [],
        "ties_or_gaps_as_published": [],
        "published_depth_conflict": None,
        "status": "primary_source_verified",
        "native_metric_statement": metric_statement,
    }
    packet_manifest = {
        "schema_version": "supplemental-provider-series-packet-v1",
        "status": "primary_source_verified",
        "evidence_status": "primary_source_verified",
        "source_scope": "Official Charts UK annual singles chart; provider-specific denominator",
        "series": [series],
        "source_urls": [plan["url"]],
        "ranking_file": "rankings.jsonl",
        "ranking_sha256": rankings_sha,
        "source_artifacts": source_artifacts,
        "capture_plan_sha256": sha256_file(capture_root / "capture-plan.json"),
        "capture_manifest_sha256": sha256_file(capture_root / "manifest.json"),
        "response_body_sha256": sha256_file(capture_root / "response-body.bin"),
        "rankings_verification_manifest_sha256": sha256_file(
            capture_root / "rankings-manifest.json"
        ),
        "native_metric_statement": metric_statement,
        "identity_limit": (
            "Official Charts song slugs are source references, not canonical recording IDs."
        ),
        "separate_denominator": True,
        "core_selection_changed": False,
        "vertex_ready": False,
    }
    packet_manifest_raw = json_bytes(packet_manifest)
    atomic_write(packet_root / "manifest.json", packet_manifest_raw)
    packet_manifest_sha = sha256_bytes(packet_manifest_raw)
    atomic_write(
        packet_root / "manifest.sha256",
        f"{packet_manifest_sha}  manifest.json\n".encode("ascii"),
    )

    additions_db = candidate_root / "packet-import-scratch.sqlite"
    additions_report = import_verified_provider_series(
        candidate_root,
        additions_db,
        packet_names=[PACKET_NAME],
    )
    atomic_write(candidate_root / "packet-import-report.json", json_bytes(additions_report))
    if (
        additions_report.get("series_count") != 1
        or additions_report.get("total_supplemental_positions") != 100
    ):
        raise ValueError(f"Importer rejected or altered packet counts: {additions_report}")

    candidate_catalog = candidate_root / "supplemental-catalog-v57.sqlite"
    candidate_table_counts, shared_song_overlap_count = merge_additions(
        parent_files["supplemental-catalog.sqlite"], additions_db, candidate_catalog
    )
    parent_index = json.loads(
        parent_files["provider-series-index.json"].read_text(encoding="utf-8")
    )
    candidate_index = json.loads(json.dumps(parent_index))
    if len(candidate_index["series"]) != 423 or candidate_index["series_count"] != 423:
        raise ValueError("Unexpected v56 series count")
    if any(entry.get("series_id") == SERIES_ID for entry in candidate_index["series"]):
        raise ValueError("Candidate series already exists in v56")
    packet_rel = (
        Path("data/derived/annual_revision/provider_series/revisions")
        / CANDIDATE_NAME
        / PACKET_NAME
    ).as_posix()
    index_entry = {
        "capture_manifest_sha256": sha256_file(capture_root / "manifest.json"),
        "chart_category": "annual_singles",
        "chart_family": plan["chart_name"],
        "chart_market_code": "GB",
        "manifest_path": f"{packet_rel}/manifest.json",
        "observed_ranked_entries": 100,
        "period_end": "2025-12-31",
        "period_start": "2025-01-01",
        "provider_code": plan["provider_code"],
        "provider_name": plan["publisher"],
        "publisher_country_code": "GB",
        "rankings_path": f"{packet_rel}/rankings.jsonl",
        "rankings_sha256": rankings_sha,
        "reported_depth": 100,
        "reporting_year": 2025,
        "separate_denominator": True,
        "series_id": SERIES_ID,
        "source_research_note": SOURCE_NOTE_REL.as_posix(),
        "source_sha256": [
            sha256_file(capture_root / "capture-plan.json"),
            sha256_file(capture_root / "response-body.bin"),
            sha256_file(capture_root / "manifest.json"),
            rankings_sha,
        ],
        "source_urls": [plan["url"]],
        "status": "primary_source_verified",
    }
    candidate_index["generated_at_utc"] = datetime.now(UTC).isoformat()
    candidate_index["parent_index_sha256"] = parent_hashes["provider-series-index.json"]
    candidate_index["series"].append(index_entry)
    candidate_index["series_count"] = 424
    candidate_index["ranked_position_memberships"] = 49268
    candidate_index["provider_summaries"][plan["provider_code"]] = {
        "markets": ["GB"],
        "ranked_entries": 100,
        "series_count": 1,
        "years": [2025],
    }
    candidate_index["revision_delta"] = {
        "added_packets": [f"{packet_rel}/manifest.json"],
        "added_ranked_position_memberships": 100,
        "added_series_count": 1,
        "core_selection_changed": False,
        "net_ranked_position_membership_delta": 100,
        "parent_series_count": 423,
        "removed_ranked_position_memberships": 0,
        "removed_series_count": 0,
        "reported_depth_unknown_series_net_change": 0,
        "review_only_packets_added": [],
        "source_series": [SERIES_ID],
    }
    index_path = candidate_root / "provider-series-index-v57.json"
    atomic_write(index_path, json_bytes(candidate_index))

    parent_report = json.loads(
        parent_files["supplemental-denominators.json"].read_text(encoding="utf-8")
    )
    if (
        parent_report["series_count"] != 423
        or parent_report["total_supplemental_positions"] != 49168
    ):
        raise ValueError("Unexpected v56 denominator report counts")
    addition_series = additions_report["series"][0]
    addition_series["packet"] = f"{packet_rel}"
    candidate_report = json.loads(json.dumps(parent_report))
    candidate_report["series"].append(addition_series)
    candidate_report["series_count"] = 424
    candidate_report["total_supplemental_positions"] = 49268
    candidate_report["total_reported_chart_depth"] += 100
    candidate_report["total_normalized_identity_keys"] += 100 - shared_song_overlap_count
    report_path = candidate_root / "supplemental-denominators-v57.json"
    atomic_write(report_path, json_bytes(candidate_report))

    output_hashes = {
        "provider-series-index-v57.json": sha256_file(index_path),
        "supplemental-catalog-v57.sqlite": sha256_file(candidate_catalog),
        "supplemental-denominators-v57.json": sha256_file(report_path),
        "packet/manifest.json": packet_manifest_sha,
        "packet/rankings.jsonl": rankings_sha,
        "packet-import-scratch.sqlite": sha256_file(additions_db),
    }
    receipt = {
        "schema_version": "provider-series-v57-candidate-receipt-v1",
        "candidate": CANDIDATE_NAME,
        "created_at_utc": datetime.now(UTC).isoformat(),
        "parent_revision": "v56",
        "parent_files": parent_hashes,
        "candidate_files": output_hashes,
        "source_series_id": SERIES_ID,
        "added_series_count": 1,
        "added_ranked_positions": 100,
        "series_count": 424,
        "ranked_position_memberships": 49268,
        "catalog_counts": candidate_table_counts,
        "shared_song_identity_overlaps_preserved": shared_song_overlap_count,
        "reported_depth": 100,
        "period_start": "2025-01-01",
        "period_end": "2025-12-31",
        "metric_statement": metric_statement,
        "explicit_ranks_verified": [1, 100],
        "core_selection_changed": False,
        "formal_vertex_ready": 0,
        "active_files_changed": False,
        "promotion_performed": False,
    }
    receipt_raw = json_bytes(receipt)
    atomic_write(candidate_root / "candidate-receipt.json", receipt_raw)
    atomic_write(
        candidate_root / "candidate-receipt.sha256",
        f"{sha256_bytes(receipt_raw)}  candidate-receipt.json\n".encode("ascii"),
    )
    return receipt


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, default=Path("."))
    args = parser.parse_args()
    print(json.dumps(build_candidate(args.project_root), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
