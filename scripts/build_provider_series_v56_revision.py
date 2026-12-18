"""Build and activate the v56 supplemental index after a verified Apple gap batch."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from chart_observatory.supplemental_series import import_verified_provider_series

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PROVIDER_ROOT = Path("data/derived/annual_revision/provider_series")
PARENT_INDEX = PROVIDER_ROOT / "provider-series-index.json"
PARENT_CATALOG = PROVIDER_ROOT / "supplemental-catalog.sqlite"
PARENT_REPORT = PROVIDER_ROOT / "supplemental-denominators.json"
GAP_BATCH = PROVIDER_ROOT / "apple-music-annual-gap-20261124-02"
EXPECTED_PARENT_INDEX_SHA256 = "50e6dbb43cd69d5d628dc763bf97cca5f52cf72e42d13b8aec2384b3411fbc0b"
EXPECTED_PARENT_CATALOG_SHA256 = "630186f60858ee6c5e42fb852a6359ae8cc8389735063df74a3d8ed2926c0d9b"
EXPECTED_PARENT_REPORT_SHA256 = "d224e30dc92d377be5d8c850e477b12c0cf8d7f0d2c7ee7ea088db91a35a57c8"
EXPECTED_BATCH_SUMMARY_SHA256 = "53686db5b5b6a2a73157cb43d9c761979a02da28c83efd064c62c43371a5badc"
APPLE_CAPTURE_ROOT = Path("data/runtime/apple-music-annual-captures-20261124-01")
EXPECTED_CAPTURE_PROGRESS_SHA256 = (
    "24a78fc3d7e1ca301171dc0aaa2d9f77f55a24a06b1f3caae192904f9d97c3e3"
)
SERIES_COLUMNS = (
    "series_id, packet_name, provider_code, chart_family, reporting_year, "
    "publisher_country_code, chart_market_code, reported_depth, imported_positions, "
    "normalized_identity_keys, ties_or_gaps_json, evidence_status, manifest_json"
)
SONG_COLUMNS = (
    "song_id, title, artist_credit, native_provider, native_song_id, "
    "version_tags_json, featured_artists_json"
)
MEMBERSHIP_COLUMNS = (
    "membership_id, series_id, song_id, position, published_rank, score, native_metric, "
    "source_url, source_sha256, raw_json"
)


def sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def json_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def read_json(path: Path) -> tuple[dict[str, Any], bytes]:
    raw = path.read_bytes()
    value = json.loads(raw.decode("utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected JSON object at {path}")
    return value, raw


def sidecar_matches(raw: bytes, digest: str, filename: str) -> bool:
    expected = f"{digest}  {filename}".encode("ascii")
    return raw in (expected + b"\n", expected + b"\r\n")


def active_input_snapshots(root: Path) -> dict[str, bytes]:
    paths = {
        "provider-series-index.json": root / PARENT_INDEX,
        "supplemental-catalog.sqlite": root / PARENT_CATALOG,
        "supplemental-denominators.json": root / PARENT_REPORT,
    }
    snapshots = {name: path.read_bytes() for name, path in paths.items()}
    expected = {
        "provider-series-index.json": EXPECTED_PARENT_INDEX_SHA256,
        "supplemental-catalog.sqlite": EXPECTED_PARENT_CATALOG_SHA256,
        "supplemental-denominators.json": EXPECTED_PARENT_REPORT_SHA256,
    }
    for name, raw in snapshots.items():
        if sha256_bytes(raw) != expected[name]:
            raise ValueError(f"Active v55 input changed since its verified snapshot: {name}")
    return snapshots


def packet_series_rows(
    packet_dir: Path,
    *,
    project_root: Path,
    expected_id: str,
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    sys.path.insert(0, str(project_root / "scripts"))
    from verify_apple_music_provider_series import verify_packet

    verification = verify_packet(packet_dir, project_root)
    if verification.get("verified") is not True or verification.get("series_id") != expected_id:
        raise ValueError(f"Provider packet verification failed for {expected_id}")
    manifest, _ = read_json(packet_dir / "manifest.json")
    manifest_series = manifest.get("series")
    if not isinstance(manifest_series, list) or len(manifest_series) != 1:
        raise ValueError(f"Provider packet has no single-series manifest: {expected_id}")
    detail = manifest_series[0]
    if detail.get("series_id") != expected_id:
        raise ValueError(f"Provider manifest series ID mismatch: {expected_id}")
    rankings_bytes = (packet_dir / "rankings.jsonl").read_bytes()
    rows = [json.loads(line) for line in rankings_bytes.splitlines() if line.strip()]
    if not rows or any(not isinstance(row, dict) for row in rows):
        raise ValueError(f"Provider rankings are empty or malformed: {expected_id}")
    positions = [row.get("position") for row in rows]
    expected_positions = list(range(1, len(rows) + 1))
    if (
        positions != expected_positions
        or any(type(row.get("published_rank")) is not int for row in rows)
        or [row["published_rank"] for row in rows] != expected_positions
        or any(row.get("series_id") != expected_id for row in rows)
        or any(row.get("provider_code") != "APPLE_MUSIC" for row in rows)
        or len({row.get("native_song_id") for row in rows}) != len(rows)
        or len({row.get("source_sha256") for row in rows}) != 1
        or len({row.get("source_url") for row in rows}) != 1
    ):
        raise ValueError(f"Provider positions or identities failed strict checks: {expected_id}")
    if (
        verification.get("row_count") != len(rows)
        or detail.get("observed_ranked_entries") != len(rows)
        or detail.get("reported_depth") != len(rows)
        or detail.get("strict_calendar_year_binding") is not False
        or detail.get("period_start") is not None
        or detail.get("period_end") is not None
    ):
        raise ValueError(f"Provider series depth or period metadata mismatch: {expected_id}")
    return manifest, detail, rows


def verify_unranked_capture_sources(
    unranked: list[dict[str, Any]], *, project_root: Path, plan_sha256: str
) -> tuple[dict[str, Any], str, list[dict[str, Any]]]:
    capture_root = project_root / APPLE_CAPTURE_ROOT
    plan_path = capture_root / "capture-plan.json"
    plan_bytes = plan_path.read_bytes()
    plan_sidecar = (capture_root / "capture-plan.sha256").read_bytes()
    plan_digest = sha256_bytes(plan_bytes)
    if plan_digest != plan_sha256 or not sidecar_matches(
        plan_sidecar, plan_digest, "capture-plan.json"
    ):
        raise ValueError("Unranked Apple captures are not bound to the frozen candidate plan")
    plan = json.loads(plan_bytes.decode("utf-8"))
    plan_rows = plan.get("series") if isinstance(plan, dict) else None
    if not isinstance(plan_rows, list):
        raise ValueError("Apple capture plan has no series list")
    plan_by_id = {row.get("series_id"): row for row in plan_rows if isinstance(row, dict)}
    if len(plan_by_id) != len(plan_rows) or len(plan_rows) != 30:
        raise ValueError("Apple capture plan has duplicate or unexpected series IDs")

    progress_path = capture_root / "capture-progress.json"
    progress_bytes = progress_path.read_bytes()
    progress_sha = sha256_bytes(progress_bytes)
    if progress_sha != EXPECTED_CAPTURE_PROGRESS_SHA256:
        raise ValueError("Apple capture progress changed since v02 verification")
    progress = json.loads(progress_bytes.decode("utf-8"))
    progress_rows = progress.get("results") if isinstance(progress, dict) else None
    if (
        not isinstance(progress_rows, list)
        or progress.get("plan_sha256") != plan_digest
        or progress.get("planned_series_count") != 30
        or progress.get("processed_series_count") != 30
        or progress.get("stop_reason") is not None
    ):
        raise ValueError("Apple capture progress is incomplete or bound to a different plan")
    progress_by_id = {row.get("series_id"): row for row in progress_rows if isinstance(row, dict)}
    if len(progress_by_id) != len(progress_rows):
        raise ValueError("Apple capture progress has duplicate series IDs")

    evidence: list[dict[str, Any]] = []
    for item in unranked:
        series_id = item.get("series_id")
        source = plan_by_id.get(series_id)
        progress_item = progress_by_id.get(series_id)
        if (
            source is None
            or progress_item is None
            or item.get("explicit_rank_count") != 0
            or item.get("captured_playlist_depth") != 100
            or progress_item.get("status") != "source_parse_rejected"
            or progress_item.get("status_code") != 200
            or progress_item.get("body_sha256") != item.get("source_body_sha256")
            or progress_item.get("capture_manifest_sha256")
            != item.get("source_capture_manifest_sha256")
            or not isinstance(progress_item.get("error"), str)
            or "no explicit numeric rankingText" not in progress_item.get("error", "")
        ):
            raise ValueError(
                f"Unranked Apple source does not match its progress evidence: {series_id}"
            )
        directory = capture_root / "captures" / series_id
        if directory.is_symlink() or not directory.is_dir():
            raise ValueError(f"Unranked Apple capture directory is missing: {series_id}")
        artifacts = list(directory.iterdir())
        if (
            any(path.is_symlink() for path in artifacts)
            or any(not path.is_file() for path in artifacts)
            or {path.name for path in artifacts}
            != {"capture.json", "response-body.bin", "manifest.json", "manifest.sha256"}
        ):
            raise ValueError(f"Unranked Apple capture has unlisted artifacts: {series_id}")
        capture_bytes = (directory / "capture.json").read_bytes()
        body = (directory / "response-body.bin").read_bytes()
        manifest_bytes = (directory / "manifest.json").read_bytes()
        manifest_sidecar = (directory / "manifest.sha256").read_bytes()
        capture = json.loads(capture_bytes.decode("utf-8"))
        manifest = json.loads(manifest_bytes.decode("utf-8"))
        if not isinstance(capture, dict) or not isinstance(manifest, dict):
            raise ValueError(f"Unranked Apple capture metadata is not an object: {series_id}")
        manifest_sha = sha256_bytes(manifest_bytes)
        body_sha = sha256_bytes(body)
        trace = capture.get("trace") if isinstance(capture, dict) else None
        if (
            not sidecar_matches(manifest_sidecar, manifest_sha, "manifest.json")
            or manifest.get("schema_version") != "apple-music-capture-bundle-v1"
            or manifest.get("series_id") != series_id
            or manifest.get("url") != source.get("url")
            or type(manifest.get("status_code")) is not int
            or manifest.get("status_code") != 200
            or manifest.get("files")
            != {
                "capture.json": sha256_bytes(capture_bytes),
                "response-body.bin": body_sha,
            }
            or capture.get("schema_version") != "apple-music-http-capture-v1"
            or capture.get("series_id") != series_id
            or capture.get("url") != source.get("url")
            or capture.get("capture_plan_sha256") != plan_digest
            or type(capture.get("status_code")) is not int
            or capture.get("status_code") != 200
            or capture.get("body_path") != "response-body.bin"
            or type(capture.get("body_bytes")) is not int
            or capture.get("body_bytes") != len(body)
            or capture.get("body_sha256") != body_sha
            or body_sha != item.get("source_body_sha256")
            or manifest_sha != item.get("source_capture_manifest_sha256")
            or not isinstance(trace, list)
            or len(trace) != 1
            or trace[0].get("url") != source.get("url")
            or type(trace[0].get("status")) is not int
            or trace[0].get("status") != 200
            or trace[0].get("body_sha256") != body_sha
        ):
            raise ValueError(f"Unranked Apple capture bundle failed validation: {series_id}")
        evidence.append(
            {
                "series_id": series_id,
                "market_code": item["market_code"],
                "period_year": item["period_year"],
                "captured_playlist_depth": 100,
                "explicit_rank_count": 0,
                "source_body_sha256": body_sha,
                "capture_manifest_sha256": manifest_sha,
                "capture_relative_path": (APPLE_CAPTURE_ROOT / "captures" / series_id).as_posix(),
            }
        )
    capture_refs = {
        "capture_root": APPLE_CAPTURE_ROOT.as_posix(),
        "capture_plan_path": (APPLE_CAPTURE_ROOT / "capture-plan.json").as_posix(),
        "capture_plan_sha256": plan_digest,
        "capture_progress_path": (APPLE_CAPTURE_ROOT / "capture-progress.json").as_posix(),
        "capture_progress_sha256": progress_sha,
        "series_evidence": evidence,
    }
    return capture_refs, progress_sha, evidence


def build_index_entry(
    packet_dir: Path,
    manifest: dict[str, Any],
    detail: dict[str, Any],
    rows: list[dict[str, Any]],
    verification: dict[str, Any],
    *,
    project_root: Path,
) -> dict[str, Any]:
    first = rows[0]
    relative_packet = packet_dir.resolve().relative_to(project_root.resolve()).as_posix()
    source_urls = sorted({row["source_url"] for row in rows})
    source_hashes = sorted({row["source_sha256"] for row in rows})
    return {
        "series_id": first["series_id"],
        "provider_code": first["provider_code"],
        "provider_name": first["provider_name"],
        "publisher_country_code": first["publisher_country_code"],
        "chart_market_code": first["chart_market_code"],
        "reporting_year": first["reporting_year"],
        "chart_family": first["chart_family"],
        "chart_category": first["chart_category"],
        "observed_ranked_entries": len(rows),
        "reported_depth": detail["reported_depth"],
        "status": manifest["evidence_status"],
        "period_start": detail["period_start"],
        "period_end": detail["period_end"],
        "manifest_path": f"{relative_packet}/manifest.json",
        "rankings_path": f"{relative_packet}/rankings.jsonl",
        "rankings_sha256": verification["ranking_sha256"],
        "source_urls": source_urls,
        "source_sha256": source_hashes,
        "separate_denominator": True,
    }


def clone_and_extend_catalog(
    parent_catalog: Path,
    added_catalog: Path,
    output_catalog: Path,
) -> dict[str, Any]:
    with sqlite3.connect(parent_catalog) as source:
        source.execute("PRAGMA query_only=ON")
        integrity = source.execute("PRAGMA quick_check").fetchone()[0]
        if integrity != "ok":
            raise ValueError(f"Parent supplemental catalog is not healthy: {integrity}")
        target = sqlite3.connect(output_catalog)
        try:
            source.backup(target)
        finally:
            target.close()

    conflicts: list[str] = []
    with sqlite3.connect(output_catalog) as target, sqlite3.connect(added_catalog) as added:
        old_series = {row[0] for row in target.execute("SELECT series_id FROM supplemental_series")}
        new_series = [
            row[0]
            for row in added.execute("SELECT series_id FROM supplemental_series ORDER BY rowid")
        ]
        if old_series.intersection(new_series):
            raise ValueError("New provider series collide with the parent catalog")

        old_songs = {
            row[0]: row[1:]
            for row in target.execute(f"SELECT {SONG_COLUMNS} FROM supplemental_songs")
        }
        new_song_rows = list(
            added.execute(f"SELECT {SONG_COLUMNS} FROM supplemental_songs ORDER BY rowid")
        )
        for row in new_song_rows:
            existing = old_songs.get(row[0])
            if existing is not None and existing != row[1:]:
                conflicts.append(row[0])

        parent_memberships = {
            row[0] for row in target.execute("SELECT membership_id FROM supplemental_memberships")
        }
        new_membership_rows = list(
            added.execute(
                f"SELECT {MEMBERSHIP_COLUMNS} FROM supplemental_memberships ORDER BY rowid"
            )
        )
        new_membership_ids = {row[0] for row in new_membership_rows}
        if len(new_membership_ids) != len(new_membership_rows) or parent_memberships.intersection(
            new_membership_ids
        ):
            raise ValueError("New provider memberships collide with the parent catalog")

        with target:
            for row in added.execute(
                f"SELECT {SERIES_COLUMNS} FROM supplemental_series ORDER BY rowid"
            ):
                placeholders = ",".join("?" for _ in row)
                target.execute(f"INSERT INTO supplemental_series VALUES ({placeholders})", row)
            for row in new_song_rows:
                placeholders = ",".join("?" for _ in row)
                target.execute(
                    f"INSERT OR IGNORE INTO supplemental_songs VALUES ({placeholders})", row
                )
            for row in new_membership_rows:
                placeholders = ",".join("?" for _ in row)
                target.execute(f"INSERT INTO supplemental_memberships VALUES ({placeholders})", row)
        integrity = target.execute("PRAGMA quick_check").fetchone()[0]
        if integrity != "ok":
            raise ValueError(f"Extended supplemental catalog is not healthy: {integrity}")
        counts = {
            "series_count": target.execute("SELECT COUNT(*) FROM supplemental_series").fetchone()[
                0
            ],
            "position_count": target.execute(
                "SELECT COUNT(*) FROM supplemental_memberships"
            ).fetchone()[0],
            "unique_song_count": target.execute(
                "SELECT COUNT(*) FROM supplemental_songs"
            ).fetchone()[0],
        }
    return {
        **counts,
        "integrity": "ok",
        "song_display_conflicts_preserved_parent": sorted(conflicts),
    }


def build_revision(output_dir: Path, project_root: Path) -> dict[str, Any]:
    project_root = project_root.resolve(strict=True)
    root = (project_root / PROVIDER_ROOT).resolve(strict=True)
    output_dir = output_dir.resolve()
    if not output_dir.is_relative_to(root) or output_dir.exists():
        raise ValueError("Revision output must be a new directory inside provider_series")
    snapshots = active_input_snapshots(project_root)
    parent_index, _ = read_json(project_root / PARENT_INDEX)
    parent_report, _ = read_json(project_root / PARENT_REPORT)
    if parent_report.get("series_count") != parent_index.get("series_count") or parent_report.get(
        "total_supplemental_positions"
    ) != parent_index.get("ranked_position_memberships"):
        raise ValueError("Parent supplemental report does not reconcile with its active index")
    index_snapshot = project_root / GAP_BATCH / "source-provider-series-index-v55.json"
    if index_snapshot.read_bytes() != snapshots["provider-series-index.json"]:
        raise ValueError("Apple gap packet embeds a different parent index")

    batch_summary_path = project_root / GAP_BATCH / "batch-summary.json"
    batch_summary_bytes = batch_summary_path.read_bytes()
    batch_summary_sha = sha256_bytes(batch_summary_bytes)
    if batch_summary_sha != EXPECTED_BATCH_SUMMARY_SHA256:
        raise ValueError("Apple gap batch summary changed since independent review")
    batch_sidecar = (project_root / GAP_BATCH / "batch-summary.sha256").read_bytes()
    if not sidecar_matches(batch_sidecar, batch_summary_sha, "batch-summary.json"):
        raise ValueError("Apple gap batch summary sidecar mismatch")
    batch_summary = json.loads(batch_summary_bytes.decode("utf-8"))
    if (
        batch_summary.get("schema_version") != "apple-music-annual-gap-build-v1"
        or batch_summary.get("source_series_index_sha256") != EXPECTED_PARENT_INDEX_SHA256
        or batch_summary.get("provider_series_packet_count") != 23
        or batch_summary.get("explicit_ranked_positions") != 2298
        or batch_summary.get("formal_vertex_ready") != 0
        or batch_summary.get("core_150k_mutation") is not False
        or batch_summary.get("catalog_index_mutation") is not False
    ):
        raise ValueError("Apple gap batch summary does not satisfy the reviewed revision scope")
    additions = batch_summary.get("series")
    unranked = batch_summary.get("unranked_review_only")
    if (
        not isinstance(additions, list)
        or len(additions) != 23
        or not isinstance(unranked, list)
        or len(unranked) != 7
    ):
        raise ValueError("Apple gap summary has unexpected ranked or unranked counts")
    capture_refs, capture_progress_sha, unranked_capture_evidence = verify_unranked_capture_sources(
        unranked,
        project_root=project_root,
        plan_sha256=batch_summary["candidate_plan_sha256"],
    )

    parent_ids = {row["series_id"] for row in parent_index.get("series", [])}
    added_ids = [row.get("series_id") for row in additions]
    if len(set(added_ids)) != 23 or parent_ids.intersection(added_ids):
        raise ValueError("Apple gap series IDs overlap or are duplicated")

    sys.path.insert(0, str(project_root / "scripts"))
    from verify_apple_music_provider_series import verify_packet

    new_entries: list[dict[str, Any]] = []
    verification_rows: list[dict[str, Any]] = []
    relative_gap_batch = GAP_BATCH.relative_to(PROVIDER_ROOT).as_posix()
    packet_names = [f"{relative_gap_batch}/{series_id}" for series_id in added_ids]
    for addition, packet_name in zip(additions, packet_names, strict=True):
        packet_dir = project_root / PROVIDER_ROOT / packet_name
        if addition.get("verified") is not True or addition.get("provider_packet_path") != (
            (PROVIDER_ROOT / packet_name).as_posix()
        ):
            raise ValueError("Apple gap summary path or verification flag differs from packet list")
        verification = verify_packet(packet_dir, project_root)
        manifest, detail, rows = packet_series_rows(
            packet_dir,
            project_root=project_root,
            expected_id=addition["series_id"],
        )
        if (
            verification.get("ranking_sha256") != addition.get("ranking_sha256")
            or verification.get("manifest_sha256")
            != addition.get("provider_series_manifest_sha256")
            or verification.get("row_count") != addition.get("row_count")
            or len(rows) != addition.get("expected_depth")
        ):
            raise ValueError(
                f"Apple gap summary does not match verified packet: {addition['series_id']}"
            )
        new_entries.append(
            build_index_entry(
                packet_dir,
                manifest,
                detail,
                rows,
                verification,
                project_root=project_root,
            )
        )
        verification_rows.append(verification)

    added_positions = sum(row["observed_ranked_entries"] for row in new_entries)
    if added_positions != 2298:
        raise ValueError(f"Unexpected Apple ranking count: {added_positions}")

    output_dir.mkdir(parents=True)
    new_only_catalog = output_dir / "apple-gap-v02-catalog.sqlite"
    new_only_report_path = output_dir / "apple-gap-v02-denominators.json"
    new_only_report = import_verified_provider_series(
        root,
        new_only_catalog,
        packet_names=packet_names,
    )
    new_only_report_path.write_bytes(json_bytes(new_only_report))
    extended_catalog = output_dir / "supplemental-catalog-v56.sqlite"
    catalog_report = clone_and_extend_catalog(
        project_root / PARENT_CATALOG,
        new_only_catalog,
        extended_catalog,
    )

    merged_report = json.loads(snapshots["supplemental-denominators.json"].decode("utf-8"))
    merged_report["series"].extend(new_only_report["series"])
    merged_report["series_count"] = len(merged_report["series"])
    merged_report["total_supplemental_positions"] = catalog_report["position_count"]
    merged_report["total_reported_chart_depth"] = sum(
        row["reported_depth"] or 0 for row in merged_report["series"]
    )
    merged_report["reported_depth_unknown_series"] = sum(
        row["reported_depth"] is None for row in merged_report["series"]
    )
    merged_report["total_normalized_identity_keys"] = catalog_report["unique_song_count"]
    report_bytes = json_bytes(merged_report)
    (output_dir / "supplemental-denominators-v56.json").write_bytes(report_bytes)

    index = json.loads(snapshots["provider-series-index.json"].decode("utf-8"))
    index["generated_at_utc"] = datetime.now(UTC).isoformat(timespec="seconds")
    index["series"].extend(new_entries)
    index["series_count"] = len(index["series"])
    index["ranked_position_memberships"] += added_positions
    index["review_only_entries_without_ranked_positions"] += sum(
        row["captured_playlist_depth"] for row in unranked
    )
    apple_summary = index["provider_summaries"]["APPLE_MUSIC"]
    apple_summary["series_count"] += len(new_entries)
    apple_summary["ranked_entries"] += added_positions
    apple_summary["markets"] = sorted(
        set(apple_summary["markets"]) | {row["chart_market_code"] for row in new_entries}
    )
    apple_summary["years"] = sorted(
        set(apple_summary["years"]) | {row["reporting_year"] for row in new_entries}
    )
    batch_relative = (GAP_BATCH / "batch-summary.json").as_posix()
    index["review_only_packets"].append(
        {
            "provider_folder": "apple-music-annual-gap-20261124-02-unranked-review",
            "path": batch_relative,
            "entry_count": sum(row["captured_playlist_depth"] for row in unranked),
            "ranked_positions": False,
            "sha256": batch_summary_sha,
            "provider_code": "APPLE_MUSIC",
            "chart_market_code": None,
            "years": sorted({row["period_year"] for row in unranked}),
            "status": "review_only_no_explicit_numeric_rankingText",
            **capture_refs,
        }
    )
    parent_memberships = int(parent_index["ranked_position_memberships"])
    index["parent_index_sha256"] = EXPECTED_PARENT_INDEX_SHA256
    index["revision_delta"] = {
        "parent_series_count": parent_index["series_count"],
        "added_series_count": len(new_entries),
        "removed_series_count": 0,
        "added_ranked_position_memberships": added_positions,
        "removed_ranked_position_memberships": 0,
        "net_ranked_position_membership_delta": added_positions,
        "added_packets": [entry["manifest_path"] for entry in new_entries],
        "review_only_packets_added": [batch_relative],
        "core_selection_changed": False,
        "reported_depth_unknown_series_net_change": 0,
        "source_series": added_ids,
    }
    if (
        index["series_count"] != 423
        or index["ranked_position_memberships"] != 49168
        or parent_memberships != 46870
        or merged_report["series_count"] != 423
        or merged_report["total_supplemental_positions"] != 49168
        or catalog_report["series_count"] != 423
        or catalog_report["position_count"] != 49168
    ):
        raise ValueError("v56 aggregate counts do not reconcile")

    index_bytes = json_bytes(index)
    (output_dir / "provider-series-index-v56.json").write_bytes(index_bytes)
    (output_dir / "provider-series-index-v56.sha256").write_bytes(
        f"{sha256_bytes(index_bytes)}  provider-series-index-v56.json\n".encode("ascii")
    )
    parent_index_copy = snapshots["provider-series-index.json"]
    (output_dir / "parent-provider-series-index-v55.json").write_bytes(parent_index_copy)
    (output_dir / "parent-supplemental-denominators-v55.json").write_bytes(
        snapshots["supplemental-denominators.json"]
    )
    receipt = {
        "schema_version": "provider-series-index-revision-receipt-v1",
        "revision": "v56",
        "built_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "parent_index_sha256": EXPECTED_PARENT_INDEX_SHA256,
        "parent_catalog_sha256": EXPECTED_PARENT_CATALOG_SHA256,
        "parent_report_sha256": EXPECTED_PARENT_REPORT_SHA256,
        "batch_summary_sha256": batch_summary_sha,
        "unranked_capture_progress_sha256": capture_progress_sha,
        "unranked_capture_series_count": len(unranked_capture_evidence),
        "series_added": len(new_entries),
        "ranked_positions_added": added_positions,
        "unranked_candidate_series_review_only": len(unranked),
        "unranked_observed_entries_review_only": sum(
            row["captured_playlist_depth"] for row in unranked
        ),
        "catalog_counts": catalog_report,
        "new_series_verifications": verification_rows,
        "files": {
            "provider-series-index-v56.json": sha256_bytes(index_bytes),
            "supplemental-denominators-v56.json": sha256_bytes(report_bytes),
            "supplemental-catalog-v56.sqlite": sha256_file(extended_catalog),
            "apple-gap-v02-denominators.json": sha256_file(new_only_report_path),
            "apple-gap-v02-catalog.sqlite": sha256_file(new_only_catalog),
        },
        "formal_vertex_ready": 0,
        "core_selection_changed": False,
        "active_files_changed": False,
    }
    receipt_bytes = json_bytes(receipt)
    (output_dir / "revision-receipt.json").write_bytes(receipt_bytes)
    (output_dir / "revision-receipt.sha256").write_bytes(
        f"{sha256_bytes(receipt_bytes)}  revision-receipt.json\n".encode("ascii")
    )
    return receipt


def activate_revision(output_dir: Path, project_root: Path) -> dict[str, Any]:
    project_root = project_root.resolve(strict=True)
    provider_root = (project_root / PROVIDER_ROOT).resolve(strict=True)
    output_dir = output_dir.resolve(strict=True)
    if not output_dir.is_relative_to(provider_root):
        raise ValueError("Revision directory must stay inside provider_series")
    receipt, receipt_bytes = read_json(output_dir / "revision-receipt.json")
    if not sidecar_matches(
        (output_dir / "revision-receipt.sha256").read_bytes(),
        sha256_bytes(receipt_bytes),
        "revision-receipt.json",
    ):
        raise ValueError("Revision receipt sidecar mismatch")
    if receipt.get("revision") != "v56" or receipt.get("active_files_changed") is not False:
        raise ValueError("Revision receipt is not an unactivated v56 candidate")
    if sha256_bytes((project_root / PARENT_INDEX).read_bytes()) != receipt["parent_index_sha256"]:
        raise ValueError("Active provider index no longer matches the v55 parent")
    if sha256_file(project_root / PARENT_CATALOG) != receipt["parent_catalog_sha256"]:
        raise ValueError("Active supplemental catalog no longer matches the v55 parent")
    if sha256_file(project_root / PARENT_REPORT) != receipt["parent_report_sha256"]:
        raise ValueError("Active supplemental report no longer matches the v55 parent")

    revision_files = {
        "provider-series-index.json": output_dir / "provider-series-index-v56.json",
        "supplemental-catalog.sqlite": output_dir / "supplemental-catalog-v56.sqlite",
        "supplemental-denominators.json": output_dir / "supplemental-denominators-v56.json",
    }
    expected_candidate_hashes = {
        "provider-series-index.json": receipt["files"]["provider-series-index-v56.json"],
        "supplemental-catalog.sqlite": receipt["files"]["supplemental-catalog-v56.sqlite"],
        "supplemental-denominators.json": receipt["files"]["supplemental-denominators-v56.json"],
    }
    for name, path in revision_files.items():
        if sha256_file(path) != expected_candidate_hashes[name]:
            raise ValueError(f"Candidate revision artifact hash mismatch: {name}")

    backup_dir = provider_root / "active-provider-series-snapshot-pre-v56-20261124"
    promotion_path = provider_root / "active-provider-series-revision-v56.json"
    if backup_dir.exists():
        raise FileExistsError(f"Pre-promotion backup already exists: {backup_dir}")
    if promotion_path.exists():
        raise FileExistsError(f"Promotion receipt already exists: {promotion_path}")
    for name in revision_files:
        active = provider_root / name
        for suffix in ("-wal", "-shm", "-journal"):
            if active.with_name(active.name + suffix).exists():
                raise ValueError(
                    f"Active file has a live SQLite sidecar; close users first: {active}"
                )
    backup_dir.mkdir()
    snapshot_receipt: dict[str, Any] = {
        "schema_version": "provider-series-pre-promotion-snapshot-v1",
        "captured_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "files": {},
    }
    active_names = list(revision_files)
    sidecar_suffixes = (".sha256", "-wal", "-shm", "-journal")
    for name in active_names:
        active = provider_root / name
        destination = backup_dir / name
        shutil.copy2(active, destination)
        snapshot_receipt["files"][name] = sha256_file(destination)
        for suffix in sidecar_suffixes:
            sidecar = active.with_name(active.name + suffix)
            if sidecar.is_file():
                shutil.copy2(sidecar, backup_dir / sidecar.name)
                snapshot_receipt["files"][sidecar.name] = sha256_file(backup_dir / sidecar.name)
    snapshot_bytes = json_bytes(snapshot_receipt)
    (backup_dir / "snapshot-receipt.json").write_bytes(snapshot_bytes)
    (backup_dir / "snapshot-receipt.sha256").write_bytes(
        f"{sha256_bytes(snapshot_bytes)}  snapshot-receipt.json\n".encode("ascii")
    )

    staged: dict[str, Path] = {}
    for name, candidate in revision_files.items():
        target = provider_root / name
        temporary = target.with_name(f".{target.name}.v56.tmp")
        if temporary.exists():
            raise FileExistsError(f"Promotion staging file already exists: {temporary}")
        shutil.copy2(candidate, temporary)
        staged[name] = temporary
    replaced: list[str] = []
    try:
        for name in (
            "supplemental-catalog.sqlite",
            "supplemental-denominators.json",
            "provider-series-index.json",
        ):
            os.replace(staged[name], provider_root / name)
            replaced.append(name)
        active_hashes = {name: sha256_file(provider_root / name) for name in active_names}
        if any(active_hashes[name] != expected_candidate_hashes[name] for name in active_names):
            raise ValueError("Post-promotion active hashes differ from the v56 candidate")
        promotion = {
            "schema_version": "provider-series-active-promotion-v1",
            "revision": "v56",
            "promoted_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
            "pre_promotion_snapshot": backup_dir.relative_to(project_root).as_posix(),
            "pre_promotion_snapshot_receipt_sha256": sha256_bytes(snapshot_bytes),
            "parent_index_sha256": receipt["parent_index_sha256"],
            "active_files": active_hashes,
            "series_count": 423,
            "ranked_position_memberships": 49168,
            "formal_vertex_ready": 0,
            "core_selection_changed": False,
        }
        promotion_bytes = json_bytes(promotion)
        temporary_promotion = promotion_path.with_name(f".{promotion_path.name}.tmp")
        temporary_promotion.write_bytes(promotion_bytes)
        os.replace(temporary_promotion, promotion_path)
    except Exception:
        for name in reversed(replaced):
            shutil.copy2(backup_dir / name, provider_root / name)
        raise
    return promotion


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=PROVIDER_ROOT / "revisions" / "provider-series-v56-20261124",
    )
    parser.add_argument("--activate", action="store_true")
    parser.add_argument("--project-root", type=Path, default=Path("."))
    args = parser.parse_args()
    if args.activate:
        result = activate_revision(args.output_dir, args.project_root)
    else:
        result = build_revision(args.output_dir, args.project_root)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
