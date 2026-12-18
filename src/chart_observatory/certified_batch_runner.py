"""Reusable, offline-first, idempotent certified-batch runner (R1-R5).

Executes chart position verification (read-only), provenance cross-referencing,
offline Genius re-extraction from cached HTTP HTML, Antigravity handoff
adaptation, strict R3 validation/quarantine/ClassificationGate checks, isolated
Vertex schema & canonical deduplication dry-runs, isolated staging catalog
testing, and single-writer catalog incorporation with second-pass idempotency.

Never performs network calls, never writes historical ``lyric_documents``,
never mutates ``quota_catalog.sqlite`` or ``overlay_v2.sqlite``, never sends
data to Vertex AI, and never logs or persists copyrighted lyric bodies in
receipts or checkpoints.
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import json
import sqlite3
from collections.abc import Callable, Iterable, Sequence
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4, uuid5

import psycopg
from bs4 import BeautifulSoup
from sqlalchemy import create_engine, select
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from chart_observatory import final_pipeline as _final_pipeline_mod
from chart_observatory.config import Settings
from chart_observatory.db.base import Base
from chart_observatory.db.models.corpus import LyricDocument
from chart_observatory.db.models.lyrics_batch import (
    LyricClassificationBatchItem,
    LyricClassificationBatchRun,
    LyricVertexEvaluationReservation,
)
from chart_observatory.db.models.tracks import CanonicalTrack
from chart_observatory.lyrics.canonical_vertex_requests import (
    plan_canonical_vertex_requests,
    write_canonical_request_plan,
)
from chart_observatory.lyrics.classification_gate import ClassificationGate
from chart_observatory.lyrics.identity_quarantine import (
    EXCLUDED_DECISIONS,
    load_quarantine_entries,
    load_suspended_sources,
)
from chart_observatory.lyrics.quota_acquisition import (
    extract_genius_preloaded_credits as _extract_genius_preloaded_credits_fn,
)
from chart_observatory.lyrics.quota_acquisition import (
    extract_html as _extract_html_fn,
)
from chart_observatory.lyrics.quota_acquisition import (
    identities_compatible as _identities_compatible_fn,
)
from chart_observatory.lyrics.quota_acquisition import (
    lrclib_text as _lrclib_text_fn,
)
from chart_observatory.lyrics.quota_discovery import (
    audit_saved_result as _audit_saved_result_fn,
)
from chart_observatory.lyrics.quota_discovery import (
    genius_performer_names as _genius_performer_names_fn,
)
from chart_observatory.lyrics.quota_staging import (
    persist_lyric_staging as _persist_lyric_staging_fn,
)
from chart_observatory.lyrics.research_contract import (
    CONTRACT_VERSION,
    build_profile,
    prepare_request,
    verify_request,
    write_contract_bundle,
)
from chart_observatory.lyrics.research_vertex_payload import vertex_payload
from chart_observatory.lyrics.review_evidence import load_review_evidence
from chart_observatory.lyrics.text_quality import prepare_lyric_derivative

final_pipeline: Any = _final_pipeline_mod
extract_genius_preloaded_credits: Callable[..., Any] = _extract_genius_preloaded_credits_fn
extract_html: Callable[..., Any] = _extract_html_fn
identities_compatible: Callable[..., bool] = _identities_compatible_fn
lrclib_text: Callable[..., str | None] = _lrclib_text_fn
audit_saved_result: Callable[..., dict[str, Any]] = _audit_saved_result_fn
genius_performer_names: Callable[..., list[str]] = _genius_performer_names_fn
persist_lyric_staging: Callable[..., dict[str, Any]] = _persist_lyric_staging_fn

GENIUS_STAGING_SCHEMA_VERSION = "certified-batch-genius-reverified-v1"
AGY_STAGING_SCHEMA_VERSION = "certified-batch-agy-handoff-v1"
INSTITUTIONAL_CONTEXT_REF = "MG.202652246900"
BATCH1_STAGING_RUN_ID = "43eebd34139c3c23feac1e295410f0844c3be0ed3e548cf7e51aa524c2136012"
_DRYRUN_UUID_NAMESPACE = UUID("6ba7b810-9dad-11d1-80b4-00c04fd430c8")


@dataclass(frozen=True, slots=True)
class CellSpec:
    country_code: str
    year: int

    def label(self) -> str:
        return f"{self.country_code}/{self.year}"


@dataclass(frozen=True, slots=True)
class BatchRunConfig:
    project_root: Path
    batch_id: str
    output_dir: Path
    cells: tuple[CellSpec, ...]
    quota_catalog_path: Path
    overlay_v2_path: Path
    catalog_dir: Path
    provenance_jsonl_path: Path
    quarantine_path: Path
    review_evidence_path: Path
    revision_registry_path: Path
    agy_handoff_path: Path | None = None
    min_distinct_sources: int = 2
    database_url: str | None = None
    apply_catalog: bool = False
    expected_positions: int | None = None
    expected_distinct_tracks: int | None = None
    expected_quotas: tuple[int, ...] | None = None
    workers: int = 1


def default_m1_config(
    project_root: Path,
    *,
    apply_catalog: bool = False,
    database_url: str | None = None,
) -> BatchRunConfig:
    root = project_root.resolve()
    batch_id = "batch-01-certified-multisource-core-17pos-16tracks"
    resolved_db_url = database_url
    if resolved_db_url is None:
        try:
            resolved_db_url = Settings.load(root).database_url
        except Exception:
            resolved_db_url = None
    return BatchRunConfig(
        project_root=root,
        batch_id=batch_id,
        output_dir=root / "outputs" / batch_id,
        cells=(
            CellSpec("CO", 2018),
            CellSpec("CL", 2019),
            CellSpec("PY", 2019),
            CellSpec("NO", 2019),
        ),
        quota_catalog_path=(
            root / "outputs" / "dot-corpus-quota-v10-20261125T205734Z" / "quota_catalog.sqlite"
        ),
        overlay_v2_path=(
            root
            / "outputs"
            / "v10-annual-certificate-overlay-v2-20261126-01"
            / "v10-annual-certificate-overlay-v2.sqlite"
        ),
        catalog_dir=root / "data" / "runtime" / "final-pipeline",
        provenance_jsonl_path=(
            root
            / "outputs"
            / "dot-reuso-proveniencia-corpus-20261126-v1"
            / "historical-spotify-lyrics.jsonl"
        ),
        quarantine_path=root / "config" / "lyrics_identity_quarantine.json",
        review_evidence_path=root / "config" / "lyrics_review_evidence.json",
        revision_registry_path=root
        / "data"
        / "derived"
        / "annual_revision"
        / "revision-registry.sqlite",
        agy_handoff_path=(
            root
            / "outputs"
            / "antigravity-verifiable-batch-20261126T0920BRT-v1"
            / "06_handoff_for_catalog_writer.json"
        ),
        min_distinct_sources=2,
        database_url=resolved_db_url,
        apply_catalog=apply_catalog,
        expected_positions=17,
        expected_distinct_tracks=16,
        expected_quotas=(141, 87, 52, 47),
    )


def utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _ro_sqlite(path: Path) -> sqlite3.Connection:
    resolved = path.resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"SQLite file not found: {resolved}")
    return sqlite3.connect(resolved.as_uri() + "?mode=ro", uri=True)


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _write_text_blob(texts_dir: Path, text: str) -> tuple[str, Path]:
    digest = sha256_text(text)
    texts_dir.mkdir(parents=True, exist_ok=True)
    target = texts_dir / f"{digest}.txt"
    payload = text.encode("utf-8")
    if target.exists():
        if sha256_file(target) != digest:
            raise ValueError(f"Existing text blob hash mismatch at {target}")
    else:
        target.write_bytes(payload)
    return digest, target


def _snapshot_sqlite_ro(source_path: Path, dest_path: Path) -> None:
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    if dest_path.exists():
        dest_path.unlink()
    for suffix in ("-wal", "-shm"):
        sidecar = Path(str(dest_path) + suffix)
        if sidecar.exists():
            sidecar.unlink()
    with closing(_ro_sqlite(source_path)) as src, closing(sqlite3.connect(dest_path)) as dst:
        src.backup(dst)


def _catalog_counts(conn: sqlite3.Connection) -> dict[str, int]:
    tables = {
        row[0]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    }
    counts: dict[str, int] = {}
    for table in ("songs", "memberships", "selections", "charts", "prepared", "replacement_ledger"):
        counts[table] = (
            int(conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0])
            if table in tables
            else 0
        )
    counts["songs_with_result"] = (
        int(conn.execute("SELECT count(*) FROM songs WHERE result IS NOT NULL").fetchone()[0])
        if "songs" in tables
        else 0
    )
    counts["songs_without_result"] = (
        int(conn.execute("SELECT count(*) FROM songs WHERE result IS NULL").fetchone()[0])
        if "songs" in tables
        else 0
    )
    counts["automatic_prepared"] = (
        int(conn.execute("SELECT count(*) FROM automatic_prepared").fetchone()[0])
        if "automatic_prepared" in tables
        else 0
    )
    return counts


RuntimeCache = dict[
    tuple[str, str], tuple[dict[str, Any], str, dict[str, Any], dict[str, Any]]
]


def _resolve_project_path(raw_path: str | Path, project_root: Path) -> Path:
    path = Path(raw_path)
    if not path.is_absolute():
        path = project_root / path
    return path.resolve()


@dataclass(slots=True)
class PreloadedCatalogData:
    """Bulk-loaded catalog songs, automatic_prepared hashes, and staging texts/metadata."""

    songs_by_cid: dict[str, tuple[dict[str, Any], dict[str, Any] | None]] = field(
        default_factory=dict
    )
    auto_prep_by_cid: dict[str, tuple[str, str]] = field(default_factory=dict)
    preloaded_by_cid: dict[str, tuple[dict[str, Any], str, dict[str, Any]]] = field(
        default_factory=dict
    )
    read_errors_by_cid: dict[str, tuple[str, str]] = field(default_factory=dict)


def _preload_catalog_and_staging(
    catalog_db_path: Path,
    candidate_ids: Sequence[str],
    project_root: Path,
) -> PreloadedCatalogData:
    """Bulk-load songs, automatic_prepared, and referenced staging blobs/texts read-only."""
    root = project_root.resolve()
    data = PreloadedCatalogData()
    unique_cids = list(dict.fromkeys(candidate_ids))
    if not unique_cids or not catalog_db_path.is_file():
        return data

    refs_by_db_run: dict[tuple[Path, str], list[tuple[str, str]]] = {}
    direct_rows: list[tuple[str, dict[str, Any]]] = []

    with closing(_ro_sqlite(catalog_db_path)) as cat_conn:
        tables = {
            r[0]
            for r in cat_conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        has_auto_prep = "automatic_prepared" in tables
        for offset in range(0, len(unique_cids), 900):
            chunk = unique_cids[offset : offset + 900]
            ph = ",".join("?" for _ in chunk)
            for cid, payload_raw, result_raw in cat_conn.execute(
                f"SELECT id, payload, result FROM songs WHERE id IN ({ph})",
                chunk,
            ).fetchall():
                payload = json.loads(payload_raw)
                result_obj = json.loads(result_raw) if result_raw else None
                data.songs_by_cid[cid] = (payload, result_obj)
                if not result_obj:
                    continue
                ref = result_obj.get("staging_reference")
                if isinstance(ref, dict):
                    try:
                        db_path = _resolve_project_path(ref["database"], root)
                        run_id = str(ref["run_id"])
                        ref_cid = str(ref["candidate_id"])
                        expected_sha = str(result_obj["text_sha256"])
                    except (KeyError, TypeError, ValueError) as exc:
                        data.read_errors_by_cid[cid] = (
                            str(result_obj.get("source") or "CATALOG"),
                            f"malformed_staging_reference: {exc}",
                        )
                        continue
                    if not db_path.is_relative_to(root):
                        data.read_errors_by_cid[cid] = (
                            str(result_obj.get("source") or "CATALOG"),
                            "staging reference outside project",
                        )
                        continue
                    refs_by_db_run.setdefault((db_path, run_id), []).append(
                        (cid, expected_sha if ref_cid == cid else f"{expected_sha}::{ref_cid}")
                    )
                else:
                    direct_rows.append((cid, result_obj))

            if has_auto_prep:
                for rec_id, req_id, text_hash in cat_conn.execute(
                    "SELECT recording_id, request_id, text_hash "
                    f"FROM automatic_prepared WHERE recording_id IN ({ph})",
                    chunk,
                ).fetchall():
                    data.auto_prep_by_cid[rec_id] = (req_id, text_hash)

    # Bulk-read each (staging_db, run_id) pair once
    for (db_path, run_id), cid_items in refs_by_db_run.items():
        if not db_path.is_file():
            for cid, _ in cid_items:
                _, res_obj = data.songs_by_cid[cid]
                src = str((res_obj or {}).get("source") or "CATALOG")
                data.read_errors_by_cid[cid] = (src, f"SQLite file not found: {db_path}")
            continue
        wanted_by_ref_cid: dict[str, tuple[str, str]] = {}
        for cid, sha_info in cid_items:
            if "::" in sha_info:
                exp_sha, ref_cid = sha_info.split("::", 1)
            else:
                exp_sha, ref_cid = sha_info, cid
            wanted_by_ref_cid[ref_cid] = (cid, exp_sha)

        try:
            with closing(_ro_sqlite(db_path)) as st_conn:
                ref_cids = list(wanted_by_ref_cid)
                found_refs: set[str] = set()
                for offset in range(0, len(ref_cids), 900):
                    chunk = ref_cids[offset : offset + 900]
                    ph = ",".join("?" for _ in chunk)
                    rows = st_conn.execute(
                        "SELECT c.candidate_id, c.source_result, c.audit, c.text_sha256, b.body "
                        "FROM quota_lyric_staging_candidates c "
                        "JOIN quota_lyric_staging_blobs b ON b.sha256 = c.text_sha256 "
                        f"WHERE c.run_id = ? AND c.candidate_id IN ({ph})",
                        [run_id, *chunk],
                    ).fetchall()
                    for ref_cid, sr_raw, aud_raw, text_sha, body in rows:
                        found_refs.add(ref_cid)
                        orig_cid, expected_sha = wanted_by_ref_cid[ref_cid]
                        if (
                            text_sha != expected_sha
                            or not isinstance(body, str)
                            or sha256_text(body) != text_sha
                        ):
                            data.read_errors_by_cid[orig_cid] = (
                                "CATALOG",
                                "immutable staging reference missing or changed",
                            )
                            continue
                        sr_obj = dict(json.loads(sr_raw), text_sha256=text_sha)
                        aud_obj = json.loads(aud_raw) if aud_raw else {}
                        data.preloaded_by_cid[orig_cid] = (sr_obj, body, aud_obj)
                for missing_ref in set(ref_cids) - found_refs:
                    orig_cid, _ = wanted_by_ref_cid[missing_ref]
                    data.read_errors_by_cid[orig_cid] = (
                        "CATALOG",
                        "immutable staging reference missing or changed",
                    )
        except (sqlite3.Error, OSError, ValueError, json.JSONDecodeError) as exc:
            for orig_cid, _ in wanted_by_ref_cid.values():
                if (
                    orig_cid not in data.preloaded_by_cid
                    and orig_cid not in data.read_errors_by_cid
                ):
                    _, res_obj = data.songs_by_cid[orig_cid]
                    src = str((res_obj or {}).get("source") or "CATALOG")
                    data.read_errors_by_cid[orig_cid] = (src, str(exc))

    for cid, res_obj in direct_rows:
        raw_tp = res_obj.get("text_path")
        if not raw_tp:
            continue
        tp = _resolve_project_path(raw_tp, root)
        if not tp.is_relative_to(root) or not tp.is_file():
            continue
        try:
            body = tp.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            data.read_errors_by_cid[cid] = (str(res_obj.get("source") or "CATALOG"), str(exc))
            continue
        data.preloaded_by_cid[cid] = (res_obj, body, {})

    return data


def _input_digests(config: BatchRunConfig) -> dict[str, str]:
    paths: dict[str, Path] = {
        "quota_catalog_sqlite": config.quota_catalog_path,
        "overlay_v2_sqlite": config.overlay_v2_path,
        "provenance_jsonl": config.provenance_jsonl_path,
        "quarantine_json": config.quarantine_path,
        "review_evidence_json": config.review_evidence_path,
        "revision_registry_sqlite": config.revision_registry_path,
    }
    if config.agy_handoff_path is not None:
        paths["agy_handoff_json"] = config.agy_handoff_path
    return {name: sha256_file(path) for name, path in sorted(paths.items()) if path.is_file()}


# ---------------------------------------------------------------------------
# Stage R1: Discover & Isolate (Read-Only)
# ---------------------------------------------------------------------------


def run_r1_discover(config: BatchRunConfig) -> dict[str, Any]:
    """Load and verify Batch 1 positions from overlay_v2 + quota_catalog (read-only)."""
    pre_digests = _input_digests(config)
    cell_pairs = [(cell.country_code, cell.year) for cell in config.cells]
    cell_filter_sql = " OR ".join("(country_code = ? AND year = ?)" for _ in cell_pairs)
    cell_params: list[Any] = [val for pair in cell_pairs for val in pair]

    with closing(_ro_sqlite(config.overlay_v2_path)) as ov_conn:
        ov_rows = ov_conn.execute(
            f"""
            SELECT country_code, year, rank, quota, spotify_track_id, v10_candidate_id,
                   v10_title, v10_artist, calendar_status, v10_provider,
                   layers_json, certificate_count, distinct_source_count, source_ids_by_layer_json
            FROM overlay_positions
            WHERE ({cell_filter_sql})
              AND distinct_source_count >= ?
              AND calendar_status = 'CALENDAR_ELIGIBLE'
              AND v10_provider = 'KAGGLE_GONZALOPEZGIL_V151'
            ORDER BY country_code, year, rank
            """,
            [*cell_params, config.min_distinct_sources],
        ).fetchall()
        ov_ru_2025 = int(
            ov_conn.execute(
                "SELECT count(*) FROM overlay_positions WHERE country_code='RU' AND year=2025"
            ).fetchone()[0]
        )
        ov_2026 = int(
            ov_conn.execute("SELECT count(*) FROM overlay_positions WHERE year=2026").fetchone()[0]
        )

    positions: list[dict[str, Any]] = []
    candidate_ids: list[str] = []
    seen_candidates: set[str] = set()
    quotas_by_cell: dict[str, int] = {}
    counts_by_cell: dict[str, int] = {cell.label(): 0 for cell in config.cells}

    with closing(_ro_sqlite(config.quota_catalog_path)) as qc_conn:
        qc_ru_2025 = int(
            qc_conn.execute(
                "SELECT count(*) FROM positions WHERE country='RU' AND year=2025"
            ).fetchone()[0]
        )
        qc_total_positions = int(qc_conn.execute("SELECT count(*) FROM positions").fetchone()[0])
        qc_2026_positions = int(
            qc_conn.execute("SELECT count(*) FROM positions WHERE year=2026").fetchone()[0]
        )

        for row in ov_rows:
            (
                country_code,
                year,
                rank,
                quota,
                spotify_track_id,
                v10_candidate_id,
                v10_title,
                v10_artist,
                calendar_status,
                v10_provider,
                layers_json,
                certificate_count,
                distinct_source_count,
                source_ids_by_layer_json,
            ) = row
            if year > 2025:
                raise ValueError(f"Non-closed year {year} leaked into Batch 1 selection")
            qc_row = qc_conn.execute(
                """
                SELECT country, year, pos, quota, candidate, title, artist,
                       calendar_status, provider
                FROM positions
                WHERE country=? AND year=? AND pos=?
                  AND year <= 2025
                  AND calendar_status='CALENDAR_ELIGIBLE'
                  AND provider='KAGGLE_GONZALOPEZGIL_V151'
                """,
                (country_code, year, rank),
            ).fetchone()
            if qc_row is None:
                raise ValueError(f"Position {country_code}/{year} #{rank} missing in quota_catalog")
            if (
                qc_row[3] != quota
                or qc_row[4] != v10_candidate_id
                or qc_row[5] != v10_title
                or qc_row[6] != v10_artist
            ):
                raise ValueError(
                    f"Mismatch between overlay_v2 and quota_catalog for "
                    f"{country_code}/{year} #{rank}"
                )
            dme_count = int(
                qc_conn.execute(
                    "SELECT count(*) FROM display_metadata_evidence "
                    "WHERE country=? AND year=? AND pos=?",
                    (country_code, year, rank),
                ).fetchone()[0]
            )
            cell_key = f"{country_code}/{year}"
            counts_by_cell[cell_key] = counts_by_cell.get(cell_key, 0) + 1
            quotas_by_cell[cell_key] = int(quota)
            positions.append(
                {
                    "country_code": country_code,
                    "year": int(year),
                    "rank": int(rank),
                    "quota": int(quota),
                    "v10_candidate_id": v10_candidate_id,
                    "spotify_track_id": spotify_track_id,
                    "title": v10_title,
                    "artist": v10_artist,
                    "calendar_status": calendar_status,
                    "provider": v10_provider,
                    "layers": json.loads(layers_json),
                    "certificate_count": int(certificate_count),
                    "distinct_source_count": int(distinct_source_count),
                    "source_ids_by_layer": json.loads(source_ids_by_layer_json),
                    "display_metadata_evidence_count": dme_count,
                }
            )
            if v10_candidate_id not in seen_candidates:
                seen_candidates.add(v10_candidate_id)
                candidate_ids.append(v10_candidate_id)

        # Explicitly segregate any 2026 memberships for these canonical tracks.
        segregated_2026: dict[str, list[dict[str, Any]]] = {}
        for cid in candidate_ids:
            rows_2026 = qc_conn.execute(
                "SELECT country, year, pos, calendar_status FROM positions "
                "WHERE candidate=? AND year=2026 ORDER BY country, pos",
                (cid,),
            ).fetchall()
            if rows_2026:
                segregated_2026[cid] = [
                    {
                        "country_code": r[0],
                        "year": int(r[1]),
                        "position": int(r[2]),
                        "calendar_status": r[3],
                    }
                    for r in rows_2026
                ]

    ordered_quotas = tuple(
        quotas_by_cell[cell.label()] for cell in config.cells if cell.label() in quotas_by_cell
    )
    if config.expected_positions is not None and len(positions) != config.expected_positions:
        raise ValueError(f"Expected {config.expected_positions} positions, got {len(positions)}")
    if (
        config.expected_distinct_tracks is not None
        and len(candidate_ids) != config.expected_distinct_tracks
    ):
        raise ValueError(
            f"Expected {config.expected_distinct_tracks} distinct tracks, got {len(candidate_ids)}"
        )
    if config.expected_quotas is not None and ordered_quotas != config.expected_quotas:
        raise ValueError(f"Expected quotas {config.expected_quotas}, got {ordered_quotas}")
    if ov_ru_2025 != 0 or qc_ru_2025 != 0 or ov_2026 != 0:
        raise ValueError("TopHit RU/2025 or 2026 isolation invariant violated")

    # Track shared positions within this batch
    by_track_positions: dict[str, list[dict[str, Any]]] = {}
    for pos in positions:
        by_track_positions.setdefault(pos["v10_candidate_id"], []).append(
            {
                "country_code": pos["country_code"],
                "year": pos["year"],
                "position": pos["rank"],
                "platform": "SPOTIFY",
                "selection_status": pos["calendar_status"],
            }
        )
    shared_tracks = {cid: occs for cid, occs in by_track_positions.items() if len(occs) > 1}

    return {
        "batch_id": config.batch_id,
        "pre_run_input_sha256": pre_digests,
        "positions_count": len(positions),
        "distinct_tracks_count": len(candidate_ids),
        "counts_by_cell": counts_by_cell,
        "quotas_by_cell": quotas_by_cell,
        "ordered_quotas": list(ordered_quotas),
        "shared_tracks_in_batch": shared_tracks,
        "year_2026_positions_in_batch": 0,
        "tophit_ru_2025_rows_in_quota_catalog": qc_ru_2025,
        "tophit_ru_2025_rows_in_overlay_v2": ov_ru_2025,
        "quota_catalog_total_positions": qc_total_positions,
        "quota_catalog_2026_positions_segregated": qc_2026_positions,
        "batch_tracks_2026_segregated_memberships": segregated_2026,
        "positions": positions,
        "distinct_candidate_ids": candidate_ids,
        "memberships_by_candidate": by_track_positions,
    }


# ---------------------------------------------------------------------------
# Stage R2: Provenance Cross-Ref, Offline Genius Re-extraction & AGY Adapter
# ---------------------------------------------------------------------------


def load_provenance_index(
    provenance_path: Path, target_spotify_ids: set[str]
) -> dict[str, dict[str, Any]]:
    """Stream historical-spotify-lyrics.jsonl for target Spotify track IDs (read-only)."""
    matches: dict[str, dict[str, Any]] = {}
    if not provenance_path.is_file() or not target_spotify_ids:
        return matches
    with provenance_path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            row = json.loads(line)
            sid = row.get("spotify_track_id")
            if sid in target_spotify_ids:
                matches[sid] = {
                    "spotify_track_id": sid,
                    "canonical_track_id": row.get("canonical_track_id"),
                    "document_id": row.get("document_id"),
                    "historical_content_sha256": row.get("content_sha256"),
                    "historical_source": row.get("historical_source"),
                    "historical_rights_label": row.get("historical_rights_label"),
                    "active_positions": row.get("active_positions"),
                    "status": row.get("status"),
                }
    return matches


def _pg_scalar(conn: psycopg.Connection[Any], query: str) -> Any:
    row = conn.execute(query).fetchone()
    if row is None:
        raise RuntimeError(f"Expected scalar row from PostgreSQL query: {query}")
    return row[0]


def inspect_pg_read_only(
    database_url: str | None,
    canonical_track_ids: Sequence[str],
    staging_candidate_ids: Sequence[str],
    staging_run_id: str = BATCH1_STAGING_RUN_ID,
) -> dict[str, Any]:
    """Read-only inspection of PG 55433 for provenance, staging, and Vertex gates."""
    if not database_url:
        return {"available": False, "reason": "database_url_not_configured"}
    url = make_url(database_url)
    dsn = url.set(drivername="postgresql", query={}).render_as_string(hide_password=False)
    try:
        with psycopg.connect(
            dsn, connect_timeout=5, options="-c default_transaction_read_only=on"
        ) as conn:
            ro_mode = _pg_scalar(conn, "SHOW transaction_read_only")
            if ro_mode != "on":
                raise RuntimeError("PostgreSQL session is not read-only")
            alembic_ver = _pg_scalar(conn, "SELECT version_num FROM alembic_version")
            rights_profiles = int(_pg_scalar(conn, "SELECT count(*) FROM rights_profiles"))
            rights_grants = int(_pg_scalar(conn, "SELECT count(*) FROM rights_grants"))
            platform_items = int(_pg_scalar(conn, "SELECT count(*) FROM platform_items"))
            adj_table = _pg_scalar(conn, "SELECT to_regclass('public.classification_adjudication')")

            tracks_meta: dict[str, dict[str, Any]] = {}
            docs_meta: dict[str, list[dict[str, Any]]] = {}
            uuid_ids = [UUID(cid) for cid in canonical_track_ids if cid]
            if uuid_ids:
                for row in conn.execute(
                    "SELECT id::text, title, duration_ms, release_date "
                    "FROM canonical_tracks WHERE id = ANY(%s)",
                    (uuid_ids,),
                ).fetchall():
                    tracks_meta[row[0]] = {
                        "canonical_track_id": row[0],
                        "title": row[1],
                        "duration_ms": row[2],
                        "release_date": row[3].isoformat() if row[3] else None,
                    }
                for row in conn.execute(
                    """
                    SELECT canonical_track_id::text, id::text, source, source_version,
                           rights_status, language_code, content_sha256, length(text)
                    FROM lyric_documents
                    WHERE canonical_track_id = ANY(%s)
                    ORDER BY created_at
                    """,
                    (uuid_ids,),
                ).fetchall():
                    docs_meta.setdefault(row[0], []).append(
                        {
                            "document_id": row[1],
                            "source": row[2],
                            "source_version": row[3],
                            "rights_status": row[4],
                            "language_code": row[5],
                            "content_sha256": row[6],
                            "text_length": int(row[7]),
                        }
                    )

            staging_rows: dict[str, dict[str, Any]] = {}
            if staging_candidate_ids:
                for row in conn.execute(
                    """
                    SELECT candidate_id, text_sha256, acquisition_status,
                           classification_ready, identity_validated,
                           completeness_validated, rights_status
                    FROM quota_lyric_staging_candidates
                    WHERE run_id = %s AND candidate_id = ANY(%s)
                    """,
                    (staging_run_id, list(staging_candidate_ids)),
                ).fetchall():
                    staging_rows[row[0]] = {
                        "candidate_id": row[0],
                        "text_sha256": row[1],
                        "acquisition_status": row[2],
                        "classification_ready": bool(row[3]),
                        "identity_validated": bool(row[4]),
                        "completeness_validated": bool(row[5]),
                        "rights_status": row[6],
                    }

            return {
                "available": True,
                "transaction_read_only": ro_mode,
                "alembic_version": alembic_ver,
                "rights_profiles_count": rights_profiles,
                "rights_grants_count": rights_grants,
                "platform_items_count": platform_items,
                "classification_adjudication_table_exists": adj_table is not None,
                "canonical_tracks": tracks_meta,
                "historical_lyric_documents": docs_meta,
                "pg_staging_candidates": staging_rows,
            }
    except Exception as exc:
        return {"available": False, "reason": f"{type(exc).__name__}: {exc}"}


def reextract_genius_from_evidence(
    payload: dict[str, Any],
    source_result: dict[str, Any],
    project_root: Path,
) -> tuple[str, dict[str, Any], dict[str, Any]]:
    """Offline re-extraction of GENIUS lyrics from verified local http_evidence HTML."""
    import base64
    from urllib.parse import urlparse

    root = project_root.resolve()
    metadata = dict(source_result.get("source_metadata") or {})
    target_url = metadata.get("url")
    if not target_url:
        raise ValueError("Missing source_metadata.url for GENIUS re-extraction")
    target_parsed = urlparse(target_url)

    extracted_text: str | None = None
    matched_evidence: dict[str, Any] | None = None
    updated_proof: dict[str, Any] | None = None
    obs_title = metadata.get("observed_title")
    obs_artist = metadata.get("observed_artist")

    allowed_hosts = {"genius.com", "www.genius.com"}
    for event in source_result.get("http_evidence", []):
        if event.get("status") != 200 or not event.get("cache_path"):
            continue
        event_url = urlparse(event.get("url") or "")
        if target_parsed.hostname not in allowed_hosts or event_url.hostname not in allowed_hosts:
            continue
        cache_path = _resolve_project_path(event["cache_path"], root)
        if not cache_path.is_relative_to(root) or not cache_path.is_file():
            continue
        try:
            saved = json.loads(cache_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        final_url = urlparse(saved.get("final_url") or event.get("url") or "")
        if final_url.hostname not in allowed_hosts:
            continue
        if target_parsed.path not in {event_url.path, final_url.path}:
            continue
        raw = (
            base64.b64decode(saved["body_base64"], validate=True)
            if "body_base64" in saved
            else saved["body"].encode("utf-8")
        )
        actual_sha = sha256_bytes(raw)
        if actual_sha != saved.get("body_sha256") or actual_sha != event.get("body_sha256"):
            raise ValueError(f"Raw HTTP cache hash mismatch for {cache_path}")
        html = raw.decode(saved.get("encoding") or "utf-8")

        proof = metadata.get("provider_credit_evidence") or {}
        song_id = proof.get("song_id") if isinstance(proof, dict) else None
        allowed = genius_performer_names(proof) if isinstance(proof, dict) else []
        if not proof or not obs_title or not obs_artist:
            preloaded = extract_genius_preloaded_credits(BeautifulSoup(html, "html.parser"))
            if preloaded:
                proof = preloaded
                updated_proof = preloaded
                obs_title = preloaded.get("title")
                obs_artist = (preloaded.get("primary_artist") or {}).get("name")
                song_id = preloaded.get("song_id")
                allowed = genius_performer_names(preloaded)
            else:
                obs_title = obs_title or payload.get("title")
                obs_artist = obs_artist or (payload.get("artist") or "").split("|", 1)[0].strip()

        candidate_text = extract_html(
            html,
            "GENIUS",
            obs_title,
            obs_artist,
            allowed,
            provider_song_id=song_id,
        )
        if candidate_text:
            extracted_text = candidate_text
            matched_evidence = {"cache_path": str(cache_path), "raw_response_sha256": actual_sha}
            break

    if not extracted_text or matched_evidence is None:
        raise ValueError("Offline GENIUS re-extraction produced no valid text from cached HTML")

    deriv = prepare_lyric_derivative(extracted_text, "GENIUS")
    new_sr = json.loads(json.dumps(source_result))
    new_sr["text_quality_flags"] = list(deriv.flags)
    new_sr["text_sha256"] = sha256_text(extracted_text)
    if updated_proof is not None:
        new_sr_meta = dict(new_sr.get("source_metadata") or {})
        new_sr_meta["provider_credit_evidence"] = updated_proof
        new_sr_meta["observed_title"] = obs_title
        new_sr_meta["observed_artist"] = obs_artist
        new_sr["source_metadata"] = new_sr_meta
    new_audit = audit_saved_result(payload, new_sr)
    new_audit["technical_verification"] = {
        "quality_state": "reextracted_offline_verified",
        "source_chain_status": "pending_reverification",
        "raw_response_sha256": matched_evidence["raw_response_sha256"],
        "extracted_text_sha256": new_sr["text_sha256"],
        "parser_version": "quota-acquisition-v2+genius-header-fix+source-chain-v1",
    }
    return extracted_text, new_sr, new_audit


def adapt_antigravity_handoff(
    *,
    handoff_path: Path,
    catalog_db_path: Path,
    quota_catalog_path: Path,
    staging_dir: Path,
    project_root: Path,
) -> dict[str, Any]:
    """Convert 06_handoff_for_catalog_writer.json + raw_http into isolated quota_lyric_staging.

    Evaluates all actionable LRCLIB items strictly using ``final_pipeline.validate_text``.
    Only items passing ``v3-strict`` receive a non-null ``text_sha256`` in the importable
    ``agy-handoff-staging.sqlite`` run; items failing strict identity/duet/credit checks
    are recorded with ``text_sha256=None`` and routed to ``blocked_by_reason``.
    """
    root = project_root.resolve()
    handoff_dir = handoff_path.resolve().parent
    handoff = json.loads(handoff_path.read_text(encoding="utf-8"))
    if handoff.get("schema_version") != "antigravity-to-catalog-writer-handoff-v1":
        raise ValueError(f"Unsupported handoff schema: {handoff.get('schema_version')}")

    val_jsonl_path = handoff_dir / "03_lyrics_acquisition_and_validation.jsonl"
    val_by_cid: dict[str, dict[str, Any]] = {}
    if val_jsonl_path.is_file():
        for line in val_jsonl_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                val_by_cid[row["v10_candidate_id"]] = row

    agy_cache_dir = staging_dir / "agy_http_cache"
    agy_cache_dir.mkdir(parents=True, exist_ok=True)
    texts_dir = staging_dir / "texts"

    eval_records: list[dict[str, Any]] = []
    eval_texts: dict[str, str] = {}
    importable_records: list[dict[str, Any]] = []
    importable_texts: dict[str, str] = {}
    evaluated_items: list[dict[str, Any]] = []
    blocked_items: list[dict[str, Any]] = []
    passed_items: list[dict[str, Any]] = []
    segregated_2026_by_cid: dict[str, list[dict[str, Any]]] = {}

    with (
        closing(_ro_sqlite(catalog_db_path)) as cat_conn,
        closing(_ro_sqlite(quota_catalog_path)) as qc_conn,
    ):
        for entry in handoff.get("actionable_entries", []):
            cid = entry["v10_candidate_id"]
            if entry.get("source") != "LRCLIB":
                blocked_items.append(
                    {
                        "candidate_id": cid,
                        "spotify_track_id": entry.get("spotify_track_id"),
                        "reason": "unsupported_handoff_source",
                        "source": entry.get("source"),
                        "certified_positions": entry.get("certified_positions", []),
                        "lrclib_id": entry.get("lrclib_id"),
                        "provider_identity_reasons": [],
                        "blocking_identity_flags": [],
                    }
                )
                continue

            song_row = cat_conn.execute(
                "SELECT payload, result FROM songs WHERE id=?", (cid,)
            ).fetchone()
            if song_row is not None:
                payload = json.loads(song_row[0])
                catalog_result_present = song_row[1] is not None
            else:
                val_row = val_by_cid.get(cid, {})
                payload = {
                    "candidate_id": cid,
                    "spotify_track_id": entry.get("spotify_track_id")
                    or (cid.split(":", 1)[1] if ":" in cid else cid),
                    "title": val_row.get("v10_title", ""),
                    "artist": val_row.get("v10_artist", ""),
                }
                catalog_result_present = False

            # Track any 2026 memberships separately (e.g., TW/2026 #80 for 3OC84eKMxRJ4x0Hcwl9i4i)
            rows_2026 = qc_conn.execute(
                "SELECT country, year, pos, calendar_status FROM positions "
                "WHERE candidate=? AND year=2026 ORDER BY country, pos",
                (cid,),
            ).fetchall()
            if rows_2026:
                segregated_2026_by_cid[cid] = [
                    {
                        "country_code": r[0],
                        "year": int(r[1]),
                        "position": int(r[2]),
                        "calendar_status": r[3],
                    }
                    for r in rows_2026
                ]

            raw_src_path = (handoff_dir / entry["source_raw_http_file"]).resolve()
            if not raw_src_path.is_relative_to(handoff_dir):
                raise ValueError(
                    f"source_raw_http_file escapes handoff directory: "
                    f"{entry['source_raw_http_file']}"
                )
            raw_obj = json.loads(raw_src_path.read_text(encoding="utf-8"))
            body_text = raw_obj["body_text"] if "body_text" in raw_obj else raw_obj["body"]
            body_bytes = body_text.encode("utf-8")
            actual_raw_sha = sha256_bytes(body_bytes)
            if actual_raw_sha != raw_obj.get("body_sha256"):
                raise ValueError(f"Raw HTTP body_sha256 mismatch in {raw_src_path}")

            normalized_cache_path = (agy_cache_dir / raw_src_path.name).resolve()
            normalized_cache_obj = {
                "url": raw_obj["url"],
                "final_url": raw_obj.get("final_url") or raw_obj["url"],
                "status": int(raw_obj["status"]),
                "encoding": "utf-8",
                "body_sha256": actual_raw_sha,
                "body": body_text,
            }
            normalized_cache_path.write_text(
                json.dumps(normalized_cache_obj, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )

            lrc_payload = json.loads(body_text)
            lrc_rows = lrc_payload if isinstance(lrc_payload, list) else [lrc_payload]
            matched_row = next(
                (r for r in lrc_rows if isinstance(r, dict) and r.get("id") == entry["lrclib_id"]),
                None,
            )
            if matched_row is None:
                raise ValueError(f"LRCLIB id {entry['lrclib_id']} missing in {raw_src_path}")

            extracted = lrclib_text(matched_row)
            if not extracted:
                raise ValueError(f"Empty lrclib_text for {cid} id={entry['lrclib_id']}")
            text_digest, text_path = _write_text_blob(texts_dir, extracted)
            if text_digest != entry["text_sha256"]:
                raise ValueError(
                    f"Extracted text SHA mismatch for {cid}: "
                    f"{text_digest} != {entry['text_sha256']}"
                )

            deriv = prepare_lyric_derivative(extracted, "LRCLIB")
            obs_title = matched_row.get("trackName")
            obs_artist = matched_row.get("artistName")
            req_artist = payload.get("artist") or ""
            full_credit_matched = bool(
                identities_compatible(obs_artist, req_artist, is_artist=True)
            )
            lyric_repr = "plain" if matched_row.get("plainLyrics") else "timestamped_lrc"
            sr: dict[str, Any] = {
                "status": "candidate_pending_validation",
                "source": "LRCLIB",
                "text_quality_flags": list(deriv.flags),
                "text_sha256": text_digest,
                "text_path": str(text_path.resolve()),
                "source_metadata": {
                    "id": matched_row.get("id"),
                    "observed_title": obs_title,
                    "observed_artist": obs_artist,
                    "requested_artist": req_artist,
                    "lyric_representation": lyric_repr,
                    "duration_seconds": matched_row.get("duration"),
                    "full_requested_artist_credit_matched": full_credit_matched,
                    "url": raw_obj["url"],
                    "agy_handoff_batch_id": handoff.get("batch_id"),
                },
                "identity_check": "exact_source_metadata",
                "generated_by_ai": False,
                "http_evidence": [
                    {
                        "url": raw_obj["url"],
                        "status": int(raw_obj["status"]),
                        "cache_path": str(normalized_cache_path),
                        "body_sha256": actual_raw_sha,
                        "cached": True,
                        "raw_bytes_preserved": True,
                    }
                ],
            }
            audit = audit_saved_result(payload, sr)
            eval_records.append(
                {
                    "candidate_id": cid,
                    "text_sha256": text_digest,
                    "acquisition_status": "agy_handoff_evaluated",
                    "payload": payload,
                    "source_result": sr,
                    "audit": audit,
                }
            )
            eval_texts[text_digest] = extracted

            # Strict evaluation using final_pipeline.validate_text
            assessment = final_pipeline.validate_text(
                payload, sr, root, preloaded=(sr, extracted, audit)
            )
            lang = assessment["language_identification"]
            item_summary = {
                "candidate_id": cid,
                "spotify_track_id": entry.get("spotify_track_id")
                or (cid.split(":", 1)[1] if ":" in cid else cid),
                "lrclib_id": entry["lrclib_id"],
                "certified_positions": entry["certified_positions"],
                "segregated_2026_memberships": segregated_2026_by_cid.get(cid, []),
                "text_sha256": text_digest,
                "text_length": len(extracted),
                "line_count": len(extracted.splitlines()),
                "language_code": lang.get("language_code"),
                "catalog_result_present_before": catalog_result_present,
                "automated_overall": assessment["automated_overall"],
                "identity_status": assessment["identity"]["status"],
                "completeness_status": assessment["completeness"]["status"],
                "source_chain_status": assessment["source_text_integrity"]["source_chain_status"],
                "provider_identity_reasons": assessment["identity"]["provider_identity_reasons"],
                "blocking_identity_flags": assessment["identity"]["blocking_quality_flags"],
                "blocking_completeness_flags": assessment["completeness"]["blocking_quality_flags"],
                "recording_version_binding": assessment["identity"]["recording_version_binding"],
            }
            evaluated_items.append(item_summary)

            if assessment["automated_overall"] == "passed":
                passed_items.append(item_summary)
                importable_records.append(
                    {
                        "candidate_id": cid,
                        "text_sha256": text_digest,
                        "acquisition_status": "agy_handoff_v3_strict_passed",
                        "payload": payload,
                        "source_result": sr,
                        "audit": audit,
                    }
                )
                importable_texts[text_digest] = extracted
            else:
                blocked_items.append(item_summary)
                importable_records.append(
                    {
                        "candidate_id": cid,
                        "text_sha256": None,
                        "acquisition_status": "blocked_v3_strict_identity_or_edition",
                        "payload": payload,
                        "source_result": sr,
                        "audit": audit,
                    }
                )

    eval_db_path = staging_dir / "agy-handoff-eval.sqlite"
    eval_engine = create_engine(f"sqlite:///{eval_db_path}")
    eval_manifest = {
        "schema_version": AGY_STAGING_SCHEMA_VERSION,
        "kind": "evaluation",
        "handoff_batch_id": handoff.get("batch_id"),
    }
    eval_res = persist_lyric_staging(eval_engine, eval_manifest, eval_records, eval_texts)
    eval_engine.dispose()

    staging_db_path = staging_dir / "agy-handoff-staging.sqlite"
    staging_engine = create_engine(f"sqlite:///{staging_db_path}")
    staging_manifest = {
        "schema_version": AGY_STAGING_SCHEMA_VERSION,
        "kind": "importable_only_v3_strict_passed",
        "handoff_batch_id": handoff.get("batch_id"),
    }
    staging_res = persist_lyric_staging(
        staging_engine, staging_manifest, importable_records, importable_texts
    )
    staging_engine.dispose()

    conflict_items: list[dict[str, Any]] = []
    for conflict in handoff.get("conflicts", []):
        c_cid = conflict["v10_candidate_id"]
        c_sid = c_cid.split(":", 1)[1] if ":" in c_cid else conflict.get("spotify_track_id")
        cand_groups = [
            {
                "text_sha256": grp.get("text_sha256"),
                "lrclib_ids": list(grp.get("lrclib_ids") or []),
                "titles": list(grp.get("titles") or []),
                "albums": list(grp.get("albums") or []),
                "durations": list(grp.get("durations") or []),
            }
            for grp in conflict.get("candidate_lrclib_ids", [])
        ]
        conflict_items.append(
            {
                "candidate_id": c_cid,
                "spotify_track_id": conflict.get("spotify_track_id") or c_sid,
                "title": conflict.get("v10_title"),
                "artist": conflict.get("v10_artist"),
                "conflict_reason": conflict.get("conflict_reason"),
                "certified_positions": conflict.get("certified_positions", []),
                "distinct_text_variant_count": len(cand_groups),
                "candidate_lrclib_ids": cand_groups,
            }
        )

    unresolved_items: list[dict[str, Any]] = []
    for unres in handoff.get("unresolved", []):
        u_cid = unres["v10_candidate_id"]
        u_sid = u_cid.split(":", 1)[1] if ":" in u_cid else unres.get("spotify_track_id")
        unresolved_items.append(
            {
                "candidate_id": u_cid,
                "spotify_track_id": unres.get("spotify_track_id") or u_sid,
                "title": unres.get("v10_title"),
                "artist": unres.get("v10_artist"),
                "status": unres.get("status"),
                "candidates_returned": int(unres.get("candidates_returned", 0)),
                "certified_positions": unres.get("certified_positions", []),
            }
        )

    return {
        "handoff_batch_id": handoff.get("batch_id"),
        "actionable_count": len(handoff.get("actionable_entries", [])),
        "conflicts_count": len(conflict_items),
        "unresolved_count": len(unresolved_items),
        "eval_staging_db": str(eval_db_path),
        "eval_run_id": eval_res["run_id"],
        "importable_staging_db": str(staging_db_path),
        "importable_run_id": staging_res["run_id"],
        "passed_count": len(passed_items),
        "blocked_count": len(blocked_items),
        "evaluated_items": evaluated_items,
        "passed_items": passed_items,
        "blocked_items": blocked_items,
        "conflict_items": conflict_items,
        "unresolved_items": unresolved_items,
        "segregated_2026_memberships": segregated_2026_by_cid,
    }


def _r2_evaluate_candidate_worker(
    task: tuple[
        str,
        dict[str, Any],
        dict[str, Any],
        dict[str, Any],
        str,
        dict[str, Any],
        str,
    ],
) -> dict[str, Any]:
    """Pure CPU R2 validation + optional offline GENIUS re-extraction for one candidate."""
    cid, payload, result_obj, sr, current_body, saved_audit, root_str = task
    root = Path(root_str)
    current_val = final_pipeline.validate_text(
        payload, result_obj, root, preloaded=(sr, current_body, saved_audit)
    )
    src_name = sr.get("source")
    outcome: dict[str, Any] = {
        "candidate_id": cid,
        "src_name": src_name,
        "current_val": current_val,
        "reextracted": None,
    }
    if src_name == "GENIUS":
        chain_status = (current_val.get("source_text_integrity") or {}).get(
            "source_chain_status"
        )
        already_verified = (
            chain_status in {"source_chain_matched", "source_chain_match_metadata_pending"}
            and current_val.get("automated_overall") == "passed"
        )
        if chain_status == "source_text_difference" and not already_verified:
            try:
                reextracted_text, new_sr, new_audit = reextract_genius_from_evidence(
                    payload, sr, root
                )
            except (ValueError, OSError, KeyError) as exc:
                outcome["reextract_error"] = str(exc)
                return outcome
            new_sha = sha256_text(reextracted_text)
            if new_sha == result_obj.get("text_sha256"):
                outcome["reextract_sha_unchanged"] = True
                return outcome
            new_sr["text_sha256"] = new_sha
            pre_val = final_pipeline.validate_text(
                payload, new_sr, root, preloaded=(new_sr, reextracted_text, new_audit)
            )
            outcome["reextracted"] = (reextracted_text, new_sr, new_audit, pre_val, new_sha)
    return outcome


def run_r2_provenance_and_staging(
    config: BatchRunConfig,
    r1_result: dict[str, Any],
    *,
    _runtime_cache: RuntimeCache | None = None,
) -> dict[str, Any]:
    """Cross-reference historical provenance, verify LRCLIB, re-extract GENIUS, and adapt AGY."""
    root = config.project_root.resolve()
    staging_dir = config.output_dir / "staging"
    texts_dir = staging_dir / "texts"
    staging_dir.mkdir(parents=True, exist_ok=True)
    catalog_db_path = config.catalog_dir / "catalog.sqlite"

    batch1_cids: list[str] = r1_result["distinct_candidate_ids"]
    batch1_spotify_ids = {cid.split(":", 1)[1] for cid in batch1_cids if ":" in cid}

    # Include AGY actionable spotify IDs in provenance/PG cross-ref
    agy_spotify_ids: set[str] = set()
    if config.agy_handoff_path and config.agy_handoff_path.is_file():
        agy_raw = json.loads(config.agy_handoff_path.read_text(encoding="utf-8"))
        agy_spotify_ids = {
            str(e["spotify_track_id"])
            for e in agy_raw.get("actionable_entries", [])
            if e.get("spotify_track_id")
        }
    all_spotify_ids = batch1_spotify_ids | agy_spotify_ids
    provenance_map = load_provenance_index(config.provenance_jsonl_path, all_spotify_ids)
    canonical_uuid_list = [
        p["canonical_track_id"] for p in provenance_map.values() if p.get("canonical_track_id")
    ]
    pg_info = inspect_pg_read_only(
        config.database_url,
        canonical_uuid_list,
        batch1_cids,
    )

    suspended_sources = (
        load_suspended_sources(config.quarantine_path)
        if config.quarantine_path.is_file()
        else frozenset()
    )
    memberships_by_cid = r1_result.get("memberships_by_candidate", {})

    lrclib_reused: list[dict[str, Any]] = []
    genius_reused_in_place: list[dict[str, Any]] = []
    genius_reverified_records: list[dict[str, Any]] = []
    genius_texts: dict[str, str] = {}
    genius_details: list[dict[str, Any]] = []
    automatic_prepared_divergences: list[dict[str, Any]] = []
    blocked_tracks: list[dict[str, Any]] = []

    def _record_blocked(
        cid: str,
        spotify_id: str,
        source: str,
        reason: str,
        *,
        detail: str | None = None,
        validation: dict[str, Any] | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        entry: dict[str, Any] = {
            "candidate_id": cid,
            "spotify_track_id": spotify_id,
            "source": source,
            "reason": reason,
            "positions": memberships_by_cid.get(cid, []),
        }
        if detail is not None:
            entry["detail"] = detail
        if validation is not None:
            entry["automated_overall"] = validation.get("automated_overall") or validation.get(
                "overall_status"
            )
            entry["identity_status"] = (validation.get("identity") or {}).get("status")
            entry["completeness_status"] = (validation.get("completeness") or {}).get("status")
            entry["source_chain_status"] = (
                validation.get("source_text_integrity") or {}
            ).get("source_chain_status")
        if extra:
            entry.update(extra)
        blocked_tracks.append(entry)

    preloaded_cat = _preload_catalog_and_staging(catalog_db_path, batch1_cids, root)

    eval_tasks: list[
        tuple[
            str,
            dict[str, Any],
            dict[str, Any],
            dict[str, Any],
            str,
            dict[str, Any],
            str,
        ]
    ] = []
    ResolvedRow = tuple[dict[str, Any], dict[str, Any], dict[str, Any], str, dict[str, Any]]
    resolved_rows: dict[str, ResolvedRow] = {}

    for cid in batch1_cids:
        spotify_id = cid.split(":", 1)[1] if ":" in cid else cid
        song_entry = preloaded_cat.songs_by_cid.get(cid)
        if song_entry is None:
            _record_blocked(cid, spotify_id, "CATALOG", "catalog_result_missing_or_null")
            continue
        payload, result_obj = song_entry
        if result_obj is None:
            _record_blocked(cid, spotify_id, "CATALOG", "catalog_result_missing_or_null")
            continue
        if cid in preloaded_cat.read_errors_by_cid:
            err_src, err_detail = preloaded_cat.read_errors_by_cid[cid]
            _record_blocked(
                cid,
                spotify_id,
                err_src,
                "cached_text_or_validation_unavailable",
                detail=err_detail,
            )
            continue

        sr: dict[str, Any] | None = None
        current_body: str | None = None
        saved_audit: dict[str, Any] | None = None
        if cid in preloaded_cat.preloaded_by_cid:
            sr, current_body, saved_audit = preloaded_cat.preloaded_by_cid[cid]
        else:
            try:
                sr, current_body, saved_audit = final_pipeline.read_result(result_obj, root)
            except (ValueError, OSError, json.JSONDecodeError, sqlite3.Error, KeyError) as exc:
                fallback_src = str(result_obj.get("source") or "CATALOG")
                _record_blocked(
                    cid,
                    spotify_id,
                    fallback_src,
                    "cached_text_or_validation_unavailable",
                    detail=str(exc),
                )
                continue
        if current_body is None or sr is None:
            fallback_src = str((sr or result_obj).get("source") or "CATALOG")
            _record_blocked(
                cid,
                spotify_id,
                fallback_src,
                "cached_text_or_validation_unavailable",
                detail="cached_text_body_unavailable",
            )
            continue
        audit_obj: dict[str, Any] = saved_audit if saved_audit is not None else {}
        resolved_rows[cid] = (payload, result_obj, sr, current_body, audit_obj)
        eval_tasks.append((cid, payload, result_obj, sr, current_body, audit_obj, str(root)))

    eval_outcomes: dict[str, dict[str, Any]] = {}
    if config.workers > 1 and len(eval_tasks) > 20:
        with concurrent.futures.ProcessPoolExecutor(max_workers=config.workers) as pool:
            for outcome in pool.map(_r2_evaluate_candidate_worker, eval_tasks, chunksize=16):
                eval_outcomes[outcome["candidate_id"]] = outcome
    else:
        for task in eval_tasks:
            outcome = _r2_evaluate_candidate_worker(task)
            eval_outcomes[outcome["candidate_id"]] = outcome

    for cid in batch1_cids:
        if cid not in resolved_rows:
            continue
        spotify_id = cid.split(":", 1)[1] if ":" in cid else cid
        payload, result_obj, sr, current_body, audit_obj = resolved_rows[cid]
        outcome = eval_outcomes[cid]
        current_val = outcome["current_val"]
        auto_prep_row = preloaded_cat.auto_prep_by_cid.get(cid)
        prov = provenance_map.get(spotify_id)
        hist_sha = prov["historical_content_sha256"] if prov else None
        src_name = sr.get("source")

        if src_name == "LRCLIB":
            if current_val.get("automated_overall") != "passed":
                _record_blocked(
                    cid,
                    spotify_id,
                    "LRCLIB",
                    "lrclib_identity_or_completeness_validation_failed",
                    detail=current_val.get("reason"),
                    validation=current_val,
                )
                continue
            if _runtime_cache is not None:
                _runtime_cache[(cid, result_obj["text_sha256"])] = (
                    sr,
                    current_body,
                    audit_obj,
                    current_val,
                )
            if auto_prep_row is not None and auto_prep_row[1] != result_obj["text_sha256"]:
                automatic_prepared_divergences.append(
                    {
                        "recording_id": cid,
                        "request_id": auto_prep_row[0],
                        "automatic_prepared_old_text_hash": auto_prep_row[1],
                        "reverified_new_text_hash": result_obj["text_sha256"],
                        "source": "LRCLIB",
                        "status": "reused_in_place",
                        "note": (
                            "Deferred to M5 reconciliation; "
                            "automatic_prepared NOT mutated in batch."
                        ),
                    }
                )
            lrclib_reused.append(
                {
                    "candidate_id": cid,
                    "spotify_track_id": spotify_id,
                    "source": "LRCLIB",
                    "lrclib_id": (sr.get("source_metadata") or {}).get("id"),
                    "text_sha256": result_obj["text_sha256"],
                    "text_length": len(current_body),
                    "line_count": len(current_body.splitlines()),
                    "language_code": current_val["language_identification"].get("language_code"),
                    "historical_document_id": prov.get("document_id") if prov else None,
                    "historical_source": prov.get("historical_source") if prov else None,
                    "historical_content_sha256": hist_sha,
                    "historical_matches_staging_hash": hist_sha == result_obj["text_sha256"],
                    "staging_reference": result_obj.get("staging_reference"),
                    "automatic_prepared_present": auto_prep_row is not None,
                    "automatic_prepared_text_hash": auto_prep_row[1] if auto_prep_row else None,
                }
            )
        elif src_name == "GENIUS":
            chain_status = (current_val.get("source_text_integrity") or {}).get(
                "source_chain_status"
            )
            already_verified = (
                chain_status in {"source_chain_matched", "source_chain_match_metadata_pending"}
                and current_val.get("automated_overall") == "passed"
            )
            if already_verified:
                if _runtime_cache is not None:
                    _runtime_cache[(cid, result_obj["text_sha256"])] = (
                        sr,
                        current_body,
                        audit_obj,
                        current_val,
                    )
                if auto_prep_row is not None and auto_prep_row[1] != result_obj["text_sha256"]:
                    automatic_prepared_divergences.append(
                        {
                            "recording_id": cid,
                            "request_id": auto_prep_row[0],
                            "automatic_prepared_old_text_hash": auto_prep_row[1],
                            "reverified_new_text_hash": result_obj["text_sha256"],
                            "source": "GENIUS",
                            "status": "reused_in_place",
                            "note": (
                                "Deferred to M5 reconciliation; "
                                "automatic_prepared NOT mutated in batch."
                            ),
                        }
                    )
                genius_reused_in_place.append(
                    {
                        "candidate_id": cid,
                        "spotify_track_id": spotify_id,
                        "source": "GENIUS",
                        "song_id": (sr.get("source_metadata") or {})
                        .get("provider_credit_evidence", {})
                        .get("song_id"),
                        "text_sha256": result_obj["text_sha256"],
                        "text_length": len(current_body),
                        "line_count": len(current_body.splitlines()),
                        "source_chain_status": chain_status,
                        "language_code": current_val["language_identification"].get(
                            "language_code"
                        ),
                        "historical_document_id": prov.get("document_id") if prov else None,
                        "historical_source": prov.get("historical_source") if prov else None,
                        "historical_content_sha256": hist_sha,
                        "historical_matches_staging_hash": hist_sha == result_obj["text_sha256"],
                        "staging_reference": result_obj.get("staging_reference"),
                        "automatic_prepared_present": auto_prep_row is not None,
                        "automatic_prepared_text_hash": auto_prep_row[1] if auto_prep_row else None,
                    }
                )
                continue
            if chain_status != "source_text_difference":
                _record_blocked(
                    cid,
                    spotify_id,
                    "GENIUS",
                    "genius_source_chain_unresolved",
                    validation=current_val,
                )
                continue
            if outcome.get("reextract_error"):
                _record_blocked(
                    cid,
                    spotify_id,
                    "GENIUS",
                    "genius_raw_evidence_unresolved",
                    detail=outcome["reextract_error"],
                    validation=current_val,
                )
                continue
            if outcome.get("reextract_sha_unchanged"):
                _record_blocked(
                    cid,
                    spotify_id,
                    "GENIUS",
                    "genius_reextract_validation_pending_or_failed",
                    detail="reextracted_sha_unchanged",
                    validation=current_val,
                )
                continue
            reextracted_tuple = outcome.get("reextracted")
            assert reextracted_tuple is not None
            reextracted_text, new_sr, new_audit, pre_val, new_sha = reextracted_tuple
            if pre_val.get("automated_overall") != "passed":
                _record_blocked(
                    cid,
                    spotify_id,
                    "GENIUS",
                    "genius_reextract_validation_pending_or_failed",
                    detail=pre_val.get("reason"),
                    validation=pre_val,
                )
                continue

            written_sha, text_file = _write_text_blob(texts_dir, reextracted_text)
            if written_sha != new_sha:
                raise ValueError(f"Written blob SHA mismatch for {cid}")
            new_sr["text_path"] = str(text_file.resolve())

            if _runtime_cache is not None:
                _runtime_cache[(cid, new_sha)] = (new_sr, reextracted_text, new_audit, pre_val)

            genius_reverified_records.append(
                {
                    "candidate_id": cid,
                    "text_sha256": new_sha,
                    "acquisition_status": "reextracted_offline_genius_header_fix",
                    "payload": payload,
                    "source_result": new_sr,
                    "audit": new_audit,
                }
            )
            genius_texts[new_sha] = reextracted_text
            if auto_prep_row is not None and auto_prep_row[1] != new_sha:
                automatic_prepared_divergences.append(
                    {
                        "recording_id": cid,
                        "request_id": auto_prep_row[0],
                        "automatic_prepared_old_text_hash": auto_prep_row[1],
                        "reverified_new_text_hash": new_sha,
                        "note": (
                            "Deferred to M5 reconciliation; "
                            "automatic_prepared NOT mutated in batch."
                        ),
                    }
                )
            genius_details.append(
                {
                    "candidate_id": cid,
                    "spotify_track_id": spotify_id,
                    "source": "GENIUS",
                    "song_id": (new_sr.get("source_metadata") or {})
                    .get("provider_credit_evidence", {})
                    .get("song_id"),
                    "old_staging_text_sha256": result_obj["text_sha256"],
                    "old_text_length": len(current_body),
                    "old_validation_status": chain_status,
                    "new_text_sha256": new_sha,
                    "new_text_length": len(reextracted_text),
                    "new_line_count": len(reextracted_text.splitlines()),
                    "new_quality_flags": new_sr["text_quality_flags"],
                    "raw_response_sha256": new_audit["technical_verification"][
                        "raw_response_sha256"
                    ],
                    "historical_document_id": prov.get("document_id") if prov else None,
                    "historical_source": prov.get("historical_source") if prov else None,
                    "historical_content_sha256": hist_sha,
                    "historical_matches_reverified_hash": hist_sha == new_sha,
                    "text_file": str(text_file.relative_to(root)).replace("\\", "/"),
                }
            )
        else:
            src_label = str(src_name or "UNKNOWN")
            if src_label.upper() in suspended_sources:
                _record_blocked(
                    cid,
                    spotify_id,
                    src_label,
                    "suspended_lyric_source",
                    validation=current_val,
                )
            else:
                _record_blocked(
                    cid,
                    spotify_id,
                    src_label,
                    "unrecognized_cached_lyric_source",
                    validation=current_val,
                )

    genius_db_path = staging_dir / "batch1-genius-reverified.sqlite"
    genius_engine = create_engine(f"sqlite:///{genius_db_path}")
    genius_manifest = {
        "schema_version": GENIUS_STAGING_SCHEMA_VERSION,
        "batch_id": config.batch_id,
        "parent_staging_run_id": BATCH1_STAGING_RUN_ID,
    }
    genius_stage_res = persist_lyric_staging(
        genius_engine, genius_manifest, genius_reverified_records, genius_texts
    )
    genius_engine.dispose()
    genius_run_id = genius_stage_res["run_id"]

    # Post-persist integrity verification on staged Genius records (using preloaded blobs)
    if genius_reverified_records:
        with closing(_ro_sqlite(genius_db_path)) as g_conn:
            staged_map: dict[str, tuple[dict[str, Any], str, dict[str, Any]]] = {}
            for c_id, sr_raw, aud_raw, sha_val, body_val in g_conn.execute(
                "SELECT c.candidate_id, c.source_result, c.audit, c.text_sha256, b.body "
                "FROM quota_lyric_staging_candidates c "
                "JOIN quota_lyric_staging_blobs b ON b.sha256 = c.text_sha256 "
                "WHERE c.run_id = ?",
                (genius_run_id,),
            ).fetchall():
                staged_map[c_id] = (
                    dict(json.loads(sr_raw), text_sha256=sha_val),
                    body_val,
                    json.loads(aud_raw),
                )
        for item, rec in zip(genius_details, genius_reverified_records, strict=True):
            cid = rec["candidate_id"]
            if cid not in staged_map or staged_map[cid][0]["text_sha256"] != rec["text_sha256"]:
                raise ValueError(f"Staged GENIUS record missing or mismatched for {cid}")
            if _runtime_cache is not None and (cid, rec["text_sha256"]) in _runtime_cache:
                val = _runtime_cache[(cid, rec["text_sha256"])][3]
            else:
                val = final_pipeline.validate_text(
                    rec["payload"],
                    {"text_sha256": rec["text_sha256"]},
                    root,
                    preloaded=staged_map[cid],
                )
            if val["automated_overall"] != "passed":
                raise ValueError(
                    f"Re-extracted GENIUS {cid} failed validate_text(): {val}"
                )
            item["new_validation_overall"] = val["automated_overall"]
            item["new_source_chain_status"] = val["source_text_integrity"]["source_chain_status"]
            item["new_language_code"] = val["language_identification"].get("language_code")

    agy_result: dict[str, Any] | None = None
    if config.agy_handoff_path is not None and config.agy_handoff_path.is_file():
        agy_result = adapt_antigravity_handoff(
            handoff_path=config.agy_handoff_path,
            catalog_db_path=catalog_db_path,
            quota_catalog_path=config.quota_catalog_path,
            staging_dir=staging_dir,
            project_root=root,
        )

    blocked_cid_set = {b["candidate_id"] for b in blocked_tracks}
    validated_candidate_ids = [cid for cid in batch1_cids if cid not in blocked_cid_set]

    return {
        "institutional_context_reference": INSTITUTIONAL_CONTEXT_REF,
        "institutional_context_note": (
            "Institutional reference only (MEC/UFMG); NOT a rights grant or adjudication."
        ),
        "historical_provenance_crossref": provenance_map,
        "pg_read_only_audit": pg_info,
        "lrclib_reused_count": len(lrclib_reused),
        "lrclib_reused": lrclib_reused,
        "genius_reused_in_place_count": len(genius_reused_in_place),
        "genius_reused_in_place": genius_reused_in_place,
        "genius_reverified_count": len(genius_details),
        "genius_staging_db": str(genius_db_path),
        "genius_staging_run_id": genius_run_id,
        "genius_reverified": genius_details,
        "blocked_tracks_count": len(blocked_tracks),
        "blocked_tracks": blocked_tracks,
        "validated_candidate_ids": validated_candidate_ids,
        "automatic_prepared_divergences": automatic_prepared_divergences,
        "agy_handoff": agy_result,
    }


# ---------------------------------------------------------------------------
# Stage R3: Quarantine, Edition, Automated Validation & ClassificationGate
# ---------------------------------------------------------------------------


def _build_synthetic_gate_doc(
    *,
    canonical_track_id: UUID,
    document_id: UUID,
    source: str,
    text: str,
    text_sha256: str,
    rights_status: str,
    metadata_json: dict[str, Any] | None = None,
) -> LyricDocument:
    return LyricDocument(
        id=document_id,
        canonical_track_id=canonical_track_id,
        language_code=None,
        source=source,
        source_version="certified-batch-r3-check",
        rights_status=rights_status,
        content_sha256=text_sha256,
        text=text,
        metadata_json=metadata_json or {},
    )


def run_r3_validation_and_gate(
    config: BatchRunConfig,
    r1_result: dict[str, Any],
    r2_result: dict[str, Any],
    *,
    _runtime_cache: RuntimeCache | None = None,
) -> dict[str, Any]:
    """Run v6, v3-strict, quarantine, edition, and ClassificationGate across Batch 1 + AGY."""
    root = config.project_root.resolve()
    quarantine_entries = load_quarantine_entries(config.quarantine_path)
    suspended_sources = load_suspended_sources(config.quarantine_path)
    review_reports = load_review_evidence(config.review_evidence_path)
    gate = ClassificationGate.load(config.quarantine_path)

    excluded_entries = [e for e in quarantine_entries if e.decision in EXCLUDED_DECISIONS]
    quarantined_hashes = {e.lyrics_hash.strip().lower() for e in excluded_entries}
    quarantined_doc_ids = {
        str(e.lyric_document_id).strip().lower()
        for e in excluded_entries
        if e.lyric_document_id
    }
    quarantined_track_ids = {
        str(e.canonical_track_id).strip().lower()
        for e in excluded_entries
        if e.canonical_track_id
    }
    review_doc_ids = {r.get("document_id") for r in review_reports}

    # Check revision-registry.sqlite read-only
    with closing(_ro_sqlite(config.revision_registry_path)) as rr_conn:
        rr_counts = {
            tbl: int(rr_conn.execute(f"SELECT count(*) FROM {tbl}").fetchone()[0])
            for tbl in (
                "recordings",
                "textual_editions",
                "edition_recording_links",
                "platform_identity_claims",
                "classification_requests",
            )
        }

    # Gather all R2-validated batch tracks (skipping tracks already blocked in R2)
    catalog_db_path = config.catalog_dir / "catalog.sqlite"
    genius_db_path = Path(r2_result["genius_staging_db"])
    genius_run_id = r2_result["genius_staging_run_id"]
    genius_by_cid = {item["candidate_id"]: item for item in r2_result["genius_reverified"]}
    prov_map = r2_result["historical_provenance_crossref"]
    r2_blocked_ids = {b["candidate_id"] for b in r2_result.get("blocked_tracks", [])}
    eligible_cids = [
        cid for cid in r1_result["distinct_candidate_ids"] if cid not in r2_blocked_ids
    ]

    track_assessments: list[dict[str, Any]] = []
    quarantine_hits = 0
    suspended_hits = 0
    automated_passed_batch1 = 0
    gate_eligible_count = 0

    preloaded_cat = _preload_catalog_and_staging(catalog_db_path, eligible_cids, root)
    staged_genius_map: dict[str, tuple[dict[str, Any], str, dict[str, Any]]] = {}
    if genius_by_cid and genius_db_path.is_file():
        with closing(_ro_sqlite(genius_db_path)) as g_conn:
            for c_id, sr_raw, aud_raw, sha_val, body_val in g_conn.execute(
                "SELECT c.candidate_id, c.source_result, c.audit, c.text_sha256, b.body "
                "FROM quota_lyric_staging_candidates c "
                "JOIN quota_lyric_staging_blobs b ON b.sha256 = c.text_sha256 "
                "WHERE c.run_id = ?",
                (genius_run_id,),
            ).fetchall():
                staged_genius_map[c_id] = (
                    dict(json.loads(sr_raw), text_sha256=sha_val),
                    body_val,
                    json.loads(aud_raw),
                )

    for cid in eligible_cids:
        spotify_id = cid.split(":", 1)[1] if ":" in cid else cid
        payload, song_res = preloaded_cat.songs_by_cid[cid]
        if cid in genius_by_cid:
            res_ref = {
                "text_sha256": genius_by_cid[cid]["new_text_sha256"],
                "staging_reference": {
                    "database": str(genius_db_path.resolve()),
                    "run_id": genius_run_id,
                    "candidate_id": cid,
                },
            }
        else:
            assert song_res is not None
            res_ref = song_res
        cache_key = (cid, res_ref["text_sha256"])
        if _runtime_cache is not None and cache_key in _runtime_cache:
            sr, body, _saved_audit, val = _runtime_cache[cache_key]
        else:
            if cid in staged_genius_map:
                sr, body, saved_audit = staged_genius_map[cid]
            elif cid in preloaded_cat.preloaded_by_cid:
                sr, body, saved_audit = preloaded_cat.preloaded_by_cid[cid]
            else:
                sr, body, saved_audit = final_pipeline.read_result(res_ref, root)
            assert body is not None
            val = final_pipeline.validate_text(
                payload, res_ref, root, preloaded=(sr, body, saved_audit)
            )
            if _runtime_cache is not None:
                _runtime_cache[cache_key] = (sr, body, saved_audit, val)
        assert body is not None
        deriv = prepare_lyric_derivative(body, sr["source"])
        lang = val["language_identification"]

        prov = prov_map.get(spotify_id) or {}
        canon_uuid = (
            UUID(prov["canonical_track_id"])
            if prov.get("canonical_track_id")
            else uuid5(_DRYRUN_UUID_NAMESPACE, cid)
        )
        doc_uuid = uuid5(_DRYRUN_UUID_NAMESPACE, f"{cid}:{res_ref['text_sha256']}")

        active_doc_id = (
            res_ref.get("document_id")
            or sr.get("document_id")
            or (sr.get("source_metadata") or {}).get("document_id")
            or (
                prov.get("document_id")
                if not res_ref.get("staging_reference")
                and isinstance(prov.get("historical_content_sha256"), str)
                and prov["historical_content_sha256"].lower()
                == str(res_ref["text_sha256"]).lower()
                else None
            )
        )
        active_doc_norm = (
            str(active_doc_id).strip().lower() if active_doc_id is not None else ""
        )
        prov_doc_norm = (
            str(prov.get("document_id")).strip().lower()
            if prov.get("document_id") is not None
            else ""
        )
        q_hit = (
            str(res_ref["text_sha256"]).strip().lower() in quarantined_hashes
            or str(doc_uuid).strip().lower() in quarantined_doc_ids
            or (bool(active_doc_norm) and active_doc_norm in quarantined_doc_ids)
        )
        hist_prov_quarantined = (
            str(canon_uuid).strip().lower() in quarantined_track_ids
            or (bool(prov_doc_norm) and prov_doc_norm in quarantined_doc_ids)
            or (
                isinstance(prov.get("historical_content_sha256"), str)
                and prov["historical_content_sha256"].strip().lower() in quarantined_hashes
            )
        )
        s_hit = sr["source"].upper() in suspended_sources
        if q_hit:
            quarantine_hits += 1
        if s_hit:
            suspended_hits += 1
        if val["automated_overall"] == "passed":
            automated_passed_batch1 += 1

        # Fail-closed ClassificationGate check (no fabricated adjudication or rights grants!)
        doc = _build_synthetic_gate_doc(
            canonical_track_id=canon_uuid,
            document_id=doc_uuid,
            source=sr["source"],
            text=body,
            text_sha256=res_ref["text_sha256"],
            rights_status="UNVERIFIED",
            metadata_json=None,
        )
        decision = gate.assess(doc)
        if decision.eligible:
            gate_eligible_count += 1

        edition_flags: list[str] = []
        if val["identity"]["recording_version_binding"] != "duration_evidence_available":
            edition_flags.append(val["identity"]["recording_version_binding"])
        if cid == "SPOTIFY:3V8UKqhEK5zBkBb6d6ub8i":
            edition_flags.append("remix_edition_audio_duration_unverified_against_spotify")

        track_assessments.append(
            {
                "cohort": "batch1_certified_multisource",
                "candidate_id": cid,
                "spotify_track_id": spotify_id,
                "title": payload.get("title"),
                "source": sr["source"],
                "text_sha256": res_ref["text_sha256"],
                "text_length": len(body),
                "line_count": len(body.splitlines()),
                "text_quality_v6_flags": list(deriv.flags),
                "automated_overall": val["automated_overall"],
                "identity_status": val["identity"]["status"],
                "completeness_status": val["completeness"]["status"],
                "source_chain_status": val["source_text_integrity"]["source_chain_status"],
                "language_code": lang.get("language_code"),
                "quarantine_hit": q_hit,
                "historical_provenance_quarantined": hist_prov_quarantined,
                "suspended_source_hit": s_hit,
                "review_evidence_hit": prov.get("document_id") in review_doc_ids,
                "recording_version_binding": val["identity"]["recording_version_binding"],
                "edition_flags": edition_flags,
                "classification_gate_eligible": decision.eligible,
                "classification_gate_reason": decision.reason,
                "remaining_blockers": [
                    "rights_grants_missing_pg_0",
                    "classification_adjudication_missing",
                    "canonical_duration_ms_none_and_revision_recordings_0",
                ],
            }
        )

    # Also evaluate AGY handoff items through Quarantine + ClassificationGate
    agy_assessments: list[dict[str, Any]] = []
    agy_passed_count = 0
    if r2_result.get("agy_handoff"):
        agy_eval_db = Path(r2_result["agy_handoff"]["eval_staging_db"])
        agy_eval_run_id = r2_result["agy_handoff"]["eval_run_id"]
        for item in r2_result["agy_handoff"]["evaluated_items"]:
            cid = item["candidate_id"]
            spotify_id = item["spotify_track_id"]
            res_ref = {
                "text_sha256": item["text_sha256"],
                "staging_reference": {
                    "database": str(agy_eval_db.resolve()),
                    "run_id": agy_eval_run_id,
                    "candidate_id": cid,
                },
            }
            sr, body, _ = final_pipeline.read_result(res_ref, root)
            assert body is not None
            prov = prov_map.get(spotify_id) or {}
            canon_uuid = (
                UUID(prov["canonical_track_id"])
                if prov.get("canonical_track_id")
                else uuid5(_DRYRUN_UUID_NAMESPACE, cid)
            )
            doc_uuid = uuid5(_DRYRUN_UUID_NAMESPACE, f"{cid}:{item['text_sha256']}")
            agy_active_doc_id = (
                res_ref.get("document_id")
                or sr.get("document_id")
                or (sr.get("source_metadata") or {}).get("document_id")
            )
            agy_active_doc_norm = (
                str(agy_active_doc_id).strip().lower() if agy_active_doc_id is not None else ""
            )
            agy_prov_doc_norm = (
                str(prov.get("document_id")).strip().lower()
                if prov.get("document_id") is not None
                else ""
            )
            q_hit = (
                str(item["text_sha256"]).strip().lower() in quarantined_hashes
                or str(doc_uuid).strip().lower() in quarantined_doc_ids
                or (bool(agy_active_doc_norm) and agy_active_doc_norm in quarantined_doc_ids)
            )
            hist_prov_quarantined = (
                str(canon_uuid).strip().lower() in quarantined_track_ids
                or (bool(agy_prov_doc_norm) and agy_prov_doc_norm in quarantined_doc_ids)
                or (
                    isinstance(prov.get("historical_content_sha256"), str)
                    and prov["historical_content_sha256"].strip().lower() in quarantined_hashes
                )
            )
            s_hit = sr["source"].upper() in suspended_sources
            if q_hit:
                quarantine_hits += 1
            if s_hit:
                suspended_hits += 1
            if item["automated_overall"] == "passed":
                agy_passed_count += 1
            doc = _build_synthetic_gate_doc(
                canonical_track_id=canon_uuid,
                document_id=doc_uuid,
                source=sr["source"],
                text=body,
                text_sha256=item["text_sha256"],
                rights_status="UNVERIFIED",
                metadata_json=None,
            )
            decision = gate.assess(doc)
            if decision.eligible:
                gate_eligible_count += 1
            agy_assessments.append(
                {
                    "cohort": "agy_handoff_actionable",
                    **item,
                    "quarantine_hit": q_hit,
                    "historical_provenance_quarantined": hist_prov_quarantined,
                    "suspended_source_hit": s_hit,
                    "classification_gate_eligible": decision.eligible,
                    "classification_gate_reason": decision.reason,
                }
            )

    if quarantine_hits != 0 or suspended_hits != 0:
        raise ValueError(
            f"Quarantine or suspended source hit detected: q={quarantine_hits}, s={suspended_hits}"
        )
    if gate_eligible_count != 0:
        raise ValueError(
            "Fail-closed gate violated: "
            f"{gate_eligible_count} items eligible without adjudication/grants"
        )

    return {
        "quarantine_entries_loaded": len(quarantine_entries),
        "suspended_sources": sorted(suspended_sources),
        "quarantine_hits": quarantine_hits,
        "suspended_source_hits": suspended_hits,
        "revision_registry_counts": rr_counts,
        "batch1_automated_passed": automated_passed_batch1,
        "batch1_total": len(track_assessments),
        "r2_blocked_count": len(r2_blocked_ids),
        "agy_automated_passed": agy_passed_count,
        "agy_total": len(agy_assessments),
        "total_automated_passed": automated_passed_batch1 + agy_passed_count,
        "classification_gate_eligible_count": gate_eligible_count,
        "batch1_tracks": track_assessments,
        "agy_tracks": agy_assessments,
    }


# ---------------------------------------------------------------------------
# Stage R4: Vertex Schema Dry-Run, Isolated Staging Test & Single-Writer Import
# ---------------------------------------------------------------------------


def _run_vertex_schema_and_dedup_dryrun(
    config: BatchRunConfig,
    r1_result: dict[str, Any],
    r2_result: dict[str, Any],
    r3_result: dict[str, Any],
    *,
    _runtime_cache: RuntimeCache | None = None,
) -> dict[str, Any]:
    """Validate research-26-topics-v1, LyricClassificationBatchItem, payload & dedup."""
    root = config.project_root.resolve()
    dryrun_dir = config.output_dir / "staging" / "vertex_schema_dryrun"
    dryrun_dir.mkdir(parents=True, exist_ok=True)

    contract_dir = dryrun_dir / "contract"
    if not (contract_dir / "manifest.json").exists():
        contract_manifest = write_contract_bundle(contract_dir)
    else:
        contract_manifest = json.loads((contract_dir / "manifest.json").read_text(encoding="utf-8"))

    profile = build_profile(
        model_id="gemini-2.5-flash",
        resolved_model_version="gemini-2.5-flash-001",
        generation_configuration={
            "provider": "vertex_ai",
            "region": "us-central1",
            "retention_days": 0,
            "temperature": 0,
            "max_output_tokens": 8192,
        },
    )

    catalog_db_path = config.catalog_dir / "catalog.sqlite"
    genius_db_path = Path(r2_result["genius_staging_db"])
    genius_run_id = r2_result["genius_staging_run_id"]
    genius_by_cid = {item["candidate_id"]: item for item in r2_result["genius_reverified"]}
    prov_map = r2_result["historical_provenance_crossref"]
    validated_cids = {t["candidate_id"] for t in r3_result["batch1_tracks"]}
    validated_positions = [
        pos for pos in r1_result["positions"] if pos["v10_candidate_id"] in validated_cids
    ]

    # Preload bodies once instead of ~68k SQLite opens
    preloaded_cat = _preload_catalog_and_staging(catalog_db_path, sorted(validated_cids), root)
    staged_genius_bodies: dict[str, str] = {}
    if genius_by_cid and genius_db_path.is_file():
        with closing(_ro_sqlite(genius_db_path)) as g_conn:
            for c_id, body_val in g_conn.execute(
                "SELECT c.candidate_id, b.body "
                "FROM quota_lyric_staging_candidates c "
                "JOIN quota_lyric_staging_blobs b ON b.sha256 = c.text_sha256 "
                "WHERE c.run_id = ?",
                (genius_run_id,),
            ).fetchall():
                staged_genius_bodies[c_id] = body_val

    def _get_body_and_sha(cid: str) -> tuple[str, str]:
        if cid in genius_by_cid:
            sha_val = str(genius_by_cid[cid]["new_text_sha256"])
            if _runtime_cache is not None and (cid, sha_val) in _runtime_cache:
                return _runtime_cache[(cid, sha_val)][1], sha_val
            if cid in staged_genius_bodies:
                return staged_genius_bodies[cid], sha_val
            res_ref = {
                "text_sha256": sha_val,
                "staging_reference": {
                    "database": str(genius_db_path.resolve()),
                    "run_id": genius_run_id,
                    "candidate_id": cid,
                },
            }
            _sr, body_val, _ = final_pipeline.read_result(res_ref, root)
            assert body_val is not None
            return body_val, sha_val
        _, song_res = preloaded_cat.songs_by_cid[cid]
        assert song_res is not None
        sha_val = str(song_res["text_sha256"])
        if _runtime_cache is not None and (cid, sha_val) in _runtime_cache:
            return _runtime_cache[(cid, sha_val)][1], sha_val
        if cid in preloaded_cat.preloaded_by_cid:
            return preloaded_cat.preloaded_by_cid[cid][1], sha_val
        _sr, body_val, _ = final_pipeline.read_result(song_res, root)
        assert body_val is not None
        return body_val, sha_val

    # Production fail-closed plan (proofs = False -> 0 ready requests)
    prod_records: list[dict[str, Any]] = []
    dryrun_records: list[dict[str, Any]] = []
    payload_validations: list[dict[str, Any]] = []

    # Build position-level input records for R2/R3-validated tracks only (2026 excluded!)
    for pos in validated_positions:
        cid = pos["v10_candidate_id"]
        spotify_id = pos["spotify_track_id"]
        body, text_sha = _get_body_and_sha(cid)

        prov = prov_map.get(spotify_id) or {}
        canon_uuid = prov.get("canonical_track_id") or str(uuid5(_DRYRUN_UUID_NAMESPACE, cid))
        membership = {
            "country_code": pos["country_code"],
            "platform": "SPOTIFY",
            "position": pos["rank"],
            "selection_status": pos["calendar_status"],
            "year": pos["year"],
        }
        prod_records.append(
            {
                "candidate_id": cid,
                "canonical_track_id": canon_uuid,
                "text": body,
                "text_sha256": text_sha,
                "memberships": [membership],
                "canonical_identity_verified": False,
                "version_evidence_verified": False,
                "source_authorized": False,
                "formal_vertex_eligible": False,
            }
        )
        dryrun_records.append(
            {
                "candidate_id": cid,
                "canonical_track_id": canon_uuid,
                "text": body,
                "text_sha256": text_sha,
                "memberships": [membership],
                "canonical_identity_verified": True,
                "version_evidence_verified": True,
                "source_authorized": True,
                "formal_vertex_eligible": True,
            }
        )

    # Validate research-26-topics-v1 prepare_request / verify_request / vertex_payload in memory
    for t in r3_result["batch1_tracks"]:
        cid = t["candidate_id"]
        spotify_id = t["spotify_track_id"]
        body, _ = _get_body_and_sha(cid)
        prov = prov_map.get(spotify_id) or {}
        edition_id = prov.get("canonical_track_id") or str(uuid5(_DRYRUN_UUID_NAMESPACE, cid))
        req = prepare_request(
            edition_id=edition_id,
            text=body,
            language=t["language_code"] or "und",
            profile=profile,
        )
        verify_request(req)
        if "".join(seg["text"] for seg in req["segments"]) != body:
            raise ValueError(f"Lossless segment roundtrip failed for {cid}")
        vp = vertex_payload(req)
        if (
            vp["dispatch_target"]["provider"] != "vertex_ai"
            or vp["dispatch_target"]["retention_days"] != 0
        ):
            raise ValueError(f"Unexpected vertex_payload target for {cid}")
        payload_validations.append(
            {
                "candidate_id": cid,
                "edition_id": edition_id,
                "request_id": req["request_id"],
                "reuse_key": req["reuse_key"],
                "text_sha256": req["text_sha256"],
                "segment_count": len(req["segments"]),
                "language": req["language"],
                "model": vp["model"],
            }
        )

    # Production fail-closed plan
    prod_plan = plan_canonical_vertex_requests(prod_records, analysis_version=CONTRACT_VERSION)
    if (
        prod_plan.report["future_vertex_requests_ready"] != 0
        or prod_plan.report["vertex_calls"] != 0
    ):
        raise ValueError(f"Production Vertex plan failed to fail closed: {prod_plan.report}")

    # Isolated schema & canonical deduplication dry-run
    dryrun_plan = plan_canonical_vertex_requests(dryrun_records, analysis_version=CONTRACT_VERSION)
    expected_pos = len(validated_positions)
    expected_tracks = len(validated_cids)
    if (
        dryrun_plan.report["target_positions"] != expected_pos
        or dryrun_plan.report["canonical_identities_reconciled"] != expected_tracks
        or dryrun_plan.report["future_vertex_requests_ready"] != expected_tracks
        or dryrun_plan.report["vertex_calls"] != 0
        or dryrun_plan.report["uploads"] != 0
    ):
        raise ValueError(f"Unexpected dryrun canonical plan report: {dryrun_plan.report}")

    # Check shared validated track(s) deduplicated once with all validated memberships
    shared_checks: list[dict[str, Any]] = []
    for shared_cid, expected_occs in r1_result["shared_tracks_in_batch"].items():
        if shared_cid not in validated_cids:
            continue
        shared_sid = shared_cid.split(":", 1)[1] if ":" in shared_cid else shared_cid
        shared_uuid = (prov_map.get(shared_sid) or {}).get("canonical_track_id") or str(
            uuid5(_DRYRUN_UUID_NAMESPACE, shared_cid)
        )
        shared_ready = [
            r for r in dryrun_plan.ready_requests if r["canonical_track_id"] == shared_uuid
        ]
        if len(shared_ready) != 1 or len(shared_ready[0]["memberships"]) != len(expected_occs):
            raise ValueError(
                f"Expected 1 deduplicated request with {len(expected_occs)} memberships "
                f"for {shared_cid}, got {shared_ready}"
            )
        shared_checks.append(
            {
                "candidate_id": shared_cid,
                "canonical_track_id": shared_uuid,
                "ready_requests_count": len(shared_ready),
                "memberships": shared_ready[0]["memberships"],
            }
        )
    if any(m["year"] == 2026 for req in dryrun_plan.ready_requests for m in req["memberships"]):
        raise ValueError("2026 membership leaked into Batch 1 canonical Vertex plan")

    canonical_plan_dir = dryrun_dir / "canonical_plan"
    write_canonical_request_plan(dryrun_plan, canonical_plan_dir)

    # Validate LyricClassificationBatchItem & active-signature uniqueness in SQLite :memory:
    mem_engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(mem_engine)
    duplicate_rejected: bool | None = False if payload_validations else None
    batch_items_inserted = 0
    with Session(mem_engine) as session:
        run_row = LyricClassificationBatchRun(
            id=uuid4(),
            kind="pilot",
            state="reserved",
            model_id="gemini-2.5-flash",
            provider_model_version="gemini-2.5-flash-001",
            taxonomy_version=CONTRACT_VERSION,
            prompt_version="research-26-topics-prompt-v1",
            thinking_level="LOW",
            project_id="dryrun-project",
            location="us-central1",
            bucket_name="dryrun-bucket",
            request_count=len(payload_validations),
        )
        session.add(run_row)
        session.flush()
        for idx, pv in enumerate(payload_validations, start=1):
            c_uuid = UUID(pv["edition_id"])
            d_uuid = uuid4()
            session.add(CanonicalTrack(id=c_uuid, title=pv["candidate_id"]))
            session.add(
                LyricDocument(
                    id=d_uuid,
                    canonical_track_id=c_uuid,
                    language_code=pv["language"],
                    source="GENIUS",
                    source_version="dryrun",
                    rights_status="AUTHORIZED",
                    content_sha256=pv["text_sha256"],
                    text="synthetic-placeholder",
                    retrieved_at=datetime.now(UTC),
                )
            )
            session.add(
                LyricVertexEvaluationReservation(canonical_track_id=c_uuid, source_kind="dryrun")
            )
            session.add(
                LyricClassificationBatchItem(
                    opaque_key=uuid4(),
                    batch_run_id=run_row.id,
                    line_number=idx,
                    lyric_document_id=d_uuid,
                    canonical_track_id=c_uuid,
                    lyrics_hash=pv["text_sha256"],
                    model_id="gemini-2.5-flash",
                    taxonomy_version=CONTRACT_VERSION,
                    prompt_version="research-26-topics-prompt-v1",
                    request_sha256=pv["request_id"],
                    state="reserved",
                )
            )
            batch_items_inserted += 1
        session.flush()

        if payload_validations:
            # Attempt inserting duplicate active signature -> must fail IntegrityError
            dup_uuid = (
                shared_checks[0]["canonical_track_id"]
                if shared_checks
                else payload_validations[0]["edition_id"]
            )
            dup_pv = next(pv for pv in payload_validations if pv["edition_id"] == dup_uuid)
            dup_doc_id = session.execute(
                select(LyricDocument.id).where(LyricDocument.canonical_track_id == UUID(dup_uuid))
            ).scalar_one()
            try:
                with session.begin_nested():
                    session.add(
                        LyricClassificationBatchItem(
                            opaque_key=uuid4(),
                            batch_run_id=run_row.id,
                            line_number=999,
                            lyric_document_id=dup_doc_id,
                            canonical_track_id=UUID(dup_uuid),
                            lyrics_hash=dup_pv["text_sha256"],
                            model_id="gemini-2.5-flash",
                            taxonomy_version=CONTRACT_VERSION,
                            prompt_version="research-26-topics-prompt-v1",
                            request_sha256=dup_pv["request_id"],
                            state="reserved",
                        )
                    )
                    session.flush()
            except IntegrityError:
                duplicate_rejected = True
    mem_engine.dispose()
    if payload_validations and not duplicate_rejected:
        raise ValueError(
            "LyricClassificationBatchItem active-signature check did not reject duplicate"
        )

    # Isolated final_pipeline.prepare_vertex fail-closed check (never touching live catalog.sqlite!)
    isolated_vertex_root = dryrun_dir / "isolated_prepare_vertex"
    isolated_vertex_root.mkdir(parents=True, exist_ok=True)
    with final_pipeline.catalog(isolated_vertex_root) as iso_db:
        fp_vertex_report = final_pipeline.prepare_vertex(iso_db, isolated_vertex_root, root)
    if (
        fp_vertex_report["dispatch_allowed"]
        or fp_vertex_report["paid_calls"] != 0
        or fp_vertex_report["uploads"] != 0
    ):
        raise ValueError(f"final_pipeline.prepare_vertex failed to fail closed: {fp_vertex_report}")

    dryrun_summary = {
        "contract_version": CONTRACT_VERSION,
        "contract_manifest": contract_manifest,
        "production_fail_closed_plan_report": prod_plan.report,
        "isolated_dedup_dryrun_plan_report": dryrun_plan.report,
        "shared_track_dedup_checks": shared_checks,
        "lyric_batch_item_schema_check": {
            "inserted_unique_items": batch_items_inserted,
            "duplicate_active_signature_rejected": duplicate_rejected,
        },
        "final_pipeline_prepare_vertex_fail_closed": {
            "ready": fp_vertex_report["ready"],
            "dispatch_allowed": fp_vertex_report["dispatch_allowed"],
            "paid_calls": fp_vertex_report["paid_calls"],
            "uploads": fp_vertex_report["uploads"],
            "prepared_songs": fp_vertex_report["prepared_songs"],
        },
        "payload_validations": payload_validations,
    }
    _write_json(dryrun_dir / "dryrun_summary.json", dryrun_summary)
    return dryrun_summary


def _verify_catalog_post_import(
    conn: sqlite3.Connection,
    config: BatchRunConfig,
    r1_result: dict[str, Any],
    r2_result: dict[str, Any],
    *,
    _runtime_cache: RuntimeCache | None = None,
) -> dict[str, Any]:
    root = config.project_root.resolve()
    r2_blocked = r2_result.get("blocked_tracks") or []
    r2_blocked_ids = {b["candidate_id"] for b in r2_blocked}
    validated_cids = [
        cid for cid in r1_result["distinct_candidate_ids"] if cid not in r2_blocked_ids
    ]
    genius_run_id = r2_result.get("genius_staging_run_id")

    songs_post: dict[str, tuple[str, str | None]] = {}
    blocked_cids = [b["candidate_id"] for b in r2_blocked]
    all_check_cids = list(dict.fromkeys([*validated_cids, *blocked_cids]))
    for offset in range(0, len(all_check_cids), 900):
        chunk = all_check_cids[offset : offset + 900]
        ph = ",".join("?" for _ in chunk)
        for cid_val, payload_raw, res_raw in conn.execute(
            f"SELECT id, payload, result FROM songs WHERE id IN ({ph})", chunk
        ).fetchall():
            songs_post[cid_val] = (payload_raw, res_raw)

    passed_batch1: list[str] = []
    for cid in validated_cids:
        row = songs_post.get(cid)
        if row is None or not row[1]:
            raise ValueError(f"Missing song/result after import for {cid}")
        payload_obj = json.loads(row[0])
        res_obj = json.loads(row[1])
        cache_key = (cid, str(res_obj.get("text_sha256") or ""))
        if _runtime_cache is not None and cache_key in _runtime_cache:
            sr_c, body_c, aud_c, _ = _runtime_cache[cache_key]
            val = final_pipeline.validate_text(
                payload_obj, res_obj, root, preloaded=(sr_c, body_c, aud_c)
            )
        else:
            val = final_pipeline.validate_text(payload_obj, res_obj, root)
        if val["automated_overall"] != "passed":
            raise ValueError(f"Post-import validate_text failed for {cid}: {val}")
        passed_batch1.append(cid)

    blocked_confirmed = 0
    for b in r2_blocked:
        cid = b["candidate_id"]
        row = songs_post.get(cid)
        if b.get("reason") == "catalog_result_missing_or_null":
            if row is not None and row[1] is not None:
                raise ValueError(
                    f"Blocked NULL-result track {cid} must NEVER be written to catalog.sqlite!"
                )
        elif row is not None and row[1] is not None and genius_run_id:
            res_obj = json.loads(row[1])
            if (res_obj.get("staging_reference") or {}).get("run_id") == genius_run_id:
                raise ValueError(
                    f"Blocked track {cid} must NEVER point to staging run {genius_run_id}!"
                )
        blocked_confirmed += 1

    agy_passed: list[str] = []
    agy_blocked_still_null: list[str] = []
    if r2_result.get("agy_handoff"):
        for item in r2_result["agy_handoff"]["passed_items"]:
            cid = item["candidate_id"]
            row = conn.execute("SELECT payload, result FROM songs WHERE id=?", (cid,)).fetchone()
            if row is None or not row[1]:
                raise ValueError(f"Missing AGY passed song/result after import for {cid}")
            val = final_pipeline.validate_text(json.loads(row[0]), json.loads(row[1]), root)
            if val["automated_overall"] != "passed":
                raise ValueError(f"Post-import validate_text failed for AGY {cid}: {val}")
            agy_passed.append(cid)
        for item in r2_result["agy_handoff"]["blocked_items"]:
            cid = item["candidate_id"]
            row = conn.execute("SELECT result FROM songs WHERE id=?", (cid,)).fetchone()
            if row is not None and row[0] is not None:
                raise ValueError(f"Blocked AGY item {cid} must NEVER be written to catalog.sqlite!")
            agy_blocked_still_null.append(cid)

    return {
        "batch1_validated_after_import": len(passed_batch1),
        "batch_blocked_confirmed_not_imported": blocked_confirmed,
        "agy_passed_validated_after_import": len(agy_passed),
        "agy_blocked_confirmed_null": len(agy_blocked_still_null),
    }


def run_r4_staging_and_incorporation(
    config: BatchRunConfig,
    r1_result: dict[str, Any],
    r2_result: dict[str, Any],
    r3_result: dict[str, Any],
    *,
    _runtime_cache: RuntimeCache | None = None,
) -> dict[str, Any]:
    """Run Vertex schema dry-run, isolated staging test, and optional single-writer apply."""
    root = config.project_root.resolve()
    dryrun_summary = _run_vertex_schema_and_dedup_dryrun(
        config, r1_result, r2_result, r3_result, _runtime_cache=_runtime_cache
    )

    live_catalog_path = config.catalog_dir / "catalog.sqlite"
    staging_catalog_path = config.output_dir / "staging" / "catalog-staging-test.sqlite"
    _snapshot_sqlite_ro(live_catalog_path, staging_catalog_path)

    genius_db_path = Path(r2_result["genius_staging_db"])
    genius_run_id = r2_result["genius_staging_run_id"]
    agy_info = r2_result.get("agy_handoff")
    agy_db_path = Path(agy_info["importable_staging_db"]) if agy_info else None
    agy_run_id = agy_info["importable_run_id"] if agy_info else None

    # 1. Isolated staging test (Pass 1 + Pass 2 idempotency)
    with closing(sqlite3.connect(staging_catalog_path)) as st_db:
        st_db.row_factory = sqlite3.Row
        st_before = _catalog_counts(st_db)
        st_pass1_genius = final_pipeline.import_staging(st_db, genius_db_path, genius_run_id, root)
        st_pass1_agy = (
            final_pipeline.import_staging(st_db, agy_db_path, agy_run_id, root)
            if agy_db_path is not None and agy_run_id is not None
            else 0
        )
        st_after_pass1 = _catalog_counts(st_db)
        st_verify = _verify_catalog_post_import(
            st_db, config, r1_result, r2_result, _runtime_cache=_runtime_cache
        )

        st_pass2_genius = final_pipeline.import_staging(st_db, genius_db_path, genius_run_id, root)
        st_pass2_agy = (
            final_pipeline.import_staging(st_db, agy_db_path, agy_run_id, root)
            if agy_db_path is not None and agy_run_id is not None
            else 0
        )
        st_after_pass2 = _catalog_counts(st_db)

    if st_pass2_genius != 0 or st_pass2_agy != 0 or st_after_pass2 != st_after_pass1:
        raise ValueError("Isolated staging catalog failed second-pass idempotency check")
    if st_after_pass1["automatic_prepared"] != st_before["automatic_prepared"]:
        raise ValueError("Isolated staging unexpectedly mutated automatic_prepared")

    isolated_staging_result = {
        "staging_catalog_path": str(staging_catalog_path),
        "counts_before": st_before,
        "pass1_imported_genius": st_pass1_genius,
        "pass1_imported_agy": st_pass1_agy,
        "pass1_imported_total": st_pass1_genius + st_pass1_agy,
        "counts_after_pass1": st_after_pass1,
        "post_import_verification": st_verify,
        "pass2_imported_genius": st_pass2_genius,
        "pass2_imported_agy": st_pass2_agy,
        "pass2_imported_total": st_pass2_genius + st_pass2_agy,
        "counts_after_pass2": st_after_pass2,
        "idempotency_verified": True,
    }

    # 2. Live single-writer incorporation ONLY when apply_catalog=True and isolated staging passed
    live_result: dict[str, Any]
    if not config.apply_catalog:
        with closing(_ro_sqlite(live_catalog_path)) as ro_db:
            live_before = _catalog_counts(ro_db)
        live_result = {
            "applied": False,
            "mode": "staging_only_dryrun",
            "counts_before": live_before,
            "pass1_imported_genius": 0,
            "pass1_imported_agy": 0,
            "pass1_imported_total": 0,
            "counts_after_pass1": live_before,
            "pass2_imported_genius": 0,
            "pass2_imported_agy": 0,
            "pass2_imported_total": 0,
            "counts_after_pass2": live_before,
            "idempotency_verified": False,
        }
    else:
        with final_pipeline.catalog(config.catalog_dir) as db:
            live_before = _catalog_counts(db)
            pass1_genius = final_pipeline.import_staging(db, genius_db_path, genius_run_id, root)
            pass1_agy = (
                final_pipeline.import_staging(db, agy_db_path, agy_run_id, root)
                if agy_db_path is not None and agy_run_id is not None
                else 0
            )
            live_after_pass1 = _catalog_counts(db)
            live_verify = _verify_catalog_post_import(
                db, config, r1_result, r2_result, _runtime_cache=_runtime_cache
            )

            pass2_genius = final_pipeline.import_staging(db, genius_db_path, genius_run_id, root)
            pass2_agy = (
                final_pipeline.import_staging(db, agy_db_path, agy_run_id, root)
                if agy_db_path is not None and agy_run_id is not None
                else 0
            )
            live_after_pass2 = _catalog_counts(db)

        if pass2_genius != 0 or pass2_agy != 0 or live_after_pass2 != live_after_pass1:
            raise ValueError("Live catalog.sqlite failed second-pass idempotency check!")
        if live_after_pass1["automatic_prepared"] != live_before["automatic_prepared"]:
            raise ValueError("Live catalog.sqlite unexpectedly mutated automatic_prepared!")

        live_result = {
            "applied": True,
            "mode": "single_writer_msvcrt_lock",
            "catalog_path": str(live_catalog_path),
            "counts_before": live_before,
            "pass1_imported_genius": pass1_genius,
            "pass1_imported_agy": pass1_agy,
            "pass1_imported_total": pass1_genius + pass1_agy,
            "counts_after_pass1": live_after_pass1,
            "post_import_verification": live_verify,
            "pass2_imported_genius": pass2_genius,
            "pass2_imported_agy": pass2_agy,
            "pass2_imported_total": pass2_genius + pass2_agy,
            "counts_after_pass2": live_after_pass2,
            "idempotency_verified": True,
        }

    return {
        "vertex_schema_dryrun": dryrun_summary,
        "isolated_staging": isolated_staging_result,
        "live_catalog_incorporation": live_result,
    }


# ---------------------------------------------------------------------------
# Stage R5: Receipts, Manifest, Checkpoint & SHA256SUMS
# ---------------------------------------------------------------------------


def _build_blocked_by_reason(
    r1_result: dict[str, Any],
    r2_result: dict[str, Any],
    r3_result: dict[str, Any],
) -> dict[str, Any]:
    pg_audit = r2_result["pg_read_only_audit"]
    rr_counts = r3_result["revision_registry_counts"]
    agy_handoff = r2_result.get("agy_handoff") or {}
    agy_blocked = agy_handoff.get("blocked_items") or []
    agy_conflicts = agy_handoff.get("conflict_items") or []
    agy_unresolved = agy_handoff.get("unresolved_items") or []
    r2_blocked = r2_result.get("blocked_tracks") or []

    validated_cids = {t["candidate_id"] for t in r3_result["batch1_tracks"]}
    validated_positions_count = sum(
        1 for pos in r1_result["positions"] if pos["v10_candidate_id"] in validated_cids
    )

    edition_unverified_tracks = [
        {
            "candidate_id": t["candidate_id"],
            "title": t["title"],
            "source": t["source"],
            "recording_version_binding": t["recording_version_binding"],
            "edition_flags": t["edition_flags"],
        }
        for t in r3_result["batch1_tracks"]
    ]
    te_bote_cid = "SPOTIFY:3V8UKqhEK5zBkBb6d6ub8i"
    flagged_special_track = (
        f"{te_bote_cid} (CO/2018 #3 Te Boté - Remix, LRCLIB 418.0s)"
        if te_bote_cid in validated_cids
        else None
    )
    flagged_special_tracks = [
        t["candidate_id"]
        for t in r3_result["batch1_tracks"]
        if len(t.get("edition_flags", [])) > 1
    ]

    result: dict[str, Any] = {
        "vertex_missing_rights_and_adjudication": {
            "count_positions": validated_positions_count,
            "count_distinct_tracks": len(edition_unverified_tracks),
            "reason": (
                "Fail-closed ClassificationGate: no item-level rights_grants "
                "or ClassificationAdjudication"
            ),
            "missing_tables_or_fields": {
                "pg_55433.alembic_version": pg_audit.get("alembic_version"),
                "pg_55433.rights_profiles": pg_audit.get("rights_profiles_count", 0),
                "pg_55433.rights_grants": pg_audit.get("rights_grants_count", 0),
                "pg_55433.classification_adjudication_table_exists": pg_audit.get(
                    "classification_adjudication_table_exists", False
                ),
                "pg_55433.platform_items": pg_audit.get("platform_items_count", 0),
                "institutional_context_only": INSTITUTIONAL_CONTEXT_REF,
            },
            "missing_permission": (
                "Explicit item-level rights_grants + ClassificationAdjudication "
                "(official_transcription or human_audio_verification with https evidence)"
            ),
        },
        "edition_audio_binding_unverified": {
            "count_distinct_tracks": len(edition_unverified_tracks),
            "flagged_special_track": flagged_special_track,
            "flagged_special_tracks": flagged_special_tracks,
            "missing_fields": {
                "pg_55433.canonical_tracks.duration_ms": (
                    f"None (for all {len(edition_unverified_tracks)} validated batch tracks)"
                ),
                "revision_registry_sqlite.recordings": rr_counts.get("recordings", 0),
                "revision_registry_sqlite.textual_editions": rr_counts.get("textual_editions", 0),
                "revision_registry_sqlite.edition_recording_links": rr_counts.get(
                    "edition_recording_links", 0
                ),
                "recording_version_binding": "not_established_by_lyrics_source",
            },
            "tracks": edition_unverified_tracks,
        },
        "agy_handoff_v3_strict_identity_or_edition_blocked": {
            "count_distinct_tracks": len(agy_blocked),
            "reason": (
                "Failed strict automated_validation v3-strict / identities_compatible / "
                "audit_saved_result or unsupported handoff source checks; "
                "held out of catalog.sqlite"
            ),
            "items": [
                {
                    "candidate_id": item.get("candidate_id"),
                    "reason": item.get("reason"),
                    "source": item.get("source"),
                    "certified_positions": item.get("certified_positions", []),
                    "lrclib_id": item.get("lrclib_id"),
                    "provider_identity_reasons": item.get("provider_identity_reasons", []),
                    "blocking_identity_flags": item.get("blocking_identity_flags", []),
                }
                for item in agy_blocked
            ],
        },
        "agy_handoff_lrclib_multi_edition_conflicts": {
            "count_distinct_tracks": len(agy_conflicts),
            "reason": (
                "Multiple LRCLIB lyric text variants returned; held out pending "
                "edition/audio adjudication (0 catalog writes)"
            ),
            "items": agy_conflicts,
        },
        "agy_handoff_unresolved": {
            "count_distinct_tracks": len(agy_unresolved),
            "reason": "Unresolved or rejected LRCLIB lookup in AGY handoff (0 catalog writes)",
            "items": agy_unresolved,
        },
    }

    r2_reason_descriptions = {
        "catalog_result_missing_or_null": (
            "catalog.sqlite songs.result is NULL or row missing; no local verified lyric text",
            "catalog.sqlite songs.result",
        ),
        "cached_text_or_validation_unavailable": (
            "Local cached text file or immutable staging reference missing/unreadable",
            "local staging blob or cached text_path",
        ),
        "lrclib_identity_or_completeness_validation_failed": (
            "Cached LRCLIB text failed strict v3-strict identity/completeness checks",
            "exact LRCLIB edition/identity proof",
        ),
        "genius_source_chain_unresolved": (
            "Cached GENIUS entry has unresolved source_chain status",
            "source_chain verification / raw HTTP evidence",
        ),
        "genius_raw_evidence_unresolved": (
            "Offline GENIUS re-extraction from cached http_evidence HTML failed",
            "valid cached GENIUS HTML http_evidence",
        ),
        "genius_reextract_validation_pending_or_failed": (
            "Re-extracted GENIUS text failed in-memory validate_text(); never staged/imported",
            "passing v3-strict / v6 automated validation",
        ),
        "suspended_lyric_source": (
            "Lyric source is suspended under repository policy "
            "(config/lyrics_identity_quarantine.json)",
            "replacement text from an authorized active source",
        ),
        "unrecognized_cached_lyric_source": (
            "Cached lyric source is not an authorized active source for certified batch import",
            "authorized source replacement (LRCLIB / GENIUS)",
        ),
    }
    r2_grouped: dict[str, list[dict[str, Any]]] = {}
    for b in r2_blocked:
        r2_grouped.setdefault(str(b.get("reason") or "unknown_r2_blocker"), []).append(b)
    for reason_key, items in sorted(r2_grouped.items()):
        desc, missing_req = r2_reason_descriptions.get(
            reason_key,
            (f"Blocked during R2 provenance/validation ({reason_key})", reason_key),
        )
        result[reason_key] = {
            "count_distinct_tracks": len(items),
            "count_positions": sum(len(item.get("positions", [])) for item in items),
            "reason": desc,
            "missing_file_field_or_permission": missing_req,
            "items": items,
        }

    return result


def _emit_sha256sums(output_dir: Path) -> Path:
    all_files = sorted(
        p for p in output_dir.rglob("*") if p.is_file() and p.name != "SHA256SUMS.txt"
    )
    lines = []
    for path in all_files:
        rel = str(path.relative_to(output_dir)).replace("\\", "/")
        lines.append(f"{sha256_file(path)}  {rel}")
    sha_path = output_dir / "SHA256SUMS.txt"
    sha_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return sha_path


def run_r5_emit_receipts(
    config: BatchRunConfig,
    r1_result: dict[str, Any],
    r2_result: dict[str, Any],
    r3_result: dict[str, Any],
    r4_result: dict[str, Any],
) -> dict[str, Any]:
    """Emit R1-R4 receipts, manifest.json, CHECKPOINT.md, and SHA256SUMS.txt."""
    out = config.output_dir
    out.mkdir(parents=True, exist_ok=True)
    post_digests = _input_digests(config)
    if post_digests != r1_result["pre_run_input_sha256"]:
        raise ValueError("Canonical input SHA-256 changed during run!")

    r1_path = out / "r1_discovery_receipt.json"
    r2_r3_path = out / "r2_r3_validation_receipt.json"
    r4_path = out / "r4_staging_and_vertex_receipt.json"

    _write_json(r1_path, r1_result)
    _write_json(
        r2_r3_path,
        {
            "r2_provenance_and_staging": r2_result,
            "r3_validation_and_gate": r3_result,
        },
    )
    _write_json(r4_path, r4_result)

    live_inc = r4_result["live_catalog_incorporation"]
    iso_stg = r4_result["isolated_staging"]
    dryrun_sum = r4_result["vertex_schema_dryrun"]
    agy_info = r2_result.get("agy_handoff") or {}
    agy_passed = int(agy_info.get("passed_count", 0))
    agy_passed_positions = sum(
        len(item.get("certified_positions", [])) for item in agy_info.get("passed_items", [])
    )

    validated_cids = {t["candidate_id"] for t in r3_result["batch1_tracks"]}
    validated_positions_count = sum(
        1 for pos in r1_result["positions"] if pos["v10_candidate_id"] in validated_cids
    )
    positions_screened = int(r1_result["positions_count"])
    positions_blocked = positions_screened - validated_positions_count
    batch_blocked_tracks = r2_result.get("blocked_tracks") or []

    blocked_by_reason = _build_blocked_by_reason(r1_result, r2_result, r3_result)
    receipt_paths = {
        "r1_discovery_receipt": str(r1_path),
        "r2_r3_validation_receipt": str(r2_r3_path),
        "r4_staging_and_vertex_receipt": str(r4_path),
        "genius_reverified_staging_db": r2_result["genius_staging_db"],
        "agy_handoff_eval_db": agy_info.get("eval_staging_db"),
        "agy_handoff_staging_db": agy_info.get("importable_staging_db"),
        "isolated_catalog_staging_db": iso_stg["staging_catalog_path"],
        "vertex_dryrun_summary": str(
            out / "staging" / "vertex_schema_dryrun" / "dryrun_summary.json"
        ),
        "vertex_dryrun_canonical_plan": str(
            out / "staging" / "vertex_schema_dryrun" / "canonical_plan" / "report.json"
        ),
        "checkpoint_md": str(out / "CHECKPOINT.md"),
        "sha256sums_txt": str(out / "SHA256SUMS.txt"),
    }

    manifest: dict[str, Any] = {
        "schema_version": "certified-batch-manifest-v1",
        "batch_id": config.batch_id,
        "generated_at_utc": utc_now_iso(),
        "network_calls_made": 0,
        "dispatch_allowed": False,
        "vertex_calls_made": 0,
        "cost_usd": 0.0,
        "positions_admitted": validated_positions_count,
        "positions_screened": positions_screened,
        "positions_blocked": positions_blocked,
        "agy_handoff_positions_admitted_2018_2025": agy_passed_positions,
        "distinct_tracks": len(validated_cids) + agy_passed,
        "batch1_distinct_tracks": r1_result["distinct_tracks_count"],
        "batch_distinct_tracks_validated": len(validated_cids),
        "batch_distinct_tracks_blocked": len(batch_blocked_tracks),
        "agy_distinct_tracks_evaluated": int(agy_info.get("actionable_count", 0)),
        "agy_distinct_tracks_admitted": agy_passed,
        "agy_distinct_tracks_blocked": int(agy_info.get("blocked_count", 0)),
        "lyrics_reused": r2_result["lrclib_reused_count"]
        + r2_result.get("genius_reused_in_place_count", 0),
        "lyrics_reused_lrclib": r2_result["lrclib_reused_count"],
        "lyrics_reused_genius_in_place": r2_result.get("genius_reused_in_place_count", 0),
        "lyrics_reused_provenance_links": len(r2_result["historical_provenance_crossref"]),
        "lyrics_newly_imported": live_inc["pass1_imported_total"],
        "lyrics_newly_imported_genius_upgrades": live_inc["pass1_imported_genius"],
        "lyrics_newly_imported_agy_new": live_inc["pass1_imported_agy"],
        "lyrics_validated": r3_result["total_automated_passed"],
        "lyrics_validated_batch1": r3_result["batch1_automated_passed"],
        "lyrics_validated_agy": r3_result["agy_automated_passed"],
        "vertex_ready": 0,
        "quarantined_hits": r3_result["quarantine_hits"],
        "suspended_source_hits": r3_result["suspended_source_hits"],
        "year_2026_positions_in_batch": r1_result["year_2026_positions_in_batch"],
        "tophit_ru_2025_rows": r1_result["tophit_ru_2025_rows_in_quota_catalog"],
        "batch1_tracks_2026_segregated_memberships": r1_result[
            "batch_tracks_2026_segregated_memberships"
        ],
        "agy_tracks_2026_segregated_memberships": agy_info.get("segregated_2026_memberships", {}),
        "isolated_staging_catalog_counts": {
            "before": iso_stg["counts_before"],
            "after_pass1": iso_stg["counts_after_pass1"],
            "pass1_imported": iso_stg["pass1_imported_total"],
            "pass2_imported": iso_stg["pass2_imported_total"],
            "after_pass2": iso_stg["counts_after_pass2"],
            "idempotency_verified": iso_stg["idempotency_verified"],
        },
        "live_catalog_incorporation": live_inc,
        "automatic_prepared_divergences_for_m5": r2_result["automatic_prepared_divergences"],
        "blocked_by_reason": blocked_by_reason,
        "canonical_inputs_sha256_pre_run": r1_result["pre_run_input_sha256"],
        "canonical_inputs_sha256_post_run": post_digests,
        "receipt_paths": receipt_paths,
        "institutional_context_only": INSTITUTIONAL_CONTEXT_REF,
    }
    manifest_path = out / "manifest.json"
    _write_json(manifest_path, manifest)

    counts_by_cell = r1_result.get("counts_by_cell", {})
    if len(counts_by_cell) <= 8:
        cells_summary = ", ".join(f"`{cell}` [{cnt}]" for cell, cnt in counts_by_cell.items())
    else:
        cells_summary = f"{len(counts_by_cell)} cells"
    quotas_str = f"`{r1_result.get('ordered_quotas', [])}`" if len(counts_by_cell) <= 8 else ""
    cell_detail = (
        f" ({cells_summary}; quotas {quotas_str})" if quotas_str else f" ({cells_summary})"
    )

    seg_2026_ids = sorted(
        set(r1_result.get("batch_tracks_2026_segregated_memberships", {}))
        | set(agy_info.get("segregated_2026_memberships", {}))
    )
    seg_2026_str = (
        ", ".join(f"`{cid.split(':', 1)[-1]}`" for cid in seg_2026_ids) if seg_2026_ids else "none"
    )

    dedup_report = dryrun_sum.get("isolated_dedup_dryrun_plan_report", {})
    shared_checks = dryrun_sum.get("shared_track_dedup_checks", [])
    shared_str = (
        ", ".join(f"`{chk['candidate_id']}`" for chk in shared_checks) if shared_checks else "none"
    )
    auto_div_count = len(r2_result.get("automatic_prepared_divergences", []))
    pg_audit = r2_result["pg_read_only_audit"]
    rr_counts = r3_result["revision_registry_counts"]
    flagged_special = blocked_by_reason["edition_audio_binding_unverified"].get(
        "flagged_special_track"
    )
    special_note = f", including `{flagged_special}`" if flagged_special else ""

    mode_str = "single_writer_applied" if live_inc["applied"] else "staging_only_dryrun"
    checkpoint_lines = [
        f"# CHECKPOINT — {config.batch_id}",
        "",
        f"- **Generated (UTC)**: `{manifest['generated_at_utc']}`",
        f"- **Mode**: `{mode_str}`",
        "- **Network calls**: `0` | **Vertex calls**: `0` | **Cost USD**: `0.0` "
        "| **Dispatch allowed**: `false`",
        "",
        "## Separated Counts (R5)",
        f"- `positions_admitted` (screened `{positions_screened}`, blocked `{positions_blocked}`): "
        f"`{manifest['positions_admitted']}`{cell_detail}",
    ]
    if agy_info:
        agy_passed_ids = ", ".join(
            f"`{item['candidate_id']}`" for item in agy_info.get("passed_items", [])
        ) or "none"
        checkpoint_lines.append(
            f"- `agy_handoff_positions_admitted_2018_2025` ({agy_passed_ids}): "
            f"`{agy_passed_positions}`"
        )
    else:
        checkpoint_lines.append(
            "- `agy_handoff_positions_admitted_2018_2025` (AGY handoff not configured): `0`"
        )
    checkpoint_lines.extend(
        [
            f"- `distinct_tracks` (admitted/validated): `{manifest['distinct_tracks']}` "
            f"(`{manifest['batch_distinct_tracks_validated']}` validated batch + "
            f"`{agy_passed}` AGY; `{manifest['batch_distinct_tracks_blocked']}` blocked in R2)",
            f"- `lyrics_reused`: `{manifest['lyrics_reused']}` (LRCLIB verified in place; "
            f"`{manifest['lyrics_reused_provenance_links']}` historical provenance cross-refs "
            "recorded separately)",
            f"- `lyrics_newly_imported`: `{manifest['lyrics_newly_imported']}` "
            f"(`{manifest['lyrics_newly_imported_genius_upgrades']}` Genius header-fix upgrades + "
            f"`{manifest['lyrics_newly_imported_agy_new']}` AGY new LRCLIB)",
            f"- `lyrics_validated`: `{manifest['lyrics_validated']}` "
            f"(`{manifest['lyrics_validated_batch1']}` batch + "
            f"`{manifest['lyrics_validated_agy']}` AGY)",
            f"- `vertex_ready`: `{manifest['vertex_ready']}` "
            "(fail-closed; `dispatch_allowed=false`)",
            f"- `isolated_staging_pass1_imported`: `{iso_stg['pass1_imported_total']}` | "
            f"`isolated_staging_pass2_imported`: `{iso_stg['pass2_imported_total']}`",
            f"- `live_catalog_pass1_imported`: `{live_inc['pass1_imported_total']}` | "
            f"`live_catalog_pass2_imported`: `{live_inc['pass2_imported_total']}`",
            "",
            "## Decisions Made",
            f"- Verified `{positions_screened}` screened positions across `{len(counts_by_cell)}` "
            f"cell(s) (`{r1_result['distinct_tracks_count']}` distinct tracks) strictly read-only "
            f"(`?mode=ro`); kept `2026` memberships ({seg_2026_str}) and TopHit `RU/2025` "
            f"(`{r1_result['tophit_ru_2025_rows_in_quota_catalog']}` rows) strictly segregated.",
            f"- Reused `{manifest['lyrics_reused']}` LRCLIB track(s) and re-extracted "
            f"`{r2_result['genius_reverified_count']}` GENIUS track(s) offline from cached HTML "
            f"(`extract_html` / `genius_lyric_container_text`); routed "
            f"`{len(batch_blocked_tracks)}` non-passing track(s) into `blocked_by_reason` "
            "without staging or importing them.",
        ]
    )
    if agy_info:
        agy_pass_str = (
            ", ".join(f"`{x['candidate_id']}`" for x in agy_info.get("passed_items", [])) or "none"
        )
        agy_blk_str = (
            ", ".join(f"`{x['candidate_id']}`" for x in agy_info.get("blocked_items", [])) or "none"
        )
        checkpoint_lines.append(
            f"- Evaluated `{agy_info.get('actionable_count', 0)}` actionable AGY handoff item(s) "
            f"via `v3-strict` (admitted {agy_pass_str}; blocked {agy_blk_str}; "
            f"`{agy_info.get('conflicts_count', 0)}` conflict(s) and "
            f"`{agy_info.get('unresolved_count', 0)}` unresolved item(s) held in triage)."
        )
    checkpoint_lines.extend(
        [
            f"- Proved `research-26-topics-v1`, `LyricClassificationBatchItem`, `vertex_payload`, "
            f"and `{dedup_report.get('target_positions', 0)} -> "
            f"{dedup_report.get('canonical_identities_reconciled', 0)}` canonical deduplication "
            f"(shared tracks: {shared_str}) in isolated dry-run while keeping production "
            f"`ClassificationGate` fail-closed (`0` Vertex calls, `{INSTITUTIONAL_CONTEXT_REF}` "
            "institutional context only).",
            f"- Left `automatic_prepared` untouched in `catalog.sqlite`; documented "
            f"`{auto_div_count}` `text_hash` divergence(s) in `manifest.json` "
            "for M5 reconciliation.",
            "",
            "## Blockers",
            f"- `rights_profiles={pg_audit.get('rights_profiles_count', 0)}`, "
            f"`rights_grants={pg_audit.get('rights_grants_count', 0)}`, "
            "`classification_adjudication="
            f"{1 if pg_audit.get('classification_adjudication_table_exists') else 0}` "
            f"(PG `55433` Alembic `{pg_audit.get('alembic_version')}`), "
            "`canonical_tracks.duration_ms=None`, "
            f"`revision-registry.sqlite recordings={rr_counts.get('recordings', 0)}` "
            f"(`recording_version_binding=not_established_by_lyrics_source`{special_note}).",
        ]
    )
    for b_reason, b_items in sorted(
        {
            str(b.get("reason") or "unknown_r2_blocker"): [
                x for x in batch_blocked_tracks if x.get("reason") == b.get("reason")
            ]
            for b in batch_blocked_tracks
        }.items()
    ):
        sample_ids = ", ".join(f"`{x['candidate_id']}`" for x in b_items[:5])
        more = f" (+{len(b_items) - 5} more)" if len(b_items) > 5 else ""
        checkpoint_lines.append(f"- `{b_reason}` (`{len(b_items)}` track(s)): {sample_ids}{more}.")
    if agy_info.get("blocked_items"):
        agy_blk_list = ", ".join(f"`{x['candidate_id']}`" for x in agy_info["blocked_items"][:5])
        checkpoint_lines.append(
            f"- `{len(agy_info['blocked_items'])}` AGY item(s) blocked ({agy_blk_list})."
        )
    if agy_info.get("conflict_items"):
        checkpoint_lines.append(
            f"- `{len(agy_info['conflict_items'])}` AGY LRCLIB multi-edition conflict(s) "
            "awaiting adjudication."
        )
    if agy_info.get("unresolved_items"):
        checkpoint_lines.append(
            f"- `{len(agy_info['unresolved_items'])}` AGY unresolved item(s) awaiting lookup."
        )

    checkpoint_lines.extend(["", "## Exact Receipt Paths"])
    for label, rpath in sorted(receipt_paths.items()):
        checkpoint_lines.append(f"- `{label}`: `{rpath}`")

    if not live_inc["applied"]:
        cell_flags = " ".join(f"--cell {cell}" for cell in counts_by_cell)
        next_cmd = (
            "uv run python scripts/run_certified_batch.py "
            f"--batch-id {config.batch_id} "
            f"--output-dir {config.output_dir} "
            f"{cell_flags} --apply-catalog"
        ).strip()
        next_desc = (
            f"Apply verified staging results for `{config.batch_id}` via single-writer "
            "`msvcrt` lock after reviewing `manifest.json`:"
        )
    else:
        next_cmd = (
            "uv run python scripts/run_certified_batch.py "
            "--batch-id batch-02c-agy-lrclib-conflicts-and-zenodo-tr-reconciliation "
            "--cells-preset m2-reconciliation "
            "--output-dir outputs/batch-02c-agy-lrclib-conflicts-and-zenodo-tr-reconciliation"
        )
        next_desc = (
            "Emit/verify read-only reconciliation receipts or proceed to the next "
            "non-overlapping certified/core batch:"
        )

    checkpoint_lines.extend(
        [
            f"- `manifest_json`: `{manifest_path}`",
            "",
            "## Concrete Next Executable Action",
            next_desc,
            "```powershell",
            next_cmd,
            "```",
            "",
        ]
    )
    (out / "CHECKPOINT.md").write_text("\n".join(checkpoint_lines), encoding="utf-8")
    _emit_sha256sums(out)
    return manifest


def run_certified_batch(config: BatchRunConfig) -> dict[str, Any]:
    """Execute R1 -> R5 end-to-end for a certified batch configuration."""
    runtime_cache: dict[
        tuple[str, str], tuple[dict[str, Any], str, dict[str, Any], dict[str, Any]]
    ] = {}
    r1 = run_r1_discover(config)
    r2 = run_r2_provenance_and_staging(config, r1, _runtime_cache=runtime_cache)
    r3 = run_r3_validation_and_gate(config, r1, r2, _runtime_cache=runtime_cache)
    r4 = run_r4_staging_and_incorporation(config, r1, r2, r3, _runtime_cache=runtime_cache)
    manifest = run_r5_emit_receipts(config, r1, r2, r3, r4)
    return manifest


def parse_cell_specs(values: Iterable[str]) -> tuple[CellSpec, ...]:
    cells: list[CellSpec] = []
    for raw in values:
        country, year_str = raw.strip().split("/", 1)
        cells.append(CellSpec(country.upper(), int(year_str)))
    return tuple(cells)


# ---------------------------------------------------------------------------
# M2 Read-Only Reconciliation Batch (Batch 02C)
# ---------------------------------------------------------------------------


def _load_jsonl_rows(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _position_key(pos: dict[str, Any]) -> tuple[str, int, int]:
    rank_val = pos["rank"] if "rank" in pos else pos["position"]
    return (str(pos["country_code"]), int(pos["year"]), int(rank_val))


def _query_catalog_song_state(
    cat_conn: sqlite3.Connection,
    candidate_id: str,
    baseline_ledger_id: int,
    *,
    has_rep_ledger: bool,
) -> dict[str, Any]:
    row = cat_conn.execute(
        "SELECT payload, result, attempts FROM songs WHERE id=?", (candidate_id,)
    ).fetchone()
    if row is None:
        state: dict[str, Any] = {
            "in_catalog_songs": False,
            "has_result": False,
            "attempts": 0,
            "result_status": None,
            "result_source": None,
            "result_text_sha256": None,
            "result_staging_run_id": None,
        }
    else:
        res_obj = json.loads(row[1]) if row[1] else None
        state = {
            "in_catalog_songs": True,
            "has_result": res_obj is not None,
            "attempts": int(row[2] or 0),
            "result_status": res_obj.get("status") if isinstance(res_obj, dict) else None,
            "result_source": res_obj.get("source") if isinstance(res_obj, dict) else None,
            "result_text_sha256": (
                res_obj.get("text_sha256") if isinstance(res_obj, dict) else None
            ),
            "result_staging_run_id": (
                (res_obj.get("staging_reference") or {}).get("run_id")
                if isinstance(res_obj, dict)
                else None
            ),
        }

    if has_rep_ledger:
        gt_rows = cat_conn.execute(
            "SELECT id, replaced_at, new_text_sha256, reason FROM replacement_ledger "
            "WHERE song_id=? AND id > ? ORDER BY id",
            (candidate_id, baseline_ledger_id),
        ).fetchall()
        pre_ids = [
            int(r[0])
            for r in cat_conn.execute(
                "SELECT id FROM replacement_ledger WHERE song_id=? AND id <= ? ORDER BY id",
                (candidate_id, baseline_ledger_id),
            ).fetchall()
        ]
        state["rep_ledger_gt_baseline_count"] = len(gt_rows)
        state["rep_ledger_gt_baseline_ids"] = [int(r[0]) for r in gt_rows]
        state["rep_ledger_pre_baseline_ids"] = pre_ids
    else:
        state["rep_ledger_gt_baseline_count"] = 0
        state["rep_ledger_gt_baseline_ids"] = []
        state["rep_ledger_pre_baseline_ids"] = []
    return state


def emit_m2_reconciliation_batch(
    project_root: Path,
    *,
    batch_id: str = "batch-02c-agy-lrclib-conflicts-and-zenodo-tr-reconciliation",
    output_dir: Path | None = None,
    overlay_v2_path: Path | None = None,
    quota_catalog_path: Path | None = None,
    catalog_db_path: Path | None = None,
    provenance_jsonl_path: Path | None = None,
    quarantine_path: Path | None = None,
    review_evidence_path: Path | None = None,
    revision_registry_path: Path | None = None,
    agy_handoff_path: Path | None = None,
    batch_01_dir: Path | None = None,
    batch_02a_dir: Path | None = None,
    batch_02b_dir: Path | None = None,
    database_url: str | None = None,
) -> dict[str, Any]:
    """Emit read-only M2 reconciliation & triage receipts (0 catalog writes, 0 Vertex calls)."""
    root = project_root.resolve()
    base = default_m1_config(root, apply_catalog=False, database_url=database_url)

    out = (output_dir or (root / "outputs" / batch_id)).resolve()
    out.mkdir(parents=True, exist_ok=True)

    ov_path = (overlay_v2_path or base.overlay_v2_path).resolve()
    qc_path = (quota_catalog_path or base.quota_catalog_path).resolve()
    cat_path = (catalog_db_path or (base.catalog_dir / "catalog.sqlite")).resolve()
    prov_path = (provenance_jsonl_path or base.provenance_jsonl_path).resolve()
    q_path = (quarantine_path or base.quarantine_path).resolve()
    rev_path = (review_evidence_path or base.review_evidence_path).resolve()
    rr_path = (revision_registry_path or base.revision_registry_path).resolve()
    agy_path = (agy_handoff_path or base.agy_handoff_path or (root / "missing.json")).resolve()

    b01_dir = (
        batch_01_dir or (root / "outputs" / "batch-01-certified-multisource-core-17pos-16tracks")
    ).resolve()
    b02a_dir = (
        batch_02a_dir
        or (root / "outputs" / "batch-02a-certified-multisource-screened-20261126T1253BRT-v3")
    ).resolve()
    b02b_dir = (
        batch_02b_dir
        or (root / "outputs" / "batch-02b-certified-single-source-exact-20261126T1304BRT-v1")
    ).resolve()

    input_paths: dict[str, Path] = {
        "quota_catalog_sqlite": qc_path,
        "overlay_v2_sqlite": ov_path,
        "provenance_jsonl": prov_path,
        "quarantine_json": q_path,
        "review_evidence_json": rev_path,
        "revision_registry_sqlite": rr_path,
        "agy_handoff_json": agy_path,
    }
    pre_digests = {name: sha256_file(p) for name, p in sorted(input_paths.items()) if p.is_file()}
    catalog_sha_pre = sha256_file(cat_path)

    # 1. Read overlay_v2 & quota_catalog strictly read-only
    overlay_positions_by_key: dict[tuple[str, int, int], dict[str, Any]] = {}
    overlay_positions_by_cid: dict[str, list[dict[str, Any]]] = {}
    zenodo_rows: list[dict[str, Any]] = []

    with closing(_ro_sqlite(ov_path)) as ov_conn, closing(_ro_sqlite(qc_path)) as qc_conn:
        all_ov_rows = ov_conn.execute(
            """
            SELECT country_code, year, rank, quota, spotify_track_id, v10_candidate_id,
                   v10_title, v10_artist, calendar_status, v10_provider,
                   layers_json, certificate_count, distinct_source_count, source_ids_by_layer_json
            FROM overlay_positions
            ORDER BY country_code, year, rank
            """
        ).fetchall()
        ov_distinct_cids: set[str] = set()
        for row in all_ov_rows:
            (
                country_code,
                year,
                rank,
                quota,
                spotify_track_id,
                v10_candidate_id,
                v10_title,
                v10_artist,
                calendar_status,
                v10_provider,
                layers_json,
                certificate_count,
                distinct_source_count,
                source_ids_by_layer_json,
            ) = row
            key = (str(country_code), int(year), int(rank))
            rec = {
                "country_code": str(country_code),
                "year": int(year),
                "rank": int(rank),
                "quota": int(quota),
                "spotify_track_id": str(spotify_track_id),
                "v10_candidate_id": str(v10_candidate_id),
                "v10_title": v10_title,
                "v10_artist": v10_artist,
                "calendar_status": calendar_status,
                "v10_provider": v10_provider,
                "layers": json.loads(layers_json),
                "certificate_count": int(certificate_count),
                "distinct_source_count": int(distinct_source_count),
                "source_ids_by_layer": json.loads(source_ids_by_layer_json),
            }
            overlay_positions_by_key[key] = rec
            overlay_positions_by_cid.setdefault(str(v10_candidate_id), []).append(
                {
                    "country_code": str(country_code),
                    "year": int(year),
                    "rank": int(rank),
                    "quota": int(quota),
                    "distinct_source_count": int(distinct_source_count),
                    "v10_provider": v10_provider,
                }
            )
            ov_distinct_cids.add(str(v10_candidate_id))
            if v10_provider == "ZENODO_23645386_SPOTIFY":
                qc_row = qc_conn.execute(
                    "SELECT country, year, pos, quota, candidate, title, artist, "
                    "calendar_status, provider FROM positions "
                    "WHERE country=? AND year=? AND pos=?",
                    (country_code, year, rank),
                ).fetchone()
                qc_match = bool(
                    qc_row is not None
                    and qc_row[3] == quota
                    and qc_row[4] == v10_candidate_id
                    and qc_row[5] == v10_title
                    and qc_row[6] == v10_artist
                    and qc_row[7] == calendar_status
                    and qc_row[8] == v10_provider
                )
                rec["quota_catalog_exact_match"] = qc_match
                rec["stratum"] = (
                    "multisource_omitted_in_m2a"
                    if int(distinct_source_count) >= 2
                    else "single_source_documented_in_m2b"
                )
                zenodo_rows.append(rec)

        qc_ru_2025 = int(
            qc_conn.execute(
                "SELECT count(*) FROM positions WHERE country='RU' AND year=2025"
            ).fetchone()[0]
        )

    # 2. Load M1, M2A, M2B discovery receipts, manifests, and review queues
    b01_r1 = json.loads((b01_dir / "r1_discovery_receipt.json").read_text(encoding="utf-8"))
    b02a_r1 = json.loads((b02a_dir / "r1_discovery_receipt.json").read_text(encoding="utf-8"))
    b02b_r1 = json.loads((b02b_dir / "r1_discovery_receipt.json").read_text(encoding="utf-8"))

    b01_manifest = json.loads((b01_dir / "manifest.json").read_text(encoding="utf-8"))
    b02a_manifest = json.loads((b02a_dir / "manifest.json").read_text(encoding="utf-8"))
    b02b_manifest = json.loads((b02b_dir / "manifest.json").read_text(encoding="utf-8"))

    b01_r2_r3 = (
        json.loads((b01_dir / "r2_r3_validation_receipt.json").read_text(encoding="utf-8"))
        if (b01_dir / "r2_r3_validation_receipt.json").is_file()
        else {}
    )
    b02a_r2_path = b02a_dir / "r2_provenance_and_staging_receipt.json"
    b02a_r2 = (
        json.loads(b02a_r2_path.read_text(encoding="utf-8")) if b02a_r2_path.is_file() else {}
    )
    b02b_r2_path = b02b_dir / "r2_provenance_and_staging_receipt.json"
    b02b_r2 = (
        json.loads(b02b_r2_path.read_text(encoding="utf-8")) if b02b_r2_path.is_file() else {}
    )

    m1_pos_keys = {_position_key(p) for p in b01_r1.get("positions", [])}
    m2a_pos_keys = {_position_key(p) for p in b02a_r1.get("positions", [])}
    m2b_pos_keys = {_position_key(p) for p in b02b_r1.get("positions", [])}
    zenodo_pos_keys = {_position_key(p) for p in zenodo_rows}

    cohorts = {
        "M1": m1_pos_keys,
        "M2A": m2a_pos_keys,
        "M2B": m2b_pos_keys,
        "ZENODO_TR": zenodo_pos_keys,
    }
    pairwise_overlaps: dict[str, int] = {}
    cohort_names = list(cohorts)
    for i, left in enumerate(cohort_names):
        for right in cohort_names[i + 1 :]:
            pairwise_overlaps[f"{left}__{right}"] = len(cohorts[left] & cohorts[right])

    union_pos_keys = m1_pos_keys | m2a_pos_keys | m2b_pos_keys | zenodo_pos_keys
    if any(cnt != 0 for cnt in pairwise_overlaps.values()):
        raise ValueError(
            f"Non-zero position overlap detected across M2 cohorts: {pairwise_overlaps}"
        )
    if union_pos_keys != set(overlay_positions_by_key):
        raise ValueError(
            "Cohort partition union does not equal overlay_positions: "
            f"missing={len(set(overlay_positions_by_key) - union_pos_keys)}, "
            f"extra={len(union_pos_keys - set(overlay_positions_by_key))}"
        )

    m1_cids = {str(p["v10_candidate_id"]) for p in b01_r1.get("positions", [])}
    m2a_cids = {str(p["v10_candidate_id"]) for p in b02a_r1.get("positions", [])}
    m2b_cids = {str(p["v10_candidate_id"]) for p in b02b_r1.get("positions", [])}
    zenodo_cids = {str(p["v10_candidate_id"]) for p in zenodo_rows}
    union_cids = m1_cids | m2a_cids | m2b_cids | zenodo_cids
    if union_cids != ov_distinct_cids:
        raise ValueError("Distinct track union mismatch against overlay_v2")

    q2a_rows = _load_jsonl_rows(b02a_dir / "screening_review_queue.jsonl")
    q2b_rows = _load_jsonl_rows(b02b_dir / "screening_review_queue.jsonl")

    m2a_blocked_ids = {str(r["candidate_id"]) for r in q2a_rows}
    m2b_blocked_ids = {str(r["candidate_id"]) for r in q2b_rows}
    dual_batch_blocked_ids = sorted(m2a_blocked_ids & m2b_blocked_ids)

    # Identify tracks validated in M2A / M2B (from r2 receipts or non-blocked IDs)
    m2a_validated_ids: set[str] = set()
    if b02a_r2:
        m2a_validated_ids |= {
            str(x["candidate_id"]) for x in b02a_r2.get("lrclib_reused", [])
        }
        m2a_validated_ids |= {
            str(x["candidate_id"]) for x in b02a_r2.get("genius_reverified", [])
        }
    else:
        m2a_validated_ids = m2a_cids - m2a_blocked_ids

    m2b_validated_ids: set[str] = set()
    if b02b_r2:
        m2b_validated_ids |= {
            str(x["candidate_id"]) for x in b02b_r2.get("lrclib_reused", [])
        }
        m2b_validated_ids |= {
            str(x["candidate_id"]) for x in b02b_r2.get("genius_reverified", [])
        }
    else:
        m2b_validated_ids = m2b_cids - m2b_blocked_ids

    # 3. Load AGY handoff, quarantine & suspended sources
    handoff = json.loads(agy_path.read_text(encoding="utf-8"))
    if handoff.get("schema_version") != "antigravity-to-catalog-writer-handoff-v1":
        raise ValueError(f"Unsupported handoff schema: {handoff.get('schema_version')}")

    quarantine_entries = (
        load_quarantine_entries(q_path) if q_path.is_file() else ()
    )
    suspended_sources = (
        load_suspended_sources(q_path) if q_path.is_file() else frozenset()
    )
    excluded_q_entries = [e for e in quarantine_entries if e.decision in EXCLUDED_DECISIONS]
    quarantined_hashes = {e.lyrics_hash.lower() for e in excluded_q_entries}

    # Baseline ledger ID prior to M1 (from M1 manifest counts_before, defaulting to 4272)
    baseline_ledger_id = int(
        (b01_manifest.get("live_catalog_incorporation") or {})
        .get("counts_before", {})
        .get("replacement_ledger", 4272)
    )

    # Index review queue entries by candidate_id
    queue_by_cid: dict[str, list[dict[str, Any]]] = {}
    for cohort_label, q_rows in (("M2A", q2a_rows), ("M2B", q2b_rows)):
        for qr in q_rows:
            cid = str(qr["candidate_id"])
            queue_by_cid.setdefault(cid, []).append(
                {
                    "batch_cohort": cohort_label,
                    "source": qr.get("source"),
                    "status": qr.get("status"),
                    "reason": qr.get("reason"),
                    "positions": qr.get("positions", []),
                }
            )

    # 4. Inspect catalog.sqlite strictly read-only
    with closing(_ro_sqlite(cat_path)) as cat_conn:
        catalog_counts = _catalog_counts(cat_conn)
        tables = {
            r[0]
            for r in cat_conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        has_rep_ledger = "replacement_ledger" in tables

        # Build AGY role lookup (no lyric bodies!)
        m1_agy_info = (b01_r2_r3.get("r2_provenance_and_staging") or {}).get("agy_handoff") or {}
        m1_agy_passed_ids = {
            str(x["candidate_id"]) for x in m1_agy_info.get("passed_items", [])
        }
        m1_agy_blocked_by_cid = {
            str(x["candidate_id"]): x for x in m1_agy_info.get("blocked_items", [])
        }

        agy_role_by_cid: dict[str, str] = {}
        actionable_admitted_m1: list[dict[str, Any]] = []
        actionable_blocked_m1: list[dict[str, Any]] = []

        for entry in handoff.get("actionable_entries", []):
            cid = str(entry["v10_candidate_id"])
            sid = str(
                entry.get("spotify_track_id") or (cid.split(":", 1)[1] if ":" in cid else cid)
            )
            cat_state = _query_catalog_song_state(
                cat_conn, cid, baseline_ledger_id, has_rep_ledger=has_rep_ledger
            )
            is_m1_admitted = cid in m1_agy_passed_ids or (
                not m1_agy_passed_ids and cat_state["has_result"]
            )
            if is_m1_admitted:
                agy_role_by_cid[cid] = "actionable_admitted_m1"
                actionable_admitted_m1.append(
                    {
                        "candidate_id": cid,
                        "spotify_track_id": sid,
                        "source": entry.get("source"),
                        "lrclib_id": entry.get("lrclib_id"),
                        "text_sha256": entry.get("text_sha256"),
                        "certified_positions": entry.get("certified_positions", []),
                        "overlay_v2_positions": overlay_positions_by_cid.get(cid, []),
                        "segregated_2026_memberships": b01_manifest.get(
                            "agy_tracks_2026_segregated_memberships", {}
                        ).get(cid, []),
                        "m1_disposition": "admitted_in_m1",
                        "m2_disposition": "reused_in_m2b_0_new_import"
                        if cid in m2b_validated_ids
                        else "not_in_m2b_validated",
                        "catalog_state": cat_state,
                    }
                )
            else:
                agy_role_by_cid[cid] = "actionable_blocked"
                m1_blk = m1_agy_blocked_by_cid.get(cid, {})
                actionable_blocked_m1.append(
                    {
                        "candidate_id": cid,
                        "spotify_track_id": sid,
                        "source": entry.get("source"),
                        "lrclib_id": entry.get("lrclib_id"),
                        "text_sha256": entry.get("text_sha256"),
                        "certified_positions": entry.get("certified_positions", []),
                        "overlay_v2_positions": overlay_positions_by_cid.get(cid, []),
                        "m1_provider_identity_reasons": m1_blk.get("provider_identity_reasons", []),
                        "m1_blocking_identity_flags": m1_blk.get("blocking_identity_flags", []),
                        "m2_review_queue_entries": queue_by_cid.get(cid, []),
                        "catalog_state": cat_state,
                    }
                )

        conflict_items: list[dict[str, Any]] = []
        conflict_positions_total = 0
        for entry in handoff.get("conflicts", []):
            cid = str(entry["v10_candidate_id"])
            sid = cid.split(":", 1)[1] if ":" in cid else str(entry.get("spotify_track_id") or "")
            agy_role_by_cid[cid] = "lrclib_conflict"
            cand_groups = [
                {
                    "text_sha256": grp.get("text_sha256"),
                    "lrclib_ids": list(grp.get("lrclib_ids") or []),
                    "titles": list(grp.get("titles") or []),
                    "albums": list(grp.get("albums") or []),
                    "durations": list(grp.get("durations") or []),
                }
                for grp in entry.get("candidate_lrclib_ids", [])
            ]
            ov_pos = overlay_positions_by_cid.get(cid, [])
            conflict_positions_total += len(ov_pos)
            cat_state = _query_catalog_song_state(
                cat_conn, cid, baseline_ledger_id, has_rep_ledger=has_rep_ledger
            )
            conflict_items.append(
                {
                    "v10_candidate_id": cid,
                    "spotify_track_id": sid,
                    "v10_title": entry.get("v10_title"),
                    "v10_artist": entry.get("v10_artist"),
                    "conflict_reason": entry.get("conflict_reason"),
                    "overlay_v2_positions": ov_pos,
                    "distinct_text_variants_count": len(cand_groups),
                    "candidate_lrclib_ids": cand_groups,
                    "m2_review_queue_entries": queue_by_cid.get(cid, []),
                    "catalog_state": cat_state,
                }
            )

        unresolved_items: list[dict[str, Any]] = []
        for entry in handoff.get("unresolved", []):
            cid = str(entry["v10_candidate_id"])
            sid = cid.split(":", 1)[1] if ":" in cid else str(entry.get("spotify_track_id") or "")
            agy_role_by_cid[cid] = "unresolved"
            cat_state = _query_catalog_song_state(
                cat_conn, cid, baseline_ledger_id, has_rep_ledger=has_rep_ledger
            )
            unresolved_items.append(
                {
                    "v10_candidate_id": cid,
                    "spotify_track_id": sid,
                    "v10_title": entry.get("v10_title"),
                    "v10_artist": entry.get("v10_artist"),
                    "status": entry.get("status"),
                    "candidates_returned": int(entry.get("candidates_returned", 0)),
                    "overlay_v2_positions": overlay_positions_by_cid.get(cid, []),
                    "m2_review_queue_entries": queue_by_cid.get(cid, []),
                    "catalog_state": cat_state,
                }
            )

        for zrow in zenodo_rows:
            zrow["catalog_state"] = _query_catalog_song_state(
                cat_conn,
                zrow["v10_candidate_id"],
                baseline_ledger_id,
                has_rep_ledger=has_rep_ledger,
            )

        # Annotate all M2A + M2B review-queue rows
        reconciled_blocked_rows: list[dict[str, Any]] = []
        cross_validation_anomalies: list[dict[str, Any]] = []
        for cohort_label, q_rows in (("M2A", q2a_rows), ("M2B", q2b_rows)):
            for qr in q_rows:
                cid = str(qr["candidate_id"])
                sid = cid.split(":", 1)[1] if ":" in cid else cid
                src = str(qr.get("source") or "")
                reason = str(qr.get("reason") or "")
                positions = list(qr.get("positions") or [])
                other_blocked = (
                    "M2B"
                    if cohort_label == "M2A" and cid in m2b_blocked_ids
                    else ("M2A" if cohort_label == "M2B" and cid in m2a_blocked_ids else None)
                )
                validated_other = (
                    "M2A"
                    if cohort_label == "M2B" and cid in m2a_validated_ids
                    else ("M2B" if cohort_label == "M2A" and cid in m2b_validated_ids else None)
                )
                cat_state = _query_catalog_song_state(
                    cat_conn, cid, baseline_ledger_id, has_rep_ledger=has_rep_ledger
                )
                q_hit = (
                    "quarantine" in reason
                    or (
                        cat_state["result_text_sha256"] is not None
                        and str(cat_state["result_text_sha256"]).lower() in quarantined_hashes
                    )
                )
                s_hit = src.upper() in suspended_sources
                rec_row = {
                    "batch_cohort": cohort_label,
                    "candidate_id": cid,
                    "spotify_track_id": sid,
                    "source": src,
                    "status": qr.get("status"),
                    "reason": reason,
                    "positions": positions,
                    "positions_count": len(positions),
                    "dual_batch_blocked": other_blocked is not None,
                    "other_blocked_batch": other_blocked,
                    "agy_handoff_role": agy_role_by_cid.get(cid),
                    "validated_in_other_m2_batch": validated_other,
                    "quarantine_hit": q_hit,
                    "suspended_source_hit": s_hit,
                    "catalog_state": cat_state,
                }
                reconciled_blocked_rows.append(rec_row)
                if validated_other is not None:
                    cross_validation_anomalies.append(
                        {
                            "candidate_id": cid,
                            "blocked_in_batch": cohort_label,
                            "blocked_reason": reason,
                            "blocked_positions": positions,
                            "validated_in_batch": validated_other,
                            "catalog_state": cat_state,
                        }
                    )

    # Confirm 0 catalog writes (> baseline) for non-admitted AGY items & ZENODO TR rows
    non_admitted_agy_writes = sum(
        x["catalog_state"]["rep_ledger_gt_baseline_count"]
        for x in [*actionable_blocked_m1, *conflict_items, *unresolved_items]
    )
    zenodo_writes = sum(
        z["catalog_state"]["rep_ledger_gt_baseline_count"] for z in zenodo_rows
    )
    if non_admitted_agy_writes != 0 or zenodo_writes != 0:
        raise ValueError(
            "Unexpected catalog writes for non-admitted AGY or ZENODO TR items: "
            f"agy={non_admitted_agy_writes}, zenodo={zenodo_writes}"
        )

    # 5. Compute review-queue breakdown & M1/M2A/M2B counts
    reason_summary: dict[str, dict[str, Any]] = {}
    distinct_blocked_ids = {r["candidate_id"] for r in reconciled_blocked_rows}
    quarantined_distinct_ids = sorted(
        {r["candidate_id"] for r in reconciled_blocked_rows if r["quarantine_hit"]}
    )
    suspended_distinct_ids = sorted(
        {r["candidate_id"] for r in reconciled_blocked_rows if r["suspended_source_hit"]}
    )
    for r in reconciled_blocked_rows:
        bucket = reason_summary.setdefault(
            r["reason"],
            {
                "m2a_entries": 0,
                "m2a_memberships": 0,
                "m2b_entries": 0,
                "m2b_memberships": 0,
                "total_entries": 0,
                "total_memberships": 0,
                "distinct_candidate_ids": set(),
            },
        )
        if r["batch_cohort"] == "M2A":
            bucket["m2a_entries"] += 1
            bucket["m2a_memberships"] += r["positions_count"]
        else:
            bucket["m2b_entries"] += 1
            bucket["m2b_memberships"] += r["positions_count"]
        bucket["total_entries"] += 1
        bucket["total_memberships"] += r["positions_count"]
        bucket["distinct_candidate_ids"].add(r["candidate_id"])

    reason_summary_serializable = {
        reason: {
            "m2a_entries": vals["m2a_entries"],
            "m2a_memberships": vals["m2a_memberships"],
            "m2b_entries": vals["m2b_entries"],
            "m2b_memberships": vals["m2b_memberships"],
            "total_entries": vals["total_entries"],
            "total_memberships": vals["total_memberships"],
            "distinct_tracks": len(vals["distinct_candidate_ids"]),
        }
        for reason, vals in sorted(reason_summary.items())
    }

    m1_pass1 = int(
        (b01_manifest.get("live_catalog_incorporation") or {}).get("pass1_imported_total", 0)
    )
    m2a_pass1 = int((b02a_manifest.get("catalog_consolidation") or {}).get("pass1_imported", 0))
    m2a_pass2 = int((b02a_manifest.get("catalog_consolidation") or {}).get("pass2_imported", 0))
    m2b_pass1 = int((b02b_manifest.get("catalog_consolidation") or {}).get("pass1_imported", 0))
    m2b_pass2 = int((b02b_manifest.get("catalog_consolidation") or {}).get("pass2_imported", 0))

    b02b_zenodo_review_path = b02b_dir / "zenodo-23645386-source-review.json"
    b02b_zenodo_review = (
        json.loads(b02b_zenodo_review_path.read_text(encoding="utf-8"))
        if b02b_zenodo_review_path.is_file()
        else None
    )

    m1_auto_div = len(b01_manifest.get("automatic_prepared_divergences_for_m5", []))
    m2a_auto_div = len(b02a_r2.get("automatic_prepared_divergences", []))
    m2b_auto_div = len(b02b_r2.get("automatic_prepared_divergences", []))

    pg_audit = (
        inspect_pg_read_only(base.database_url, (), ())
        if base.database_url
        else {"available": False, "reason": "database_url_not_configured"}
    )
    with closing(_ro_sqlite(rr_path)) as rr_conn:
        rr_counts = {
            tbl: int(rr_conn.execute(f"SELECT count(*) FROM {tbl}").fetchone()[0])
            for tbl in (
                "recordings",
                "textual_editions",
                "edition_recording_links",
                "platform_identity_claims",
                "classification_requests",
            )
        }

    generated_utc = utc_now_iso()

    # 6. Emit artifacts
    agy_triage_path = out / "agy_lrclib_conflicts_and_handoff_triage.json"
    _write_json(
        agy_triage_path,
        {
            "schema_version": "agy-lrclib-conflicts-and-handoff-triage-v1",
            "batch_id": batch_id,
            "generated_at_utc": generated_utc,
            "source_handoff_path": str(agy_path),
            "handoff_batch_id": handoff.get("batch_id"),
            "canonical_writes_confirmed_zero": non_admitted_agy_writes == 0,
            "baseline_replacement_ledger_id": baseline_ledger_id,
            "summary": {
                "actionable_entries_total": len(handoff.get("actionable_entries", [])),
                "actionable_admitted_in_m1": len(actionable_admitted_m1),
                "actionable_blocked_in_m1": len(actionable_blocked_m1),
                "lrclib_multi_edition_conflicts": len(conflict_items),
                "lrclib_multi_edition_conflict_positions": conflict_positions_total,
                "unresolved_items": len(unresolved_items),
                "non_admitted_tracks_total": (
                    len(actionable_blocked_m1) + len(conflict_items) + len(unresolved_items)
                ),
                "matched_in_m2_review_queues": sum(
                    1
                    for x in [*actionable_blocked_m1, *conflict_items, *unresolved_items]
                    if x["m2_review_queue_entries"]
                ),
                "replacement_ledger_gt_baseline_writes_for_non_admitted": non_admitted_agy_writes,
            },
            "actionable_admitted_m1": actionable_admitted_m1,
            "actionable_blocked_m1": actionable_blocked_m1,
            "lrclib_multi_edition_conflicts": conflict_items,
            "unresolved": unresolved_items,
        },
    )

    zenodo_path = out / "zenodo_23645386_tr_reconciliation.json"
    _write_json(
        zenodo_path,
        {
            "schema_version": "zenodo-23645386-tr-reconciliation-v1",
            "batch_id": batch_id,
            "generated_at_utc": generated_utc,
            "source_review_receipt_m2b": b02b_zenodo_review,
            "summary": {
                "total_rows": len(zenodo_rows),
                "multisource_rows_count": sum(
                    1 for z in zenodo_rows if z["distinct_source_count"] >= 2
                ),
                "single_source_rows_count": sum(
                    1 for z in zenodo_rows if z["distinct_source_count"] < 2
                ),
                "distinct_tracks_count": len(zenodo_cids),
                "quota_catalog_exact_matches": sum(
                    1 for z in zenodo_rows if z["quota_catalog_exact_match"]
                ),
                "quota_catalog_mismatches": sum(
                    1 for z in zenodo_rows if not z["quota_catalog_exact_match"]
                ),
                "overlap_with_m1_m2a_m2b_positions": (
                    pairwise_overlaps["M1__ZENODO_TR"]
                    + pairwise_overlaps["M2A__ZENODO_TR"]
                    + pairwise_overlaps["M2B__ZENODO_TR"]
                ),
                "overlap_with_m1_m2a_m2b_tracks": len(
                    zenodo_cids & (m1_cids | m2a_cids | m2b_cids)
                ),
                "core_positions_imported": 0,
                "replacement_ledger_gt_baseline_count": zenodo_writes,
                "methodological_decision": (
                    "Held strictly separate as weekly Spotify Top 200; "
                    "0 core annual fills or catalog writes."
                ),
            },
            "rows": zenodo_rows,
        },
    )

    blocked_jsonl_path = out / "m2_blocked_tracks_reconciliation.jsonl"
    blocked_jsonl_path.write_text(
        "".join(
            json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n"
            for row in reconciled_blocked_rows
        ),
        encoding="utf-8",
    )

    unified_reconciliation = {
        "overlay_v2_total_positions": len(overlay_positions_by_key),
        "overlay_v2_distinct_tracks": len(ov_distinct_cids),
        "partition_counts": {
            "m1_positions": len(m1_pos_keys),
            "m1_distinct_tracks": len(m1_cids),
            "m2a_positions": len(m2a_pos_keys),
            "m2a_distinct_tracks": len(m2a_cids),
            "m2b_positions": len(m2b_pos_keys),
            "m2b_distinct_tracks": len(m2b_cids),
            "zenodo_tr_positions": len(zenodo_pos_keys),
            "zenodo_tr_distinct_tracks": len(zenodo_cids),
            "partition_sum": (
                len(m1_pos_keys) + len(m2a_pos_keys) + len(m2b_pos_keys) + len(zenodo_pos_keys)
            ),
            "pairwise_position_overlaps": pairwise_overlaps,
            "partition_exact_match": True,
        },
        "catalog_imports": {
            "baseline_replacement_ledger_max_id": baseline_ledger_id,
            "m1_pass1_imported": m1_pass1,
            "m2a_pass1_imported": m2a_pass1,
            "m2a_pass2_imported": m2a_pass2,
            "m2b_pass1_imported": m2b_pass1,
            "m2b_pass2_imported": m2b_pass2,
            "m2a_plus_m2b_imported_total": m2a_pass1 + m2b_pass1,
            "m1_plus_m2a_plus_m2b_imported_total": m1_pass1 + m2a_pass1 + m2b_pass1,
            "batch_02c_imported_total": 0,
            "catalog_sqlite_replacement_ledger_total": catalog_counts["replacement_ledger"],
            "catalog_sqlite_sha256_pre_run": catalog_sha_pre,
            "catalog_sqlite_sha256_post_run": sha256_file(cat_path),
        },
        "m2_review_queue": {
            "m2a_entries": len(q2a_rows),
            "m2a_memberships": sum(
                len(r.get("positions", [])) for r in q2a_rows
            ),
            "m2b_entries": len(q2b_rows),
            "m2b_memberships": sum(
                len(r.get("positions", [])) for r in q2b_rows
            ),
            "total_entries": len(reconciled_blocked_rows),
            "total_memberships": sum(r["positions_count"] for r in reconciled_blocked_rows),
            "distinct_candidate_ids": len(distinct_blocked_ids),
            "dual_batch_blocked_candidate_ids": dual_batch_blocked_ids,
            "cross_validation_anomalies": cross_validation_anomalies,
            "quarantined_distinct_candidate_ids": quarantined_distinct_ids,
            "suspended_source_distinct_candidate_ids": suspended_distinct_ids,
            "by_reason": reason_summary_serializable,
        },
        "agy_handoff_triage": {
            "actionable_total": len(handoff.get("actionable_entries", [])),
            "actionable_admitted_in_m1": len(actionable_admitted_m1),
            "actionable_blocked_in_m1": len(actionable_blocked_m1),
            "lrclib_multi_edition_conflicts": len(conflict_items),
            "unresolved": len(unresolved_items),
            "non_admitted_writes_gt_baseline": non_admitted_agy_writes,
        },
        "zenodo_23645386_tr": {
            "total_rows": len(zenodo_rows),
            "multisource_rows": sum(1 for z in zenodo_rows if z["distinct_source_count"] >= 2),
            "single_source_rows": sum(1 for z in zenodo_rows if z["distinct_source_count"] < 2),
            "core_imports": 0,
            "replacement_ledger_gt_baseline_writes": zenodo_writes,
        },
        "automatic_prepared_divergences_summary": {
            "m1_count": m1_auto_div,
            "m2a_count": m2a_auto_div,
            "m2b_count": m2b_auto_div,
            "total_deferred_to_m5": m1_auto_div + m2a_auto_div + m2b_auto_div,
            "automatic_prepared_rows": catalog_counts["automatic_prepared"],
            "mutated": False,
        },
    }

    unified_receipt_path = out / "m2_unified_reconciliation_receipt.json"
    _write_json(
        unified_receipt_path,
        {
            "schema_version": "m2-unified-reconciliation-receipt-v1",
            "batch_id": batch_id,
            "generated_at_utc": generated_utc,
            "mode": "read_only_reconciliation",
            "institutional_context_only": INSTITUTIONAL_CONTEXT_REF,
            "m2_unified_reconciliation": unified_reconciliation,
            "catalog_counts_read_only": catalog_counts,
            "revision_registry_counts": rr_counts,
            "pg_read_only_audit": pg_audit,
        },
    )

    blocked_by_reason: dict[str, Any] = {
        "agy_handoff_lrclib_multi_edition_conflicts": {
            "count_distinct_tracks": len(conflict_items),
            "count_positions": conflict_positions_total,
            "reason": (
                "Multiple LRCLIB lyric text variants returned; held out pending "
                "edition/audio adjudication (0 catalog writes)"
            ),
            "missing_permission": "Manual/audio edition adjudication across LRCLIB candidate IDs",
            "receipt_path": str(agy_triage_path),
            "items": [
                {
                    "candidate_id": c["v10_candidate_id"],
                    "title": c["v10_title"],
                    "artist": c["v10_artist"],
                    "conflict_reason": c["conflict_reason"],
                    "distinct_text_variants_count": c["distinct_text_variants_count"],
                    "overlay_v2_positions": c["overlay_v2_positions"],
                }
                for c in conflict_items
            ],
        },
        "agy_handoff_v3_strict_identity_or_edition_blocked": {
            "count_distinct_tracks": len(actionable_blocked_m1),
            "reason": (
                "Failed strict v3-strict title/duet/collaboration-credit checks in M1; "
                "preserved with result=NULL in catalog.sqlite"
            ),
            "missing_permission": "Manual edition/performer credit adjudication",
            "receipt_path": str(agy_triage_path),
            "items": [
                {
                    "candidate_id": item["candidate_id"],
                    "certified_positions": item["certified_positions"],
                    "lrclib_id": item["lrclib_id"],
                    "m1_provider_identity_reasons": item["m1_provider_identity_reasons"],
                    "m1_blocking_identity_flags": item["m1_blocking_identity_flags"],
                }
                for item in actionable_blocked_m1
            ],
        },
        "agy_handoff_unresolved": {
            "count_distinct_tracks": len(unresolved_items),
            "reason": (
                "Not found or all candidates rejected in AGY LRCLIB lookup (0 catalog writes)"
            ),
            "missing_file_field_or_permission": "Authorized lyric source lookup/evidence",
            "receipt_path": str(agy_triage_path),
            "items": [
                {
                    "candidate_id": u["v10_candidate_id"],
                    "status": u["status"],
                    "candidates_returned": u["candidates_returned"],
                    "overlay_v2_positions": u["overlay_v2_positions"],
                }
                for u in unresolved_items
            ],
        },
        "zenodo_23645386_spotify_tr_methodological_separation": {
            "count_distinct_tracks": len(zenodo_cids),
            "count_positions": len(zenodo_rows),
            "reason": (
                "Weekly Spotify Top 200 (Zenodo 23645386) is methodologically incompatible with "
                "civil-year annual core ranking; held strictly separate (0 core imports)"
            ),
            "missing_permission": "Not eligible for core annual rank merge",
            "receipt_path": str(zenodo_path),
        },
        "m2a_m2b_review_queue_by_reason": {
            "count_distinct_tracks": len(distinct_blocked_ids),
            "count_entries": len(reconciled_blocked_rows),
            "count_positions": sum(r["positions_count"] for r in reconciled_blocked_rows),
            "dual_batch_blocked_candidate_ids": dual_batch_blocked_ids,
            "cross_validation_anomalies": cross_validation_anomalies,
            "by_reason": reason_summary_serializable,
            "receipt_path": str(blocked_jsonl_path),
        },
        "vertex_missing_rights_and_adjudication": {
            "count_positions": 0,
            "count_distinct_tracks": 0,
            "reason": (
                "Fail-closed ClassificationGate: no item-level rights_grants "
                "or ClassificationAdjudication"
            ),
            "missing_tables_or_fields": {
                "pg_55433.alembic_version": pg_audit.get("alembic_version"),
                "pg_55433.rights_profiles": pg_audit.get("rights_profiles_count", 0),
                "pg_55433.rights_grants": pg_audit.get("rights_grants_count", 0),
                "pg_55433.classification_adjudication_table_exists": pg_audit.get(
                    "classification_adjudication_table_exists", False
                ),
                "pg_55433.platform_items": pg_audit.get("platform_items_count", 0),
                "revision_registry_sqlite.recordings": rr_counts.get("recordings", 0),
                "institutional_context_only": INSTITUTIONAL_CONTEXT_REF,
            },
            "missing_permission": (
                "Explicit item-level rights_grants + ClassificationAdjudication "
                "(official_transcription or human_audio_verification with https evidence)"
            ),
        },
    }

    post_digests = {name: sha256_file(p) for name, p in sorted(input_paths.items()) if p.is_file()}
    catalog_sha_post = sha256_file(cat_path)
    if post_digests != pre_digests or catalog_sha_post != catalog_sha_pre:
        raise ValueError("Read-only reconciliation detected input/catalog file modification!")

    checkpoint_path = out / "CHECKPOINT.md"
    manifest_path = out / "manifest.json"
    sha_path = out / "SHA256SUMS.txt"

    receipt_paths = {
        "agy_lrclib_conflicts_and_handoff_triage": str(agy_triage_path),
        "zenodo_23645386_tr_reconciliation": str(zenodo_path),
        "m2_blocked_tracks_reconciliation": str(blocked_jsonl_path),
        "m2_unified_reconciliation_receipt": str(unified_receipt_path),
        "checkpoint_md": str(checkpoint_path),
        "sha256sums_txt": str(sha_path),
    }

    live_inc_ro = {
        "applied": False,
        "catalog_path": str(cat_path),
        "mode": "read_only_reconciliation",
        "counts_before": catalog_counts,
        "counts_after_pass1": catalog_counts,
        "counts_after_pass2": catalog_counts,
        "pass1_imported_genius": 0,
        "pass1_imported_agy": 0,
        "pass1_imported_total": 0,
        "pass2_imported_genius": 0,
        "pass2_imported_agy": 0,
        "pass2_imported_total": 0,
        "idempotency_verified": True,
        "post_import_verification": {
            "replacement_ledger_total": catalog_counts["replacement_ledger"],
            "catalog_sqlite_sha256_unchanged": catalog_sha_pre == catalog_sha_post,
        },
    }

    manifest: dict[str, Any] = {
        "schema_version": "certified-batch-manifest-v1",
        "batch_id": batch_id,
        "generated_at_utc": generated_utc,
        "mode": "read_only_reconciliation",
        "institutional_context_only": INSTITUTIONAL_CONTEXT_REF,
        "network_calls_made": 0,
        "dispatch_allowed": False,
        "vertex_calls_made": 0,
        "cost_usd": 0.0,
        "pass1_imported_total": 0,
        "pass2_imported_total": 0,
        "positions_admitted": 0,
        "agy_handoff_positions_admitted_2018_2025": 0,
        "distinct_tracks": 0,
        "batch1_distinct_tracks": 0,
        "agy_distinct_tracks_evaluated": len(handoff.get("actionable_entries", []))
        + len(conflict_items)
        + len(unresolved_items),
        "agy_distinct_tracks_admitted": 0,
        "agy_distinct_tracks_blocked": (
            len(actionable_blocked_m1) + len(conflict_items) + len(unresolved_items)
        ),
        "lyrics_reused": 0,
        "lyrics_reused_provenance_links": 0,
        "lyrics_newly_imported": 0,
        "lyrics_newly_imported_genius_upgrades": 0,
        "lyrics_newly_imported_agy_new": 0,
        "lyrics_validated": 0,
        "lyrics_validated_batch1": 0,
        "lyrics_validated_agy": 0,
        "vertex_ready": 0,
        "quarantined_hits": len(quarantined_distinct_ids),
        "suspended_source_hits": len(suspended_distinct_ids),
        "year_2026_positions_in_batch": 0,
        "tophit_ru_2025_rows": qc_ru_2025,
        "batch1_tracks_2026_segregated_memberships": {},
        "agy_tracks_2026_segregated_memberships": b01_manifest.get(
            "agy_tracks_2026_segregated_memberships", {}
        ),
        "isolated_staging_catalog_counts": None,
        "live_catalog_incorporation": live_inc_ro,
        "automatic_prepared_divergences_for_m5": {
            "m1_count": m1_auto_div,
            "m2a_count": m2a_auto_div,
            "m2b_count": m2b_auto_div,
            "total_deferred_to_m5": m1_auto_div + m2a_auto_div + m2b_auto_div,
        },
        "m2_unified_reconciliation": unified_reconciliation,
        "blocked_by_reason": blocked_by_reason,
        "canonical_inputs_sha256_pre_run": pre_digests,
        "canonical_inputs_sha256_post_run": post_digests,
        "receipt_paths": receipt_paths,
    }
    _write_json(manifest_path, manifest)

    zenodo_multisource_count = sum(1 for z in zenodo_rows if z["distinct_source_count"] >= 2)
    zenodo_single_source_count = sum(1 for z in zenodo_rows if z["distinct_source_count"] < 2)
    next_cmd = (
        "uv run pytest tests/unit/test_certified_batch_runner.py "
        "--basetemp D:\\Repositórios\\PromiscuidadeMusical\\.pytest_tmp_m2"
    )
    checkpoint_lines = [
        f"# CHECKPOINT — {batch_id}",
        "",
        f"- **Generated (UTC)**: `{generated_utc}`",
        "- **Mode**: `read_only_reconciliation`",
        "- **Network calls**: `0` | **Vertex calls**: `0` | **Cost USD**: `0.0` "
        "| **Dispatch allowed**: `false`",
        "",
        "## Separated Counts (R5)",
        f"- `positions_admitted` (new core imports in `batch-02c`): `0` "
        f"(reconciled `{len(overlay_positions_by_key)}` `overlay_v2` positions = "
        f"`{len(m1_pos_keys)}` M1 + `{len(m2a_pos_keys)}` M2A + `{len(m2b_pos_keys)}` M2B + "
        f"`{len(zenodo_pos_keys)}` ZENODO_TR; `0` overlaps)",
        f"- `distinct_tracks` (new in `batch-02c`): `0` "
        f"(total reconciled across `overlay_v2`: `{len(ov_distinct_cids)}`)",
        "- `lyrics_reused`: `0` | `lyrics_newly_imported`: `0` | `lyrics_validated`: `0`",
        "- `vertex_ready`: `0` (fail-closed; `dispatch_allowed=false`)",
        f"- `m2_catalog_imports_reconciled`: `{m2a_pass1 + m2b_pass1}` "
        f"(`{m2a_pass1}` M2A + `{m2b_pass1}` M2B; `pass2=0`; "
        f"`replacement_ledger={catalog_counts['replacement_ledger']}`)",
        f"- `m2_review_queue_reconciled`: `{len(reconciled_blocked_rows)}` entries "
        f"(`{len(q2a_rows)}` M2A + `{len(q2b_rows)}` M2B; "
        f"`{len(distinct_blocked_ids)}` distinct IDs; "
        f"`{sum(r['positions_count'] for r in reconciled_blocked_rows)}` memberships; "
        f"`{len(dual_batch_blocked_ids)}` dual-batch blocked)",
        f"- `agy_handoff_triage`: `{len(conflict_items)}` LRCLIB conflicts + "
        f"`{len(actionable_blocked_m1)}` M1 blocked + `{len(unresolved_items)}` unresolved "
        f"(`{non_admitted_agy_writes}` catalog writes > baseline)",
        f"- `zenodo_23645386_tr`: `{len(zenodo_rows)}` rows "
        f"(`{zenodo_multisource_count}` multi-source + "
        f"`{zenodo_single_source_count}` single-source; "
        "`0` core imports)",
        "",
        "## Decisions Made",
        f"- Verified exact non-overlapping `overlay_v2` partition (`{len(m1_pos_keys)} + "
        f"{len(m2a_pos_keys)} + {len(m2b_pos_keys)} + {len(zenodo_pos_keys)} = "
        f"{len(overlay_positions_by_key)}` positions / `{len(ov_distinct_cids)}` distinct tracks; "
        "all 6 pairwise intersections = `0`).",
        f"- Confirmed `catalog.sqlite` read-only integrity (`replacement_ledger="
        f"{catalog_counts['replacement_ledger']}`, `pass1_imported_total=0`, "
        "`pass2_imported_total=0`, SHA-256 unchanged).",
        f"- Reconciled all `{len(conflict_items)}` AGY LRCLIB multi-edition conflicts, "
        f"`{len(actionable_blocked_m1)}` M1 AGY blocked, `{len(unresolved_items)}` AGY unresolved, "
        f"and `{len(actionable_admitted_m1)}` M1 AGY admitted cross-ref with ZERO lyric bodies.",
        f"- Reconciled all `{len(zenodo_rows)}` `ZENODO_23645386_SPOTIFY` TR rows (including the "
        f"`{zenodo_multisource_count}` multi-source rows "
        "omitted in M2A), holding them strictly separate as weekly Spotify Top 200.",
        f"- Annotated all `{len(reconciled_blocked_rows)}` M2A+M2B review-queue entries, flagging "
        f"`{len(dual_batch_blocked_ids)}` dual-batch blocked IDs and "
        f"`{len(cross_validation_anomalies)}` cross-validation edge case(s) "
        f"(`{', '.join(a['candidate_id'] for a in cross_validation_anomalies) or 'none'}`).",
        "",
        "## Blockers",
        f"- `{len(conflict_items)}` AGY LRCLIB multi-edition conflicts and "
        f"`{len(actionable_blocked_m1)}` M1 AGY `v3-strict` blocks await manual edition/credit "
        "adjudication (`0` writes in `catalog.sqlite`).",
        f"- `{len(unresolved_items)}` AGY unresolved items and `{len(distinct_blocked_ids)}` "
        "M2A+M2B review-queue distinct tracks await source/identity resolution.",
        f"- `{len(zenodo_rows)}` `ZENODO_23645386_SPOTIFY` TR rows remain excluded from core "
        "annual ranking due to weekly Spotify Top 200 methodology.",
        "- Vertex AI remains fail-closed "
        f"(`rights_grants={pg_audit.get('rights_grants_count', 0)}`, "
        f"`recordings={rr_counts.get('recordings', 0)}`, `dispatch_allowed=false`).",
        "",
        "## Exact Receipt Paths",
    ]
    for label, rpath in sorted(receipt_paths.items()):
        checkpoint_lines.append(f"- `{label}`: `{rpath}`")
    checkpoint_lines.extend(
        [
            f"- `manifest_json`: `{manifest_path}`",
            "",
            "## Concrete Next Executable Action (M2 Verification & M3 Core Expansion)",
            "Verify M2 unit suite and `batch-02c` SHA256SUMS, then proceed to M3 pilot/sharded "
            "`CALENDAR_ELIGIBLE` expansion using the fixed `certified_batch_runner.py`:",
            "```powershell",
            next_cmd,
            "```",
            "",
        ]
    )
    checkpoint_path.write_text("\n".join(checkpoint_lines), encoding="utf-8")
    _emit_sha256sums(out)
    return manifest

