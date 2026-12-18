"""Build an isolated v58 review candidate from pinned provider-series evidence.

The builder only writes beneath a new revisions directory. It treats the active
v57 marker and its candidate files as immutable parent snapshots and never has
an activation path.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from chart_observatory.supplemental_series import (
    import_verified_provider_series,
    verify_packet_hashes,
)

PROVIDER_ROOT = Path("data/derived/annual_revision/provider_series")
ACTIVE_MARKER = PROVIDER_ROOT / "active-provider-series-revision-v57.json"
ACTIVE_FILES = {
    "provider-series-index.json": "provider-series-index-v57.json",
    "supplemental-catalog.sqlite": "supplemental-catalog-v57.sqlite",
    "supplemental-denominators.json": "supplemental-denominators-v57.json",
}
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
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Required regular file is missing: {path}")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def json_bytes(value: Any) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    ).encode("utf-8")


def _read_json(path: Path) -> tuple[dict[str, Any], bytes]:
    raw = path.read_bytes()
    value = json.loads(raw.decode("utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object: {path}")
    return value, raw


def _write_new(path: Path, raw: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(raw)


def _write_json_new(path: Path, value: Any) -> bytes:
    raw = json_bytes(value)
    _write_new(path, raw)
    return raw


def _sidecar_matches(raw: bytes, digest: str, filename: str) -> bool:
    expected = f"{digest}  {filename}".encode("ascii")
    return raw in (expected + b"\n", expected + b"\r\n")


def _write_sidecar(path: Path, digest: str, filename: str) -> None:
    _write_new(path, f"{digest}  {filename}\n".encode("ascii"))


def _regular_tree_hashes(root: Path) -> dict[str, str]:
    root = root.resolve(strict=True)
    if not root.is_dir():
        raise ValueError(f"Expected a directory: {root}")
    result: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise ValueError(f"Evidence directory contains a symbolic link: {path}")
        if path.is_dir():
            continue
        if not path.is_file():
            raise ValueError(f"Evidence directory contains a non-file entry: {path}")
        resolved = path.resolve(strict=True)
        if not resolved.is_relative_to(root):
            raise ValueError(f"Evidence file resolves outside its directory: {path}")
        result[path.relative_to(root).as_posix()] = sha256_file(path)
    return result


def _copy_tree_exact(source: Path, destination: Path) -> dict[str, str]:
    source_hashes = _regular_tree_hashes(source)
    destination.mkdir(parents=True, exist_ok=False)
    for relative in source_hashes:
        source_path = source / Path(relative)
        destination_path = destination / Path(relative)
        destination_path.parent.mkdir(parents=True, exist_ok=True)
        _write_new(destination_path, source_path.read_bytes())
    copied_hashes = _regular_tree_hashes(destination)
    if copied_hashes != source_hashes:
        raise ValueError("Copied provider packet differs from its source byte snapshot")
    return copied_hashes


def _resolved_inside(root: Path, path: Path, label: str, *, must_exist: bool) -> Path:
    root = root.resolve(strict=True)
    resolved = path.resolve(strict=must_exist)
    if not resolved.is_relative_to(root):
        raise ValueError(f"{label} must remain inside {root}: {path}")
    return resolved


def _sqlite_counts(path: Path) -> dict[str, int]:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Catalog is missing or not a regular file: {path}")
    if any(Path(f"{path}{suffix}").exists() for suffix in ("-wal", "-shm", "-journal")):
        raise ValueError(f"Catalog has an unexpected SQLite sidecar: {path}")
    conn = sqlite3.connect(path)
    try:
        conn.execute("PRAGMA query_only=ON")
        integrity = conn.execute("PRAGMA quick_check").fetchone()[0]
        if integrity != "ok":
            raise ValueError(f"SQLite quick_check failed for {path}: {integrity}")
        counts = {
            "supplemental_series": conn.execute(
                "SELECT COUNT(*) FROM supplemental_series"
            ).fetchone()[0],
            "supplemental_songs": conn.execute(
                "SELECT COUNT(*) FROM supplemental_songs"
            ).fetchone()[0],
            "supplemental_memberships": conn.execute(
                "SELECT COUNT(*) FROM supplemental_memberships"
            ).fetchone()[0],
        }
    finally:
        conn.close()
    return {key: int(value) for key, value in counts.items()}


def _read_v57_parent(
    project_root: Path,
    marker_path: Path,
    parent_candidate_dir: Path | None,
) -> dict[str, Any]:
    provider_root = (project_root / PROVIDER_ROOT).resolve(strict=True)
    marker_path = _resolved_inside(
        project_root, marker_path if marker_path.is_absolute() else project_root / marker_path,
        "Active v57 marker", must_exist=True
    )
    marker, marker_raw = _read_json(marker_path)
    marker_sha = sha256_bytes(marker_raw)
    if (
        marker.get("schema_version") != "provider-series-active-promotion-v1"
        or marker.get("revision") != "v57"
        or marker.get("status") != "active"
    ):
        raise ValueError("The supplied parent marker is not the active v57 marker")

    marker_candidate = _resolved_inside(
        project_root,
        project_root / str(marker.get("candidate", "")),
        "v57 candidate snapshot",
        must_exist=True,
    )
    if not marker_candidate.is_relative_to(provider_root):
        raise ValueError("The v57 candidate snapshot is outside provider_series")
    if parent_candidate_dir is not None:
        supplied_candidate = _resolved_inside(
            project_root,
            parent_candidate_dir
            if parent_candidate_dir.is_absolute()
            else project_root / parent_candidate_dir,
            "Supplied v57 candidate snapshot",
            must_exist=True,
        )
        if supplied_candidate != marker_candidate:
            raise ValueError("Supplied parent snapshot does not match the active v57 marker")

    receipt_path = marker_candidate / "candidate-receipt.json"
    receipt, receipt_raw = _read_json(receipt_path)
    receipt_sha = sha256_bytes(receipt_raw)
    if receipt_sha != marker.get("candidate_receipt_sha256"):
        raise ValueError("v57 candidate receipt does not match its active marker pin")
    receipt_sidecar = (marker_candidate / "candidate-receipt.sha256").read_bytes()
    if not _sidecar_matches(receipt_sidecar, receipt_sha, "candidate-receipt.json"):
        raise ValueError("v57 candidate receipt sidecar does not match")
    if (
        receipt.get("schema_version") != "provider-series-v57-candidate-receipt-v1"
        or receipt.get("candidate") != marker_candidate.name
        or receipt.get("promotion_performed") is not False
        or receipt.get("core_selection_changed") is not False
        or receipt.get("formal_vertex_ready") != 0
    ):
        raise ValueError("v57 candidate receipt has unexpected scope or provenance")

    candidate_files = receipt.get("candidate_files")
    marker_files = marker.get("active_files")
    if not isinstance(candidate_files, dict) or not isinstance(marker_files, dict):
        raise ValueError("v57 marker or receipt has no file hash map")
    paths: dict[str, Path] = {}
    hashes: dict[str, str] = {}
    for active_name, candidate_name in ACTIVE_FILES.items():
        expected_hash = candidate_files.get(candidate_name)
        if not isinstance(expected_hash, str) or marker_files.get(active_name) != expected_hash:
            raise ValueError(f"v57 marker and candidate receipt disagree for {active_name}")
        snapshot_path = marker_candidate / candidate_name
        active_path = provider_root / active_name
        if sha256_file(snapshot_path) != expected_hash:
            raise ValueError(f"Immutable v57 candidate snapshot hash mismatch: {candidate_name}")
        if sha256_file(active_path) != expected_hash:
            raise ValueError(f"Active v57 file hash differs from its marker: {active_name}")
        paths[active_name] = snapshot_path
        hashes[active_name] = expected_hash

    parent_index, _ = _read_json(paths["provider-series-index.json"])
    parent_report, _ = _read_json(paths["supplemental-denominators.json"])
    catalog_counts = _sqlite_counts(paths["supplemental-catalog.sqlite"])
    if (
        parent_index.get("series_count") != parent_report.get("series_count")
        or parent_index.get("ranked_position_memberships")
        != parent_report.get("total_supplemental_positions")
        or catalog_counts["supplemental_series"] != parent_index.get("series_count")
        or catalog_counts["supplemental_memberships"]
        != parent_index.get("ranked_position_memberships")
    ):
        raise ValueError("v57 index, denominator report, and catalog do not reconcile")
    return {
        "marker": marker,
        "marker_sha256": marker_sha,
        "candidate_dir": marker_candidate,
        "candidate_receipt": receipt,
        "candidate_receipt_sha256": receipt_sha,
        "paths": paths,
        "hashes": hashes,
        "index": parent_index,
        "report": parent_report,
        "catalog_counts": catalog_counts,
    }


def _verify_validation_receipt(
    project_root: Path,
    packet_dir: Path,
    manifest: dict[str, Any],
    manifest_sha256: str,
    rankings_sha256: str,
    rows_by_series: dict[str, list[dict[str, Any]]],
    receipt: Mapping[str, Any],
) -> None:
    if (
        receipt.get("schema_version") != "provider-series-validation-receipt-v1"
        or receipt.get("status") != "verified"
        or receipt.get("core_selection_merged") is not False
        or receipt.get("vertex_eligible") is not False
        or receipt.get("packet_manifest_sha256") != manifest_sha256
        or receipt.get("source_rankings_sha256") != rankings_sha256
    ):
        raise ValueError("Provider validation receipt does not pin this verified packet")
    validator_path = receipt.get("validator_path")
    validator_sha256 = receipt.get("validator_sha256")
    if not isinstance(validator_path, str) or not isinstance(validator_sha256, str):
        raise ValueError("Provider validation receipt has no validator provenance pin")
    validator = _resolved_inside(
        project_root, project_root / validator_path, "Provider validator", must_exist=True
    )
    if sha256_file(validator) != validator_sha256:
        raise ValueError("Provider validator source does not match its receipt hash")

    manifest_series = manifest.get("series")
    receipt_series = receipt.get("series")
    if not isinstance(manifest_series, list) or not isinstance(receipt_series, list):
        raise ValueError("Manifest and validation receipt must list their series")
    manifest_ids = [item.get("series_id") for item in manifest_series if isinstance(item, dict)]
    receipt_ids = [
        item.get("series_id") for item in receipt_series if isinstance(item, dict)
    ]
    if (
        len(manifest_ids) != len(manifest_series)
        or len(receipt_ids) != len(receipt_series)
        or len(set(manifest_ids)) != len(manifest_ids)
        or set(manifest_ids) != set(rows_by_series)
        or set(receipt_ids) != set(rows_by_series)
    ):
        raise ValueError("Provider receipt, manifest, and ranked rows name different series")
    expected_by_id = {item["series_id"]: item for item in receipt_series}
    for series_id, rows in rows_by_series.items():
        evidence = expected_by_id[series_id]
        ordered_positions = [
            row.get("position") for row in rows
        ]
        if (
            type(evidence.get("row_count")) is not int
            or evidence["row_count"] != len(rows)
            or evidence.get("ordered_positions") != ordered_positions
        ):
            raise ValueError(f"Provider validation did not pin row ordering for {series_id}")
    if receipt.get("ranked_entry_count") != sum(map(len, rows_by_series.values())):
        raise ValueError("Provider validation ranked-entry count does not match its rows")


def _load_and_verify_packet(
    project_root: Path,
    packet_dir: Path,
    receipt: Mapping[str, Any],
) -> tuple[dict[str, Any], bytes, bytes, dict[str, list[dict[str, Any]]], str, str]:
    packet_dir = _resolved_inside(
        project_root, packet_dir, "Provider packet", must_exist=True
    )
    _regular_tree_hashes(packet_dir)
    manifest_path = packet_dir / "manifest.json"
    sidecar_path = packet_dir / "manifest.sha256"
    rankings_path = packet_dir / "rankings.jsonl"
    if not all(path.is_file() and not path.is_symlink() for path in (
        manifest_path,
        sidecar_path,
        rankings_path,
    )):
        raise ValueError("Provider packet must contain manifest, manifest sidecar, and rankings")
    manifest_bytes = manifest_path.read_bytes()
    rankings_bytes = rankings_path.read_bytes()
    manifest_sha256 = sha256_bytes(manifest_bytes)
    manifest = json.loads(manifest_bytes.decode("utf-8"))
    if not isinstance(manifest, dict):
        raise ValueError("Provider manifest is not a JSON object")
    if not _sidecar_matches(sidecar_path.read_bytes(), manifest_sha256, "manifest.json"):
        raise ValueError("Provider packet manifest sidecar does not match")
    if manifest.get("schema_version") != "annual-provider-series-v1":
        raise ValueError("Provider packet has an unsupported manifest schema")
    if manifest.get("ranking_file") != "rankings.jsonl":
        raise ValueError("Provider packet must use the importer-supported rankings.jsonl")
    rankings_sha256 = sha256_bytes(rankings_bytes)
    if manifest.get("ranking_sha256") != rankings_sha256:
        raise ValueError("Provider manifest ranking hash does not match the ranking bytes")
    artifacts = manifest.get("artifacts")
    artifact_files = artifacts.get("files") if isinstance(artifacts, dict) else None
    tree_hashes = _regular_tree_hashes(packet_dir)
    if not isinstance(artifact_files, dict) or set(artifact_files) != (
        set(tree_hashes) - {"manifest.json", "manifest.sha256"}
    ):
        raise ValueError("Provider packet file set does not match its complete artifact map")
    for relative, expected in artifact_files.items():
        if not isinstance(expected, str) or tree_hashes.get(relative) != expected:
            raise ValueError(f"Provider packet artifact hash mismatch: {relative}")
    hash_errors = verify_packet_hashes(packet_dir, manifest)
    if hash_errors:
        raise ValueError(f"Provider manifest source hash verification failed: {hash_errors}")

    rows_by_series: dict[str, list[dict[str, Any]]] = {}
    manifest_series = manifest.get("series")
    if not isinstance(manifest_series, list):
        raise ValueError("Provider manifest has no series metadata")
    manifest_series_ids = [
        item.get("series_id") for item in manifest_series if isinstance(item, dict)
    ]
    if (
        len(manifest_series_ids) != len(manifest_series)
        or any(not isinstance(series_id, str) for series_id in manifest_series_ids)
        or len(set(manifest_series_ids)) != len(manifest_series_ids)
    ):
        raise ValueError("Provider manifest series IDs are missing or duplicated")
    for line_number, line in enumerate(rankings_bytes.decode("utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        row = json.loads(line)
        if not isinstance(row, dict):
            raise ValueError(f"Rankings line {line_number} is not a JSON object")
        series_id = row.get("series_id")
        if series_id is None and len(manifest_series_ids) == 1:
            series_id = manifest_series_ids[0]
        position = row.get("position")
        if not isinstance(series_id, str) or type(position) is not int:
            raise ValueError(f"Rankings line {line_number} has no explicit series/rank")
        rows_by_series.setdefault(series_id, []).append(row)
    if not rows_by_series:
        raise ValueError("Provider packet contains no ranked rows")
    _verify_validation_receipt(
        project_root,
        packet_dir,
        manifest,
        manifest_sha256,
        rankings_sha256,
        rows_by_series,
        receipt,
    )
    return (
        manifest,
        manifest_bytes,
        rankings_bytes,
        rows_by_series,
        manifest_sha256,
        rankings_sha256,
    )


def _merge_catalog(
    parent_catalog: Path,
    added_catalog: Path,
    output_catalog: Path,
) -> dict[str, Any]:
    source = sqlite3.connect(parent_catalog)
    try:
        source.execute("PRAGMA query_only=ON")
        integrity = source.execute("PRAGMA quick_check").fetchone()[0]
        if integrity != "ok":
            raise ValueError(f"Parent catalog failed SQLite quick_check: {integrity}")
        target = sqlite3.connect(output_catalog)
        try:
            source.backup(target)
        finally:
            target.close()
    finally:
        source.close()

    preserved_song_conflicts: list[str] = []
    target = sqlite3.connect(output_catalog)
    added = sqlite3.connect(added_catalog)
    try:
        parent_series = {
            row[0] for row in target.execute("SELECT series_id FROM supplemental_series")
        }
        new_series_rows = list(
            added.execute(f"SELECT {SERIES_COLUMNS} FROM supplemental_series ORDER BY rowid")
        )
        new_series = [row[0] for row in new_series_rows]
        if len(set(new_series)) != len(new_series) or parent_series.intersection(new_series):
            raise ValueError("Provider series IDs collide with the immutable parent catalog")

        parent_songs = {
            row[0]: row[1:]
            for row in target.execute(f"SELECT {SONG_COLUMNS} FROM supplemental_songs")
        }
        new_song_rows = list(
            added.execute(f"SELECT {SONG_COLUMNS} FROM supplemental_songs ORDER BY rowid")
        )
        for row in new_song_rows:
            if row[0] in parent_songs and parent_songs[row[0]] != row[1:]:
                preserved_song_conflicts.append(row[0])

        parent_memberships = {
            row[0]
            for row in target.execute("SELECT membership_id FROM supplemental_memberships")
        }
        new_membership_rows = list(
            added.execute(
                f"SELECT {MEMBERSHIP_COLUMNS} FROM supplemental_memberships ORDER BY rowid"
            )
        )
        new_membership_ids = [row[0] for row in new_membership_rows]
        if (
            len(set(new_membership_ids)) != len(new_membership_ids)
            or parent_memberships.intersection(new_membership_ids)
        ):
            raise ValueError("Provider membership IDs collide with the immutable parent catalog")

        with target:
            for row in new_series_rows:
                target.execute(
                    f"INSERT INTO supplemental_series VALUES ({','.join('?' for _ in row)})",
                    row,
                )
            for row in new_song_rows:
                target.execute(
                    f"INSERT OR IGNORE INTO supplemental_songs VALUES "
                    f"({','.join('?' for _ in row)})",
                    row,
                )
            for row in new_membership_rows:
                target.execute(
                    f"INSERT INTO supplemental_memberships VALUES "
                    f"({','.join('?' for _ in row)})",
                    row,
                )
        integrity = target.execute("PRAGMA quick_check").fetchone()[0]
        if integrity != "ok":
            raise ValueError(f"Extended catalog failed SQLite quick_check: {integrity}")
        counts = {
            "supplemental_series": target.execute(
                "SELECT COUNT(*) FROM supplemental_series"
            ).fetchone()[0],
            "supplemental_songs": target.execute(
                "SELECT COUNT(*) FROM supplemental_songs"
            ).fetchone()[0],
            "supplemental_memberships": target.execute(
                "SELECT COUNT(*) FROM supplemental_memberships"
            ).fetchone()[0],
        }
    finally:
        added.close()
        target.close()
    return {
        **{key: int(value) for key, value in counts.items()},
        "integrity": "ok",
        "song_display_conflicts_preserved_parent": sorted(preserved_song_conflicts),
    }


def _source_index_entry(
    *,
    project_root: Path,
    candidate_path: Path,
    packet_path: Path,
    manifest: dict[str, Any],
    manifest_sha256: str,
    rankings_sha256: str,
    series_metadata: dict[str, Any],
    rows: list[dict[str, Any]],
    validation_series: dict[str, Any],
    validation_receipt_path: str,
) -> dict[str, Any]:
    first = rows[0]
    source_artifacts = manifest.get("source_artifacts") or []
    source_urls = {
        row.get("source_url") for row in rows if isinstance(row.get("source_url"), str)
    }
    source_urls.update(
        item.get("url")
        for item in source_artifacts
        if isinstance(item, dict) and isinstance(item.get("url"), str)
    )
    source_hashes = {
        row.get("source_sha256") for row in rows if isinstance(row.get("source_sha256"), str)
    }
    source_hashes.update(
        item.get("sha256")
        for item in source_artifacts
        if isinstance(item, dict) and isinstance(item.get("sha256"), str)
    )
    source_hashes.add(rankings_sha256)
    relative_manifest = (packet_path / "manifest.json").resolve().relative_to(
        project_root.resolve()
    ).as_posix()
    relative_rankings = (packet_path / "rankings.jsonl").resolve().relative_to(
        project_root.resolve()
    ).as_posix()
    metadata = dict(series_metadata)
    return {
        "series_id": series_metadata["series_id"],
        "provider_code": first["provider_code"],
        "provider_name": manifest.get("provider_name") or first["provider_code"],
        "publisher_country_code": first["publisher_country_code"],
        "chart_market_code": first.get("chart_market_code"),
        "reporting_year": first["reporting_year"],
        "chart_family": first["chart_family"],
        "chart_category": metadata.get("chart_category"),
        "observed_ranked_entries": len(rows),
        "reported_depth": metadata.get("reported_depth"),
        "status": metadata.get("status") or manifest.get("evidence_status"),
        "period_start": metadata.get("period_start"),
        "period_end": metadata.get("period_end"),
        "manifest_path": relative_manifest,
        "rankings_path": relative_rankings,
        "rankings_sha256": rankings_sha256,
        "source_manifest_sha256": manifest_sha256,
        "source_urls": sorted(source_urls),
        "source_sha256": sorted(source_hashes),
        "source_artifacts": source_artifacts,
        "provider_series_metadata": metadata,
        "published_positions_in_order": validation_series["ordered_positions"],
        "provider_validation_receipt_path": validation_receipt_path,
        "separate_denominator": True,
    }


def _parent_still_matches(project_root: Path, parent: dict[str, Any]) -> None:
    marker_path = project_root / ACTIVE_MARKER
    if sha256_file(marker_path) != parent["marker_sha256"]:
        raise ValueError("Active v57 marker changed while building the review candidate")
    provider_root = (project_root / PROVIDER_ROOT).resolve(strict=True)
    for name, expected in parent["hashes"].items():
        if sha256_file(provider_root / name) != expected:
            raise ValueError(f"Active v57 file changed during the build: {name}")
        candidate_name = ACTIVE_FILES[name]
        if sha256_file(parent["candidate_dir"] / candidate_name) != expected:
            raise ValueError(f"Immutable v57 snapshot changed during the build: {candidate_name}")


def build_provider_series_v58_candidate(
    *,
    project_root: Path,
    parent_marker_path: Path,
    parent_candidate_dir: Path | None,
    provider_packet_dir: Path,
    provider_validation_receipt: Mapping[str, Any],
    output_dir: Path,
) -> dict[str, Any]:
    """Create one immutable, non-activated v58 review candidate.

    The caller supplies a complete annual-provider-series packet and a receipt
    emitted by its provider-specific validator. The generic builder checks the
    receipt pins, preserves the packet bytes and source series metadata, and
    appends the normalized memberships to the pinned v57 supplemental catalog.
    """
    project_root = project_root.resolve(strict=True)
    provider_root = (project_root / PROVIDER_ROOT).resolve(strict=True)
    revisions_root = (provider_root / "revisions").resolve(strict=True)
    output_dir = _resolved_inside(
        project_root,
        output_dir if output_dir.is_absolute() else project_root / output_dir,
        "v58 candidate output",
        must_exist=False,
    )
    if not output_dir.is_relative_to(revisions_root) or output_dir.exists():
        raise ValueError("v58 candidate output must be a new directory under revisions")
    parent = _read_v57_parent(project_root, parent_marker_path, parent_candidate_dir)
    packet_dir = _resolved_inside(
        project_root, provider_packet_dir, "Provider packet", must_exist=True
    )
    if packet_dir.is_relative_to(output_dir):
        raise ValueError("Provider packet cannot be inside the new candidate output")
    (
        manifest,
        manifest_bytes,
        rankings_bytes,
        rows_by_series,
        manifest_sha256,
        rankings_sha256,
    ) = _load_and_verify_packet(
        project_root, packet_dir, provider_validation_receipt
    )

    stage_dir = output_dir.with_name(f".{output_dir.name}.build-{uuid4().hex}")
    if stage_dir.exists():
        raise ValueError("Generated v58 staging directory unexpectedly exists")
    stage_dir.parent.mkdir(parents=True, exist_ok=True)
    try:
        packet_copy = stage_dir / "provider-packet"
        copied_packet_hashes = _copy_tree_exact(packet_dir, packet_copy)
        copied_manifest_sha = sha256_file(packet_copy / "manifest.json")
        copied_rankings_sha = sha256_file(packet_copy / "rankings.jsonl")
        if (
            copied_manifest_sha != manifest_sha256
            or copied_rankings_sha != rankings_sha256
            or (packet_copy / "manifest.json").read_bytes() != manifest_bytes
            or (packet_copy / "rankings.jsonl").read_bytes() != rankings_bytes
        ):
            raise ValueError("Candidate packet copy is not byte-identical to verified input")

        validation_path = stage_dir / "provider-validation-receipt.json"
        validation_bytes = _write_json_new(validation_path, dict(provider_validation_receipt))

        scratch_catalog = stage_dir / "provider-import-scratch.sqlite"
        imported = import_verified_provider_series(
            stage_dir,
            scratch_catalog,
            packet_names=["provider-packet"],
        )
        expected_position_count = sum(map(len, rows_by_series.values()))
        if (
            imported.get("series_count") != len(rows_by_series)
            or imported.get("total_supplemental_positions") != expected_position_count
            or imported.get("review_only_series")
            or imported.get("skipped_packets")
            or {row["series_id"] for row in imported.get("series", [])}
            != set(rows_by_series)
        ):
            raise ValueError("Generic provider importer did not reconcile the verified packet")

        catalog_path = stage_dir / "supplemental-catalog-v58.sqlite"
        catalog_report = _merge_catalog(
            parent["paths"]["supplemental-catalog.sqlite"],
            scratch_catalog,
            catalog_path,
        )
        scratch_catalog.unlink()
        for suffix in ("-wal", "-shm", "-journal"):
            sidecar = Path(f"{scratch_catalog}{suffix}")
            if sidecar.exists():
                raise ValueError(f"Provider importer left a scratch SQLite sidecar: {sidecar}")

        source_series = manifest["series"]
        validation_series = {
            item["series_id"]: item for item in provider_validation_receipt["series"]
        }
        new_entries: list[dict[str, Any]] = []
        for metadata in source_series:
            series_id = metadata["series_id"]
            rows = rows_by_series[series_id]
            first = rows[0]
            for field in (
                "provider_code",
                "publisher_country_code",
                "chart_market_code",
                "reporting_year",
                "series_id",
            ):
                manifest_field = (
                    manifest.get(field)
                    if field != "series_id"
                    else metadata.get(field)
                )
                if field == "series_id" and first.get("series_id") is None:
                    row_value = metadata["series_id"]
                elif field == "chart_market_code" and field not in rows[0]:
                    row_value = None
                else:
                    row_value = first.get(field)
                if manifest_field is not None and row_value != manifest_field:
                    raise ValueError(
                        f"Manifest and ranking row disagree on {field} for {series_id}"
                    )
            new_entries.append(
                _source_index_entry(
                    project_root=project_root,
                    candidate_path=output_dir,
                    packet_path=output_dir / "provider-packet",
                    manifest=manifest,
                    manifest_sha256=manifest_sha256,
                    rankings_sha256=rankings_sha256,
                    series_metadata=metadata,
                    rows=rows,
                    validation_series=validation_series[series_id],
                    validation_receipt_path=(
                        output_dir.relative_to(project_root).as_posix()
                        + "/provider-validation-receipt.json"
                    ),
                )
            )

        added_positions = expected_position_count
        report = json.loads(json_bytes(parent["report"]).decode("utf-8"))
        report["series"].extend(imported["series"])
        report["series_count"] = len(report["series"])
        report["total_supplemental_positions"] = catalog_report[
            "supplemental_memberships"
        ]
        report["total_reported_chart_depth"] = sum(
            row.get("reported_depth") or 0 for row in report["series"]
        )
        report["reported_depth_unknown_series"] = sum(
            row.get("reported_depth") is None for row in report["series"]
        )
        report["total_normalized_identity_keys"] = catalog_report["supplemental_songs"]
        report_path = stage_dir / "supplemental-denominators-v58.json"
        report_bytes = _write_json_new(report_path, report)
        _write_sidecar(
            stage_dir / "supplemental-denominators-v58.sha256",
            sha256_bytes(report_bytes),
            "supplemental-denominators-v58.json",
        )

        index = json.loads(json_bytes(parent["index"]).decode("utf-8"))
        index["generated_at_utc"] = datetime.now(UTC).isoformat(timespec="seconds")
        index["series"].extend(new_entries)
        index["series_count"] = len(index["series"])
        index["ranked_position_memberships"] = (
            parent["index"]["ranked_position_memberships"] + added_positions
        )
        for entry in new_entries:
            summary = index.setdefault("provider_summaries", {}).setdefault(
                entry["provider_code"],
                {"markets": [], "ranked_entries": 0, "series_count": 0, "years": []},
            )
            summary["series_count"] += 1
            summary["ranked_entries"] += entry["observed_ranked_entries"]
            summary["markets"] = sorted(
                set(summary.get("markets", []))
                | (
                    {entry["chart_market_code"]}
                    if isinstance(entry.get("chart_market_code"), str)
                    else set()
                )
            )
            summary["years"] = sorted(
                set(summary.get("years", [])) | {entry["reporting_year"]}
            )
        parent_index_sha256 = parent["hashes"]["provider-series-index.json"]
        index["parent_index_sha256"] = parent_index_sha256
        index["revision_delta"] = {
            "parent_revision": "v57",
            "parent_series_count": parent["index"]["series_count"],
            "added_series_count": len(new_entries),
            "removed_series_count": 0,
            "added_ranked_position_memberships": added_positions,
            "removed_ranked_position_memberships": 0,
            "net_ranked_position_membership_delta": added_positions,
            "added_packets": [entry["manifest_path"] for entry in new_entries],
            "review_only_packets_added": [],
            "core_selection_changed": False,
            "reported_depth_unknown_series_net_change": sum(
                entry.get("reported_depth") is None for entry in new_entries
            ),
            "source_series": [entry["series_id"] for entry in new_entries],
        }
        index_path = stage_dir / "provider-series-index-v58.json"
        index_bytes = _write_json_new(index_path, index)
        _write_sidecar(
            stage_dir / "provider-series-index-v58.sha256",
            sha256_bytes(index_bytes),
            "provider-series-index-v58.json",
        )

        candidate_counts = _sqlite_counts(catalog_path)
        if (
            index["series_count"] != candidate_counts["supplemental_series"]
            or index["ranked_position_memberships"]
            != candidate_counts["supplemental_memberships"]
            or report["series_count"] != candidate_counts["supplemental_series"]
            or report["total_supplemental_positions"]
            != candidate_counts["supplemental_memberships"]
        ):
            raise ValueError("v58 index, denominator report, and catalog do not reconcile")

        content_files = {
            "provider-series-index-v58.json": sha256_file(index_path),
            "provider-series-index-v58.sha256": sha256_file(
                stage_dir / "provider-series-index-v58.sha256"
            ),
            "supplemental-catalog-v58.sqlite": sha256_file(catalog_path),
            "supplemental-denominators-v58.json": sha256_file(report_path),
            "supplemental-denominators-v58.sha256": sha256_file(
                stage_dir / "supplemental-denominators-v58.sha256"
            ),
            "provider-validation-receipt.json": sha256_file(validation_path),
        }
        content_files.update(
            {f"provider-packet/{name}": digest for name, digest in copied_packet_hashes.items()}
        )
        _parent_still_matches(project_root, parent)
        verification_receipt = {
            "schema_version": "provider-series-v58-dry-run-verification-v1",
            "status": "dry_run_verified",
            "revision": "v58",
            "built_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
            "parent_revision": "v57",
            "parent_marker_sha256": parent["marker_sha256"],
            "parent_candidate_receipt_sha256": parent["candidate_receipt_sha256"],
            "parent_files": parent["hashes"],
            "parent_catalog_counts": parent["catalog_counts"],
            "source_validation_receipt_sha256": sha256_bytes(validation_bytes),
            "source_manifest_sha256": manifest_sha256,
            "source_rankings_sha256": rankings_sha256,
            "series_ids": [entry["series_id"] for entry in new_entries],
            "ranked_positions_added": added_positions,
            "ordered_positions_by_series": {
                series_id: validation_series[series_id]["ordered_positions"]
                for series_id in rows_by_series
            },
            "catalog_counts": candidate_counts,
            "catalog_merge": catalog_report,
            "candidate_content_files": content_files,
            "core_selection_changed": False,
            "formal_vertex_ready": 0,
            "active_files_changed": False,
            "activation_performed": False,
        }
        verification_path = stage_dir / "dry-run-verification-receipt.json"
        verification_bytes = _write_json_new(verification_path, verification_receipt)
        _write_sidecar(
            stage_dir / "dry-run-verification-receipt.sha256",
            sha256_bytes(verification_bytes),
            "dry-run-verification-receipt.json",
        )

        candidate_files = {
            **content_files,
            "dry-run-verification-receipt.json": sha256_file(verification_path),
            "dry-run-verification-receipt.sha256": sha256_file(
                stage_dir / "dry-run-verification-receipt.sha256"
            ),
        }
        candidate_receipt = {
            "schema_version": "provider-series-v58-candidate-receipt-v1",
            "revision": "v58",
            "candidate": output_dir.name,
            "created_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
            "parent_revision": "v57",
            "parent_marker_sha256": parent["marker_sha256"],
            "parent_candidate_receipt_sha256": parent["candidate_receipt_sha256"],
            "parent_files": parent["hashes"],
            "source_series_ids": [entry["series_id"] for entry in new_entries],
            "added_series_count": len(new_entries),
            "added_ranked_positions": added_positions,
            "series_count": index["series_count"],
            "ranked_position_memberships": index["ranked_position_memberships"],
            "candidate_files": candidate_files,
            "dry_run_verification_receipt_sha256": sha256_bytes(verification_bytes),
            "formal_vertex_ready": 0,
            "core_selection_changed": False,
            "promotion_performed": False,
            "active_files_changed": False,
        }
        candidate_receipt_bytes = _write_json_new(
            stage_dir / "candidate-receipt.json", candidate_receipt
        )
        _write_sidecar(
            stage_dir / "candidate-receipt.sha256",
            sha256_bytes(candidate_receipt_bytes),
            "candidate-receipt.json",
        )
        _parent_still_matches(project_root, parent)
        if any(
            Path(f"{catalog_path}{suffix}").exists()
            for suffix in ("-wal", "-shm", "-journal")
        ):
            raise ValueError("Candidate catalog has an unexpected SQLite sidecar")
        stage_dir.rename(output_dir)
        _parent_still_matches(project_root, parent)
        return {
            **candidate_receipt,
            "candidate_path": output_dir.relative_to(project_root).as_posix(),
            "candidate_receipt_sha256": sha256_bytes(candidate_receipt_bytes),
            "verification_receipt_path": (
                output_dir / "dry-run-verification-receipt.json"
            ).relative_to(project_root).as_posix(),
            "verification_receipt_sha256": sha256_bytes(verification_bytes),
        }
    except Exception:
        if stage_dir.exists():
            resolved_stage = stage_dir.resolve(strict=True)
            if resolved_stage.parent == revisions_root:
                shutil.rmtree(resolved_stage)
        raise

