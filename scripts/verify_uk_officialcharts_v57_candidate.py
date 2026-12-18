"""Verify the isolated Official Charts UK 2025 v57 provider-series candidate offline."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import runpy
import sqlite3
from pathlib import Path
from typing import Any

from chart_observatory.supplemental_series import verify_packet_hashes

PARENT_HASHES = {
    "provider-series-index.json": (
        "90c07b3f67a94cff2acf4737cdf55ffcea5caa0b1f22db230ca7655224b74546"
    ),
    "supplemental-catalog.sqlite": (
        "a2cbfaad821b63b865206ada2f1d97f89f8c0f15d04c424c44b394a6209893bf"
    ),
    "supplemental-denominators.json": (
        "6f875c723e01e1e459420eb60b7ec3d384110eac4c70a6064e4cec6df8bf6ff6"
    ),
}
SERIES_ID = "UK_OFFICIAL_CHARTS_END_OF_YEAR_SINGLES_2025"
SERIES_PATH = (
    Path("data/derived/annual_revision/provider_series/revisions")
    / "provider-series-v57-candidate-officialcharts-uk-2025-20261124-r3"
)
EXPECTED_METRIC = (
    "Official Charts says this annual ranking uses the weekly Official Singles Chart "
    "formula; no numeric score is published in the captured source."
)


def sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def sha256_file(path: Path) -> str:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Required candidate artifact is missing or a symlink: {path}")
    return sha256_bytes(path.read_bytes())


def parse_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected JSON object: {path}")
    return value


def table_count(conn: sqlite3.Connection, table: str) -> int:
    return int(conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0])


def ordered_table_digest(db_path: Path, table: str, limit: int | None = None) -> tuple[int, str]:
    conn = sqlite3.connect(db_path)
    try:
        query = f"SELECT * FROM {table} ORDER BY rowid"
        params: tuple[int, ...] = ()
        if limit is not None:
            query += " LIMIT ?"
            params = (limit,)
        digest = hashlib.sha256()
        count = 0
        for row in conn.execute(query, params):
            raw = json.dumps(list(row), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            digest.update(len(raw).to_bytes(8, "big"))
            digest.update(raw)
            count += 1
        return count, digest.hexdigest()
    finally:
        conn.close()


def verify_candidate(candidate_root: Path, project_root: Path) -> dict[str, Any]:
    candidate_root = Path(os.path.abspath(candidate_root))
    project_root = Path(os.path.abspath(project_root))
    if any(path.is_symlink() for path in (candidate_root, *candidate_root.parents)):
        raise ValueError("Candidate root or one of its parents is a symbolic link")
    if any(path.is_symlink() for path in (project_root, *project_root.parents)):
        raise ValueError("Candidate or project root must not be a symbolic link")
    candidate_root = candidate_root.resolve(strict=True)
    project_root = project_root.resolve(strict=True)
    receipt_path = candidate_root / "candidate-receipt.json"
    receipt_raw = receipt_path.read_bytes()
    receipt_sha = sha256_bytes(receipt_raw)
    sidecar = (candidate_root / "candidate-receipt.sha256").read_bytes()
    if sidecar not in {
        f"{receipt_sha}  candidate-receipt.json\n".encode("ascii"),
        f"{receipt_sha}  candidate-receipt.json\r\n".encode("ascii"),
    }:
        raise ValueError("Candidate receipt sidecar does not match")
    receipt = json.loads(receipt_raw.decode("utf-8"))
    candidate_files = receipt["candidate_files"]
    for name, expected in candidate_files.items():
        if sha256_file(candidate_root / name) != expected:
            raise ValueError(f"Candidate file hash mismatch: {name}")
    verifier_sha = sha256_file(Path(__file__))
    if (
        receipt.get("candidate_verifier_sha256") != verifier_sha
        or candidate_files.get("verify-candidate.py") != verifier_sha
    ):
        raise ValueError("Portable candidate verifier hash is not pinned by the receipt")
    builder_sha = sha256_file(candidate_root / "build-candidate.py")
    if (
        receipt.get("candidate_builder_sha256") != builder_sha
        or candidate_files.get("build-candidate.py") != builder_sha
    ):
        raise ValueError("Candidate builder hash is not pinned by the receipt")
    parent_root = candidate_root / "parent-v56"
    parent_paths = {
        "provider-series-index.json": parent_root / "provider-series-index.json",
        "supplemental-catalog.sqlite": parent_root / "supplemental-catalog.sqlite",
        "supplemental-denominators.json": parent_root / "supplemental-denominators.json",
    }
    for name, expected in PARENT_HASHES.items():
        if sha256_file(parent_paths[name]) != expected:
            raise ValueError(f"Preserved v56 snapshot hash mismatch: {name}")
    active_root = project_root / "data/derived/annual_revision/provider_series"
    active_paths = {
        "provider-series-index.json": active_root / "provider-series-index.json",
        "supplemental-catalog.sqlite": active_root / "supplemental-catalog.sqlite",
        "supplemental-denominators.json": active_root / "supplemental-denominators.json",
    }
    if {name: sha256_file(path) for name, path in active_paths.items()} != PARENT_HASHES:
        raise ValueError("Active v56 files changed while building the candidate")
    packet_root = candidate_root / "packet"
    packet_manifest = parse_object(packet_root / "manifest.json")
    packet_manifest_sha = sha256_file(packet_root / "manifest.json")
    packet_sidecar = (packet_root / "manifest.sha256").read_bytes()
    if packet_sidecar not in {
        f"{packet_manifest_sha}  manifest.json\n".encode("ascii"),
        f"{packet_manifest_sha}  manifest.json\r\n".encode("ascii"),
    }:
        raise ValueError("Provider packet manifest sidecar does not match")
    if verify_packet_hashes(packet_root, packet_manifest):
        raise ValueError("Provider packet source-artifact hashes failed")
    parser_path = packet_root / "verify_official_charts_annual_capture.py"
    parser_namespace = runpy.run_path(str(parser_path), run_name="candidate_parser_verify")
    source_capture = packet_root / "source-capture"
    replay = parser_namespace["verify_and_parse"](source_capture)
    packet_rankings = sha256_file(packet_root / "rankings.jsonl")
    source_rankings = sha256_file(source_capture / "rankings.jsonl")
    if packet_rankings != source_rankings or packet_rankings != replay["rankings_sha256"]:
        raise ValueError("Provider rankings do not byte-match parser output")
    parser_report = parse_object(source_capture / "rankings-verification.json")
    if (
        parser_report.get("positions_verified") != 100
        or parser_report.get("rank_sequence") != [1, 100]
        or parser_report.get("explicit_numeric_rank_labels_verified") is not True
        or parser_report.get("core_selection_changed") is not False
        or parser_report.get("vertex_ready") is not False
    ):
        raise ValueError("Offline source parser report does not meet the 100-rank contract")

    parent_index = parse_object(parent_paths["provider-series-index.json"])
    candidate_index = parse_object(candidate_root / "provider-series-index-v57.json")
    if (
        candidate_index.get("parent_index_sha256") != PARENT_HASHES["provider-series-index.json"]
        or candidate_index.get("series_count") != 424
        or candidate_index.get("ranked_position_memberships") != 49268
        or candidate_index.get("series")[:423] != parent_index.get("series")
        or [item.get("series_id") for item in candidate_index.get("series", [])[-1:]] != [SERIES_ID]
        or candidate_index.get("revision_delta", {}).get("core_selection_changed") is not False
    ):
        raise ValueError("Candidate index does not preserve v56 and append exactly the UK series")
    if candidate_index.get("provider_summaries", {}).get("OFFICIAL_CHARTS_UK") != {
        "markets": ["GB"],
        "ranked_entries": 100,
        "series_count": 1,
        "years": [2025],
    }:
        raise ValueError("Candidate provider summary is incorrect")

    parent_report = parse_object(parent_paths["supplemental-denominators.json"])
    candidate_report = parse_object(candidate_root / "supplemental-denominators-v57.json")
    if (
        candidate_report.get("series_count") != 424
        or candidate_report.get("total_supplemental_positions") != 49268
        or candidate_report.get("total_normalized_identity_keys") != 24805
        or candidate_report.get("series")[:423] != parent_report.get("series")
        or candidate_report.get("merged_into_150k_spotify_youtube_selection") is not False
    ):
        raise ValueError("Candidate denominator report does not preserve v56 plus the new series")

    parent_db = parent_paths["supplemental-catalog.sqlite"]
    candidate_db = candidate_root / "supplemental-catalog-v57.sqlite"
    expected_parent_counts = {
        "supplemental_series": 423,
        "supplemental_songs": 24706,
        "supplemental_memberships": 49168,
    }
    for table, expected_count in expected_parent_counts.items():
        parent_count, parent_digest = ordered_table_digest(parent_db, table)
        copied_count, copied_digest = ordered_table_digest(candidate_db, table, expected_count)
        if parent_count != expected_count or (
            copied_count,
            copied_digest,
        ) != (expected_count, parent_digest):
            raise ValueError(f"v56 {table} prefix changed in candidate database")
    conn = sqlite3.connect(candidate_db)
    try:
        counts = {
            table: table_count(conn, table)
            for table in ("supplemental_series", "supplemental_songs", "supplemental_memberships")
        }
        if counts != {
            "supplemental_series": 424,
            "supplemental_songs": 24805,
            "supplemental_memberships": 49268,
        }:
            raise ValueError(f"Candidate SQLite counts are wrong: {counts}")
        if conn.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError("Candidate SQLite quick_check failed")
        if conn.execute("PRAGMA foreign_key_check").fetchall():
            raise ValueError("Candidate SQLite has a foreign-key violation")
        series = conn.execute(
            "SELECT provider_code,chart_family,reporting_year,publisher_country_code,"
            "chart_market_code,reported_depth,imported_positions,evidence_status "
            "FROM supplemental_series WHERE series_id=?",
            (SERIES_ID,),
        ).fetchone()
        if series != (
            "OFFICIAL_CHARTS_UK",
            "Official Charts End of Year Singles Chart",
            2025,
            "GB",
            "GB",
            100,
            100,
            "primary_source_verified",
        ):
            raise ValueError(f"Candidate SQLite series metadata is wrong: {series}")
        memberships = conn.execute(
            "SELECT position,published_rank,score,native_metric,source_url,source_sha256,raw_json "
            "FROM supplemental_memberships WHERE series_id=? ORDER BY position",
            (SERIES_ID,),
        ).fetchall()
        if len(memberships) != 100:
            raise ValueError(f"Candidate series has {len(memberships)} memberships")
        for position, row in enumerate(memberships, 1):
            expected_published_rank = f"Number {position}"
            raw = json.loads(row[6])
            if (
                row[0] != position
                or row[1] != expected_published_rank
                or row[2] is not None
                or row[3] != EXPECTED_METRIC
                or row[4] != "https://www.officialcharts.com/charts/end-of-year-singles-chart/"
                or row[5] != replay["response_body_sha256"]
                or raw.get("source_rank_label") != expected_published_rank
                or raw.get("position") != position
            ):
                raise ValueError(
                    f"Candidate membership does not preserve published rank {position}"
                )
    finally:
        conn.close()

    if (
        receipt.get("core_selection_changed") is not False
        or receipt.get("active_files_changed") is not False
        or receipt.get("promotion_performed") is not False
        or receipt.get("formal_vertex_ready") != 0
        or receipt.get("shared_song_identity_overlaps_preserved") != 1
    ):
        raise ValueError("Candidate receipt scope flags are incorrect")
    return {
        "candidate": candidate_root.name,
        "candidate_receipt_sha256": receipt_sha,
        "series_id": SERIES_ID,
        "positions_verified": 100,
        "rank_sequence": [1, 100],
        "candidate_catalog_counts": counts,
        "core_selection_changed": False,
        "vertex_ready": False,
        "active_v56_unchanged": True,
        "promotion_performed": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path)
    parser.add_argument("--candidate-dir", type=Path)
    args = parser.parse_args()
    script_path = Path(__file__).resolve()
    project_root = args.project_root
    if project_root is None:
        project_root = next(
            (parent for parent in script_path.parents if (parent / "pyproject.toml").is_file()),
            Path.cwd(),
        )
    project_root = project_root.resolve()
    if args.candidate_dir is not None:
        candidate_root = args.candidate_dir
    elif (script_path.parent / "candidate-receipt.json").is_file():
        candidate_root = script_path.parent
    else:
        candidate_root = project_root / SERIES_PATH
    print(json.dumps(verify_candidate(candidate_root, project_root), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
