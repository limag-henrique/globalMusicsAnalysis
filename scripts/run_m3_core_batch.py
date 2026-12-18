"""Milestone M3 Wave 2C Pilot + Sharded Batch 3 (2018-2025 CALENDAR_ELIGIBLE Core).

Strictly offline ($0.0 cost, 0 live network calls, 0 Vertex AI calls), read-only
across ``quota_catalog.sqlite`` (?mode=ro), ``overlay_v2.sqlite`` (?mode=ro),
local acquisition caches (?mode=ro), and PostgreSQL 55433
(``default_transaction_read_only=on``, queried ONLY by targeted ``run_id`` using
``::text`` casts parsed in Python).

Enforces strict R1 stratification (Daily Spotify Annual Core vs R1-held weekly
``ZENODO_23645386_SPOTIFY`` ``TR/*`` and ``ZENODO_23645386_YOUTUBE`` incl.
``LU/EE`` 43 rows, plus ``dot-v10-exact-track-uuid`` non-promotion), R2/R3
quarantine & ``LETRAS`` exclusion with clean-replacement preservation for
historically quarantined PG docs, and R4 isolated staging + single-writer
``catalog.sqlite`` incorporation with ``pass2=0`` idempotency and
``automatic_prepared`` preservation.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import csv
import json
import os
import sqlite3
import sys
from collections import Counter
from collections.abc import Callable, Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4, uuid5

import psycopg
from sqlalchemy import create_engine, select
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from chart_observatory import certified_batch_runner as cbr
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
from chart_observatory.lyrics.quota_acquisition import identity as _identity_fn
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
identity: Callable[..., str] = _identity_fn
persist_lyric_staging: Callable[..., dict[str, Any]] = _persist_lyric_staging_fn

REPO_ROOT = Path(__file__).resolve().parents[1]
MANIFEST_SCHEMA_VERSION = "certified-batch-manifest-v1"
M3_STAGING_SCHEMA_VERSION = "m3-core-verified-staging-v1"
INSTITUTIONAL_CONTEXT_REF = cbr.INSTITUTIONAL_CONTEXT_REF
PG_V5_RUN_ID = cbr.BATCH1_STAGING_RUN_ID
_UUID_NAMESPACE = cbr._DRYRUN_UUID_NAMESPACE

PILOT_BATCH_ID = "batch-03a-wave2c-pilot"
UNIFIED_CORE_BATCH_ID = "batch-03b-calendar-eligible-core"
PILOT_CELLS: tuple[tuple[str, int], ...] = (
    ("LT", 2024),
    ("LV", 2024),
    ("LV", 2025),
    ("UY", 2020),
)
PILOT_CELL_SET: frozenset[tuple[str, int]] = frozenset(PILOT_CELLS)

DAILY_ELIGIBLE_PROVIDERS: frozenset[str] = frozenset(
    {
        "KAGGLE_GONZALOPEZGIL_V151",
        "KAGGLE_DHRUVILDAVE_V85",
        "MGD_PLUS_WITH_KAGGLE_V85_MISSING_DAYS",
    }
)
ZENODO_SPOTIFY_TR_PROVIDER = "ZENODO_23645386_SPOTIFY"
ZENODO_YOUTUBE_PROVIDER = "ZENODO_23645386_YOUTUBE"
LU_EE_CELLS: frozenset[tuple[str, int]] = frozenset({("LU", 2023), ("EE", 2023)})

EXPECTED_PRODUCTION_COUNTS = {
    "quota_catalog_2018_2025_ce": 51_874,
    "overlay_v2_total": 1_217,
    "m3_total_positions": 50_657,
    "m3_total_cells": 425,
    "m3_total_distinct_candidates": 21_979,
    "pilot_net_positions": 120,
    "pilot_gross_positions": 127,
    "pilot_cells": 4,
    "pilot_distinct_candidates": 99,
    "b3_positions": 50_537,
    "b3_cells": 421,
    "b3_distinct_candidates": 21_960,
    "tr_held_positions": 1_252,
    "yt_held_positions": 821,
    "yt_lu_ee_positions": 43,
    "dot_v10_overlap_positions": 2_447,
    "automatic_prepared_count": 21_474,
}


@dataclass(frozen=True, slots=True)
class M3Paths:
    project_root: Path
    output_root: Path
    quota_catalog_path: Path
    overlay_v2_path: Path
    catalog_dir: Path
    provenance_jsonl_path: Path
    quarantine_path: Path
    review_evidence_path: Path
    revision_registry_path: Path
    final_pipeline_config_path: Path
    v5_staging_db_path: Path
    quota_20261030_db_path: Path
    dot_v10_track_uuid_csv_path: Path
    database_url: str | None = None


def default_m3_paths(
    project_root: Path,
    *,
    output_root: Path | None = None,
    skip_pg: bool = False,
) -> M3Paths:
    root = project_root.resolve()
    db_url: str | None = None
    if not skip_pg:
        try:
            db_url = Settings.load(root).database_url
        except Exception:
            db_url = None
    return M3Paths(
        project_root=root,
        output_root=(output_root.resolve() if output_root else root / "outputs"),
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
        revision_registry_path=(
            root / "data" / "derived" / "annual_revision" / "revision-registry.sqlite"
        ),
        final_pipeline_config_path=root / "config" / "final_pipeline.json",
        v5_staging_db_path=(
            root
            / "data"
            / "runtime"
            / "antigravity-collaboration-20261115"
            / "full-corpus-acquisition-20261116"
            / "v5-state"
            / "pending-staging.sqlite"
        ),
        quota_20261030_db_path=root
        / "data"
        / "derived"
        / "lyrics"
        / "quota-20261030"
        / "acquisition.sqlite",
        dot_v10_track_uuid_csv_path=(
            root
            / "outputs"
            / "dot-v10-exact-track-uuid-annual-batch-20261126-v1"
            / "eligible_positions.csv"
        ),
        database_url=db_url,
    )


def _canonical_input_digests(paths: M3Paths) -> dict[str, str]:
    targets = {
        "quota_catalog_sqlite": paths.quota_catalog_path,
        "overlay_v2_sqlite": paths.overlay_v2_path,
        "provenance_jsonl": paths.provenance_jsonl_path,
        "quarantine_json": paths.quarantine_path,
        "review_evidence_json": paths.review_evidence_path,
        "revision_registry_sqlite": paths.revision_registry_path,
    }
    return {name: cbr.sha256_file(p) for name, p in sorted(targets.items()) if p.is_file()}


def _automatic_prepared_snapshot(catalog_path: Path) -> tuple[str, int, dict[str, tuple[str, str]]]:
    with closing(cbr._ro_sqlite(catalog_path)) as conn:
        tables = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        if "automatic_prepared" not in tables:
            return cbr.sha256_text("[]"), 0, {}
        rows = conn.execute(
            "SELECT recording_id, request_id, text_hash "
            "FROM automatic_prepared ORDER BY recording_id"
        ).fetchall()
    serial = json.dumps(
        [[r[0], r[1], r[2]] for r in rows],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    by_cid = {str(r[0]): (str(r[1]), str(r[2])) for r in rows}
    return cbr.sha256_text(serial), len(rows), by_cid


def _catalog_counts_ro(catalog_path: Path) -> dict[str, int]:
    with closing(cbr._ro_sqlite(catalog_path)) as conn:
        return cbr._catalog_counts(conn)


def discover_m3_cohort(
    paths: M3Paths,
    *,
    strict_production_counts: bool = True,
) -> dict[str, Any]:
    """Anti-join 2018-2025 CALENDAR_ELIGIBLE positions against overlay_v2 (read-only)."""
    with (
        closing(cbr._ro_sqlite(paths.overlay_v2_path)) as ov_conn,
        closing(cbr._ro_sqlite(paths.quota_catalog_path)) as qc_conn,
    ):
        ov_rows = ov_conn.execute(
            "SELECT country_code, year, rank FROM overlay_positions"
        ).fetchall()
        ov_keys = {(str(r[0]), int(r[1]), int(r[2])) for r in ov_rows}
        ov_2026 = int(
            ov_conn.execute("SELECT count(*) FROM overlay_positions WHERE year=2026").fetchone()[0]
        )
        ov_ru_2025 = int(
            ov_conn.execute(
                "SELECT count(*) FROM overlay_positions WHERE country_code='RU' AND year=2025"
            ).fetchone()[0]
        )

        qc_ru_2025 = int(
            qc_conn.execute(
                "SELECT count(*) FROM positions WHERE country='RU' AND year=2025"
            ).fetchone()[0]
        )
        qc_total_positions = int(qc_conn.execute("SELECT count(*) FROM positions").fetchone()[0])
        qc_2026_positions = int(
            qc_conn.execute("SELECT count(*) FROM positions WHERE year=2026").fetchone()[0]
        )
        qc_ce_rows = qc_conn.execute(
            """
            SELECT country, year, pos, quota, candidate, title, artist, calendar_status, provider
            FROM positions
            WHERE year <= 2025 AND calendar_status = 'CALENDAR_ELIGIBLE'
            ORDER BY country, year, pos
            """
        ).fetchall()

        dme_keys = {
            (str(r[0]), int(r[1]), int(r[2])): str(r[3])
            for r in qc_conn.execute(
                "SELECT country, year, pos, status FROM display_metadata_evidence"
            ).fetchall()
        }

        all_m3_positions: list[dict[str, Any]] = []
        pilot_gross_count = 0
        cell_providers: dict[tuple[str, int], set[str]] = {}
        cell_pos_counts: Counter[tuple[str, int]] = Counter()
        m3_cids_seen: set[str] = set()

        for row in qc_ce_rows:
            country = str(row[0])
            year = int(row[1])
            rank = int(row[2])
            if year > 2025:
                raise ValueError(f"Non-closed year {year} leaked into M3 CE query")
            if (country, year) in PILOT_CELL_SET:
                pilot_gross_count += 1
            if (country, year, rank) in ov_keys:
                continue
            cid = str(row[4])
            provider = str(row[8])
            cell = (country, year)
            cell_providers.setdefault(cell, set()).add(provider)
            cell_pos_counts[cell] += 1
            m3_cids_seen.add(cid)
            sid = cid.split(":", 1)[1] if ":" in cid else cid
            all_m3_positions.append(
                {
                    "country_code": country,
                    "year": year,
                    "rank": rank,
                    "quota": int(row[3]),
                    "v10_candidate_id": cid,
                    "spotify_track_id": sid,
                    "title": str(row[5]),
                    "artist": str(row[6]),
                    "calendar_status": str(row[7]),
                    "provider": provider,
                    "display_metadata_evidence_status": dme_keys.get((country, year, rank)),
                }
            )

        # Explicitly segregate any 2026 memberships for M3 candidates
        segregated_2026: dict[str, list[dict[str, Any]]] = {}
        if m3_cids_seen:
            cid_list = sorted(m3_cids_seen)
            for offset in range(0, len(cid_list), 900):
                chunk = cid_list[offset : offset + 900]
                ph = ",".join("?" for _ in chunk)
                for c_id, ctry, yr, p_rank, cal_st in qc_conn.execute(
                    f"SELECT candidate, country, year, pos, calendar_status FROM positions "
                    f"WHERE year=2026 AND candidate IN ({ph}) ORDER BY country, pos",
                    chunk,
                ).fetchall():
                    segregated_2026.setdefault(str(c_id), []).append(
                        {
                            "country_code": str(ctry),
                            "year": int(yr),
                            "position": int(p_rank),
                            "calendar_status": str(cal_st),
                        }
                    )

    if ov_ru_2025 != 0 or qc_ru_2025 != 0 or ov_2026 != 0:
        raise ValueError("TopHit RU/2025 or 2026 isolation invariant violated")

    mixed_cells = {c: sorted(ps) for c, ps in cell_providers.items() if len(ps) > 1}
    if mixed_cells:
        raise ValueError(f"Unexpected mixed-provider cells in M3: {mixed_cells}")

    pilot_positions = [
        p for p in all_m3_positions if (p["country_code"], p["year"]) in PILOT_CELL_SET
    ]
    b3_positions = [
        p for p in all_m3_positions if (p["country_code"], p["year"]) not in PILOT_CELL_SET
    ]
    b3_cells_sorted = sorted(
        (cell, cell_pos_counts[cell], next(iter(cell_providers[cell])))
        for cell in cell_pos_counts
        if cell not in PILOT_CELL_SET
    )

    if strict_production_counts:
        assert len(qc_ce_rows) == EXPECTED_PRODUCTION_COUNTS["quota_catalog_2018_2025_ce"]
        assert len(ov_keys) == EXPECTED_PRODUCTION_COUNTS["overlay_v2_total"]
        assert len(all_m3_positions) == EXPECTED_PRODUCTION_COUNTS["m3_total_positions"]
        assert len(cell_pos_counts) == EXPECTED_PRODUCTION_COUNTS["m3_total_cells"]
        assert len(m3_cids_seen) == EXPECTED_PRODUCTION_COUNTS["m3_total_distinct_candidates"]
        assert len(pilot_positions) == EXPECTED_PRODUCTION_COUNTS["pilot_net_positions"]
        assert pilot_gross_count == EXPECTED_PRODUCTION_COUNTS["pilot_gross_positions"]
        assert (
            len({p["v10_candidate_id"] for p in pilot_positions})
            == (EXPECTED_PRODUCTION_COUNTS["pilot_distinct_candidates"])
        )
        assert len(b3_positions) == EXPECTED_PRODUCTION_COUNTS["b3_positions"]
        assert len(b3_cells_sorted) == EXPECTED_PRODUCTION_COUNTS["b3_cells"]
        assert (
            len({p["v10_candidate_id"] for p in b3_positions})
            == (EXPECTED_PRODUCTION_COUNTS["b3_distinct_candidates"])
        )

    return {
        "quota_catalog_total_positions": qc_total_positions,
        "quota_catalog_2018_2025_ce": len(qc_ce_rows),
        "quota_catalog_2026_positions_segregated": qc_2026_positions,
        "overlay_v2_excluded_positions": len(ov_keys),
        "tophit_ru_2025_rows": qc_ru_2025,
        "all_m3_positions": all_m3_positions,
        "pilot_positions": pilot_positions,
        "pilot_gross_positions": pilot_gross_count,
        "b3_positions": b3_positions,
        "b3_cells_sorted": b3_cells_sorted,
        "segregated_2026_all": segregated_2026,
    }


def partition_b3_cells(
    b3_cells_sorted: Sequence[tuple[tuple[str, int], int, str]],
    shard_count: int,
) -> list[list[tuple[tuple[str, int], int, str]]]:
    """Deterministically partition sorted (country, year) cells into N contiguous shards."""
    if shard_count < 1:
        raise ValueError("shard_count must be >= 1")
    if shard_count > len(b3_cells_sorted):
        raise ValueError(
            f"shard_count ({shard_count}) exceeds available cells ({len(b3_cells_sorted)})"
        )
    weights = [cnt for _, cnt, _ in b3_cells_sorted]
    if shard_count == 1:
        return [list(b3_cells_sorted)]

    # Binary search minimum possible max shard weight for contiguous K partitions
    lo = max(weights)
    hi = sum(weights)

    def _can_split(cap: int) -> bool:
        shards_used = 1
        cur = 0
        for w in weights:
            if cur + w > cap:
                shards_used += 1
                cur = w
            else:
                cur += w
        return shards_used <= shard_count

    while lo < hi:
        mid = (lo + hi) // 2
        if _can_split(mid):
            hi = mid
        else:
            lo = mid + 1

    # Greedily build contiguous slices respecting cap AND leaving >= 1 cell per remaining shard
    shards: list[list[tuple[tuple[str, int], int, str]]] = []
    idx = 0
    total_cells = len(b3_cells_sorted)
    for s_idx in range(shard_count):
        remaining_shards_after = shard_count - s_idx - 1
        max_end = total_cells - remaining_shards_after
        cur_sum = 0
        shard: list[tuple[tuple[str, int], int, str]] = []
        while idx < max_end:
            item = b3_cells_sorted[idx]
            if shard and cur_sum + item[1] > lo:
                break
            shard.append(item)
            cur_sum += item[1]
            idx += 1
        shards.append(shard)
    assert idx == total_cells
    return shards


def _load_dot_v10_review_links(csv_path: Path) -> dict[tuple[str, int, int], dict[str, str]]:
    if not csv_path.is_file():
        return {}
    links: dict[tuple[str, int, int], dict[str, str]] = {}
    with csv_path.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            country = str(row.get("country_code") or row["country"])
            rank = int(row.get("rank") or row["pos"])
            key = (country, int(row["year"]), rank)
            links[key] = {
                "candidate": str(row.get("candidate_id") or row.get("candidate") or ""),
                "canonical_track_id": str(
                    row.get("canonical_track_uuid") or row.get("canonical_track_id") or ""
                ),
                "evidence_status": str(
                    row.get("selection_status") or row.get("evidence_status") or ""
                ),
            }
    return links


def _inspect_pg_m3_read_only(
    database_url: str | None,
    canonical_uuid_list: Sequence[str],
) -> dict[str, Any]:
    """Read-only PG 55433 inspection using ONLY run_id=43eebd... and ::text casts."""
    if not database_url:
        return {"available": False, "reason": "database_url_not_configured"}
    url = make_url(database_url)
    dsn = url.set(drivername="postgresql", query={}).render_as_string(hide_password=False)
    try:
        with psycopg.connect(
            dsn, connect_timeout=10, options="-c default_transaction_read_only=on"
        ) as conn:
            ro_mode = conn.execute("SHOW transaction_read_only").fetchone()
            if ro_mode is None or ro_mode[0] != "on":
                raise RuntimeError("PostgreSQL session is not read-only")
            alembic_ver = conn.execute("SELECT version_num FROM alembic_version").fetchone()
            rights_profiles = conn.execute("SELECT count(*) FROM rights_profiles").fetchone()
            rights_grants = conn.execute("SELECT count(*) FROM rights_grants").fetchone()
            platform_items = conn.execute("SELECT count(*) FROM platform_items").fetchone()
            adj_table = conn.execute(
                "SELECT to_regclass('public.classification_adjudication')"
            ).fetchone()

            # Query ONLY by run_id = PG_V5_RUN_ID using ::text parsed in Python
            pg43_meta: dict[str, dict[str, Any]] = {}
            for cid, sha, acq_st, sr_txt, aud_txt in conn.execute(
                """
                SELECT candidate_id, text_sha256, acquisition_status,
                       source_result::text, audit::text
                FROM quota_lyric_staging_candidates
                WHERE run_id = %s
                """,
                (PG_V5_RUN_ID,),
            ).fetchall():
                sr_obj = json.loads(sr_txt or "{}")
                aud_obj = json.loads(aud_txt or "{}")
                pg43_meta[str(cid)] = {
                    "text_sha256": sha,
                    "acquisition_status": acq_st,
                    "source": sr_obj.get("source"),
                    "automated_overall": (aud_obj.get("automated_validation") or {}).get(
                        "automated_overall"
                    ),
                }

            hist_docs_count = 0
            uuid_ids = [UUID(u) for u in canonical_uuid_list if u]
            if uuid_ids:
                row = conn.execute(
                    "SELECT count(*) FROM lyric_documents WHERE canonical_track_id = ANY(%s)",
                    (uuid_ids,),
                ).fetchone()
                hist_docs_count = int(row[0]) if row else 0

            return {
                "available": True,
                "transaction_read_only": "on",
                "alembic_version": alembic_ver[0] if alembic_ver else None,
                "rights_profiles_count": int(rights_profiles[0]) if rights_profiles else 0,
                "rights_grants_count": int(rights_grants[0]) if rights_grants else 0,
                "platform_items_count": int(platform_items[0]) if platform_items else 0,
                "classification_adjudication_table_exists": bool(adj_table and adj_table[0]),
                "pg43_run_id": PG_V5_RUN_ID,
                "pg43_total_rows": len(pg43_meta),
                "pg43_meta": pg43_meta,
                "historical_lyric_documents_matched": hist_docs_count,
            }
    except Exception as exc:
        return {"available": False, "reason": f"{type(exc).__name__}: {exc}"}


def _payload_compatible(cat_payload: dict[str, Any], cand_payload: dict[str, Any]) -> bool:
    if any(
        identity(cat_payload.get(k)) != identity(cand_payload.get(k)) for k in ("title", "artist")
    ):
        return False
    return bool(final_pipeline._native_ids_compatible(cat_payload, cand_payload))


def _load_fallback_candidates(
    paths: M3Paths,
    need_cids: Sequence[str],
    cat_songs: dict[str, tuple[dict[str, Any], dict[str, Any] | None]],
) -> dict[str, list[dict[str, Any]]]:
    """Load clean local fallback candidates (v5-state 43eebd + final_pipeline staging + stores)."""
    fallbacks: dict[str, list[dict[str, Any]]] = {}
    if not need_cids:
        return fallbacks
    need_set = set(need_cids)
    seen_keys: set[tuple[str, str, str]] = set()
    root = paths.project_root

    def _add_candidate(
        cid: str,
        origin: str,
        cand_payload: dict[str, Any],
        sr_obj: dict[str, Any],
        aud_obj: dict[str, Any],
        body: str,
        text_sha: str,
    ) -> None:
        cat_entry = cat_songs.get(cid)
        if cat_entry is not None and not _payload_compatible(cat_entry[0], cand_payload):
            return
        src = str(sr_obj.get("source") or "").strip().upper()
        key = (cid, src, text_sha)
        if key in seen_keys:
            return
        seen_keys.add(key)
        fallbacks.setdefault(cid, []).append(
            {
                "origin": origin,
                "payload": cat_entry[0] if cat_entry is not None else cand_payload,
                "source_result": dict(sr_obj, text_sha256=text_sha),
                "audit": aud_obj,
                "body": body,
                "text_sha256": text_sha,
            }
        )

    # 1. Local staging DBs from config/final_pipeline.json + v5-state 43eebd
    staging_sources: list[tuple[Path, str, str]] = []
    if paths.v5_staging_db_path.is_file():
        staging_sources.append((paths.v5_staging_db_path, PG_V5_RUN_ID, "local_43eebd_staging"))
    if paths.final_pipeline_config_path.is_file():
        fp_cfg = json.loads(paths.final_pipeline_config_path.read_text(encoding="utf-8"))
        for st in fp_cfg.get("staging", []):
            p = cbr._resolve_project_path(st["database"], root)
            if p.is_file():
                staging_sources.append(
                    (p, str(st["run_id"]), f"fp_staging:{str(st['run_id'])[:8]}")
                )
    else:
        fp_cfg = {}

    cid_list = sorted(need_set)
    for db_path, run_id, label in staging_sources:
        with closing(cbr._ro_sqlite(db_path)) as conn:
            for offset in range(0, len(cid_list), 900):
                chunk = cid_list[offset : offset + 900]
                ph = ",".join("?" for _ in chunk)
                rows = conn.execute(
                    "SELECT c.candidate_id, c.payload, c.source_result, c.audit, "
                    "c.text_sha256, b.body "
                    "FROM quota_lyric_staging_candidates c "
                    "JOIN quota_lyric_staging_blobs b ON b.sha256 = c.text_sha256 "
                    f"WHERE c.run_id = ? AND c.candidate_id IN ({ph})",
                    [run_id, *chunk],
                ).fetchall()
                for cid_val, p_raw, sr_raw, aud_raw, sha_val, body in rows:
                    if not isinstance(body, str) or cbr.sha256_text(body) != sha_val:
                        continue
                    _add_candidate(
                        str(cid_val),
                        label,
                        json.loads(p_raw),
                        json.loads(sr_raw),
                        json.loads(aud_raw) if aud_raw else {},
                        body,
                        str(sha_val),
                    )

    # 2. Local acquisition.sqlite stores + quota-20261030
    store_dbs: list[tuple[Path, str]] = []
    for rel in fp_cfg.get("stores", []):
        p = cbr._resolve_project_path(Path(rel) / "acquisition.sqlite", root)
        if p.is_file():
            store_dbs.append((p, f"store:{Path(rel).name}"))
    if paths.quota_20261030_db_path.is_file():
        store_dbs.append((paths.quota_20261030_db_path, "store:quota-20261030"))

    for db_path, label in store_dbs:
        with closing(cbr._ro_sqlite(db_path)) as conn:
            for offset in range(0, len(cid_list), 900):
                chunk = cid_list[offset : offset + 900]
                ph = ",".join("?" for _ in chunk)
                rows = conn.execute(
                    "SELECT identity, payload, result FROM tasks "
                    f"WHERE status='candidate_pending_validation' AND identity IN ({ph})",
                    chunk,
                ).fetchall()
                for cid_val, p_raw, r_raw in rows:
                    if not r_raw:
                        continue
                    res_obj = json.loads(r_raw)
                    tp_raw = res_obj.get("text_path")
                    if not tp_raw:
                        continue
                    tp = cbr._resolve_project_path(tp_raw, root)
                    if not tp.is_relative_to(root) or not tp.is_file():
                        continue
                    body = tp.read_text(encoding="utf-8")
                    sha_val = str(res_obj.get("text_sha256") or cbr.sha256_text(body))
                    if cbr.sha256_text(body) != sha_val:
                        continue
                    _add_candidate(
                        str(cid_val),
                        label,
                        json.loads(p_raw),
                        res_obj,
                        {},
                        body,
                        sha_val,
                    )

    return fallbacks


def _evaluate_m3_candidate_task(task: tuple[Any, ...]) -> dict[str, Any]:
    """Offline R2/R3 evaluation + Genius re-extraction for one eligible M3 candidate."""
    (
        cid,
        cat_payload,
        cat_result_obj,
        cat_preloaded,
        cat_read_error,
        fallback_list,
        quarantined_hashes_list,
        suspended_sources_list,
        root_str,
    ) = task
    root = Path(root_str)
    q_hashes = frozenset(quarantined_hashes_list)
    susp_sources = frozenset(suspended_sources_list)

    saw_quarantined_active = False
    saw_suspended_source = False
    last_failure_reason: str | None = None
    last_failure_detail: str | None = None
    last_failure_source = "CATALOG"
    last_validation: dict[str, Any] | None = None

    def _try_candidate(
        payload: dict[str, Any],
        sr: dict[str, Any],
        body: str,
        aud: dict[str, Any],
        *,
        from_catalog: bool,
        orig_sha: str,
    ) -> dict[str, Any] | None:
        nonlocal saw_quarantined_active, saw_suspended_source
        nonlocal last_failure_reason, last_failure_detail, last_failure_source, last_validation

        src = str(sr.get("source") or "UNKNOWN").upper()
        if src in susp_sources:
            saw_suspended_source = True
            last_failure_source = src
            last_failure_reason = "suspended_lyric_source"
            return None
        if orig_sha.lower() in q_hashes:
            saw_quarantined_active = True
            last_failure_source = src
            last_failure_reason = "quarantined_lyric_hash"
            return None

        val = final_pipeline.validate_text(
            payload, dict(sr, text_sha256=orig_sha), root, preloaded=(sr, body, aud)
        )
        if src == "LRCLIB":
            if val.get("automated_overall") == "passed":
                return {
                    "status": "reused_in_place" if from_catalog else "staged_upgrade",
                    "source": "LRCLIB",
                    "text_sha256": orig_sha,
                    "source_result": dict(sr, text_sha256=orig_sha),
                    "audit": aud,
                    "body": body,
                    "validation": val,
                    "acquisition_status": "m3_verified_lrclib_upgrade",
                }
            last_failure_source = "LRCLIB"
            last_failure_reason = "lrclib_identity_or_completeness_validation_failed"
            last_failure_detail = val.get("reason")
            last_validation = val
            return None

        if src == "GENIUS":
            chain_status = (val.get("source_text_integrity") or {}).get("source_chain_status")
            already_verified = (
                chain_status in {"source_chain_matched", "source_chain_match_metadata_pending"}
                and val.get("automated_overall") == "passed"
            )
            if already_verified:
                return {
                    "status": "reused_in_place" if from_catalog else "staged_upgrade",
                    "source": "GENIUS",
                    "text_sha256": orig_sha,
                    "source_result": dict(sr, text_sha256=orig_sha),
                    "audit": aud,
                    "body": body,
                    "validation": val,
                    "acquisition_status": "m3_verified_genius_upgrade",
                }
            if sr.get("http_evidence"):
                try:
                    re_txt, new_sr, new_aud = cbr.reextract_genius_from_evidence(payload, sr, root)
                except (ValueError, OSError, KeyError) as exc:
                    last_failure_source = "GENIUS"
                    last_failure_reason = "genius_raw_evidence_unresolved"
                    last_failure_detail = str(exc)
                    last_validation = val
                    return None
                new_sha = cbr.sha256_text(re_txt)
                if new_sha.lower() == orig_sha.lower():
                    last_failure_source = "GENIUS"
                    last_failure_reason = "genius_reextract_validation_pending_or_failed"
                    last_failure_detail = "reextracted_sha_unchanged"
                    last_validation = val
                    return None
                if new_sha.lower() in q_hashes:
                    saw_quarantined_active = True
                    last_failure_source = "GENIUS"
                    last_failure_reason = "quarantined_lyric_hash"
                    return None
                new_sr["text_sha256"] = new_sha
                pre_val = final_pipeline.validate_text(
                    payload, new_sr, root, preloaded=(new_sr, re_txt, new_aud)
                )
                if pre_val.get("automated_overall") == "passed":
                    return {
                        "status": "genius_reextracted",
                        "source": "GENIUS",
                        "text_sha256": new_sha,
                        "old_text_sha256": orig_sha,
                        "old_text_length": len(body),
                        "old_validation_status": chain_status,
                        "source_result": new_sr,
                        "audit": new_aud,
                        "body": re_txt,
                        "validation": pre_val,
                        "acquisition_status": "reextracted_offline_genius_header_fix",
                    }
                last_failure_source = "GENIUS"
                last_failure_reason = "genius_reextract_validation_pending_or_failed"
                last_failure_detail = pre_val.get("reason")
                last_validation = pre_val
                return None

            last_failure_source = "GENIUS"
            last_failure_reason = "genius_source_chain_unresolved"
            last_validation = val
            return None

        last_failure_source = src
        last_failure_reason = "unrecognized_cached_lyric_source"
        last_validation = val
        return None

    # 1. Try current catalog.sqlite entry first (preserving M1/M2 & existing passed entries!)
    if cat_read_error is not None:
        last_failure_source = cat_read_error[0]
        last_failure_reason = "cached_text_or_validation_unavailable"
        last_failure_detail = cat_read_error[1]
    elif cat_result_obj is None:
        last_failure_source = "CATALOG"
        last_failure_reason = "catalog_result_missing_or_null"
    elif cat_preloaded is not None:
        sr_cat, body_cat, aud_cat = cat_preloaded
        sha_cat = str(cat_result_obj.get("text_sha256") or cbr.sha256_text(body_cat))
        res = _try_candidate(
            cat_payload, sr_cat, body_cat, aud_cat, from_catalog=True, orig_sha=sha_cat
        )
        if res is not None:
            res["candidate_id"] = cid
            res["payload"] = cat_payload
            res["saw_quarantined_active"] = saw_quarantined_active
            res["saw_suspended_source"] = saw_suspended_source
            return res

    # 2. Try local fallback candidates (43eebd -> fp staging -> local stores)
    for fb in fallback_list:
        res = _try_candidate(
            fb["payload"],
            fb["source_result"],
            fb["body"],
            fb["audit"],
            from_catalog=False,
            orig_sha=fb["text_sha256"],
        )
        if res is not None:
            res["candidate_id"] = cid
            res["payload"] = cat_payload
            res["origin"] = fb["origin"]
            res["saw_quarantined_active"] = saw_quarantined_active
            res["saw_suspended_source"] = saw_suspended_source
            return res

    # Prefer specific suspended/quarantine reason if encountered and nothing else passed
    final_reason = last_failure_reason or "catalog_result_missing_or_null"
    if saw_quarantined_active:
        final_reason = "quarantined_lyric_hash_no_clean_replacement"
    elif saw_suspended_source and final_reason in {
        "catalog_result_missing_or_null",
        "suspended_lyric_source",
    }:
        final_reason = "suspended_lyric_source"

    return {
        "candidate_id": cid,
        "status": "blocked",
        "source": last_failure_source,
        "reason": final_reason,
        "detail": last_failure_detail,
        "validation": last_validation,
        "saw_quarantined_active": saw_quarantined_active,
        "saw_suspended_source": saw_suspended_source,
    }


def _execute_m3_unit(
    paths: M3Paths,
    *,
    batch_id: str,
    mode: str,
    selected_positions: Sequence[dict[str, Any]],
    gross_positions_count: int,
    discovery: dict[str, Any],
    apply_catalog: bool,
    workers: int,
    shard_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run full R1-R5 pipeline for Pilot or one Batch 3 shard."""
    root = paths.project_root
    out = paths.output_root / batch_id
    staging_dir = out / "staging"
    texts_dir = staging_dir / "texts"
    out.mkdir(parents=True, exist_ok=True)
    staging_dir.mkdir(parents=True, exist_ok=True)

    pre_digests = _canonical_input_digests(paths)
    live_catalog_path = paths.catalog_dir / "catalog.sqlite"
    pre_catalog_sha = cbr.sha256_file(live_catalog_path)
    pre_auto_sha, pre_auto_count, _ = _automatic_prepared_snapshot(live_catalog_path)
    dot_v10_links = _load_dot_v10_review_links(paths.dot_v10_track_uuid_csv_path)

    # 1. R1 Stratification
    eligible_positions: list[dict[str, Any]] = []
    zenodo_tr_positions: list[dict[str, Any]] = []
    zenodo_yt_lu_ee_positions: list[dict[str, Any]] = []
    zenodo_yt_other_positions: list[dict[str, Any]] = []
    dot_v10_overlap_positions: list[dict[str, Any]] = []
    counts_by_cell: Counter[str] = Counter()
    quotas_by_cell: dict[str, int] = {}
    providers_by_cell: dict[str, str] = {}

    for pos in selected_positions:
        key = (pos["country_code"], pos["year"], pos["rank"])
        cell_label = f"{pos['country_code']}/{pos['year']}"
        counts_by_cell[cell_label] += 1
        quotas_by_cell[cell_label] = pos["quota"]
        providers_by_cell[cell_label] = pos["provider"]
        if key in dot_v10_links:
            dot_v10_overlap_positions.append(
                {
                    "country_code": pos["country_code"],
                    "year": pos["year"],
                    "rank": pos["rank"],
                    "v10_candidate_id": pos["v10_candidate_id"],
                    **dot_v10_links[key],
                }
            )
        prov = pos["provider"]
        if prov in DAILY_ELIGIBLE_PROVIDERS:
            eligible_positions.append(pos)
        elif prov == ZENODO_SPOTIFY_TR_PROVIDER:
            zenodo_tr_positions.append(pos)
        elif prov == ZENODO_YOUTUBE_PROVIDER:
            if (pos["country_code"], pos["year"]) in LU_EE_CELLS:
                zenodo_yt_lu_ee_positions.append(pos)
            else:
                zenodo_yt_other_positions.append(pos)
        else:
            raise ValueError(f"Unknown R1 provider in M3: {prov}")

    eligible_cids = list(dict.fromkeys(p["v10_candidate_id"] for p in eligible_positions))
    tr_only_cids = sorted({p["v10_candidate_id"] for p in zenodo_tr_positions} - set(eligible_cids))
    yt_cids = sorted(
        {p["v10_candidate_id"] for p in zenodo_yt_lu_ee_positions + zenodo_yt_other_positions}
    )

    memberships_by_cid: dict[str, list[dict[str, Any]]] = {}
    for pos in eligible_positions:
        memberships_by_cid.setdefault(pos["v10_candidate_id"], []).append(
            {
                "country_code": pos["country_code"],
                "year": pos["year"],
                "position": pos["rank"],
                "platform": "SPOTIFY",
                "selection_status": pos["calendar_status"],
            }
        )
    shared_tracks_in_batch = {
        cid: occs for cid, occs in memberships_by_cid.items() if len(occs) > 1
    }

    spotify_ids = {cid.split(":", 1)[1] for cid in eligible_cids if cid.startswith("SPOTIFY:")}
    provenance_map = cbr.load_provenance_index(paths.provenance_jsonl_path, spotify_ids)
    canon_uuids = [
        p["canonical_track_id"] for p in provenance_map.values() if p.get("canonical_track_id")
    ]
    pg_info = _inspect_pg_m3_read_only(paths.database_url, canon_uuids)
    pg43_meta = pg_info.pop("pg43_meta", {}) if pg_info.get("available") else {}

    # 2. R2 Preload & Parallel Evaluation
    preloaded_cat = cbr._preload_catalog_and_staging(live_catalog_path, eligible_cids, root)
    missing_cat = [cid for cid in eligible_cids if cid not in preloaded_cat.songs_by_cid]
    if missing_cat:
        raise ValueError(f"Eligible M3 candidates missing from catalog.sqlite: {missing_cat[:5]}")

    quarantine_entries = load_quarantine_entries(paths.quarantine_path)
    suspended_sources = load_suspended_sources(paths.quarantine_path)
    review_reports = load_review_evidence(paths.review_evidence_path)
    gate = ClassificationGate.load(paths.quarantine_path)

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

    # Identify candidates that need fallback lookup (null, read error, non-passed,
    # suspended source, or quarantined hash in catalog)
    need_fallback_cids: list[str] = []
    for cid in eligible_cids:
        _, res_obj = preloaded_cat.songs_by_cid[cid]
        if (
            res_obj is None
            or cid in preloaded_cat.read_errors_by_cid
            or cid not in preloaded_cat.preloaded_by_cid
        ):
            need_fallback_cids.append(cid)
        else:
            sr_obj, body_obj, aud_obj = preloaded_cat.preloaded_by_cid[cid]
            aov = (aud_obj.get("automated_validation") or {}).get("automated_overall")
            cat_src = str(sr_obj.get("source") or res_obj.get("source") or "").strip().upper()
            cat_sha = str(
                res_obj.get("text_sha256")
                or sr_obj.get("text_sha256")
                or cbr.sha256_text(body_obj)
            ).strip().lower()
            if aov != "passed" or cat_src in suspended_sources or cat_sha in quarantined_hashes:
                need_fallback_cids.append(cid)

    fallbacks_by_cid = _load_fallback_candidates(
        paths, need_fallback_cids, preloaded_cat.songs_by_cid
    )

    tasks = [
        (
            cid,
            preloaded_cat.songs_by_cid[cid][0],
            preloaded_cat.songs_by_cid[cid][1],
            preloaded_cat.preloaded_by_cid.get(cid),
            preloaded_cat.read_errors_by_cid.get(cid),
            fallbacks_by_cid.get(cid, []),
            sorted(quarantined_hashes),
            sorted(suspended_sources),
            str(root),
        )
        for cid in eligible_cids
    ]

    eval_outcomes: dict[str, dict[str, Any]] = {}
    if workers > 1 and len(tasks) > 30:
        with concurrent.futures.ProcessPoolExecutor(max_workers=workers) as pool:
            for outcome in pool.map(_evaluate_m3_candidate_task, tasks, chunksize=16):
                eval_outcomes[outcome["candidate_id"]] = outcome
    else:
        for task in tasks:
            outcome = _evaluate_m3_candidate_task(task)
            eval_outcomes[outcome["candidate_id"]] = outcome

    lrclib_reused: list[dict[str, Any]] = []
    genius_reused_in_place: list[dict[str, Any]] = []
    genius_details: list[dict[str, Any]] = []
    upgrade_records: list[dict[str, Any]] = []
    upgrade_texts: dict[str, str] = {}
    blocked_tracks: list[dict[str, Any]] = []
    auto_prep_divergences: list[dict[str, Any]] = []
    reused_in_place_cids: set[str] = set()
    validated_cache: dict[str, tuple[dict[str, Any], str, dict[str, Any], dict[str, Any], str]] = {}
    quarantine_hits = 0
    suspended_hits = 0

    for cid in eligible_cids:
        sid = cid.split(":", 1)[1] if ":" in cid else cid
        out_res = eval_outcomes[cid]
        if out_res["saw_quarantined_active"]:
            quarantine_hits += 1
        if out_res["saw_suspended_source"]:
            suspended_hits += 1
        prov = provenance_map.get(sid)
        hist_sha = prov["historical_content_sha256"] if prov else None
        auto_prep_row = preloaded_cat.auto_prep_by_cid.get(cid)

        if out_res["status"] == "blocked":
            val_obj = out_res.get("validation")
            b_entry: dict[str, Any] = {
                "candidate_id": cid,
                "spotify_track_id": sid,
                "source": out_res["source"],
                "reason": out_res["reason"],
                "positions": memberships_by_cid.get(cid, []),
            }
            if out_res.get("detail") is not None:
                b_entry["detail"] = out_res["detail"]
            if val_obj is not None:
                b_entry["automated_overall"] = val_obj.get("automated_overall") or val_obj.get(
                    "overall_status"
                )
                b_entry["identity_status"] = (val_obj.get("identity") or {}).get("status")
                b_entry["completeness_status"] = (val_obj.get("completeness") or {}).get("status")
                b_entry["source_chain_status"] = (val_obj.get("source_text_integrity") or {}).get(
                    "source_chain_status"
                )
            blocked_tracks.append(b_entry)
            continue

        sr = out_res["source_result"]
        body = out_res["body"]
        aud = out_res["audit"]
        val = out_res["validation"]
        sha = out_res["text_sha256"]
        src = out_res["source"]
        validated_cache[cid] = (sr, body, aud, val, sha)

        if auto_prep_row is not None and auto_prep_row[1] != sha:
            auto_prep_divergences.append(
                {
                    "recording_id": cid,
                    "request_id": auto_prep_row[0],
                    "automatic_prepared_old_text_hash": auto_prep_row[1],
                    "current_verified_text_hash": sha,
                    "source": src,
                    "status": out_res["status"],
                    "note": "Deferred to M5 reconciliation; automatic_prepared NOT mutated in M3.",
                }
            )

        if out_res["status"] == "reused_in_place":
            reused_in_place_cids.add(cid)
            rec_info = {
                "candidate_id": cid,
                "spotify_track_id": sid,
                "source": src,
                "text_sha256": sha,
                "text_length": len(body),
                "line_count": len(body.splitlines()),
                "language_code": val["language_identification"].get("language_code"),
                "historical_document_id": prov.get("document_id") if prov else None,
                "historical_content_sha256": hist_sha,
            }
            if src == "LRCLIB":
                lrclib_reused.append(rec_info)
            else:
                genius_reused_in_place.append(rec_info)
        else:
            # New import or upgrade -> stage into M3 staging SQLite
            written_sha, text_file = cbr._write_text_blob(texts_dir, body)
            if written_sha != sha:
                raise ValueError(f"Written blob SHA mismatch for {cid}")
            sr_staged = dict(sr)
            sr_staged["text_path"] = str(text_file.resolve())
            validated_cache[cid] = (sr_staged, body, aud, val, sha)
            upgrade_records.append(
                {
                    "candidate_id": cid,
                    "text_sha256": sha,
                    "acquisition_status": out_res["acquisition_status"],
                    "payload": out_res["payload"],
                    "source_result": sr_staged,
                    "audit": aud,
                }
            )
            upgrade_texts[sha] = body
            if out_res["status"] == "genius_reextracted":
                genius_details.append(
                    {
                        "candidate_id": cid,
                        "spotify_track_id": sid,
                        "source": "GENIUS",
                        "old_text_sha256": out_res["old_text_sha256"],
                        "new_text_sha256": sha,
                        "new_text_length": len(body),
                        "new_line_count": len(body.splitlines()),
                        "text_file": str(text_file.relative_to(root)).replace("\\", "/"),
                    }
                )

    m3_staging_db_path = staging_dir / "m3-verified-staging.sqlite"
    m3_engine = create_engine(f"sqlite:///{m3_staging_db_path}")
    m3_stage_manifest = {
        "schema_version": M3_STAGING_SCHEMA_VERSION,
        "batch_id": batch_id,
        "parent_staging_run_id": PG_V5_RUN_ID,
    }
    m3_stage_res = persist_lyric_staging(
        m3_engine, m3_stage_manifest, upgrade_records, upgrade_texts
    )
    m3_engine.dispose()
    m3_staging_run_id = m3_stage_res["run_id"]

    # 3. R3 Quarantine, Revision Registry & Fail-Closed ClassificationGate
    with closing(cbr._ro_sqlite(paths.revision_registry_path)) as rr_conn:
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

    gate_eligible_count = 0
    r3_tracks: list[dict[str, Any]] = []
    for cid in eligible_cids:
        if cid not in validated_cache:
            continue
        sid = cid.split(":", 1)[1] if ":" in cid else cid
        sr, body, _aud, val, sha = validated_cache[cid]
        prov = provenance_map.get(sid) or {}
        canon_uuid = (
            UUID(prov["canonical_track_id"])
            if prov.get("canonical_track_id")
            else uuid5(_UUID_NAMESPACE, cid)
        )
        doc_uuid = uuid5(_UUID_NAMESPACE, f"{cid}:{sha}")
        reused_res_ref = (
            (preloaded_cat.songs_by_cid[cid][1] or {}) if cid in reused_in_place_cids else {}
        )
        active_doc_id = (
            reused_res_ref.get("document_id")
            or sr.get("document_id")
            or (sr.get("source_metadata") or {}).get("document_id")
            or (
                prov.get("document_id")
                if cid in reused_in_place_cids
                and not reused_res_ref.get("staging_reference")
                and isinstance(prov.get("historical_content_sha256"), str)
                and prov["historical_content_sha256"].lower() == sha.lower()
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
            sha.strip().lower() in quarantined_hashes
            or str(doc_uuid).strip().lower() in quarantined_doc_ids
            or (bool(active_doc_norm) and active_doc_norm in quarantined_doc_ids)
        )
        s_hit = str(sr.get("source") or "").upper() in suspended_sources
        if q_hit or s_hit:
            raise ValueError(f"Quarantined/suspended track {cid} escaped R2 filtering")
        hist_prov_quarantined = (
            str(canon_uuid).strip().lower() in quarantined_track_ids
            or (bool(prov_doc_norm) and prov_doc_norm in quarantined_doc_ids)
            or (
                isinstance(prov.get("historical_content_sha256"), str)
                and prov["historical_content_sha256"].strip().lower() in quarantined_hashes
            )
        )
        doc = cbr._build_synthetic_gate_doc(
            canonical_track_id=canon_uuid,
            document_id=doc_uuid,
            source=str(sr["source"]),
            text=body,
            text_sha256=sha,
            rights_status="UNVERIFIED",
            metadata_json=None,
        )
        decision = gate.assess(doc)
        if decision.eligible:
            gate_eligible_count += 1
        deriv = prepare_lyric_derivative(body, str(sr["source"]))
        r3_tracks.append(
            {
                "candidate_id": cid,
                "spotify_track_id": sid,
                "source": sr["source"],
                "text_sha256": sha,
                "text_length": len(body),
                "line_count": len(body.splitlines()),
                "text_quality_v6_flags": list(deriv.flags),
                "automated_overall": val["automated_overall"],
                "language_code": val["language_identification"].get("language_code"),
                "quarantine_hit": False,
                "historical_provenance_quarantined": hist_prov_quarantined,
                "suspended_source_hit": False,
                "review_evidence_hit": prov.get("document_id") in review_doc_ids,
                "recording_version_binding": val["identity"]["recording_version_binding"],
                "classification_gate_eligible": decision.eligible,
                "classification_gate_reason": decision.reason,
            }
        )

    if gate_eligible_count != 0:
        raise ValueError(
            f"Fail-closed gate violated: {gate_eligible_count} eligible without grants/adjudication"
        )

    # 4. R4 Vertex Dry-Run, Isolated Staging & Optional Live Catalog Incorporation
    dryrun_dir = staging_dir / "vertex_schema_dryrun"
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

    validated_cid_set = set(validated_cache)
    validated_positions = [
        pos for pos in eligible_positions if pos["v10_candidate_id"] in validated_cid_set
    ]
    prod_records: list[dict[str, Any]] = []
    dryrun_records: list[dict[str, Any]] = []
    for pos in validated_positions:
        cid = pos["v10_candidate_id"]
        sid = pos["spotify_track_id"]
        _, body, _, _, sha = validated_cache[cid]
        prov = provenance_map.get(sid) or {}
        canon_uuid_str = prov.get("canonical_track_id") or str(uuid5(_UUID_NAMESPACE, cid))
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
                "canonical_track_id": canon_uuid_str,
                "text": body,
                "text_sha256": sha,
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
                "canonical_track_id": canon_uuid_str,
                "text": body,
                "text_sha256": sha,
                "memberships": [membership],
                "canonical_identity_verified": True,
                "version_evidence_verified": True,
                "source_authorized": True,
                "formal_vertex_eligible": True,
            }
        )

    payload_validations: list[dict[str, Any]] = []
    for t in r3_tracks:
        cid = t["candidate_id"]
        sid = t["spotify_track_id"]
        _, body, _, _, _ = validated_cache[cid]
        prov = provenance_map.get(sid) or {}
        edition_id = prov.get("canonical_track_id") or str(uuid5(_UUID_NAMESPACE, cid))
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

    prod_plan = plan_canonical_vertex_requests(prod_records, analysis_version=CONTRACT_VERSION)
    if (
        prod_plan.report["future_vertex_requests_ready"] != 0
        or prod_plan.report["vertex_calls"] != 0
    ):
        raise ValueError(f"Production Vertex plan failed to fail closed: {prod_plan.report}")

    dryrun_plan = plan_canonical_vertex_requests(dryrun_records, analysis_version=CONTRACT_VERSION)
    if (
        dryrun_plan.report["target_positions"] != len(validated_positions)
        or dryrun_plan.report["canonical_identities_reconciled"] != len(validated_cid_set)
        or dryrun_plan.report["future_vertex_requests_ready"] != len(validated_cid_set)
        or dryrun_plan.report["vertex_calls"] != 0
        or dryrun_plan.report["uploads"] != 0
    ):
        raise ValueError(f"Unexpected dryrun canonical plan report: {dryrun_plan.report}")
    if any(m["year"] == 2026 for req in dryrun_plan.ready_requests for m in req["memberships"]):
        raise ValueError("2026 membership leaked into M3 canonical Vertex plan")

    canonical_plan_dir = dryrun_dir / "canonical_plan"
    write_canonical_request_plan(dryrun_plan, canonical_plan_dir)

    # Validate LyricClassificationBatchItem schema uniqueness on a bounded sample
    mem_engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(mem_engine)
    sample_pvs = payload_validations[: min(50, len(payload_validations))]
    duplicate_rejected: bool | None = False if sample_pvs else None
    with Session(mem_engine) as session:
        run_row = LyricClassificationBatchRun(
            id=uuid4(),
            kind="pilot" if mode == "pilot" else "batch",
            state="reserved",
            model_id="gemini-2.5-flash",
            provider_model_version="gemini-2.5-flash-001",
            taxonomy_version=CONTRACT_VERSION,
            prompt_version="research-26-topics-prompt-v1",
            thinking_level="LOW",
            project_id="dryrun-project",
            location="us-central1",
            bucket_name="dryrun-bucket",
            request_count=len(sample_pvs),
        )
        session.add(run_row)
        session.flush()
        for idx, pv in enumerate(sample_pvs, start=1):
            c_uuid = UUID(pv["edition_id"])
            d_uuid = uuid4()
            if session.get(CanonicalTrack, c_uuid) is None:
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
            if session.get(LyricVertexEvaluationReservation, c_uuid) is None:
                session.add(
                    LyricVertexEvaluationReservation(
                        canonical_track_id=c_uuid, source_kind="dryrun"
                    )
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
        session.flush()
        if sample_pvs:
            dup_pv = sample_pvs[0]
            dup_doc_id = session.execute(
                select(LyricDocument.id)
                .where(LyricDocument.canonical_track_id == UUID(dup_pv["edition_id"]))
                .limit(1)
            ).scalar_one()
            try:
                with session.begin_nested():
                    session.add(
                        LyricClassificationBatchItem(
                            opaque_key=uuid4(),
                            batch_run_id=run_row.id,
                            line_number=9999,
                            lyric_document_id=dup_doc_id,
                            canonical_track_id=UUID(dup_pv["edition_id"]),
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
    if sample_pvs and not duplicate_rejected:
        raise ValueError("LyricClassificationBatchItem active-signature check failed")

    iso_vertex_root = dryrun_dir / "isolated_prepare_vertex"
    iso_vertex_root.mkdir(parents=True, exist_ok=True)
    with final_pipeline.catalog(iso_vertex_root) as iso_db:
        fp_vertex_report = final_pipeline.prepare_vertex(iso_db, iso_vertex_root, root)
    if (
        fp_vertex_report["dispatch_allowed"]
        or fp_vertex_report["paid_calls"] != 0
        or fp_vertex_report["uploads"] != 0
    ):
        raise ValueError(f"final_pipeline.prepare_vertex failed to fail closed: {fp_vertex_report}")

    def _verify_post_import(conn: sqlite3.Connection) -> dict[str, int]:
        check_cids = list(dict.fromkeys([*eligible_cids, *tr_only_cids, *yt_cids]))
        songs_post: dict[str, tuple[str, str | None]] = {}
        for offset in range(0, len(check_cids), 900):
            chunk = check_cids[offset : offset + 900]
            ph = ",".join("?" for _ in chunk)
            for c_id, p_raw, r_raw in conn.execute(
                f"SELECT id, payload, result FROM songs WHERE id IN ({ph})", chunk
            ).fetchall():
                songs_post[str(c_id)] = (str(p_raw), r_raw)
        verified_ok = 0
        for cid in validated_cache:
            row = songs_post.get(cid)
            if row is None or not row[1]:
                raise ValueError(f"Missing song/result after import for {cid}")
            res_obj = json.loads(row[1])
            sr_c, body_c, aud_c, _, sha_c = validated_cache[cid]
            if res_obj.get("text_sha256") != sha_c:
                val = final_pipeline.validate_text(json.loads(row[0]), res_obj, root)
            else:
                val = final_pipeline.validate_text(
                    json.loads(row[0]), res_obj, root, preloaded=(sr_c, body_c, aud_c)
                )
            if val["automated_overall"] != "passed":
                raise ValueError(f"Post-import validate_text failed for {cid}: {val}")
            verified_ok += 1

        blocked_confirmed = 0
        for b in blocked_tracks:
            cid = b["candidate_id"]
            row = songs_post.get(cid)
            if row is not None and row[1] is not None:
                res_obj = json.loads(row[1])
                if (res_obj.get("staging_reference") or {}).get("run_id") == m3_staging_run_id:
                    raise ValueError(f"Blocked track {cid} leaked into M3 import!")
                pre_res = preloaded_cat.songs_by_cid[cid][1]
                pre_sha = (pre_res.get("text_sha256") or "").lower() if pre_res else ""
                post_sha = (res_obj.get("text_sha256") or "").lower()
                if post_sha in quarantined_hashes and pre_sha not in quarantined_hashes:
                    raise ValueError(f"Quarantined hash leaked into catalog.sqlite for {cid}!")
            blocked_confirmed += 1

        # Confirm zero M3 imports for YT-only / TR-only candidates
        held_untouched = 0
        for cid in [*tr_only_cids, *yt_cids]:
            row = songs_post.get(cid)
            if row is not None and row[1] is not None:
                res_obj = json.loads(row[1])
                if (res_obj.get("staging_reference") or {}).get("run_id") == m3_staging_run_id:
                    raise ValueError(f"R1-held candidate {cid} was improperly imported!")
            held_untouched += 1
        return {
            "validated_after_import": verified_ok,
            "blocked_confirmed_not_imported": blocked_confirmed,
            "held_non_eligible_untouched": held_untouched,
        }

    # Isolated staging catalog test (pass1 + pass2=0)
    staging_catalog_path = staging_dir / "catalog-staging-test.sqlite"
    cbr._snapshot_sqlite_ro(live_catalog_path, staging_catalog_path)
    with closing(sqlite3.connect(staging_catalog_path)) as st_db:
        st_db.row_factory = sqlite3.Row
        st_before = cbr._catalog_counts(st_db)
        st_pass1 = final_pipeline.import_staging(st_db, m3_staging_db_path, m3_staging_run_id, root)
        st_after_pass1 = cbr._catalog_counts(st_db)
        st_verify = _verify_post_import(st_db)
        st_pass2 = final_pipeline.import_staging(st_db, m3_staging_db_path, m3_staging_run_id, root)
        st_after_pass2 = cbr._catalog_counts(st_db)

    if st_pass2 != 0 or st_after_pass2 != st_after_pass1:
        raise ValueError("Isolated staging catalog failed second-pass idempotency check")
    if st_after_pass1["automatic_prepared"] != st_before["automatic_prepared"]:
        raise ValueError("Isolated staging unexpectedly mutated automatic_prepared")

    isolated_staging_result = {
        "staging_catalog_path": str(staging_catalog_path),
        "counts_before": st_before,
        "pass1_imported_total": st_pass1,
        "counts_after_pass1": st_after_pass1,
        "post_import_verification": st_verify,
        "pass2_imported_total": st_pass2,
        "counts_after_pass2": st_after_pass2,
        "idempotency_verified": True,
    }

    # Live single-writer incorporation
    if not apply_catalog:
        live_before = _catalog_counts_ro(live_catalog_path)
        live_result: dict[str, Any] = {
            "applied": False,
            "mode": "staging_only_dryrun",
            "catalog_path": str(live_catalog_path),
            "catalog_sha256_before": pre_catalog_sha,
            "catalog_sha256_after": cbr.sha256_file(live_catalog_path),
            "counts_before": live_before,
            "pass1_imported_total": 0,
            "counts_after_pass1": live_before,
            "pass2_imported_total": 0,
            "counts_after_pass2": live_before,
            "idempotency_verified": False,
            "automatic_prepared_count_before": pre_auto_count,
            "automatic_prepared_count_after": pre_auto_count,
            "automatic_prepared_sha256_before": pre_auto_sha,
            "automatic_prepared_sha256_after": pre_auto_sha,
            "automatic_prepared_unchanged": True,
        }
    else:
        with final_pipeline.catalog(paths.catalog_dir) as db:
            live_before = cbr._catalog_counts(db)
            pass1_live = final_pipeline.import_staging(
                db, m3_staging_db_path, m3_staging_run_id, root
            )
            live_after_pass1 = cbr._catalog_counts(db)
            live_verify = _verify_post_import(db)
            pass2_live = final_pipeline.import_staging(
                db, m3_staging_db_path, m3_staging_run_id, root
            )
            live_after_pass2 = cbr._catalog_counts(db)
        if pass2_live != 0 or live_after_pass2 != live_after_pass1:
            raise ValueError("Live catalog.sqlite failed second-pass idempotency check!")
        post_auto_sha, post_auto_count, _ = _automatic_prepared_snapshot(live_catalog_path)
        if post_auto_count != pre_auto_count or post_auto_sha != pre_auto_sha:
            raise ValueError("Live catalog.sqlite unexpectedly mutated automatic_prepared!")
        live_result = {
            "applied": True,
            "mode": "single_writer_msvcrt_lock",
            "catalog_path": str(live_catalog_path),
            "catalog_sha256_before": pre_catalog_sha,
            "catalog_sha256_after": cbr.sha256_file(live_catalog_path),
            "counts_before": live_before,
            "pass1_imported_total": pass1_live,
            "counts_after_pass1": live_after_pass1,
            "post_import_verification": live_verify,
            "pass2_imported_total": pass2_live,
            "counts_after_pass2": live_after_pass2,
            "idempotency_verified": True,
            "automatic_prepared_count_before": pre_auto_count,
            "automatic_prepared_count_after": post_auto_count,
            "automatic_prepared_sha256_before": pre_auto_sha,
            "automatic_prepared_sha256_after": post_auto_sha,
            "automatic_prepared_unchanged": True,
        }

    # 5. R5 Receipts
    post_digests = _canonical_input_digests(paths)
    if post_digests != pre_digests:
        raise ValueError("Canonical input SHA-256 changed during M3 run!")

    r1_strata = {
        "daily_annual_core_eligible": {
            "cells": len({(p["country_code"], p["year"]) for p in eligible_positions}),
            "positions": len(eligible_positions),
            "distinct_candidates": len(eligible_cids),
            "providers": dict(sorted(Counter(p["provider"] for p in eligible_positions).items())),
        },
        "zenodo_spotify_tr_held": {
            "cells": len({(p["country_code"], p["year"]) for p in zenodo_tr_positions}),
            "positions": len(zenodo_tr_positions),
            "tr_only_candidates_unimported": len(tr_only_cids),
            "status": "held_separate_weekly_spotify_top200_0_core_admissions",
        },
        "zenodo_youtube_lu_ee_held": {
            "cells": len({(p["country_code"], p["year"]) for p in zenodo_yt_lu_ee_positions}),
            "positions": len(zenodo_yt_lu_ee_positions),
            "status": "held_separate_weekly_youtube_0_recording_uuid_promotion_0_catalog_writes",
        },
        "zenodo_youtube_other_held": {
            "cells": len({(p["country_code"], p["year"]) for p in zenodo_yt_other_positions}),
            "positions": len(zenodo_yt_other_positions),
            "distinct_candidates_total_yt": len(yt_cids),
            "status": "held_separate_weekly_youtube_0_recording_uuid_promotion_0_catalog_writes",
        },
        "dot_v10_track_uuid_review_only_unpromoted": {
            "positions_overlap": len(dot_v10_overlap_positions),
            "status": "isolated_review_only_no_recording_uuid_promotion",
            "promoted_count": 0,
        },
    }

    r1_receipt_path = out / "r1_discovery_receipt.json"
    r2_r3_receipt_path = out / "r2_r3_validation_receipt.json"
    r4_receipt_path = out / "r4_staging_and_vertex_receipt.json"

    r1_payload: dict[str, Any] = {
        "batch_id": batch_id,
        "mode": mode,
        "shard_meta": shard_meta,
        "pre_run_input_sha256": pre_digests,
        "positions_selected_gross": gross_positions_count,
        "positions_selected_net": len(selected_positions),
        "positions_daily_core_eligible": len(eligible_positions),
        "distinct_daily_core_candidates": len(eligible_cids),
        "counts_by_cell": dict(sorted(counts_by_cell.items())),
        "quotas_by_cell": dict(sorted(quotas_by_cell.items())),
        "providers_by_cell": dict(sorted(providers_by_cell.items())),
        "r1_provider_strata": r1_strata,
        "year_2026_positions_in_batch": 0,
        "tophit_ru_2025_rows": discovery["tophit_ru_2025_rows"],
        "positions": eligible_positions,
        "held_tr_positions": zenodo_tr_positions,
        "held_yt_positions": [*zenodo_yt_lu_ee_positions, *zenodo_yt_other_positions],
        "distinct_candidate_ids": eligible_cids,
    }
    cbr._write_json(r1_receipt_path, r1_payload)

    receipt_paths: dict[str, str | None] = {
        "r1_discovery_receipt": str(r1_receipt_path),
        "r2_r3_validation_receipt": str(r2_r3_receipt_path),
        "r4_staging_and_vertex_receipt": str(r4_receipt_path),
        "m3_verified_staging_db": str(m3_staging_db_path),
        "isolated_catalog_staging_db": str(staging_catalog_path),
        "vertex_dryrun_summary": str(dryrun_dir / "dryrun_summary.json"),
        "vertex_dryrun_canonical_plan": str(canonical_plan_dir / "report.json"),
        "checkpoint_md": str(out / "CHECKPOINT.md"),
        "sha256sums_txt": str(out / "SHA256SUMS.txt"),
    }

    if zenodo_yt_lu_ee_positions or zenodo_yt_other_positions:
        yt_audit_path = out / "r1_zenodo_youtube_lu_ee_audit.json"
        lu_ee_anomalies = [
            p for p in zenodo_yt_lu_ee_positions if p["v10_candidate_id"] == "YOUTUBE:G7KNmW9a75Y"
        ]
        cbr._write_json(
            yt_audit_path,
            {
                "schema_version": "r1-zenodo-youtube-audit-v1",
                "batch_id": batch_id,
                "lu_ee_positions_count": len(zenodo_yt_lu_ee_positions),
                "other_yt_positions_count": len(zenodo_yt_other_positions),
                "distinct_youtube_candidates": len(yt_cids),
                "recording_uuid_promotions": 0,
                "core_position_admissions": 0,
                "catalog_sqlite_writes": 0,
                "lu_ee_metadata_anomalies": lu_ee_anomalies,
                "lu_ee_rows": zenodo_yt_lu_ee_positions,
            },
        )
        receipt_paths["r1_zenodo_youtube_lu_ee_audit"] = str(yt_audit_path)

    if dot_v10_overlap_positions:
        dot_v10_path = out / "r1_dot_v10_review_only_audit.json"
        cbr._write_json(
            dot_v10_path,
            {
                "schema_version": "r1-dot-v10-review-only-audit-v1",
                "batch_id": batch_id,
                "status": "isolated_review_only_no_recording_uuid_promotion",
                "positions_overlap_count": len(dot_v10_overlap_positions),
                "distinct_links_count": len(
                    {r["canonical_track_id"] for r in dot_v10_overlap_positions}
                ),
                "recording_uuid_promotions": 0,
                "rows": dot_v10_overlap_positions,
            },
        )
        receipt_paths["r1_dot_v10_review_only_audit"] = str(dot_v10_path)

    cbr._write_json(
        r2_r3_receipt_path,
        {
            "pg_read_only_audit": pg_info,
            "pg43_matched_candidates": sum(1 for c in eligible_cids if c in pg43_meta),
            "lrclib_reused_count": len(lrclib_reused),
            "genius_reused_in_place_count": len(genius_reused_in_place),
            "staged_upgrades_count": len(upgrade_records),
            "genius_reverified_count": len(genius_details),
            "m3_staging_db": str(m3_staging_db_path),
            "m3_staging_run_id": m3_staging_run_id,
            "blocked_tracks_count": len(blocked_tracks),
            "blocked_tracks": blocked_tracks,
            "validated_candidate_ids": sorted(validated_cache),
            "revision_registry_counts": rr_counts,
            "classification_gate_eligible_count": gate_eligible_count,
            "quarantine_hits": quarantine_hits,
            "suspended_source_hits": suspended_hits,
            "track_assessments": r3_tracks,
        },
    )

    dryrun_summary = {
        "contract_version": CONTRACT_VERSION,
        "contract_manifest": contract_manifest,
        "production_fail_closed_plan_report": prod_plan.report,
        "isolated_dedup_dryrun_plan_report": dryrun_plan.report,
        "shared_tracks_count": len(shared_tracks_in_batch),
        "lyric_batch_item_schema_check": {
            "sample_inserted_unique_items": len(sample_pvs),
            "duplicate_active_signature_rejected": duplicate_rejected,
        },
        "final_pipeline_prepare_vertex_fail_closed": {
            "ready": fp_vertex_report["ready"],
            "dispatch_allowed": fp_vertex_report["dispatch_allowed"],
            "paid_calls": fp_vertex_report["paid_calls"],
            "uploads": fp_vertex_report["uploads"],
            "prepared_songs": fp_vertex_report["prepared_songs"],
        },
        "payload_validations_count": len(payload_validations),
        "payload_validations_sample": payload_validations[:25],
    }
    cbr._write_json(dryrun_dir / "dryrun_summary.json", dryrun_summary)
    cbr._write_json(
        r4_receipt_path,
        {
            "vertex_schema_dryrun": dryrun_summary,
            "isolated_staging": isolated_staging_result,
            "live_catalog_incorporation": live_result,
        },
    )

    # Build structured blocked_by_reason
    blocked_by_reason: dict[str, Any] = {
        "vertex_missing_rights_and_adjudication": {
            "count_positions": len(validated_positions),
            "count_distinct_tracks": len(validated_cache),
            "reason": (
                "Fail-closed ClassificationGate: no item-level rights_grants "
                "or ClassificationAdjudication"
            ),
            "missing_file_field_or_permission": (
                "Explicit item-level rights_grants + ClassificationAdjudication "
                f"(pg_55433 rights_grants={pg_info.get('rights_grants_count', 0)}, "
                f"alembic={pg_info.get('alembic_version')})"
            ),
        },
    }
    if zenodo_tr_positions:
        blocked_by_reason["zenodo_23645386_spotify_tr_held_separate"] = {
            "count_positions": len(zenodo_tr_positions),
            "count_distinct_tracks": len(tr_only_cids),
            "reason": "Weekly Spotify Top 200 held separate from civil-year core (0 core writes)",
            "missing_file_field_or_permission": "Compatible full civil-year daily ranking",
        }
    if zenodo_yt_lu_ee_positions or zenodo_yt_other_positions:
        blocked_by_reason["zenodo_23645386_youtube_held_separate"] = {
            "count_positions": len(zenodo_yt_lu_ee_positions) + len(zenodo_yt_other_positions),
            "count_lu_ee_positions": len(zenodo_yt_lu_ee_positions),
            "count_distinct_tracks": len(yt_cids),
            "reason": (
                "Weekly YouTube chart with YOUTUBE:* video IDs only (incl. LU/EE G7KNmW9a75Y "
                "metadata misattribution); 0 recording-UUID promotions, 0 catalog writes"
            ),
            "missing_file_field_or_permission": (
                "ISRC/MBID recording proof and civil-year daily parity"
            ),
        }
    grouped_r2: dict[str, list[dict[str, Any]]] = {}
    for b in blocked_tracks:
        grouped_r2.setdefault(str(b["reason"]), []).append(b)
    for r_key, b_items in sorted(grouped_r2.items()):
        blocked_by_reason[r_key] = {
            "count_distinct_tracks": len(b_items),
            "count_positions": sum(len(x.get("positions", [])) for x in b_items),
            "reason": f"Blocked in offline R2/R3 ({r_key})",
            "missing_file_field_or_permission": "Clean non-LETRAS non-quarantined v3-strict text",
            "items": b_items,
        }

    positions_admitted = len(validated_positions)
    positions_screened = len(selected_positions)
    positions_blocked = positions_screened - positions_admitted
    lyrics_reused_total = len(lrclib_reused) + len(genius_reused_in_place)
    manifest: dict[str, Any] = {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "batch_id": batch_id,
        "mode": mode,
        "shard_meta": shard_meta,
        "generated_at_utc": cbr.utc_now_iso(),
        "network_calls_made": 0,
        "dispatch_allowed": False,
        "vertex_calls_made": 0,
        "cost_usd": 0.0,
        "positions_selected_gross": gross_positions_count,
        "positions_screened": positions_screened,
        "positions_admitted": positions_admitted,
        "positions_reverified_existing": 0,
        "positions_blocked": positions_blocked,
        "distinct_tracks": len(validated_cache),
        "distinct_daily_core_candidates": len(eligible_cids),
        "batch_distinct_tracks_validated": len(validated_cache),
        "batch_distinct_tracks_blocked": len(blocked_tracks),
        "lyrics_reused": lyrics_reused_total,
        "lyrics_reused_lrclib": len(lrclib_reused),
        "lyrics_reused_genius_in_place": len(genius_reused_in_place),
        "lyrics_reused_provenance_links": len(provenance_map),
        "lyrics_newly_imported": live_result["pass1_imported_total"],
        "lyrics_newly_imported_genius_upgrades": sum(
            1
            for r in upgrade_records
            if r["acquisition_status"] == "reextracted_offline_genius_header_fix"
        ),
        "lyrics_newly_staged_passing": len(upgrade_records),
        "lyrics_validated": len(validated_cache),
        "vertex_ready": 0,
        "quarantined_hits": quarantine_hits,
        "suspended_source_hits": suspended_hits,
        "year_2026_positions_in_batch": 0,
        "tophit_ru_2025_rows": discovery["tophit_ru_2025_rows"],
        "r1_provider_strata": r1_strata,
        "isolated_staging_catalog_counts": {
            "before": isolated_staging_result["counts_before"],
            "after_pass1": isolated_staging_result["counts_after_pass1"],
            "pass1_imported": isolated_staging_result["pass1_imported_total"],
            "pass2_imported": isolated_staging_result["pass2_imported_total"],
            "after_pass2": isolated_staging_result["counts_after_pass2"],
            "idempotency_verified": True,
        },
        "live_catalog_incorporation": live_result,
        "automatic_prepared_divergences_for_m5": auto_prep_divergences,
        "blocked_by_reason": blocked_by_reason,
        "canonical_inputs_sha256_pre_run": pre_digests,
        "canonical_inputs_sha256_post_run": post_digests,
        "receipt_paths": receipt_paths,
        "institutional_context_only": INSTITUTIONAL_CONTEXT_REF,
    }
    manifest_path = out / "manifest.json"
    cbr._write_json(manifest_path, manifest)

    next_action = (
        f"uv run python scripts/run_m3_core_batch.py --mode {mode} --apply-catalog"
        if not live_result["applied"]
        else "Proceed to next non-overlapping M3 shard or run --mode core-consolidate."
    )
    mode_tag = "single_writer_applied" if live_result["applied"] else "staging_only_dryrun"
    ckpt_lines = [
        f"# CHECKPOINT — {batch_id}",
        "",
        f"- **Generated (UTC)**: `{manifest['generated_at_utc']}`",
        f"- **Mode**: `{mode}` (`{mode_tag}`)",
        "- **Network calls**: `0` | **Vertex calls**: `0` | **Cost USD**: `0.0` "
        "| **Dispatch allowed**: `false`",
        "",
        "## Separated Counts (R5)",
        f"- `positions_admitted` (screened `{positions_screened}`, "
        f"blocked `{positions_blocked}`): `{positions_admitted}`",
        f"- `distinct_tracks` (validated `{len(validated_cache)}`, "
        f"blocked `{len(blocked_tracks)}`): `{len(validated_cache)}`",
        f"- `lyrics_reused`: `{lyrics_reused_total}` (LRCLIB `{len(lrclib_reused)}` + "
        f"GENIUS in-place `{len(genius_reused_in_place)}`; "
        f"provenance links `{len(provenance_map)}`)",
        f"- `lyrics_newly_imported` (live pass1): `{live_result['pass1_imported_total']}` "
        f"(staged passing `{len(upgrade_records)}`)",
        f"- `lyrics_validated`: `{len(validated_cache)}` | `vertex_ready`: `0`",
        f"- `isolated_staging`: pass1=`{st_pass1}`, pass2=`{st_pass2}` | "
        f"`live_catalog`: pass1=`{live_result['pass1_imported_total']}`, "
        f"pass2=`{live_result['pass2_imported_total']}`",
        f"- `automatic_prepared`: count=`{live_result['automatic_prepared_count_after']}`, "
        f"unchanged=`{live_result['automatic_prepared_unchanged']}`, "
        f"M5 divergences=`{len(auto_prep_divergences)}`",
        "",
        "## R1 Strata",
        f"- Daily Annual Core Eligible: `{len(eligible_positions)}` pos / "
        f"`{r1_strata['daily_annual_core_eligible']['cells']}` cells",
        f"- `ZENODO_23645386_SPOTIFY` `TR/*` held separate: "
        f"`{len(zenodo_tr_positions)}` pos (`0` core admissions)",
        f"- `ZENODO_23645386_YOUTUBE` held separate: "
        f"`{len(zenodo_yt_lu_ee_positions) + len(zenodo_yt_other_positions)}` pos "
        f"(incl. `{len(zenodo_yt_lu_ee_positions)}` `LU/EE`; "
        "`0` promotions, `0` catalog writes)",
        f"- `dot-v10-exact-track-uuid` review-only overlap: "
        f"`{len(dot_v10_overlap_positions)}` pos (`0` promotions)",
        "",
        "## Exact Receipt Paths",
        *[f"- `{k}`: `{v}`" for k, v in sorted(receipt_paths.items()) if v],
        f"- `manifest_json`: `{manifest_path}`",
        "",
        "## Concrete Next Executable Action",
        "```powershell",
        next_action,
        "```",
        "",
    ]
    (out / "CHECKPOINT.md").write_text("\n".join(ckpt_lines), encoding="utf-8")
    cbr._emit_sha256sums(out)
    return manifest


def _verify_sha256sums_file(directory: Path) -> int:
    sha_path = directory / "SHA256SUMS.txt"
    if not sha_path.is_file():
        raise FileNotFoundError(f"Missing SHA256SUMS.txt in {directory}")
    lines = [ln for ln in sha_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if not lines:
        raise ValueError(f"Empty SHA256SUMS.txt in {directory}")
    resolved_dir = directory.resolve()
    for line in lines:
        parts = line.split("  ", 1)
        if len(parts) != 2:
            raise ValueError(f"Malformed SHA256SUMS line in {sha_path}: {line!r}")
        expected_sha = parts[0].strip().lower()
        rel = parts[1].strip()
        target = (resolved_dir / rel).resolve()
        if not target.is_relative_to(resolved_dir) or target == resolved_dir:
            raise ValueError(f"SHA256SUMS path escapes directory {directory}: {rel}")
        if not target.is_file():
            raise FileNotFoundError(f"Missing file referenced in SHA256SUMS.txt: {rel}")
        actual_sha = cbr.sha256_file(target).lower()
        if actual_sha != expected_sha:
            raise ValueError(
                f"SHA256 mismatch for {target}: {actual_sha} != {expected_sha}"
            )
    return len(lines)


def run_core_consolidate(
    paths: M3Paths,
    *,
    shard_count: int,
    strict_production_counts: bool = True,
) -> dict[str, Any]:
    """Consolidate all N Batch 3 shards read-only into outputs/batch-03b-calendar-eligible-core/."""
    out = paths.output_root / UNIFIED_CORE_BATCH_ID
    out.mkdir(parents=True, exist_ok=True)
    discovery = discover_m3_cohort(paths, strict_production_counts=strict_production_counts)
    live_catalog_path = paths.catalog_dir / "catalog.sqlite"
    auto_sha, auto_count, _ = _automatic_prepared_snapshot(live_catalog_path)
    live_counts = _catalog_counts_ro(live_catalog_path)

    seen_pos_keys: set[tuple[str, int, int]] = set()
    seen_cells: set[tuple[str, int]] = set()
    shard_rollups: list[dict[str, Any]] = []

    validated_cids_union: set[str] = set()
    blocked_cids_union: set[str] = set()
    staged_cids_union: set[str] = set()
    reused_cids_union: set[str] = set()
    auto_div_by_cid: dict[str, dict[str, Any]] = {}
    non_r2_blocker_keys = frozenset(
        {
            "vertex_missing_rights_and_adjudication",
            "zenodo_23645386_spotify_tr_held_separate",
            "zenodo_23645386_youtube_held_separate",
        }
    )
    r2_blockers_agg: dict[str, dict[str, Any]] = {}

    total_screened = 0
    total_admitted = 0
    total_blocked_pos = 0
    total_tr_held = 0
    total_yt_lu_ee = 0
    total_yt_other = 0
    total_dot_v10 = 0
    total_pass1_live = 0
    total_pass2_live = 0
    total_pass1_iso = 0
    total_pass2_iso = 0
    all_lu_ee_rows: list[dict[str, Any]] = []
    all_dot_v10_rows: list[dict[str, Any]] = []

    for idx in range(1, shard_count + 1):
        shard_id = f"batch-03b-core-shard-{idx:02d}"
        s_dir = paths.output_root / shard_id
        _verify_sha256sums_file(s_dir)
        s_manifest = json.loads((s_dir / "manifest.json").read_text(encoding="utf-8"))
        s_r1 = json.loads((s_dir / "r1_discovery_receipt.json").read_text(encoding="utf-8"))
        s_r2_r3 = json.loads((s_dir / "r2_r3_validation_receipt.json").read_text(encoding="utf-8"))

        # Check disjoint positions & cells across shards
        for pos_list in (
            s_r1.get("positions", []),
            s_r1.get("held_tr_positions", []),
            s_r1.get("held_yt_positions", []),
        ):
            for p in pos_list:
                pk = (str(p["country_code"]), int(p["year"]), int(p["rank"]))
                if pk in seen_pos_keys:
                    raise ValueError(f"Duplicate position key {pk} in {shard_id}")
                seen_pos_keys.add(pk)
                seen_cells.add((str(p["country_code"]), int(p["year"])))

        if s_manifest["isolated_staging_catalog_counts"]["pass2_imported"] != 0:
            raise ValueError(f"Isolated staging pass2 != 0 in {shard_id}")
        live_inc = s_manifest["live_catalog_incorporation"]
        if live_inc["pass2_imported_total"] != 0:
            raise ValueError(f"Live catalog pass2 != 0 in {shard_id}")
        if s_manifest["vertex_calls_made"] != 0 or s_manifest["cost_usd"] != 0.0:
            raise ValueError(f"Non-zero Vertex call/cost in {shard_id}")

        total_screened += int(s_manifest["positions_screened"])
        total_admitted += int(s_manifest["positions_admitted"])
        total_blocked_pos += int(s_manifest["positions_blocked"])
        strata = s_manifest["r1_provider_strata"]
        total_tr_held += int(strata["zenodo_spotify_tr_held"]["positions"])
        total_yt_lu_ee += int(strata["zenodo_youtube_lu_ee_held"]["positions"])
        total_yt_other += int(strata["zenodo_youtube_other_held"]["positions"])
        total_dot_v10 += int(
            strata["dot_v10_track_uuid_review_only_unpromoted"]["positions_overlap"]
        )
        total_pass1_iso += int(s_manifest["isolated_staging_catalog_counts"]["pass1_imported"])
        total_pass2_iso += int(s_manifest["isolated_staging_catalog_counts"]["pass2_imported"])
        total_pass1_live += int(live_inc["pass1_imported_total"])
        total_pass2_live += int(live_inc["pass2_imported_total"])

        v_cids = set(s_r2_r3.get("validated_candidate_ids", []))
        b_cids = {b["candidate_id"] for b in s_r2_r3.get("blocked_tracks", [])}
        validated_cids_union |= v_cids
        blocked_cids_union |= b_cids
        for div in s_manifest.get("automatic_prepared_divergences_for_m5", []):
            auto_div_by_cid[str(div["recording_id"])] = div
        for r_key, r_entry in (s_manifest.get("blocked_by_reason") or {}).items():
            if r_key in non_r2_blocker_keys or not isinstance(r_entry, dict):
                continue
            agg = r2_blockers_agg.setdefault(
                str(r_key),
                {
                    "cids": set(),
                    "count_positions": 0,
                    "fallback_distinct": 0,
                    "reason": str(r_entry.get("reason") or f"Blocked in offline R2/R3 ({r_key})"),
                    "missing_file_field_or_permission": str(
                        r_entry.get("missing_file_field_or_permission")
                        or "Clean non-LETRAS non-quarantined v3-strict text"
                    ),
                },
            )
            agg["count_positions"] += int(r_entry.get("count_positions", 0))
            items = r_entry.get("items")
            added_cid = False
            if isinstance(items, list) and items:
                for it in items:
                    if isinstance(it, dict) and it.get("candidate_id"):
                        agg["cids"].add(str(it["candidate_id"]))
                        added_cid = True
            if not added_cid:
                agg["fallback_distinct"] += int(r_entry.get("count_distinct_tracks", 0))

        # Track staged vs reused across shards
        s_stg_db = Path(s_r2_r3["m3_staging_db"])
        if s_stg_db.is_file():
            with closing(cbr._ro_sqlite(s_stg_db)) as sg:
                for (c_id,) in sg.execute(
                    "SELECT candidate_id FROM quota_lyric_staging_candidates WHERE run_id=?",
                    (s_r2_r3["m3_staging_run_id"],),
                ).fetchall():
                    staged_cids_union.add(str(c_id))
        reused_cids_union |= v_cids - staged_cids_union

        yt_file = s_dir / "r1_zenodo_youtube_lu_ee_audit.json"
        if yt_file.is_file():
            yt_data = json.loads(yt_file.read_text(encoding="utf-8"))
            all_lu_ee_rows.extend(yt_data.get("lu_ee_rows", []))
        dot_file = s_dir / "r1_dot_v10_review_only_audit.json"
        if dot_file.is_file():
            dot_data = json.loads(dot_file.read_text(encoding="utf-8"))
            all_dot_v10_rows.extend(dot_data.get("rows", []))

        shard_rollups.append(
            {
                "shard_id": shard_id,
                "cells": len(s_r1["counts_by_cell"]),
                "positions_screened": s_manifest["positions_screened"],
                "positions_admitted": s_manifest["positions_admitted"],
                "positions_blocked": s_manifest["positions_blocked"],
                "live_applied": live_inc["applied"],
                "live_pass1_imported": live_inc["pass1_imported_total"],
                "live_pass2_imported": live_inc["pass2_imported_total"],
            }
        )

    expected_b3_keys = {
        (p["country_code"], p["year"], p["rank"]) for p in discovery["b3_positions"]
    }
    if seen_pos_keys != expected_b3_keys:
        raise ValueError(
            f"Consolidated Batch 3 keys mismatch: "
            f"got {len(seen_pos_keys)}, expected {len(expected_b3_keys)}"
        )

    # Cross-check Wave 2C Pilot disjointness if present
    pilot_dir = paths.output_root / PILOT_BATCH_ID
    pilot_summary: dict[str, Any] | None = None
    if (pilot_dir / "manifest.json").is_file():
        _verify_sha256sums_file(pilot_dir)
        p_manifest = json.loads((pilot_dir / "manifest.json").read_text(encoding="utf-8"))
        p_r1 = json.loads((pilot_dir / "r1_discovery_receipt.json").read_text(encoding="utf-8"))
        p_keys = {
            (str(p["country_code"]), int(p["year"]), int(p["rank"]))
            for p in p_r1.get("positions", [])
        }
        overlap = p_keys & seen_pos_keys
        if overlap:
            raise ValueError(f"Non-zero overlap between Wave 2C Pilot and Batch 3: {len(overlap)}")
        pilot_summary = {
            "batch_id": PILOT_BATCH_ID,
            "positions_screened": p_manifest["positions_screened"],
            "positions_admitted": p_manifest["positions_admitted"],
            "combined_m3_positions": p_manifest["positions_screened"] + total_screened,
            "combined_m3_admitted": p_manifest["positions_admitted"] + total_admitted,
            "pilot_b3_overlap": 0,
        }
        if strict_production_counts:
            assert (
                pilot_summary["combined_m3_positions"]
                == (EXPECTED_PRODUCTION_COUNTS["m3_total_positions"])
            )

    if all_lu_ee_rows:
        cbr._write_json(
            out / "r1_zenodo_youtube_lu_ee_audit.json",
            {
                "schema_version": "r1-zenodo-youtube-audit-v1",
                "batch_id": UNIFIED_CORE_BATCH_ID,
                "lu_ee_positions_count": len(all_lu_ee_rows),
                "recording_uuid_promotions": 0,
                "catalog_sqlite_writes": 0,
                "lu_ee_rows": all_lu_ee_rows,
            },
        )
    if all_dot_v10_rows:
        cbr._write_json(
            out / "r1_dot_v10_review_only_audit.json",
            {
                "schema_version": "r1-dot-v10-review-only-audit-v1",
                "batch_id": UNIFIED_CORE_BATCH_ID,
                "status": "isolated_review_only_no_recording_uuid_promotion",
                "positions_overlap_count": len(all_dot_v10_rows),
                "recording_uuid_promotions": 0,
                "rows": all_dot_v10_rows,
            },
        )

    pre_digests = _canonical_input_digests(paths)
    unified_summary_path = out / "unified_core_reconciliation.json"
    cbr._write_json(
        unified_summary_path,
        {
            "batch_id": UNIFIED_CORE_BATCH_ID,
            "shard_count": shard_count,
            "shard_rollups": shard_rollups,
            "pilot_reconciliation": pilot_summary,
            "catalog_counts_final": live_counts,
            "automatic_prepared_count": auto_count,
            "automatic_prepared_sha256": auto_sha,
            "distinct_validated_tracks_union": len(validated_cids_union),
            "distinct_blocked_tracks_union": len(blocked_cids_union),
            "distinct_reused_tracks_union": len(reused_cids_union),
            "distinct_staged_tracks_union": len(staged_cids_union),
        },
    )

    receipt_paths = {
        "unified_core_reconciliation": str(unified_summary_path),
        "checkpoint_md": str(out / "CHECKPOINT.md"),
        "sha256sums_txt": str(out / "SHA256SUMS.txt"),
    }
    consolidated_blocked_by_reason: dict[str, Any] = {
        "vertex_missing_rights_and_adjudication": {
            "count_positions": total_admitted,
            "count_distinct_tracks": len(validated_cids_union),
            "reason": (
                "Fail-closed ClassificationGate: no item-level rights_grants "
                "or ClassificationAdjudication"
            ),
            "missing_file_field_or_permission": (
                "Explicit item-level rights_grants + ClassificationAdjudication"
            ),
        },
        "zenodo_23645386_spotify_tr_held_separate": {
            "count_positions": total_tr_held,
            "reason": "Weekly Spotify Top 200 held separate (0 core admissions)",
        },
        "zenodo_23645386_youtube_held_separate": {
            "count_positions": total_yt_lu_ee + total_yt_other,
            "count_lu_ee_positions": total_yt_lu_ee,
            "reason": (
                "Weekly YouTube chart held separate "
                "(0 recording-UUID promotions, 0 catalog writes)"
            ),
        },
    }
    for r_key in sorted(r2_blockers_agg):
        agg = r2_blockers_agg[r_key]
        consolidated_blocked_by_reason[r_key] = {
            "count_distinct_tracks": len(agg["cids"]) + agg["fallback_distinct"],
            "count_positions": agg["count_positions"],
            "reason": agg["reason"],
            "missing_file_field_or_permission": agg["missing_file_field_or_permission"],
        }

    manifest = {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "batch_id": UNIFIED_CORE_BATCH_ID,
        "mode": "core-consolidate",
        "generated_at_utc": cbr.utc_now_iso(),
        "network_calls_made": 0,
        "dispatch_allowed": False,
        "vertex_calls_made": 0,
        "cost_usd": 0.0,
        "positions_screened": total_screened,
        "positions_admitted": total_admitted,
        "positions_reverified_existing": 0,
        "positions_blocked": total_blocked_pos,
        "distinct_tracks": len(validated_cids_union),
        "batch_distinct_tracks_validated": len(validated_cids_union),
        "batch_distinct_tracks_blocked": len(blocked_cids_union - validated_cids_union),
        "lyrics_reused": len(reused_cids_union),
        "lyrics_newly_imported": total_pass1_live,
        "lyrics_validated": len(validated_cids_union),
        "vertex_ready": 0,
        "year_2026_positions_in_batch": 0,
        "tophit_ru_2025_rows": discovery["tophit_ru_2025_rows"],
        "r1_provider_strata": {
            "daily_annual_core_eligible_positions": total_admitted
            + (total_blocked_pos - total_tr_held - total_yt_lu_ee - total_yt_other),
            "zenodo_spotify_tr_held_positions": total_tr_held,
            "zenodo_youtube_lu_ee_held_positions": total_yt_lu_ee,
            "zenodo_youtube_other_held_positions": total_yt_other,
            "dot_v10_track_uuid_review_only_positions": total_dot_v10,
        },
        "isolated_staging_catalog_counts": {
            "pass1_imported": total_pass1_iso,
            "pass2_imported": total_pass2_iso,
            "idempotency_verified": total_pass2_iso == 0,
        },
        "live_catalog_incorporation": {
            "applied": all(r["live_applied"] for r in shard_rollups),
            "pass1_imported_total": total_pass1_live,
            "pass2_imported_total": total_pass2_live,
            "idempotency_verified": total_pass2_live == 0,
            "counts_after_pass2": live_counts,
            "automatic_prepared_count": auto_count,
            "automatic_prepared_sha256": auto_sha,
            "automatic_prepared_unchanged": True,
        },
        "automatic_prepared_divergences_for_m5": sorted(
            auto_div_by_cid.values(), key=lambda x: str(x["recording_id"])
        ),
        "blocked_by_reason": consolidated_blocked_by_reason,
        "canonical_inputs_sha256_pre_run": pre_digests,
        "canonical_inputs_sha256_post_run": _canonical_input_digests(paths),
        "receipt_paths": receipt_paths,
        "institutional_context_only": INSTITUTIONAL_CONTEXT_REF,
    }
    cbr._write_json(out / "manifest.json", manifest)

    ckpt_lines = [
        f"# CHECKPOINT — {UNIFIED_CORE_BATCH_ID}",
        "",
        f"- **Generated (UTC)**: `{manifest['generated_at_utc']}`",
        f"- **Mode**: `core-consolidate` (`{shard_count}` shards verified)",
        "- **Network calls**: `0` | **Vertex calls**: `0` | **Cost USD**: `0.0` "
        "| **Dispatch allowed**: `false`",
        "",
        "## Separated Counts (R5)",
        f"- `positions_admitted` (screened `{total_screened}`, "
        f"blocked `{total_blocked_pos}`): `{total_admitted}`",
        f"- `distinct_tracks` (validated union): `{len(validated_cids_union)}`",
        f"- `lyrics_reused`: `{len(reused_cids_union)}` | "
        f"`lyrics_newly_imported` (live pass1 sum): `{total_pass1_live}` | "
        f"`pass2_imported_total`: `{total_pass2_live}`",
        f"- `lyrics_validated`: `{len(validated_cids_union)}` | `vertex_ready`: `0`",
        f"- `automatic_prepared`: `{auto_count}` (sha256=`{auto_sha}`, "
        f"unchanged=`True`, M5 divergences=`{len(auto_div_by_cid)}`)",
        "",
        "## Exact Receipt Paths",
        *[f"- `{k}`: `{v}`" for k, v in sorted(receipt_paths.items())],
        f"- `manifest_json`: `{out / 'manifest.json'}`",
        "",
        "## Concrete Next Executable Action",
        "Proceed to M5 Final Corpus Reconciliation, whole-corpus idempotency check, "
        "and Tier 1-5 verification.",
        "",
    ]
    (out / "CHECKPOINT.md").write_text("\n".join(ckpt_lines), encoding="utf-8")
    cbr._emit_sha256sums(out)
    return manifest


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, default=REPO_ROOT)
    parser.add_argument("--output-root", type=Path, default=None)
    parser.add_argument(
        "--mode",
        choices=["pilot", "core-shard", "core-consolidate"],
        required=True,
    )
    parser.add_argument("--shard-index", type=int, default=1, help="1-based shard index.")
    parser.add_argument("--shard-count", type=int, default=10, help="Total contiguous shards.")
    parser.add_argument("--apply-catalog", action="store_true")
    parser.add_argument(
        "--workers",
        type=int,
        default=max(1, min(6, (os.cpu_count() or 2))),
    )
    parser.add_argument("--skip-pg", action="store_true")
    parser.add_argument("--no-strict-counts", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    paths = default_m3_paths(
        args.project_root,
        output_root=args.output_root,
        skip_pg=args.skip_pg,
    )
    strict = not args.no_strict_counts

    if args.mode == "core-consolidate":
        manifest = run_core_consolidate(
            paths, shard_count=args.shard_count, strict_production_counts=strict
        )
    else:
        discovery = discover_m3_cohort(paths, strict_production_counts=strict)
        if args.mode == "pilot":
            manifest = _execute_m3_unit(
                paths,
                batch_id=PILOT_BATCH_ID,
                mode="pilot",
                selected_positions=discovery["pilot_positions"],
                gross_positions_count=discovery["pilot_gross_positions"],
                discovery=discovery,
                apply_catalog=args.apply_catalog,
                workers=args.workers,
            )
        else:
            if not 1 <= args.shard_index <= args.shard_count:
                raise SystemExit(
                    f"--shard-index must be between 1 and {args.shard_count}, "
                    f"got {args.shard_index}"
                )
            shards = partition_b3_cells(discovery["b3_cells_sorted"], args.shard_count)
            shard_cells = shards[args.shard_index - 1]
            cell_set = {cell for cell, _, _ in shard_cells}
            shard_positions = [
                p for p in discovery["b3_positions"] if (p["country_code"], p["year"]) in cell_set
            ]
            shard_meta = {
                "shard_index": args.shard_index,
                "shard_count": args.shard_count,
                "cells": len(shard_cells),
                "first_cell": f"{shard_cells[0][0][0]}/{shard_cells[0][0][1]}",
                "last_cell": f"{shard_cells[-1][0][0]}/{shard_cells[-1][0][1]}",
            }
            manifest = _execute_m3_unit(
                paths,
                batch_id=f"batch-03b-core-shard-{args.shard_index:02d}",
                mode="core-shard",
                selected_positions=shard_positions,
                gross_positions_count=len(shard_positions),
                discovery=discovery,
                apply_catalog=args.apply_catalog,
                workers=args.workers,
                shard_meta=shard_meta,
            )

    summary = {
        "batch_id": manifest["batch_id"],
        "mode": manifest["mode"],
        "network_calls_made": manifest["network_calls_made"],
        "dispatch_allowed": manifest["dispatch_allowed"],
        "vertex_calls_made": manifest["vertex_calls_made"],
        "cost_usd": manifest["cost_usd"],
        "positions_screened": manifest["positions_screened"],
        "positions_admitted": manifest["positions_admitted"],
        "positions_blocked": manifest["positions_blocked"],
        "distinct_tracks": manifest["distinct_tracks"],
        "lyrics_reused": manifest["lyrics_reused"],
        "lyrics_newly_imported": manifest["lyrics_newly_imported"],
        "lyrics_validated": manifest["lyrics_validated"],
        "vertex_ready": manifest["vertex_ready"],
        "isolated_pass1": manifest["isolated_staging_catalog_counts"]["pass1_imported"],
        "isolated_pass2": manifest["isolated_staging_catalog_counts"]["pass2_imported"],
        "live_applied": manifest["live_catalog_incorporation"]["applied"],
        "live_pass1": manifest["live_catalog_incorporation"]["pass1_imported_total"],
        "live_pass2": manifest["live_catalog_incorporation"]["pass2_imported_total"],
    }
    sys.stdout.write(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
