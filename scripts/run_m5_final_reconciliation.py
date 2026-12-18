"""Milestone M5 Final Corpus Reconciliation, Carry-Forward Hardening & Vertex Readiness Audit.

Strictly read-only across live ``data/runtime/final-pipeline/catalog.sqlite``,
``quota_catalog.sqlite``, ``v10-annual-certificate-overlay-v2.sqlite``, all 22
staging SQLite databases, all M1-M4 ``outputs/`` receipts, and PostgreSQL ``55433``
(``options='-c default_transaction_read_only=on'``).

All write checks (``reconciled_catalog.sqlite``, ``idempotency-check-catalog.sqlite``,
``owner.lock`` contention test, and ``final_pipeline.prepare_vertex`` dry-run) execute
exclusively inside ``outputs/batch-08-final-corpus-reconciliation/staging/``.

Performs zero network/HTTP/Vertex calls (``vertex_calls_made=0``, ``cost_usd=0.0``,
``dispatch_allowed=false``) and never emits lyric bodies or credentials.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import shutil
import sqlite3
import sys
from collections import Counter
from collections.abc import Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid5

import psycopg
from sqlalchemy.engine import make_url

from chart_observatory import certified_batch_runner as cbr
from chart_observatory import final_pipeline
from chart_observatory.automatic_preparation import POLICY as AUTO_PREP_POLICY
from chart_observatory.config import Settings
from chart_observatory.db.models.corpus import LyricDocument
from chart_observatory.lyrics.canonical_vertex_requests import (
    MAX_UNIQUE_REQUESTS,
    plan_canonical_vertex_requests,
)
from chart_observatory.lyrics.classification_gate import ClassificationGate
from chart_observatory.lyrics.evaluation_cap import MAX_UNIQUE_VERTEX_EVALUATIONS
from chart_observatory.lyrics.identity_quarantine import (
    EXCLUDED_DECISIONS,
    load_quarantine_entries,
    load_suspended_sources,
)
from chart_observatory.lyrics.research_contract import contract
from chart_observatory.lyrics.text_quality import prepare_lyric_derivative

REPO_ROOT = Path(__file__).resolve().parents[1]
MANIFEST_SCHEMA_VERSION = "certified-batch-manifest-v1"
M5_BATCH_ID = "batch-08-final-corpus-reconciliation"
INSTITUTIONAL_CONTEXT_REF = "MG.202652246900"
_UUID_NAMESPACE = UUID("6ba7b810-9dad-11d1-80b4-00c04fd430c8")

M1_BATCH_ID = "batch-01-certified-multisource-core-17pos-16tracks"
M2A_BATCH_ID = "batch-02a-certified-multisource-screened-20261126T1253BRT-v3"
M2B_BATCH_ID = "batch-02b-certified-single-source-exact-20261126T1304BRT-v1"
M2C_BATCH_ID = "batch-02c-agy-lrclib-conflicts-and-zenodo-tr-reconciliation"
M3A_BATCH_ID = "batch-03a-wave2c-pilot"
M3B_CORE_BATCH_ID = "batch-03b-calendar-eligible-core"
M4_B4_BATCH_ID = "batch-04-provisional-and-ipf-stratum"
M4_B5_BATCH_ID = "batch-05-2026-partial-stratum"
M4_B6_BATCH_ID = "batch-06-tophit-ru2025-and-supplemental"
M4_B7_BATCH_ID = "batch-07-open-gaps-and-yt-crosswalk"
M4_Q_BATCH_ID = "batch-quarantine-cohort"

BATCH_25_HDU_ID = "batch-25-hdu-hr-supplemental-import-80-confirmed-20261201-01"
BATCH_26_NATIVE_ID = "batch-26-native-identity-lyric-import-49-20261201-01"
BATCH_26_ORMAX_ID = "batch-26-ormax-in-hindi-annual-top20-2024-2025-20261201-01"
BATCH_19_SCREEN_ID = "batch-19-annual-rank-source-screen-20261127-01"
BATCH_48_ECHO_ID = "batch-48-local-echo-cap-reconciliation-20261201-20261201-170137"
CODEX_SCREEN_BATCHES_27_30: tuple[str, ...] = (
    "batch-27-bd2022-official-spotify-youtube-route-screen-20261201-01",
    "batch-28-ao2019-youtube-official-route-screen-20261201-01",
    "batch-29-kz2021-apple-terms-screen-20261201-01",
    "batch-30-v151-open-cell-local-audit-20261201-01",
)

EXPECTED_M5_COUNTS: dict[str, int] = {
    "allocation_total_rows": 2_250,
    "allocation_allocated_cells": 2_178,
    "allocation_uninhabited_cells": 72,
    "allocation_cap_slots": 150_000,
    "occupied_positions": 69_032,
    "occupied_cells": 623,
    "unfilled_slots": 80_968,
    "unfilled_cells": 1_555,
    "calendar_eligible_2018_2025": 51_874,
    "provisional_and_ipf_2018_2025": 9_416,
    "partial_2026": 7_742,
    "overlay_v2_total": 1_217,
    "overlay_v2_distinct_spotify_ids": 718,
    "m3_total_positions": 50_657,
    "core_admitted_positions": 42_403,
    "m3b_blocked_positions": 9_230,
    "m3b_r2_blocked_positions": 7_157,
    "m3b_r2_blocked_distinct_tracks": 3_394,
    "m3b_tr_held_positions": 1_252,
    "m3b_yt_held_positions": 821,
    "m3b_yt_lu_ee_positions": 43,
    "m3_dot_v10_positions": 2_447,
    "dot_v10_csv_positions": 2_504,
    "tophit_ru_2025_rows": 200,
    "radio_supplemental_rows": 719,
    "radio_numerically_in_quota": 82,
    "promusica_br_rows": 100,
    "yt_268_crosswalk_rows": 268,
    "yt_268_video_ref_rows": 256,
    "quarantine_excluded_hashes": 23,
    "quarantine_triage_hashes": 12,
    "automatic_prepared_total": 21_474,
    "automatic_prepared_matching": 12_085,
    "automatic_prepared_non_core_matching": 3_757,
    "automatic_prepared_diverging": 9_389,
    "automatic_prepared_diverging_m3": 9_342,
    "automatic_prepared_diverging_m2_only": 47,
    "automatic_prepared_diverging_no_ledger": 6,
    "songs_total": 39_042,
    "songs_with_result": 30_434,
    "songs_without_result": 8_608,
    "memberships": 270_138,
    "replacement_ledger": 13_799,
    "staging_reference_total": 25_864,
    "staging_databases_total": 22,
    "legacy_direct_total": 4_527,
    "not_found_or_unverified_total": 43,
    "legacy_staged_letras_total": 101,
    "legacy_staged_letras_v5": 88,
    "legacy_staged_letras_v4": 13,
    "azlyrics_total": 74,
    "lyrics_ovh_total": 7,
    "pg_prior_vertex_unique_tracks": 159_080,
}


@dataclass(frozen=True, slots=True)
class M5Paths:
    project_root: Path
    output_root: Path
    quota_catalog_path: Path
    allocation_csv_path: Path
    overlay_v2_path: Path
    catalog_db_path: Path
    provenance_jsonl_path: Path
    quarantine_json_path: Path
    final_pipeline_config_path: Path
    dot_v10_track_uuid_csv_path: Path
    database_url: str | None = None


def default_m5_paths(
    project_root: Path,
    *,
    output_root: Path | None = None,
    skip_pg: bool = False,
) -> M5Paths:
    root = project_root.resolve()
    db_url: str | None = None
    if not skip_pg:
        try:
            db_url = Settings.load(root).database_url
        except Exception as exc:
            raise RuntimeError(
                f"Settings.load({root}) failed with skip_pg=False: {exc}"
            ) from exc
        if not db_url:
            raise RuntimeError("Settings.load returned empty database_url with skip_pg=False")
    return M5Paths(
        project_root=root,
        output_root=(output_root.resolve() if output_root else root / "outputs"),
        quota_catalog_path=(
            root / "outputs" / "dot-corpus-quota-v10-20261125T205734Z" / "quota_catalog.sqlite"
        ),
        allocation_csv_path=(
            root
            / "data"
            / "derived"
            / "annual_revision"
            / "population-total-150k-2018-2026-20261116-v10-archives"
            / "allocation.csv"
        ),
        overlay_v2_path=(
            root
            / "outputs"
            / "v10-annual-certificate-overlay-v2-20261126-01"
            / "v10-annual-certificate-overlay-v2.sqlite"
        ),
        catalog_db_path=root / "data" / "runtime" / "final-pipeline" / "catalog.sqlite",
        provenance_jsonl_path=(
            root
            / "outputs"
            / "dot-reuso-proveniencia-corpus-20261126-v1"
            / "historical-spotify-lyrics.jsonl"
        ),
        quarantine_json_path=root / "config" / "lyrics_identity_quarantine.json",
        final_pipeline_config_path=root / "config" / "final_pipeline.json",
        dot_v10_track_uuid_csv_path=(
            root
            / "outputs"
            / "dot-v10-exact-track-uuid-annual-batch-20261126-v1"
            / "eligible_positions.csv"
        ),
        database_url=db_url,
    )


def utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ro_sqlite(path: Path) -> sqlite3.Connection:
    resolved = path.resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"Missing SQLite database: {resolved}")
    return sqlite3.connect(f"{resolved.as_uri()}?mode=ro", uri=True)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _fp_encode(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _fp_digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _canonical_input_digests(paths: M5Paths) -> dict[str, str]:
    items = {
        "quota_catalog_sqlite": paths.quota_catalog_path,
        "allocation_csv": paths.allocation_csv_path,
        "overlay_v2_sqlite": paths.overlay_v2_path,
        "catalog_sqlite": paths.catalog_db_path,
        "provenance_jsonl": paths.provenance_jsonl_path,
        "quarantine_json": paths.quarantine_json_path,
    }
    return {k: _sha256_file(p) for k, p in sorted(items.items()) if p.is_file()}


def verify_sha256sums_dir(batch_dir: Path) -> dict[str, Any]:
    sums_path = batch_dir / "SHA256SUMS.txt"
    if not sums_path.is_file():
        return {
            "batch_id": batch_dir.name,
            "sha256sums_present": False,
            "files_checked": 0,
            "failures": [f"missing SHA256SUMS.txt in {batch_dir}"],
            "ok": False,
        }
    lines = [ln for ln in sums_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    failures: list[str] = []
    checked = 0
    resolved_dir = batch_dir.resolve()
    for line in lines:
        parts = line.split(None, 1)
        if len(parts) != 2:
            failures.append(f"malformed line in {sums_path}: {line}")
            continue
        expected_hex = parts[0].strip().lower()
        rel_str = parts[1].strip()
        if rel_str.startswith("*"):
            rel_str = rel_str[1:].strip()
        target = (resolved_dir / rel_str).resolve()
        if not target.is_relative_to(resolved_dir):
            failures.append(f"path escapes batch dir: {rel_str}")
            continue
        if not target.is_file():
            failures.append(f"missing file: {rel_str}")
            continue
        actual_hex = _sha256_file(target)
        checked += 1
        if actual_hex != expected_hex:
            failures.append(
                f"digest mismatch: {rel_str} (expected {expected_hex}, got {actual_hex})"
            )
    return {
        "batch_id": batch_dir.name,
        "sha256sums_present": True,
        "files_checked": checked,
        "failures": failures,
        "ok": len(failures) == 0 and checked > 0,
    }


def verify_all_milestone_sha256sums(
    output_root: Path,
    *,
    shard_count: int = 10,
) -> dict[str, Any]:
    batch_ids = [
        M1_BATCH_ID,
        M2A_BATCH_ID,
        M2B_BATCH_ID,
        M2C_BATCH_ID,
        M3A_BATCH_ID,
        *[f"batch-03b-core-shard-{idx:02d}" for idx in range(1, shard_count + 1)],
        M3B_CORE_BATCH_ID,
        M4_B4_BATCH_ID,
        M4_B5_BATCH_ID,
        M4_B6_BATCH_ID,
        M4_B7_BATCH_ID,
        M4_Q_BATCH_ID,
    ]
    results: list[dict[str, Any]] = []
    total_checked = 0
    total_failures = 0
    for bid in batch_ids:
        b_dir = output_root / bid
        if not b_dir.is_dir():
            results.append(
                {
                    "batch_id": bid,
                    "sha256sums_present": False,
                    "files_checked": 0,
                    "failures": [f"missing directory: {b_dir}"],
                    "ok": False,
                }
            )
            total_failures += 1
            continue
        res = verify_sha256sums_dir(b_dir)
        results.append(res)
        total_checked += int(res["files_checked"])
        total_failures += len(res["failures"])
    return {
        "directories_verified": len(results),
        "files_checked_total": total_checked,
        "failures_total": total_failures,
        "all_passed": total_failures == 0,
        "per_directory": results,
    }


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _pos_key(row: dict[str, Any]) -> tuple[str, int, int]:
    rank_val = row.get("rank")
    pos_val = rank_val if rank_val is not None else row["position"]
    return (
        str(row["country_code"]),
        int(row["year"]),
        int(pos_val),
    )


def reconcile_r1_whole_corpus(
    paths: M5Paths,
    sha256_verification: dict[str, Any],
    *,
    shard_count: int = 10,
    strict_production_counts: bool = True,
) -> dict[str, Any]:
    """Reconcile 150k cap, 69,032 occupied slots, 51,874 CE, 42,403 core-admitted, and strata."""
    # 1. allocation.csv
    alloc_rows: list[dict[str, str]] = []
    with paths.allocation_csv_path.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            alloc_rows.append(dict(row))
    alloc_allocated = [r for r in alloc_rows if r.get("status") == "ALLOCATED"]
    alloc_uninhabited = [r for r in alloc_rows if r.get("status") != "ALLOCATED"]
    alloc_cell_quotas: dict[tuple[str, int], int] = {
        (str(r["country_code"]), int(r["year"])): int(r["quota"]) for r in alloc_allocated
    }
    alloc_2018_2025_slots = sum(
        int(r["quota"]) for r in alloc_allocated if int(r["year"]) <= 2025
    )
    alloc_2026_slots = sum(int(r["quota"]) for r in alloc_allocated if int(r["year"]) == 2026)

    # 2. quota_catalog.sqlite & overlay_v2.sqlite (strictly read-only)
    with (
        closing(_ro_sqlite(paths.quota_catalog_path)) as qc_conn,
        closing(_ro_sqlite(paths.overlay_v2_path)) as ov_conn,
    ):
        qc_rows = qc_conn.execute(
            "SELECT country, year, pos, quota, candidate, calendar_status, provider FROM positions"
        ).fetchall()
        ov_rows = ov_conn.execute(
            "SELECT country_code, year, rank, spotify_track_id FROM overlay_positions"
        ).fetchall()

    qc_keys: set[tuple[str, int, int]] = set()
    qc_ce_keys: set[tuple[str, int, int]] = set()
    qc_prov_ipf_keys: set[tuple[str, int, int]] = set()
    qc_2026_keys: set[tuple[str, int, int]] = set()
    qc_cell_quotas: dict[tuple[str, int], int] = {}
    qc_tophit_ru_2025 = 0
    for ctry, yr, pos, quota, _cand, cal_st, prov in qc_rows:
        key = (str(ctry), int(yr), int(pos))
        qc_keys.add(key)
        qc_cell_quotas[(str(ctry), int(yr))] = int(quota)
        if str(ctry) == "RU" and int(yr) == 2025 and "TOPHIT" in str(prov).upper():
            qc_tophit_ru_2025 += 1
        if int(yr) == 2026:
            qc_2026_keys.add(key)
        elif str(cal_st) == "CALENDAR_ELIGIBLE":
            qc_ce_keys.add(key)
        else:
            qc_prov_ipf_keys.add(key)

    outside_allocated_cells = set(qc_cell_quotas) - set(alloc_cell_quotas)
    cell_quota_mismatches = [
        {"cell": f"{c}/{y}", "qc_quota": q, "alloc_quota": alloc_cell_quotas[(c, y)]}
        for (c, y), q in sorted(qc_cell_quotas.items())
        if (c, y) in alloc_cell_quotas and alloc_cell_quotas[(c, y)] != q
    ]
    unfilled_cells = set(alloc_cell_quotas) - set(qc_cell_quotas)
    unfilled_2018_2025_cells = {c for c in unfilled_cells if c[1] <= 2025}
    unfilled_2026_cells = {c for c in unfilled_cells if c[1] == 2026}
    unfilled_2018_2025_slots = sum(alloc_cell_quotas[c] for c in unfilled_2018_2025_cells)
    unfilled_2026_slots = sum(alloc_cell_quotas[c] for c in unfilled_2026_cells)

    ov_keys = {(str(c), int(y), int(r)) for c, y, r, _ in ov_rows}
    ov_distinct_sids = {str(s) for _, _, _, s in ov_rows}
    ov_ru_2025 = sum(1 for c, y, _, _ in ov_rows if str(c) == "RU" and int(y) == 2025)
    ov_2026 = sum(1 for _, y, _, _ in ov_rows if int(y) == 2026)

    # 3. Partition of 51,874 CALENDAR_ELIGIBLE across M1, M2A, M2B, M2C, M3A, M3B
    out_root = paths.output_root
    m1_manifest = _load_json(out_root / M1_BATCH_ID / "manifest.json")
    m1_r1 = _load_json(out_root / M1_BATCH_ID / "r1_discovery_receipt.json")
    m2a_manifest = _load_json(out_root / M2A_BATCH_ID / "manifest.json")
    m2a_r1 = _load_json(out_root / M2A_BATCH_ID / "r1_discovery_receipt.json")
    m2b_manifest = _load_json(out_root / M2B_BATCH_ID / "manifest.json")
    m2b_r1 = _load_json(out_root / M2B_BATCH_ID / "r1_discovery_receipt.json")
    m2c_manifest = _load_json(out_root / M2C_BATCH_ID / "manifest.json")
    m2c_tr = _load_json(out_root / M2C_BATCH_ID / "zenodo_23645386_tr_reconciliation.json")
    m3a_manifest = _load_json(out_root / M3A_BATCH_ID / "manifest.json")
    m3a_r1 = _load_json(out_root / M3A_BATCH_ID / "r1_discovery_receipt.json")
    m3b_core_manifest = _load_json(out_root / M3B_CORE_BATCH_ID / "manifest.json")

    m1_keys = {_pos_key(p) for p in m1_r1.get("positions", [])}
    m2a_keys = {_pos_key(p) for p in m2a_r1.get("positions", [])}
    m2b_keys = {_pos_key(p) for p in m2b_r1.get("positions", [])}
    m2c_keys = {_pos_key(p) for p in m2c_tr.get("rows", [])}
    m3a_keys = {
        _pos_key(p)
        for lst in (
            m3a_r1.get("positions", []),
            m3a_r1.get("held_tr_positions", []),
            m3a_r1.get("held_yt_positions", []),
        )
        for p in lst
    }

    m3b_keys: set[tuple[str, int, int]] = set()
    m3b_shard_summaries: list[dict[str, Any]] = []
    non_r2_keys = frozenset(
        {
            "vertex_missing_rights_and_adjudication",
            "zenodo_23645386_spotify_tr_held_separate",
            "zenodo_23645386_youtube_held_separate",
        }
    )
    m3b_r2_agg: dict[str, dict[str, Any]] = {}
    m3b_r2_union_cids: set[str] = set()
    for idx in range(1, shard_count + 1):
        sid = f"batch-03b-core-shard-{idx:02d}"
        s_dir = out_root / sid
        s_man = _load_json(s_dir / "manifest.json")
        s_r1 = _load_json(s_dir / "r1_discovery_receipt.json")
        s_keys = {
            _pos_key(p)
            for lst in (
                s_r1.get("positions", []),
                s_r1.get("held_tr_positions", []),
                s_r1.get("held_yt_positions", []),
            )
            for p in lst
        }
        m3b_keys |= s_keys
        m3b_shard_summaries.append(
            {
                "shard_id": sid,
                "positions_screened": int(s_man["positions_screened"]),
                "positions_admitted": int(s_man["positions_admitted"]),
                "positions_blocked": int(s_man["positions_blocked"]),
            }
        )
        for r_key, r_entry in (s_man.get("blocked_by_reason") or {}).items():
            if r_key in non_r2_keys or not isinstance(r_entry, dict):
                continue
            bucket = m3b_r2_agg.setdefault(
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
            bucket["count_positions"] += int(r_entry.get("count_positions", 0))
            items = r_entry.get("items")
            added_cid = False
            if isinstance(items, list) and items:
                for item in items:
                    if isinstance(item, dict) and item.get("candidate_id"):
                        cid_str = str(item["candidate_id"])
                        bucket["cids"].add(cid_str)
                        m3b_r2_union_cids.add(cid_str)
                        added_cid = True
            if not added_cid:
                bucket["fallback_distinct"] += int(r_entry.get("count_distinct_tracks", 0))

    # Pairwise disjointness check across all 6 core strata
    strata_sets: list[tuple[str, set[tuple[str, int, int]]]] = [
        ("M1", m1_keys),
        ("M2A", m2a_keys),
        ("M2B", m2b_keys),
        ("M2C", m2c_keys),
        ("M3A", m3a_keys),
        ("M3B", m3b_keys),
    ]
    pairwise_overlaps: dict[str, int] = {}
    for i, (n1, s1) in enumerate(strata_sets):
        for n2, s2 in strata_sets[i + 1 :]:
            ov = len(s1 & s2)
            if ov:
                pairwise_overlaps[f"{n1}&{n2}"] = ov

    ov_partition_union = m1_keys | m2a_keys | m2b_keys | m2c_keys
    ce_partition_union = ov_partition_union | m3a_keys | m3b_keys

    # Admitted counts (exact from M1/M2/M3 manifests)
    m1_admitted = int(m1_manifest["positions_admitted"])
    m1_agy_admitted_in_m2b = int(m1_manifest.get("agy_handoff_positions_admitted_2018_2025", 0))
    m2a_admitted = int(m2a_manifest["selection"]["position_memberships_with_lyric_clearance"])
    m2a_sel = m2a_manifest["selection"]
    m2a_blocked = int(
        m2a_sel.get("position_memberships_held_with_lyric_identity_review")
        if m2a_sel.get("position_memberships_held_with_lyric_identity_review") is not None
        else m2a_sel["position_memberships_held_with_lyric_review"]
    )
    m2b_admitted = int(m2b_manifest["selection"]["position_memberships_with_lyric_clearance"])
    m2b_sel = m2b_manifest["selection"]
    m2b_blocked = int(
        m2b_sel.get("position_memberships_held_with_lyric_review")
        if m2b_sel.get("position_memberships_held_with_lyric_review") is not None
        else m2b_sel["position_memberships_held_with_lyric_identity_review"]
    )
    m2c_held = len(m2c_keys)
    m3a_admitted = int(m3a_manifest["positions_admitted"])
    m3a_blocked = int(m3a_manifest["positions_blocked"])
    m3b_admitted = int(m3b_core_manifest["positions_admitted"])
    m3b_blocked = int(m3b_core_manifest["positions_blocked"])
    core_admitted_total = m1_admitted + m2a_admitted + m2b_admitted + m3a_admitted + m3b_admitted

    # M3B blocked breakdown
    m3b_strata = m3b_core_manifest["r1_provider_strata"]
    m3b_tr_held = int(m3b_strata["zenodo_spotify_tr_held_positions"])
    m3b_yt_lu_ee = int(m3b_strata["zenodo_youtube_lu_ee_held_positions"])
    m3b_yt_other = int(m3b_strata["zenodo_youtube_other_held_positions"])
    m3b_yt_held = m3b_yt_lu_ee + m3b_yt_other
    m3b_r2_total_pos = sum(int(v["count_positions"]) for v in m3b_r2_agg.values())
    m3a_dot_v10 = int(
        m3a_manifest["r1_provider_strata"]["dot_v10_track_uuid_review_only_unpromoted"][
            "positions_overlap"
        ]
    )
    m3b_dot_v10 = int(m3b_strata["dot_v10_track_uuid_review_only_positions"])
    m3_dot_v10_total = m3a_dot_v10 + m3b_dot_v10
    dot_v10_csv_rows = 0
    if paths.dot_v10_track_uuid_csv_path.is_file():
        with paths.dot_v10_track_uuid_csv_path.open(encoding="utf-8-sig", newline="") as handle:
            dot_v10_csv_rows = sum(1 for _ in csv.DictReader(handle))

    # M4 strata manifests
    m4_b4 = _load_json(out_root / M4_B4_BATCH_ID / "manifest.json")
    m4_b5 = _load_json(out_root / M4_B5_BATCH_ID / "manifest.json")
    m4_b6 = _load_json(out_root / M4_B6_BATCH_ID / "manifest.json")
    m4_b7 = _load_json(out_root / M4_B7_BATCH_ID / "manifest.json")
    m4_q = _load_json(out_root / M4_Q_BATCH_ID / "manifest.json")

    m4_b4_counts = m4_b4["stratum_audit_counts"]
    m4_b5_counts = m4_b5["stratum_audit_counts"]
    m4_b6_counts = m4_b6["stratum_audit_counts"]
    m4_b7_counts = m4_b7["stratum_audit_counts"]
    m4_q_counts = m4_q["stratum_audit_counts"]

    # Quarantine manifest metrics
    q_entries = load_quarantine_entries(paths.quarantine_json_path)
    excluded_q_hashes = {
        e.lyrics_hash.lower() for e in q_entries if e.decision in EXCLUDED_DECISIONS
    }
    triage_q_hashes = {
        e.lyrics_hash.lower()
        for e in q_entries
        if e.decision in EXCLUDED_DECISIONS and e.review_method.startswith("human_review")
    }

    # Core R1 / partition / isolation safety invariants (always enforced)
    if outside_allocated_cells:
        raise ValueError(
            "quota_catalog has positions outside ALLOCATED cells: "
            f"{sorted(outside_allocated_cells)[:5]}"
        )
    if cell_quota_mismatches:
        raise ValueError(f"quota_catalog cell quota mismatches: {cell_quota_mismatches[:5]}")
    if ov_ru_2025 != 0 or qc_tophit_ru_2025 != 0 or ov_2026 != 0:
        raise ValueError(
            "R1 isolation invariant violated: "
            f"ov_ru_2025={ov_ru_2025}, qc_tophit_ru_2025={qc_tophit_ru_2025}, ov_2026={ov_2026}"
        )
    if pairwise_overlaps:
        raise ValueError(f"Non-zero pairwise overlaps across core strata: {pairwise_overlaps}")
    if ov_partition_union != ov_keys:
        raise ValueError("overlay_v2 partition union does not match overlay_positions")
    if ce_partition_union != qc_ce_keys:
        raise ValueError("CALENDAR_ELIGIBLE partition union does not match quota_catalog")
    if (
        len(qc_keys) + unfilled_2018_2025_slots + unfilled_2026_slots
        != alloc_2018_2025_slots + alloc_2026_slots
    ):
        raise ValueError("150k cap accounting mismatch between occupied and unfilled slots")
    if m3b_r2_total_pos + m3b_tr_held + m3b_yt_held != m3b_blocked:
        raise ValueError(
            "M3B blocked breakdown mismatch: "
            f"{m3b_r2_total_pos} + {m3b_tr_held} + {m3b_yt_held} != {m3b_blocked}"
        )
    if not sha256_verification["all_passed"]:
        raise RuntimeError(f"M1-M4 SHA256SUMS verification failed: {sha256_verification}")

    if strict_production_counts:
        assert len(alloc_rows) == EXPECTED_M5_COUNTS["allocation_total_rows"]
        assert len(alloc_allocated) == EXPECTED_M5_COUNTS["allocation_allocated_cells"]
        assert len(alloc_uninhabited) == EXPECTED_M5_COUNTS["allocation_uninhabited_cells"]
        assert (
            alloc_2018_2025_slots + alloc_2026_slots
            == EXPECTED_M5_COUNTS["allocation_cap_slots"]
        )
        assert len(qc_keys) == EXPECTED_M5_COUNTS["occupied_positions"]
        assert len(qc_cell_quotas) == EXPECTED_M5_COUNTS["occupied_cells"]
        assert len(unfilled_cells) == EXPECTED_M5_COUNTS["unfilled_cells"]
        assert (
            unfilled_2018_2025_slots + unfilled_2026_slots
            == EXPECTED_M5_COUNTS["unfilled_slots"]
        )
        assert len(qc_ce_keys) == EXPECTED_M5_COUNTS["calendar_eligible_2018_2025"]
        assert len(qc_prov_ipf_keys) == EXPECTED_M5_COUNTS["provisional_and_ipf_2018_2025"]
        assert len(qc_2026_keys) == EXPECTED_M5_COUNTS["partial_2026"]
        assert len(ov_keys) == EXPECTED_M5_COUNTS["overlay_v2_total"]
        assert len(ov_distinct_sids) == EXPECTED_M5_COUNTS["overlay_v2_distinct_spotify_ids"]
        assert len(m3a_keys) + len(m3b_keys) == EXPECTED_M5_COUNTS["m3_total_positions"]
        assert core_admitted_total == EXPECTED_M5_COUNTS["core_admitted_positions"]
        assert m3b_blocked == EXPECTED_M5_COUNTS["m3b_blocked_positions"]
        assert m3b_r2_total_pos == EXPECTED_M5_COUNTS["m3b_r2_blocked_positions"]
        assert len(m3b_r2_union_cids) == EXPECTED_M5_COUNTS["m3b_r2_blocked_distinct_tracks"]
        assert m3b_tr_held == EXPECTED_M5_COUNTS["m3b_tr_held_positions"]
        assert m3b_yt_held == EXPECTED_M5_COUNTS["m3b_yt_held_positions"]
        assert m3b_yt_lu_ee == EXPECTED_M5_COUNTS["m3b_yt_lu_ee_positions"]
        assert m3_dot_v10_total == EXPECTED_M5_COUNTS["m3_dot_v10_positions"]
        assert dot_v10_csv_rows == EXPECTED_M5_COUNTS["dot_v10_csv_positions"]
        assert (
            int(m4_b6_counts["tophit_ru_2025_supplemental_rows"])
            == EXPECTED_M5_COUNTS["tophit_ru_2025_rows"]
        )
        assert (
            int(m4_b6_counts["radio_supplemental_rows"])
            == EXPECTED_M5_COUNTS["radio_supplemental_rows"]
        )
        assert (
            int(m4_b6_counts["radio_in_empty_core_slots"])
            == EXPECTED_M5_COUNTS["radio_numerically_in_quota"]
        )
        assert (
            int(m4_b6_counts["promusica_br_observed_rows"])
            == EXPECTED_M5_COUNTS["promusica_br_rows"]
        )
        assert (
            int(m4_b7_counts["yt_crosswalk_unoccupied_rows"])
            == EXPECTED_M5_COUNTS["yt_268_crosswalk_rows"]
        )
        assert (
            int(m4_b7_counts["yt_crosswalk_rows_with_video_refs"])
            == EXPECTED_M5_COUNTS["yt_268_video_ref_rows"]
        )
        assert len(excluded_q_hashes) == EXPECTED_M5_COUNTS["quarantine_excluded_hashes"]
        assert len(triage_q_hashes) == EXPECTED_M5_COUNTS["quarantine_triage_hashes"]

    m3b_r2_breakdown = {
        k: {
            "count_positions": int(v["count_positions"]),
            "count_distinct_tracks": len(v["cids"]) + int(v["fallback_distinct"]),
            "reason": v["reason"],
            "missing_file_field_or_permission": v["missing_file_field_or_permission"],
        }
        for k, v in sorted(m3b_r2_agg.items())
    }

    return {
        "schema_version": "m5-corpus-reconciliation-v1",
        "batch_id": M5_BATCH_ID,
        "generated_at_utc": utc_now_iso(),
        "sha256sums_verification": sha256_verification,
        "allocation_ceiling": {
            "total_allocation_rows": len(alloc_rows),
            "allocated_cells": len(alloc_allocated),
            "uninhabited_or_unresolved_cells_excluded": len(alloc_uninhabited),
            "allocated_cap_slots": alloc_2018_2025_slots + alloc_2026_slots,
            "allocated_2018_2025_slots": alloc_2018_2025_slots,
            "allocated_2026_slots": alloc_2026_slots,
            "occupied_positions": len(qc_keys),
            "occupied_cells": len(qc_cell_quotas),
            "unfilled_slots": unfilled_2018_2025_slots + unfilled_2026_slots,
            "unfilled_cells": len(unfilled_cells),
            "unfilled_2018_2025_slots": unfilled_2018_2025_slots,
            "unfilled_2018_2025_cells": len(unfilled_2018_2025_cells),
            "unfilled_2026_slots": unfilled_2026_slots,
            "unfilled_2026_cells": len(unfilled_2026_cells),
            "outside_allocated_cells": len(outside_allocated_cells),
            "cell_quota_mismatches": len(cell_quota_mismatches),
            "cap_accounting_exact": (
                len(qc_keys) + unfilled_2018_2025_slots + unfilled_2026_slots
                == alloc_2018_2025_slots + alloc_2026_slots
            ),
        },
        "quota_catalog_partition": {
            "total_occupied": len(qc_keys),
            "calendar_eligible_2018_2025": len(qc_ce_keys),
            "provisional_and_ipf_2018_2025": len(qc_prov_ipf_keys),
            "provisional_2018_2025": int(m4_b4_counts["provisional_observed_periods_positions"]),
            "ipf_2018_2025": int(m4_b4_counts["ipf_binding_review_positions"]),
            "partial_2026": len(qc_2026_keys),
            "partial_2026_partial_year": int(m4_b5_counts["partial_year_positions"]),
            "partial_2026_provisional": int(m4_b5_counts["provisional_observed_periods_positions"]),
            "tophit_ru_2025_rows_in_quota_catalog": qc_tophit_ru_2025,
            "tophit_ru_2025_rows_in_overlay_v2": ov_ru_2025,
            "year_2026_rows_in_overlay_v2": ov_2026,
        },
        "calendar_eligible_core_reconciliation": {
            "calendar_eligible_total": len(qc_ce_keys),
            "overlay_v2_positions": len(ov_keys),
            "overlay_v2_distinct_spotify_ids": len(ov_distinct_sids),
            "m3_positions_total": len(m3a_keys) + len(m3b_keys),
            "pairwise_overlaps": pairwise_overlaps,
            "double_counting_count": sum(pairwise_overlaps.values()),
            "overlay_v2_partition_exact": ov_partition_union == ov_keys,
            "calendar_eligible_partition_exact": ce_partition_union == qc_ce_keys,
            "core_admitted_positions_total": core_admitted_total,
            "by_batch": {
                "M1": {
                    "positions_in_partition": len(m1_keys),
                    "positions_admitted": m1_admitted,
                    "positions_blocked": 0,
                    "agy_handoff_positions_in_m2b_partition_reused": m1_agy_admitted_in_m2b,
                },
                "M2A": {
                    "positions_in_partition": len(m2a_keys),
                    "positions_admitted": m2a_admitted,
                    "positions_blocked": m2a_blocked,
                },
                "M2B": {
                    "positions_in_partition": len(m2b_keys),
                    "positions_admitted": m2b_admitted,
                    "positions_blocked": m2b_blocked,
                },
                "M2C": {
                    "positions_in_partition": len(m2c_keys),
                    "positions_admitted": 0,
                    "positions_held_tr": m2c_held,
                },
                "M3A": {
                    "positions_in_partition": len(m3a_keys),
                    "positions_admitted": m3a_admitted,
                    "positions_blocked": m3a_blocked,
                },
                "M3B": {
                    "positions_in_partition": len(m3b_keys),
                    "positions_admitted": m3b_admitted,
                    "positions_blocked": m3b_blocked,
                    "shard_summaries": m3b_shard_summaries,
                },
            },
        },
        "m3b_blocked_breakdown": {
            "total_blocked_positions": m3b_blocked,
            "r2_blocked_positions": m3b_r2_total_pos,
            "r2_blocked_distinct_tracks_union": len(m3b_r2_union_cids),
            "r2_buckets": m3b_r2_breakdown,
            "zenodo_spotify_tr_held_positions": m3b_tr_held,
            "zenodo_youtube_held_positions": m3b_yt_held,
            "zenodo_youtube_lu_ee_positions": m3b_yt_lu_ee,
        },
        "segregated_and_held_strata": {
            "core_promotions": 0,
            "tophit_ru_2025_supplemental": int(m4_b6_counts["tophit_ru_2025_supplemental_rows"]),
            "radio_supplemental_rows": int(m4_b6_counts["radio_supplemental_rows"]),
            "radio_numerically_in_quota": int(m4_b6_counts["radio_in_empty_core_slots"]),
            "promusica_br_review_only": int(m4_b6_counts["promusica_br_observed_rows"]),
            "deferred_free_slot_series": int(m4_b6_counts["deferred_free_slot_series_count"]),
            "yt_crosswalk_unoccupied_rows": int(m4_b7_counts["yt_crosswalk_unoccupied_rows"]),
            "yt_crosswalk_video_refs": int(m4_b7_counts["yt_crosswalk_rows_with_video_refs"]),
            "overlay_v2_tr_held": m2c_held,
            "m3b_tr_held": m3b_tr_held,
            "m3b_youtube_held": m3b_yt_held,
            "m3b_youtube_lu_ee": m3b_yt_lu_ee,
            "dot_v10_m3_review_only": m3_dot_v10_total,
            "dot_v10_csv_total": dot_v10_csv_rows,
            "provisional_and_ipf_2018_2025": int(m4_b4_counts["provisional_positions_audited"]),
            "partial_2026": int(m4_b5_counts["positions_2026_partial_audited"]),
            "quarantine_excluded_hashes": len(excluded_q_hashes),
            "quarantine_human_triage_hashes": int(m4_q_counts["human_triage_defective_hashes"]),
            "pg_letras_suspended_docs": int(m4_q_counts["pg_55433_letras_suspended_rows"]),
            "v1_freeze_source_rows": int(m4_b7_counts["v1_freeze_source_rows"]),
        },
        "m1_m2_m3a_m4_blockers": {
            "m1_agy_blocked_tracks": int(m1_manifest["agy_distinct_tracks_blocked"]),
            "m2a_review_tracks": int(m2a_manifest["lyrics"]["blocked_ids_in_review"]),
            "m2a_review_positions": m2a_blocked,
            "m2b_review_tracks": int(m2b_manifest["lyrics"]["blocked_ids_in_review"]),
            "m2b_review_positions": m2b_blocked,
            "m2c_agy_lrclib_conflicts_tracks": int(
                m2c_manifest["blocked_by_reason"]["agy_handoff_lrclib_multi_edition_conflicts"][
                    "count_distinct_tracks"
                ]
            ),
            "m2c_agy_lrclib_conflicts_positions": int(
                m2c_manifest["blocked_by_reason"]["agy_handoff_lrclib_multi_edition_conflicts"][
                    "count_positions"
                ]
            ),
            "m3a_pilot_blocked_positions": m3a_blocked,
            "m4_b4_offline_r3_pending_or_missing_tracks": int(
                m4_b4["blocked_by_reason"]["offline_r3_pending_or_missing_clean_candidate"][
                    "count_distinct_tracks"
                ]
            ),
            "m4_b5_offline_r3_pending_or_missing_tracks": int(
                m4_b5["blocked_by_reason"]["offline_r3_pending_or_missing_clean_candidate"][
                    "count_distinct_tracks"
                ]
            ),
            "m4_quarantine_remaining_blocked_tracks": int(
                m4_q["blocked_by_reason"]["v10_quarantine_tracks_remaining_blocked"][
                    "count_distinct_tracks"
                ]
            ),
            "m4_quarantine_remaining_blocked_positions": int(
                m4_q["blocked_by_reason"]["v10_quarantine_tracks_remaining_blocked"][
                    "count_positions"
                ]
            ),
        },
    }


def reconcile_automatic_prepared_and_shadow_db(
    paths: M5Paths,
    reconciled_db_path: Path,
    *,
    strict_production_counts: bool = True,
) -> dict[str, Any]:
    """Audit all 21,474 automatic_prepared rows and materialize reconciled_catalog.sqlite."""
    settings = (
        Settings.load(paths.project_root)
        if (paths.project_root / "config" / "countries.yaml").is_file()
        else None
    )
    gemini_model = settings.gemini_model if settings is not None else "gemini-3.8-flash"
    definition_hash = _fp_digest(_fp_encode(contract()).encode())

    q_entries = load_quarantine_entries(paths.quarantine_json_path)
    excluded_q_hashes = {
        e.lyrics_hash.lower() for e in q_entries if e.decision in EXCLUDED_DECISIONS
    }

    # Load M1/M2/M3 divergence IDs from receipts
    out_root = paths.output_root
    m1_manifest = _load_json(out_root / M1_BATCH_ID / "manifest.json")
    m1_div_cids = {
        str(d["recording_id"])
        for d in m1_manifest.get("automatic_prepared_divergences_for_m5", [])
    }
    m3a_manifest = _load_json(out_root / M3A_BATCH_ID / "manifest.json")
    m3a_div_cids = {
        str(d["recording_id"])
        for d in m3a_manifest.get("automatic_prepared_divergences_for_m5", [])
    }
    m3b_manifest = _load_json(out_root / M3B_CORE_BATCH_ID / "manifest.json")
    m3b_div_cids = {
        str(d["recording_id"])
        for d in m3b_manifest.get("automatic_prepared_divergences_for_m5", [])
    }
    m3_div_union = m3a_div_cids | m3b_div_cids

    # Build candidate -> quota_catalog strata map (strictly read-only)
    cid_strata: dict[str, set[str]] = {}
    with closing(_ro_sqlite(paths.quota_catalog_path)) as qc_conn:
        for cid, yr, cal_st in qc_conn.execute(
            "SELECT candidate, year, calendar_status FROM positions"
        ).fetchall():
            label = (
                "2026"
                if int(yr) == 2026
                else (
                    "CALENDAR_ELIGIBLE"
                    if str(cal_st) == "CALENDAR_ELIGIBLE"
                    else "PROVISIONAL_OR_IPF"
                )
            )
            cid_strata.setdefault(str(cid), set()).add(label)

    with closing(_ro_sqlite(paths.catalog_db_path)) as cat_conn:
        ap_rows = cat_conn.execute(
            "SELECT recording_id, request_id, text_hash, selection_hash "
            "FROM automatic_prepared ORDER BY recording_id"
        ).fetchall()
        songs_res_map: dict[str, dict[str, Any] | None] = {}
        for cid, res_raw in cat_conn.execute("SELECT id, result FROM songs").fetchall():
            songs_res_map[str(cid)] = json.loads(res_raw) if res_raw else None
        ledger_rows = cat_conn.execute(
            "SELECT id, song_id, new_result, reason FROM replacement_ledger ORDER BY id"
        ).fetchall()

    ledger_pre_m1: set[str] = set()
    ledger_m1_m2: set[str] = set()
    ledger_m3: set[str] = set()
    ledger_reasons_by_cid: dict[str, list[tuple[int, str, str]]] = {}
    for lid, song_id, new_res_raw, reason in ledger_rows:
        cid = str(song_id)
        lid_int = int(lid)
        db_hint = ""
        if new_res_raw:
            try:
                nr = json.loads(new_res_raw)
                db_hint = str((nr.get("staging_reference") or {}).get("database") or "")
            except json.JSONDecodeError:
                db_hint = ""
        if lid_int <= 4272:
            ledger_pre_m1.add(cid)
        elif lid_int <= 4596:
            ledger_m1_m2.add(cid)
        else:
            ledger_m3.add(cid)
        ledger_reasons_by_cid.setdefault(cid, []).append((lid_int, str(reason), db_hint))

    # Batch-dereference staging_reference sources for automatic_prepared rows (?mode=ro)
    root = paths.project_root.resolve()
    ap_refs_by_db: dict[Path, list[tuple[str, str, str]]] = {}
    for cid_raw, _req, _old_h, _sel_h in ap_rows:
        cid = str(cid_raw)
        song_res = songs_res_map.get(cid)
        if song_res and isinstance(song_res.get("staging_reference"), dict):
            ref = song_res["staging_reference"]
            raw_db = str(ref.get("database") or "")
            if not raw_db:
                raise ValueError(f"staging_reference missing database for {cid}")
            db_p = Path(raw_db)
            if not db_p.is_absolute():
                db_p = root / db_p
            db_p = db_p.resolve()
            if not db_p.is_relative_to(root):
                raise ValueError(
                    f"staging_reference outside project root for {cid}: {db_p}"
                )
            if not db_p.is_file():
                raise ValueError(
                    f"staging_reference database missing for {cid}: {db_p}"
                )
            ap_refs_by_db.setdefault(db_p, []).append(
                (cid, str(ref.get("run_id") or ""), str(ref.get("candidate_id") or cid))
            )
    staged_source_by_cid: dict[str, str] = {}
    for db_p, ref_items in sorted(ap_refs_by_db.items()):
        with closing(_ro_sqlite(db_p)) as stg_conn:
            needed_runs = sorted({run_id for _, run_id, _ in ref_items})
            sr_lookup: dict[tuple[str, str], str] = {}
            for run_id in needed_runs:
                for cand_id, sr_raw in stg_conn.execute(
                    "SELECT candidate_id, source_result "
                    "FROM quota_lyric_staging_candidates WHERE run_id=?",
                    (run_id,),
                ).fetchall():
                    sr_obj = json.loads(sr_raw) if sr_raw else {}
                    sr_lookup[(run_id, str(cand_id))] = str(
                        sr_obj.get("source") or "UNKNOWN"
                    ).upper()
        for cid, run_id, cand_id in ref_items:
            if (run_id, cand_id) in sr_lookup:
                staged_source_by_cid[cid] = sr_lookup[(run_id, cand_id)]

    matching_count = 0
    matching_sources: Counter[str] = Counter()
    matching_quarantine_hits = 0
    matching_letras_hits = 0
    matching_ce_linked = 0
    matching_non_core_only = 0
    matching_non_core_breakdown: Counter[str] = Counter()

    diverging_rows: list[dict[str, Any]] = []
    diverging_sources: Counter[str] = Counter()
    diverging_quarantine_hits = 0
    diverging_letras_hits = 0
    diverging_ledger_buckets: Counter[str] = Counter()
    diverging_cohort_buckets: Counter[str] = Counter()
    diverging_no_ledger_cids: list[str] = []
    diverging_m2_only_cids: list[str] = []
    diverging_ce_linked = 0
    diverging_non_core_only = 0
    ap_old_hash_quarantined = 0
    formula_mismatches = 0

    for cid_raw, req_id_raw, old_hash_raw, sel_hash_raw in ap_rows:
        cid = str(cid_raw)
        req_id = str(req_id_raw)
        old_hash = str(old_hash_raw)
        sel_hash = str(sel_hash_raw)
        expected_old_req_id = _fp_digest(
            _fp_encode(
                [AUTO_PREP_POLICY, cid, old_hash, definition_hash, gemini_model]
            ).encode()
        )
        if expected_old_req_id != req_id:
            formula_mismatches += 1
        if old_hash.lower() in excluded_q_hashes:
            ap_old_hash_quarantined += 1

        song_res = songs_res_map.get(cid)
        if song_res is None or not song_res.get("text_sha256"):
            raise ValueError(f"automatic_prepared row {cid} missing songs.result.text_sha256")
        cur_sha = str(song_res["text_sha256"])
        src_label = (
            "STAGING_REF"
            if song_res.get("staging_reference")
            else str(song_res.get("source") or "UNKNOWN")
        )
        resolved_source = (
            staged_source_by_cid.get(cid)
            if song_res.get("staging_reference")
            else str(song_res.get("source") or "UNKNOWN")
        ) or "UNKNOWN"

        strata = cid_strata.get(cid, set())
        has_ce = "CALENDAR_ELIGIBLE" in strata

        if cur_sha == old_hash:
            matching_count += 1
            matching_sources[src_label] += 1
            if resolved_source.upper() == "LETRAS":
                matching_letras_hits += 1
            if cur_sha.lower() in excluded_q_hashes:
                matching_quarantine_hits += 1
            if has_ce:
                matching_ce_linked += 1
            else:
                matching_non_core_only += 1
                if strata == {"2026"}:
                    matching_non_core_breakdown["2026_only"] += 1
                elif strata == {"PROVISIONAL_OR_IPF"}:
                    matching_non_core_breakdown["provisional_only"] += 1
                elif strata == {"2026", "PROVISIONAL_OR_IPF"}:
                    matching_non_core_breakdown["2026_and_provisional"] += 1
                else:
                    matching_non_core_breakdown["unlinked_other"] += 1
        else:
            diverging_sources[src_label] += 1
            if resolved_source.upper() == "LETRAS":
                diverging_letras_hits += 1
            if cur_sha.lower() in excluded_q_hashes:
                diverging_quarantine_hits += 1
            if has_ce:
                diverging_ce_linked += 1
            else:
                diverging_non_core_only += 1

            in_m1_m2 = cid in ledger_m1_m2
            in_m3_led = cid in ledger_m3
            if in_m1_m2 and in_m3_led:
                led_bucket = "both_m1_m2_and_m3_ledger"
            elif in_m3_led:
                led_bucket = "m3_ledger_only"
            elif in_m1_m2:
                led_bucket = "m1_m2_ledger_only"
            else:
                led_bucket = "no_m1_m2_m3_ledger_row"
                diverging_no_ledger_cids.append(cid)
            diverging_ledger_buckets[led_bucket] += 1

            if cid in m3_div_union:
                cohort_bucket = "m3_union_incl_m1_overlap"
            else:
                cohort_bucket = "m2_overlay_v2_only"
                diverging_m2_only_cids.append(cid)
            diverging_cohort_buckets[cohort_bucket] += 1

            new_req_id = _fp_digest(
                _fp_encode(
                    [AUTO_PREP_POLICY, cid, cur_sha, definition_hash, gemini_model]
                ).encode()
            )
            diverging_rows.append(
                {
                    "recording_id": cid,
                    "old_request_id": req_id,
                    "old_text_hash": old_hash,
                    "new_request_id": new_req_id,
                    "new_text_hash": cur_sha,
                    "selection_hash": sel_hash,
                    "songs_result_source": src_label,
                    "in_m1_divergences": cid in m1_div_cids,
                    "in_m3_divergences_union": cid in m3_div_union,
                    "cohort_bucket": cohort_bucket,
                    "ledger_bucket": led_bucket,
                    "reason": "songs_result_verified_upgrade_reconciled_in_shadow_m5",
                }
            )

    # Snapshot live catalog.sqlite read-only to reconciled_catalog.sqlite and apply reconciliations
    reconciled_db_path.parent.mkdir(parents=True, exist_ok=True)
    if reconciled_db_path.exists():
        reconciled_db_path.unlink()
    cbr._snapshot_sqlite_ro(paths.catalog_db_path, reconciled_db_path)

    reconciled_ts = utc_now_iso()
    with closing(sqlite3.connect(reconciled_db_path)) as shadow_conn, shadow_conn:
        shadow_conn.execute(
            """
            CREATE TABLE IF NOT EXISTS automatic_prepared_reconciliation_ledger(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                recording_id TEXT NOT NULL UNIQUE,
                old_request_id TEXT NOT NULL,
                old_text_hash TEXT NOT NULL,
                new_request_id TEXT NOT NULL,
                new_text_hash TEXT NOT NULL,
                selection_hash TEXT NOT NULL,
                cohort_bucket TEXT NOT NULL,
                ledger_bucket TEXT NOT NULL,
                reason TEXT NOT NULL,
                reconciled_at TEXT NOT NULL
            )
            """
        )
        shadow_conn.executemany(
            """
            INSERT INTO automatic_prepared_reconciliation_ledger(
                recording_id, old_request_id, old_text_hash,
                new_request_id, new_text_hash, selection_hash,
                cohort_bucket, ledger_bucket, reason, reconciled_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?)
            """,
            [
                (
                    r["recording_id"],
                    r["old_request_id"],
                    r["old_text_hash"],
                    r["new_request_id"],
                    r["new_text_hash"],
                    r["selection_hash"],
                    r["cohort_bucket"],
                    r["ledger_bucket"],
                    r["reason"],
                    reconciled_ts,
                )
                for r in diverging_rows
            ],
        )
        shadow_conn.executemany(
            "UPDATE automatic_prepared SET request_id=?, text_hash=? WHERE recording_id=?",
            [
                (r["new_request_id"], r["new_text_hash"], r["recording_id"])
                for r in diverging_rows
            ],
        )
    with closing(sqlite3.connect(reconciled_db_path)) as flush_conn:
        flush_conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        flush_conn.execute("PRAGMA journal_mode=DELETE")

    # Verify 0 remaining divergences in reconciled_catalog.sqlite (?mode=ro)
    with closing(_ro_sqlite(reconciled_db_path)) as check_conn:
        post_ap_rows = check_conn.execute(
            "SELECT recording_id, text_hash FROM automatic_prepared"
        ).fetchall()
        post_songs = {
            str(r[0]): (json.loads(r[1]) if r[1] else None)
            for r in check_conn.execute("SELECT id, result FROM songs").fetchall()
        }
        ledger_cnt_row = check_conn.execute(
            "SELECT count(*) FROM automatic_prepared_reconciliation_ledger"
        ).fetchone()
        assert ledger_cnt_row is not None
        post_ledger_cnt = int(ledger_cnt_row[0])
    remaining_divergences = sum(
        1
        for cid, th in post_ap_rows
        if (post_songs.get(str(cid)) or {}).get("text_sha256") != str(th)
    )

    # Core automatic_prepared safety invariants (always enforced)
    if ap_old_hash_quarantined != 0:
        raise ValueError(
            f"Quarantined old_hash detected in automatic_prepared: {ap_old_hash_quarantined}"
        )
    if matching_quarantine_hits != 0 or diverging_quarantine_hits != 0:
        raise ValueError(
            "Quarantined hash detected in automatic_prepared songs.result: "
            f"matching={matching_quarantine_hits}, diverging={diverging_quarantine_hits}"
        )
    if matching_letras_hits != 0 or diverging_letras_hits != 0:
        raise ValueError(
            "Suspended source LETRAS detected in automatic_prepared: "
            f"matching_letras_hits={matching_letras_hits}, "
            f"diverging_letras_hits={diverging_letras_hits}"
        )
    if formula_mismatches != 0:
        raise ValueError(f"automatic_prepared request_id formula mismatches: {formula_mismatches}")
    if remaining_divergences != 0:
        raise ValueError(
            f"Shadow reconciled_catalog.sqlite still has divergences: {remaining_divergences}"
        )
    if post_ledger_cnt != len(diverging_rows):
        raise ValueError(
            f"Reconciliation ledger count mismatch: {post_ledger_cnt} != {len(diverging_rows)}"
        )

    if strict_production_counts:
        assert len(ap_rows) == EXPECTED_M5_COUNTS["automatic_prepared_total"]
        assert matching_count == EXPECTED_M5_COUNTS["automatic_prepared_matching"]
        assert matching_non_core_only == EXPECTED_M5_COUNTS["automatic_prepared_non_core_matching"]
        assert len(diverging_rows) == EXPECTED_M5_COUNTS["automatic_prepared_diverging"]
        assert (
            diverging_cohort_buckets["m3_union_incl_m1_overlap"]
            == EXPECTED_M5_COUNTS["automatic_prepared_diverging_m3"]
        )
        assert (
            diverging_cohort_buckets["m2_overlay_v2_only"]
            == EXPECTED_M5_COUNTS["automatic_prepared_diverging_m2_only"]
        )
        assert (
            len(diverging_no_ledger_cids)
            == EXPECTED_M5_COUNTS["automatic_prepared_diverging_no_ledger"]
        )

    return {
        "schema_version": "m5-automatic-prepared-reconciliation-v1",
        "batch_id": M5_BATCH_ID,
        "generated_at_utc": utc_now_iso(),
        "live_catalog_mutated": False,
        "shadow_reconciled_catalog_path": str(reconciled_db_path),
        "request_id_formula": {
            "policy": AUTO_PREP_POLICY,
            "gemini_model": gemini_model,
            "definition_sha256": definition_hash,
            "formula_mismatches_in_live_automatic_prepared": formula_mismatches,
        },
        "total_automatic_prepared_rows": len(ap_rows),
        "old_hash_quarantined_hits": ap_old_hash_quarantined,
        "matching": {
            "count": matching_count,
            "quarantine_hits": matching_quarantine_hits,
            "letras_hits": matching_letras_hits,
            "calendar_eligible_linked": matching_ce_linked,
            "non_core_only_count": matching_non_core_only,
            "non_core_only_breakdown": dict(sorted(matching_non_core_breakdown.items())),
            "by_songs_result_source": dict(sorted(matching_sources.items())),
        },
        "diverging": {
            "count": len(diverging_rows),
            "quarantine_hits": diverging_quarantine_hits,
            "letras_hits": diverging_letras_hits,
            "calendar_eligible_linked": diverging_ce_linked,
            "non_core_only_count": diverging_non_core_only,
            "by_cohort_bucket": dict(sorted(diverging_cohort_buckets.items())),
            "by_ledger_bucket": dict(sorted(diverging_ledger_buckets.items())),
            "by_songs_result_source": dict(sorted(diverging_sources.items())),
            "m2_overlay_v2_only_recording_ids": sorted(diverging_m2_only_cids),
            "no_ledger_direct_lrclib_recording_ids": sorted(diverging_no_ledger_cids),
            "sample_rows": diverging_rows[:15],
        },
        "shadow_verification": {
            "reconciled_catalog_total_rows": len(post_ap_rows),
            "reconciled_ledger_rows": post_ledger_cnt,
            "remaining_divergences": remaining_divergences,
            "reconciled_cleanly": (
                remaining_divergences == 0 and post_ledger_cnt == len(diverging_rows)
            ),
        },
    }


def run_catalog_hygiene_audit(
    paths: M5Paths,
    *,
    shard_count: int = 10,
    strict_production_counts: bool = True,
) -> dict[str, Any]:
    """Dereference all 25,864 staging_reference rows and audit legacy/quarantined hygiene."""
    root = paths.project_root.resolve()
    q_entries = load_quarantine_entries(paths.quarantine_json_path)
    excluded_q_hashes = {
        e.lyrics_hash.lower() for e in q_entries if e.decision in EXCLUDED_DECISIONS
    }
    suspended_sources = load_suspended_sources(paths.quarantine_json_path)

    with closing(_ro_sqlite(paths.catalog_db_path)) as cat_conn:
        songs_rows = cat_conn.execute("SELECT id, result FROM songs ORDER BY id").fetchall()
        ap_cids = {
            str(r[0])
            for r in cat_conn.execute("SELECT recording_id FROM automatic_prepared").fetchall()
        }
        ledger_cids = {
            str(r[0])
            for r in cat_conn.execute("SELECT DISTINCT song_id FROM replacement_ledger").fetchall()
        }
        mem_row = cat_conn.execute("SELECT count(*) FROM memberships").fetchone()
        memberships_total = int(mem_row[0]) if mem_row is not None else 0
        led_tot_row = cat_conn.execute("SELECT count(*) FROM replacement_ledger").fetchone()
        replacement_ledger_total = int(led_tot_row[0]) if led_tot_row is not None else 0

    songs_with_result = 0
    songs_without_result = 0
    staging_refs: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
    direct_rows: list[tuple[str, dict[str, Any]]] = []
    not_found_rows: list[str] = []
    direct_source_status_counts: Counter[str] = Counter()
    direct_quarantine_hits = 0

    for cid_raw, res_raw in songs_rows:
        cid = str(cid_raw)
        if not res_raw:
            songs_without_result += 1
            continue
        songs_with_result += 1
        res_obj = json.loads(res_raw)
        sha = str(res_obj.get("text_sha256") or "")
        if sha and sha.lower() in excluded_q_hashes:
            direct_quarantine_hits += 1
        if res_obj.get("staging_reference"):
            staging_refs.append((cid, res_obj, res_obj["staging_reference"]))
        elif res_obj.get("status") == "not_found_or_unverified":
            not_found_rows.append(cid)
        else:
            direct_rows.append((cid, res_obj))
            src = str(res_obj.get("source") or "UNKNOWN")
            st = str(res_obj.get("status") or "NONE")
            direct_source_status_counts[f"{src}:{st}"] += 1

    # Group staging references by database path for efficient batch dereferencing
    refs_by_db: dict[Path, list[tuple[str, str, str, str]]] = {}
    for cid, res_obj, ref in staging_refs:
        raw_db = str(ref.get("database") or "")
        if not raw_db:
            raise ValueError(f"staging_reference missing database for {cid}")
        db_path = Path(raw_db)
        if not db_path.is_absolute():
            db_path = root / db_path
        db_path = db_path.resolve()
        if not db_path.is_relative_to(root):
            raise ValueError(f"staging_reference outside project root for {cid}: {db_path}")
        refs_by_db.setdefault(db_path, []).append(
            (cid, str(res_obj["text_sha256"]), str(ref["run_id"]), str(ref["candidate_id"]))
        )

    missing_dbs = 0
    missing_rows = 0
    hash_mismatches = 0
    staged_quarantine_hits = 0
    staged_source_counts: Counter[str] = Counter()
    staged_letras_cids: list[str] = []
    staged_letras_by_db: Counter[str] = Counter()
    staged_letras_in_ap = 0
    staged_azlyrics_cids: list[str] = []
    staged_lyrics_ovh_cids: list[str] = []

    for db_path, items in sorted(refs_by_db.items()):
        if not db_path.is_file():
            missing_dbs += 1
            missing_rows += len(items)
            continue
        rel_db = str(db_path.relative_to(root)).replace("\\", "/")
        with closing(_ro_sqlite(db_path)) as stg_conn:
            needed_runs = sorted({run_id for _, _, run_id, _ in items})
            lookup: dict[tuple[str, str], tuple[str, dict[str, Any]]] = {}
            for run_id in needed_runs:
                for cand_id, t_sha, sr_raw in stg_conn.execute(
                    "SELECT candidate_id, text_sha256, source_result "
                    "FROM quota_lyric_staging_candidates WHERE run_id=?",
                    (run_id,),
                ).fetchall():
                    lookup[(run_id, str(cand_id))] = (str(t_sha), json.loads(sr_raw))

        for cid, expected_sha, run_id, cand_id in items:
            found = lookup.get((run_id, cand_id))
            if found is None:
                missing_rows += 1
                continue
            actual_sha, sr_obj = found
            if actual_sha != expected_sha:
                hash_mismatches += 1
            if actual_sha.lower() in excluded_q_hashes:
                staged_quarantine_hits += 1
            src = str(sr_obj.get("source") or "UNKNOWN").upper()
            staged_source_counts[src] += 1
            if src == "LETRAS":
                staged_letras_cids.append(cid)
                staged_letras_by_db[rel_db] += 1
                if cid in ap_cids:
                    staged_letras_in_ap += 1
            elif src == "AZLYRICS":
                staged_azlyrics_cids.append(cid)
            elif src == "LYRICS_OVH":
                staged_lyrics_ovh_cids.append(cid)

    direct_source_counts: Counter[str] = Counter()
    direct_letras_cids: list[str] = []
    for cid_d, res_obj in direct_rows:
        d_src = str(res_obj.get("source") or "UNKNOWN").upper()
        direct_source_counts[d_src] += 1
        if d_src == "LETRAS":
            direct_letras_cids.append(cid_d)
    direct_letras_in_ap = sum(1 for c in direct_letras_cids if c in ap_cids)

    # Check M1-M3 admissions did not admit any LETRAS row
    def _extract_cids_from_seq(items: Any) -> set[str]:
        out_cids: set[str] = set()
        if not isinstance(items, list):
            return out_cids
        for item in items:
            if isinstance(item, str):
                if item.strip():
                    out_cids.add(item.strip())
            elif isinstance(item, dict) and item.get("candidate_id"):
                out_cids.add(str(item["candidate_id"]).strip())
        return out_cids

    def _extract_admitted_cids(receipt: Any) -> set[str]:
        admitted: set[str] = set()
        if not isinstance(receipt, dict):
            return admitted
        top_keys = (
            "validated_candidate_ids",
            "lrclib_reused",
            "genius_reused_in_place",
            "genius_reverified",
        )
        for k in top_keys:
            admitted |= _extract_cids_from_seq(receipt.get(k))
        top_agy = receipt.get("agy_handoff")
        if isinstance(top_agy, dict):
            admitted |= _extract_cids_from_seq(top_agy.get("passed_items"))

        r2 = receipt.get("r2_provenance_and_staging")
        if isinstance(r2, dict):
            for k in top_keys:
                admitted |= _extract_cids_from_seq(r2.get(k))
            r2_agy = r2.get("agy_handoff")
            if isinstance(r2_agy, dict):
                admitted |= _extract_cids_from_seq(r2_agy.get("passed_items"))

        r3 = receipt.get("r3_validation_and_gate")
        if isinstance(r3, dict):
            for k in ("batch1_tracks", "agy_tracks"):
                tracks = r3.get(k)
                if isinstance(tracks, list):
                    for item in tracks:
                        if isinstance(item, str):
                            if item.strip():
                                admitted.add(item.strip())
                        elif (
                            isinstance(item, dict)
                            and item.get("candidate_id")
                            and (
                                "automated_overall" not in item
                                or item.get("automated_overall") == "passed"
                            )
                        ):
                            admitted.add(str(item["candidate_id"]).strip())
        return admitted

    m1_m3_admitted_cids: set[str] = set()
    m1_m3_batch_ids = [
        M1_BATCH_ID,
        M2A_BATCH_ID,
        M2B_BATCH_ID,
        M3A_BATCH_ID,
        *[f"batch-03b-core-shard-{idx:02d}" for idx in range(1, shard_count + 1)],
    ]
    for bid in m1_m3_batch_ids:
        b_dir = paths.output_root / bid
        for fname in ("r2_r3_validation_receipt.json", "r2_provenance_and_staging_receipt.json"):
            receipt_p = b_dir / fname
            if receipt_p.is_file():
                m1_m3_admitted_cids |= _extract_admitted_cids(_load_json(receipt_p))
    staged_letras_in_m1_m3 = len(set(staged_letras_cids) & m1_m3_admitted_cids)
    direct_letras_in_m1_m3 = len(set(direct_letras_cids) & m1_m3_admitted_cids)

    # Check M4 carry-forward 5 quarantine-affected v10 tracks
    clean_m4_tracks = (
        "SPOTIFY:1Sym1HsTqsa2pYKhYL1j15",
        "SPOTIFY:05bfbizlM5AX6Mf1RRyMho",
        "SPOTIFY:1yoMvmasuxZfqHEipJhRbp",
    )
    blocked_m4_tracks = (
        "SPOTIFY:7rwX0O3RlxqqIjQM8evm5E",
        "SPOTIFY:62aP9fBQKYKxi7PDXwcUAS",
    )
    res_map = {str(cid): (json.loads(raw) if raw else None) for cid, raw in songs_rows}
    m4_clean_in_catalog = all(
        (res_map.get(c) or {}).get("text_sha256") is not None and c in ledger_cids
        for c in clean_m4_tracks
    )
    m4_blocked_not_upgraded = all(c not in ledger_cids for c in blocked_m4_tracks)

    azlyrics_total = int(direct_source_counts.get("AZLYRICS", 0)) + int(
        staged_source_counts.get("AZLYRICS", 0)
    )
    lyrics_ovh_total = int(direct_source_counts.get("LYRICS_OVH", 0)) + int(
        staged_source_counts.get("LYRICS_OVH", 0)
    )

    # Core hygiene safety invariants (always enforced)
    if missing_dbs != 0 or missing_rows != 0 or hash_mismatches != 0:
        raise ValueError(
            f"Staging reference integrity failure: missing_dbs={missing_dbs}, "
            f"missing_rows={missing_rows}, hash_mismatches={hash_mismatches}"
        )
    if direct_quarantine_hits != 0 or staged_quarantine_hits != 0:
        raise ValueError(
            "Quarantined hash detected in catalog.sqlite: "
            f"direct={direct_quarantine_hits}, staged={staged_quarantine_hits}"
        )
    if (
        staged_letras_in_ap != 0
        or staged_letras_in_m1_m3 != 0
        or direct_letras_in_ap != 0
        or direct_letras_in_m1_m3 != 0
    ):
        raise ValueError(
            "Suspended source LETRAS leak detected: "
            f"staged_in_ap={staged_letras_in_ap}, staged_in_m1_m3={staged_letras_in_m1_m3}, "
            f"direct_in_ap={direct_letras_in_ap}, direct_in_m1_m3={direct_letras_in_m1_m3}"
        )

    if strict_production_counts:
        assert len(songs_rows) == EXPECTED_M5_COUNTS["songs_total"]
        assert songs_with_result == EXPECTED_M5_COUNTS["songs_with_result"]
        assert songs_without_result == EXPECTED_M5_COUNTS["songs_without_result"]
        assert memberships_total == EXPECTED_M5_COUNTS["memberships"]
        assert replacement_ledger_total == EXPECTED_M5_COUNTS["replacement_ledger"]
        assert len(staging_refs) == EXPECTED_M5_COUNTS["staging_reference_total"]
        assert len(refs_by_db) == EXPECTED_M5_COUNTS["staging_databases_total"]
        assert len(direct_rows) == EXPECTED_M5_COUNTS["legacy_direct_total"]
        assert len(not_found_rows) == EXPECTED_M5_COUNTS["not_found_or_unverified_total"]
        assert len(staged_letras_cids) == EXPECTED_M5_COUNTS["legacy_staged_letras_total"]
        assert azlyrics_total == EXPECTED_M5_COUNTS["azlyrics_total"]
        assert lyrics_ovh_total == EXPECTED_M5_COUNTS["lyrics_ovh_total"]
        assert m4_clean_in_catalog and m4_blocked_not_upgraded

    return {
        "schema_version": "m5-catalog-hygiene-audit-v1",
        "batch_id": M5_BATCH_ID,
        "generated_at_utc": utc_now_iso(),
        "songs_total": len(songs_rows),
        "songs_with_result": songs_with_result,
        "songs_without_result": songs_without_result,
        "memberships": memberships_total,
        "replacement_ledger": replacement_ledger_total,
        "quarantine_excluded_hashes_count": len(excluded_q_hashes),
        "suspended_sources": sorted(suspended_sources),
        "direct_quarantine_hits": direct_quarantine_hits,
        "staging_reference_audit": {
            "total_staging_references": len(staging_refs),
            "staging_databases_dereferenced": len(refs_by_db),
            "missing_databases": missing_dbs,
            "missing_rows": missing_rows,
            "hash_mismatches": hash_mismatches,
            "quarantine_hits": staged_quarantine_hits,
            "by_source": dict(sorted(staged_source_counts.items())),
        },
        "legacy_direct_audit": {
            "total_pending_validation": len(direct_rows),
            "by_source": dict(sorted(direct_source_counts.items())),
            "by_source_and_status": dict(sorted(direct_source_status_counts.items())),
            "not_found_or_unverified_count": len(not_found_rows),
        },
        "vertex_exclusion_flags": {
            "legacy_staged_letras_count": len(staged_letras_cids),
            "legacy_staged_letras_by_db": dict(sorted(staged_letras_by_db.items())),
            "legacy_staged_letras_in_automatic_prepared": staged_letras_in_ap,
            "legacy_staged_letras_admitted_m1_m3": staged_letras_in_m1_m3,
            "azlyrics_total": azlyrics_total,
            "azlyrics_direct": int(direct_source_counts.get("AZLYRICS", 0)),
            "azlyrics_staged": int(staged_source_counts.get("AZLYRICS", 0)),
            "lyrics_ovh_total": lyrics_ovh_total,
            "lyrics_ovh_direct": int(direct_source_counts.get("LYRICS_OVH", 0)),
            "lyrics_ovh_staged": int(staged_source_counts.get("LYRICS_OVH", 0)),
            "legacy_pending_validation_excluded": len(direct_rows),
            "not_found_or_unverified_excluded": len(not_found_rows),
            "strictly_excluded_from_vertex_dispatch": True,
        },
        "m4_quarantine_carry_forward_resolution": {
            "certified_batch_runner_lines": "1892-1912",
            "status": "already_resolved_in_m3",
            "clean_replacement_tracks_in_catalog": list(clean_m4_tracks),
            "all_3_clean_tracks_incorporated": m4_clean_in_catalog,
            "remaining_blocked_tracks": list(blocked_m4_tracks),
            "remaining_blocked_not_upgraded": m4_blocked_not_upgraded,
        },
    }


def run_idempotency_audit(
    paths: M5Paths,
    idempotency_db_path: Path,
    *,
    shard_count: int = 10,
) -> dict[str, Any]:
    """Clone catalog.sqlite, verify msvcrt owner.lock contention, and prove pass1=0 / pass2=0."""
    root = paths.project_root.resolve()
    idempotency_db_path.parent.mkdir(parents=True, exist_ok=True)
    if idempotency_db_path.exists():
        idempotency_db_path.unlink()

    # 1. Test exclusive msvcrt owner.lock enforcement via final_pipeline.catalog()
    lock_probe_dir = idempotency_db_path.parent / "_lock_probe"
    lock_contention_enforced = False
    lock_error_message = ""
    try:
        if lock_probe_dir.exists():
            shutil.rmtree(lock_probe_dir)
        lock_probe_dir.mkdir(parents=True, exist_ok=True)
        cbr._snapshot_sqlite_ro(paths.catalog_db_path, lock_probe_dir / "catalog.sqlite")
        with final_pipeline.catalog(lock_probe_dir):
            try:
                with final_pipeline.catalog(lock_probe_dir):
                    pass
            except RuntimeError as exc:
                lock_contention_enforced = "owns this catalog" in str(exc)
                lock_error_message = str(exc)
    finally:
        if lock_probe_dir.exists():
            shutil.rmtree(lock_probe_dir)
    if not lock_contention_enforced:
        raise RuntimeError("final_pipeline.catalog() did not enforce exclusive msvcrt owner.lock")

    # 2. Clone catalog.sqlite -> staging/idempotency-check-catalog.sqlite and run pass1 + pass2
    cbr._snapshot_sqlite_ro(paths.catalog_db_path, idempotency_db_path)

    staging_candidates: list[Path] = [
        paths.output_root / M3A_BATCH_ID / "staging" / "m3-verified-staging.sqlite",
        *[
            paths.output_root
            / f"batch-03b-core-shard-{idx:02d}"
            / "staging"
            / "m3-verified-staging.sqlite"
            for idx in range(1, shard_count + 1)
        ],
        paths.output_root / M1_BATCH_ID / "staging" / "batch1-genius-reverified.sqlite",
        paths.output_root / M2A_BATCH_ID / "staging" / "batch1-genius-reverified.sqlite",
        paths.output_root / M2B_BATCH_ID / "staging" / "batch1-genius-reverified.sqlite",
        paths.project_root
        / "data"
        / "runtime"
        / "native-proof-missing-lyrics-53-20261201-01"
        / "filtered-staging-49.sqlite",
    ]
    existing_dbs = [p for p in staging_candidates if p.is_file()]

    db_results: list[dict[str, Any]] = []
    pass1_total = 0
    pass2_total = 0
    with closing(sqlite3.connect(idempotency_db_path)) as clone_conn:
        clone_conn.row_factory = sqlite3.Row
        counts_before = cbr._catalog_counts(clone_conn)
        for stg_db in existing_dbs:
            with closing(_ro_sqlite(stg_db)) as sc:
                run_rows = sc.execute(
                    "SELECT id FROM quota_lyric_staging_runs ORDER BY created_at, id"
                ).fetchall()
            for (run_id_raw,) in run_rows:
                run_id = str(run_id_raw)
                p1 = final_pipeline.import_staging(  # type: ignore[no-untyped-call]
                    clone_conn, stg_db, run_id, root
                )
                p2 = final_pipeline.import_staging(  # type: ignore[no-untyped-call]
                    clone_conn, stg_db, run_id, root
                )
                pass1_total += int(p1)
                pass2_total += int(p2)
                db_results.append(
                    {
                        "staging_db": str(stg_db.relative_to(root)).replace("\\", "/"),
                        "run_id": run_id,
                        "pass1_imported": int(p1),
                        "pass2_imported": int(p2),
                    }
                )
        counts_after = cbr._catalog_counts(clone_conn)

    if pass1_total != 0 or pass2_total != 0 or counts_after != counts_before:
        raise RuntimeError(
            f"Idempotency check failed: pass1={pass1_total}, pass2={pass2_total}, "
            f"before={counts_before}, after={counts_after}"
        )

    return {
        "schema_version": "m5-idempotency-audit-v1",
        "batch_id": M5_BATCH_ID,
        "generated_at_utc": utc_now_iso(),
        "isolated_catalog_path": str(idempotency_db_path),
        "owner_lock_contention_enforced": lock_contention_enforced,
        "owner_lock_error_message": lock_error_message,
        "staging_dbs_tested": len(db_results),
        "pass1_imported_total": pass1_total,
        "pass2_imported_total": pass2_total,
        "counts_before": counts_before,
        "counts_after": counts_after,
        "zero_duplicates_and_zero_mutations": (
            pass1_total == 0 and pass2_total == 0 and counts_after == counts_before
        ),
        "per_staging_db": db_results,
    }


def _pg_scalar(conn: psycopg.Connection[Any], query: str) -> Any:
    row = conn.execute(query).fetchone()
    if row is None:
        raise RuntimeError(f"Expected scalar row for query: {query}")
    return row[0]


def _audit_vertex_echo_and_cap_barriers(
    paths: M5Paths,
    pg_audit: dict[str, Any],
) -> dict[str, Any]:
    """Reconcile PG 55433 cap overage with batch-48 echo-only evidence on disk."""
    b48_summary_path = paths.output_root / BATCH_48_ECHO_ID / "summary.json"
    b48_present = b48_summary_path.is_file()
    b48_data: dict[str, Any] = _load_json(b48_summary_path) if b48_present else {}
    b48_echo: dict[str, Any] = (
        b48_data.get("echo_reconciliation", {}) if isinstance(b48_data, dict) else {}
    )
    b48_cap: dict[str, Any] = (
        b48_data.get("cap_reconciliation", {}) if isinstance(b48_data, dict) else {}
    )
    b48_gates: dict[str, Any] = (
        b48_data.get("current_gates_read_only", {}) if isinstance(b48_data, dict) else {}
    )

    research_doc_path = (
        paths.project_root / "research" / "vertex_batch_echo_reconciliation_2026-12-01.md"
    )
    research_doc_present = research_doc_path.is_file()
    research_doc_sha256: str | None = None
    gcloud_active_account_or_adc: bool | None = None
    if research_doc_present:
        research_doc_sha256 = _sha256_file(research_doc_path)
        doc_txt = research_doc_path.read_text(encoding="utf-8")
        if "sem status `ACTIVE`" in doc_txt and "token não foi emitido" in doc_txt:
            gcloud_active_account_or_adc = False

    conservative_uuids = int(
        pg_audit.get("historical_unique_vertex_canonical_tracks")
        or b48_cap.get("migration_0016_source_union_distinct_canonical_uuids")
        or 0
    )
    echo_only_uuids = int(b48_echo.get("legacy_subset_90262_count") or 0)
    failed_runs = [
        {
            "run_id": str(item.get("run_id")),
            "run_state": str(item.get("run_state")),
            "rows": int(item.get("rows", 0)),
            "provider_job_name_present": bool(item.get("provider_job_name_present", False)),
            "submitted_at_present": bool(item.get("submitted_at_present", False)),
        }
        for item in b48_echo.get("target_subset_output_run_item_status_counts", [])
        if isinstance(item, dict)
    ]

    return {
        "batch48_present": b48_present,
        "batch48_summary_path": str(b48_summary_path) if b48_present else None,
        "research_doc_present": research_doc_present,
        "research_doc_path": str(research_doc_path) if research_doc_present else None,
        "research_doc_sha256": research_doc_sha256,
        "conservative_historical_unique_uuids": conservative_uuids,
        "max_unique_vertex_evaluations_cap": MAX_UNIQUE_VERTEX_EVALUATIONS,
        "cap_overage_tracks": max(0, conservative_uuids - MAX_UNIQUE_VERTEX_EVALUATIONS),
        "conservative_headroom": max(0, MAX_UNIQUE_VERTEX_EVALUATIONS - conservative_uuids),
        "echo_only_unique_uuids": echo_only_uuids,
        "echo_only_failed_runs": failed_runs,
        "capacity_released": 0,
        "can_release_capacity_without_remote_and_billing_proof": False,
        "billing_audited": bool(b48_echo.get("billing_audited", False)),
        "vertex_dispatch_allowed": False,
        "vertex_calls_made": 0,
        "alembic_version": pg_audit.get("alembic_version", "skipped"),
        "alembic_lt_0017": bool(pg_audit.get("alembic_lt_0017", True)),
        "rights_profiles": int(
            pg_audit.get("rights_profiles", b48_gates.get("rights_profiles", 0))
        ),
        "rights_grants": int(pg_audit.get("rights_grants", b48_gates.get("rights_grants", 0))),
        "platform_items": int(pg_audit.get("platform_items", b48_gates.get("platform_items", 0))),
        "rights_status": "UNVERIFIED",
        "gcloud_active_account_or_adc": gcloud_active_account_or_adc,
    }


def _audit_batch_26_post_import(
    paths: M5Paths,
    live_counts_post: dict[str, int],
    hygiene_audit: dict[str, Any],
    ap_rec: dict[str, Any],
) -> dict[str, Any]:
    """Verify post-batch-26 live catalog reconciliation from on-disk receipts and DBs."""
    b26_dir = paths.output_root / BATCH_26_NATIVE_ID
    receipt_path = b26_dir / "live-import-receipt.json"
    fsm_path = b26_dir / "review-evidence" / "filtered-staging-manifest.json"
    stg49_path = (
        paths.project_root
        / "data"
        / "runtime"
        / "native-proof-missing-lyrics-53-20261201-01"
        / "filtered-staging-49.sqlite"
    )

    with closing(_ro_sqlite(paths.catalog_db_path)) as cat_conn:
        try:
            led_row = cat_conn.execute("SELECT count(*) FROM replacement_ledger").fetchone()
            ledger_count = int(led_row[0]) if led_row is not None else 0
        except sqlite3.OperationalError:
            ledger_count = 0

    live_summary: dict[str, Any] = {
        "songs_total": int(live_counts_post["songs"]),
        "songs_with_result": int(live_counts_post["songs_with_result"]),
        "songs_without_result": int(live_counts_post["songs_without_result"]),
        "memberships": int(live_counts_post["memberships"]),
        "replacement_ledger": ledger_count,
        "automatic_prepared": int(live_counts_post["automatic_prepared"]),
        "automatic_prepared_matching": int(ap_rec["matching"]["count"]),
        "automatic_prepared_diverging": int(ap_rec["diverging"]["count"]),
        "staging_reference_total": int(
            hygiene_audit["staging_reference_audit"]["total_staging_references"]
        ),
        "staging_databases_total": int(
            hygiene_audit["staging_reference_audit"]["staging_databases_dereferenced"]
        ),
        "legacy_staged_letras_count": int(
            hygiene_audit["vertex_exclusion_flags"]["legacy_staged_letras_count"]
        ),
        "quarantine_hits": (
            int(hygiene_audit["direct_quarantine_hits"])
            + int(hygiene_audit["staging_reference_audit"]["quarantine_hits"])
        ),
        "vertex_dispatch": 0,
    }

    if not receipt_path.is_file():
        return {
            "batch26_present": False,
            "batch_id": BATCH_26_NATIVE_ID,
            "live_catalog_post_batch26": live_summary,
        }

    receipt = _load_json(receipt_path)
    fsm: dict[str, Any] = _load_json(fsm_path) if fsm_path.is_file() else {}

    stg_sources: Counter[str] = Counter()
    stg_statuses: Counter[str] = Counter()
    if stg49_path.is_file():
        with closing(_ro_sqlite(stg49_path)) as stg_conn:
            for sr_raw, in stg_conn.execute(
                "SELECT source_result FROM quota_lyric_staging_candidates"
            ).fetchall():
                sr_obj = json.loads(sr_raw) if sr_raw else {}
                stg_sources[str(sr_obj.get("source") or "UNKNOWN").upper()] += 1
                stg_statuses[str(sr_obj.get("status") or "UNKNOWN")] += 1

    raw_excluded = fsm.get("excluded") or fsm.get("excluded_items") or []
    excluded_ids = [
        str(item["candidate_id"])
        for item in raw_excluded
        if isinstance(item, dict) and item.get("candidate_id")
    ]
    before = receipt.get("before", {})
    after = receipt.get("after", {})
    return {
        "batch26_present": True,
        "batch_id": BATCH_26_NATIVE_ID,
        "results_before": int(before.get("results", 0)),
        "results_after": int(after.get("results", live_counts_post["songs_with_result"])),
        "live_imported_rows": int(receipt.get("live_imported_rows", 0)),
        "replay_idempotent_return": int(receipt.get("live_idempotency_replay_return", 0)),
        "staging_sources": dict(sorted(stg_sources.items())),
        "staging_statuses": dict(sorted(stg_statuses.items())),
        "audit_status": "candidate_pending_validation / review_required",
        "rights_status": str(fsm.get("rights_status_preserved", "UNVERIFIED")),
        "excluded_cases_count": int(fsm.get("excluded_count", len(excluded_ids))),
        "excluded_candidate_ids": excluded_ids,
        "classification_ready": bool(fsm.get("classification_ready", False)),
        "vertex_calls": int(fsm.get("vertex_calls", 0)),
        "live_catalog_post_batch26": live_summary,
    }


def _has_nonzero_mutation(value: Any) -> bool:
    """Return True if a Codex receipt field indicates a non-zero write or truthy mutation."""
    if value is None:
        return False
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value > 0
    if isinstance(value, str):
        return value.strip().lower() not in ("", "0", "false", "none", "null")
    if isinstance(value, dict):
        return any(_has_nonzero_mutation(v) for v in value.values())
    if isinstance(value, (list, tuple, set)):
        return any(_has_nonzero_mutation(v) for v in value)
    return bool(value)


def _doc_reports_core_mutation(doc: Any) -> bool:
    """Inspect all real Codex mutation/write keys in manifest/summary/gains JSON receipts."""
    if not isinstance(doc, dict):
        return False

    top_keys = (
        "canonical_apply_performed",
        "catalog_or_active_index_changed",
        "active_index_mutated",
        "active_index_or_catalog_modified",
        "shared_data_modified",
        "promotion_performed",
        "canonical_or_shared_mutation",
        "protected_writes",
        "protected_shared_paths_written",
        "database_writes",
        "catalog_writes",
        "index_writes",
        "catalog_or_index_writes",
        "database_catalog_index_writes",
    )
    for key in top_keys:
        if key in doc and _has_nonzero_mutation(doc[key]):
            return True

    net_gains = doc.get("net_gains")
    if isinstance(net_gains, dict):
        for key in ("protected_shared_paths_written", "canonical_or_shared_mutation"):
            if key in net_gains and _has_nonzero_mutation(net_gains[key]):
                return True

    nested_write_keys = (
        "database_writes",
        "catalog_or_index_writes",
        "catalog_writes",
        "index_writes",
        "database_catalog_index_writes",
    )
    for parent_key in ("guardrails", "actions"):
        sub = doc.get(parent_key)
        if isinstance(sub, dict):
            for key in nested_write_keys:
                if key in sub and _has_nonzero_mutation(sub[key]):
                    return True

    return False


def _find_unhashed_files(batch_dir: Path) -> list[str]:
    """Return sorted relative POSIX paths for non-SHA256SUMS files missing from SHA256SUMS.txt."""
    resolved_dir = batch_dir.resolve()
    actual_files = {
        p.relative_to(resolved_dir).as_posix()
        for p in resolved_dir.rglob("*")
        if p.is_file() and p.name != "SHA256SUMS.txt"
    }
    sums_path = resolved_dir / "SHA256SUMS.txt"
    if not sums_path.is_file():
        return sorted(actual_files)
    hashed_files: set[str] = set()
    for line in sums_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        rel_str = parts[1].strip()
        if rel_str.startswith("*"):
            rel_str = rel_str[1:].strip()
        target = (resolved_dir / rel_str).resolve()
        if target.is_relative_to(resolved_dir):
            hashed_files.add(target.relative_to(resolved_dir).as_posix())
    return sorted(actual_files - hashed_files)


def _audit_codex_batches_27_to_30(paths: M5Paths) -> dict[str, Any]:
    """Verify Codex batch-27..30 manifests/SHA256SUMS and batch-27..50+ 0-core-write integrity."""
    per_batch_27_30: list[dict[str, Any]] = []
    manifest_hashes_checked = 0
    manifest_hashes_failures = 0
    sums_27_30_checked = 0
    sums_27_30_failures = 0
    new_eligible_positions_total = 0

    b27_hash_map = {
        "route_observations_sha256": "route-observations.json",
        "coverage_receipt_sha256": "coverage-receipt.json",
        "source_review_sha256": "source-review.json",
    }

    for bid in CODEX_SCREEN_BATCHES_27_30:
        b_dir = paths.output_root / bid
        if not b_dir.is_dir():
            continue
        sha_res = verify_sha256sums_dir(b_dir)
        sums_27_30_checked += int(sha_res["files_checked"])
        sums_27_30_failures += len(sha_res["failures"]) + (
            0 if sha_res["ok"] or sha_res["failures"] else 1
        )
        unhashed_27_30 = _find_unhashed_files(b_dir)

        man_path = b_dir / "manifest.json"
        man = _load_json(man_path) if man_path.is_file() else {}
        linked_checked = 0
        linked_failures = 0
        if isinstance(man.get("file_hashes"), dict):
            for rel_name, expected_hex in man["file_hashes"].items():
                target = b_dir / str(rel_name)
                linked_checked += 1
                if not target.is_file() or _sha256_file(target) != str(expected_hex).lower():
                    linked_failures += 1
        for k_hash, rel_name in b27_hash_map.items():
            if k_hash in man:
                target = b_dir / rel_name
                linked_checked += 1
                if not target.is_file() or _sha256_file(target) != str(man[k_hash]).lower():
                    linked_failures += 1

        manifest_hashes_checked += linked_checked
        manifest_hashes_failures += linked_failures

        cov_path = b_dir / "coverage-receipt.json"
        cov = _load_json(cov_path) if cov_path.is_file() else {}
        net_gains = cov.get("net_gains", {}) if isinstance(cov, dict) else {}
        new_pos = int(net_gains.get("new_core_positions", 0))
        new_eligible_positions_total += new_pos

        per_batch_27_30.append(
            {
                "batch_id": bid,
                "new_eligible_positions": new_pos,
                "canonical_importable": bool(man.get("canonical_importable", False)),
                "disposition": str(
                    cov.get("disposition")
                    or man.get("result")
                    or (cov.get("EG_2018") or {}).get("decision")
                    or "NO_ELIGIBLE_POSITION_ROWS"
                ),
                "manifest_file_hashes_checked": linked_checked,
                "manifest_file_hashes_failures": linked_failures,
                "sha256sums_files_checked": int(sha_res["files_checked"]),
                "sha256sums_ok": bool(sha_res["ok"]),
                "unhashed_files_count": len(unhashed_27_30),
            }
        )

    # Verify batch-27..48 and batch-27..50+ SHA256SUMS, unhashed files & 0 core writes
    b27_48_dirs: list[str] = []
    b27_48_sums_checked = 0
    b27_48_sums_failures = 0
    b27_48_core_writes = 0
    b27_48_unhashed_count = 0
    b49_50_dirs: list[str] = []
    b49_50_sums_checked = 0
    b49_50_sums_failures = 0
    b49_50_core_writes = 0
    b49_50_unhashed_count = 0
    b27_50_dirs: list[str] = []
    b27_50_sums_checked = 0
    b27_50_sums_failures = 0
    b27_50_core_writes = 0
    b27_50_all_sums_ok = True
    b27_50_unhashed_files: list[str] = []
    if paths.output_root.is_dir():
        for b_dir in sorted(paths.output_root.glob("batch-*")):
            if not b_dir.is_dir():
                continue
            parts = b_dir.name.split("-", 2)
            if len(parts) < 2 or not parts[1].isdigit():
                continue
            num = int(parts[1])
            if num < 27:
                continue
            s_res = verify_sha256sums_dir(b_dir)
            s_checked = int(s_res["files_checked"])
            s_failures = len(s_res["failures"]) + (0 if s_res["ok"] or s_res["failures"] else 1)
            if not bool(s_res["ok"]):
                b27_50_all_sums_ok = False
            unhashed = _find_unhashed_files(b_dir)
            if unhashed:
                b27_50_unhashed_files.extend(f"{b_dir.name}/{rel}" for rel in unhashed)
            wrote_core = any(
                _doc_reports_core_mutation(_load_json(doc_p))
                for doc_name in (
                    "manifest.json",
                    "summary.json",
                    "gains.json",
                    "coverage-receipt.json",
                )
                if (doc_p := b_dir / doc_name).is_file()
            )
            b27_50_dirs.append(b_dir.name)
            b27_50_sums_checked += s_checked
            b27_50_sums_failures += s_failures
            if wrote_core:
                b27_50_core_writes += 1
            if num <= 48:
                b27_48_dirs.append(b_dir.name)
                b27_48_sums_checked += s_checked
                b27_48_sums_failures += s_failures
                b27_48_unhashed_count += len(unhashed)
                if wrote_core:
                    b27_48_core_writes += 1
            else:
                b49_50_dirs.append(b_dir.name)
                b49_50_sums_checked += s_checked
                b49_50_sums_failures += s_failures
                b49_50_unhashed_count += len(unhashed)
                if wrote_core:
                    b49_50_core_writes += 1

    return {
        "batches_27_30_present": len(per_batch_27_30),
        "batches_27_30_new_eligible_positions": new_eligible_positions_total,
        "manifest_file_hashes_checked": manifest_hashes_checked,
        "manifest_file_hashes_failures": manifest_hashes_failures,
        "sha256sums_entries_checked": sums_27_30_checked,
        "sha256sums_failures": sums_27_30_failures,
        "per_batch_27_30": per_batch_27_30,
        "batches_27_48_present": len(b27_48_dirs),
        "batches_27_48_core_writes": b27_48_core_writes,
        "batches_27_48_sha256sums_checked": b27_48_sums_checked,
        "batches_27_48_sha256sums_failures": b27_48_sums_failures,
        "batches_27_48_unhashed_files_count": b27_48_unhashed_count,
        "batches_49_50_present": len(b49_50_dirs),
        "batches_49_50_core_writes": b49_50_core_writes,
        "batches_49_50_sha256sums_checked": b49_50_sums_checked,
        "batches_49_50_sha256sums_failures": b49_50_sums_failures,
        "batches_49_50_unhashed_files_count": b49_50_unhashed_count,
        "batches_27_50_present": len(b27_50_dirs),
        "batches_27_50_core_writes": b27_50_core_writes,
        "batches_27_50_sha256sums_checked": b27_50_sums_checked,
        "batches_27_50_sha256sums_failures": b27_50_sums_failures,
        "batches_27_50_sha256sums_all_ok": b27_50_all_sums_ok,
        "batches_27_50_unhashed_files_count": len(b27_50_unhashed_files),
        "unhashed_files_count": len(b27_50_unhashed_files),
        "unhashed_files": b27_50_unhashed_files,
    }


def _discover_next_importable_delta(
    paths: M5Paths,
    ap_rec: dict[str, Any],
) -> dict[str, Any]:
    """Identify the next non-overlapping importable deltas directly from workspace state."""
    root = paths.project_root.resolve()
    v57_index_path = (
        root
        / "data"
        / "derived"
        / "annual_revision"
        / "provider_series"
        / "provider-series-index.json"
    )
    v57_active_series: set[str] = set()
    if v57_index_path.is_file():
        v57_obj = _load_json(v57_index_path)
        for item in v57_obj.get("series", []):
            if isinstance(item, dict) and item.get("series_id"):
                v57_active_series.add(str(item["series_id"]))

    supplemental_packets: list[dict[str, Any]] = []
    for bid in (BATCH_25_HDU_ID, BATCH_26_ORMAX_ID):
        imp_path = paths.output_root / bid / "importability-receipt.json"
        if not imp_path.is_file():
            continue
        imp = _load_json(imp_path)
        series_ids = [str(s) for s in imp.get("separate_series_ids", [])]
        supplemental_packets.append(
            {
                "batch_id": bid,
                "path": str(paths.output_root / bid),
                "provider": str(imp.get("provider") or ""),
                "separate_series_ids": series_ids,
                "already_active_in_v57": any(s in v57_active_series for s in series_ids),
                "identity_confirmed_import_rows": int(
                    imp.get("identity_confirmed_import_rows", 0)
                ),
                "confirmed_position_rows_with_valid_isrc": int(
                    imp.get("confirmed_position_rows_with_valid_isrc", 0)
                ),
                "distinct_valid_isrc_recording_versions": int(
                    imp.get("distinct_valid_isrc_recording_versions", 0)
                ),
                "review_required_positions": int(imp.get("review_required_positions", 0)),
                "core_quota_merge_allowed": False,
            }
        )

    # Scan catalog.sqlite & dot-reuso for next lyric recovery deltas
    q_entries = load_quarantine_entries(paths.quarantine_json_path)
    excluded_q_hashes = {
        e.lyrics_hash.lower() for e in q_entries if e.decision in EXCLUDED_DECISIONS
    }
    with closing(_ro_sqlite(paths.catalog_db_path)) as cat_conn:
        song_rows = cat_conn.execute("SELECT id, result FROM songs").fetchall()
        ap_ids = {
            str(r[0])
            for r in cat_conn.execute("SELECT recording_id FROM automatic_prepared").fetchall()
        }

    null_ids = {str(cid) for cid, res_raw in song_rows if res_raw is None}

    # 1. dot-reuso non-LETRAS, non-quarantined tracks still NULL in catalog.sqlite
    reuso_null_docs: dict[str, tuple[str, str]] = {}
    if paths.provenance_jsonl_path.is_file():
        with paths.provenance_jsonl_path.open(encoding="utf-8") as handle:
            for line in handle:
                if not line.strip():
                    continue
                row = json.loads(line)
                sp_id = str(row.get("spotify_track_id") or "")
                if not sp_id:
                    continue
                cid = f"SPOTIFY:{sp_id}"
                src = str(row.get("historical_source") or "").upper()
                sha = str(row.get("content_sha256") or "").lower()
                doc_id = str(row.get("document_id") or "")
                if cid in null_ids and src != "LETRAS" and sha not in excluded_q_hashes and doc_id:
                    reuso_null_docs[cid] = (src, doc_id)

    reuso_by_source = Counter(v[0] for v in reuso_null_docs.values())
    reuso_zero_flag_cids: set[str] = set()
    if paths.database_url is not None and reuso_null_docs:
        dsn = (
            make_url(paths.database_url)
            .set(drivername="postgresql", query={})
            .render_as_string(hide_password=False)
        )
        doc_to_cids: dict[str, list[str]] = {}
        for cid, (_src, did) in reuso_null_docs.items():
            doc_to_cids.setdefault(did, []).append(cid)
        with psycopg.connect(
            dsn,
            connect_timeout=15,
            options="-c default_transaction_read_only=on -c timezone=UTC",
        ) as pg_conn:
            tx_ro = str(_pg_scalar(pg_conn, "SHOW transaction_read_only"))
            if tx_ro != "on":
                raise RuntimeError(
                    f"PostgreSQL session is not read-only: transaction_read_only={tx_ro!r}"
                )
            pg_docs = pg_conn.execute(
                "SELECT id::text, source, text FROM lyric_documents WHERE id::text = ANY(%s)",
                (list(doc_to_cids.keys()),),
            ).fetchall()
        for did_raw, src_raw, text_raw in pg_docs:
            deriv = prepare_lyric_derivative(str(text_raw or ""), source=str(src_raw or ""))
            if not deriv.flags:
                for cid in doc_to_cids.get(str(did_raw), []):
                    reuso_zero_flag_cids.add(cid)

    reuso_ce_positions = 0
    reuso_zero_flag_ce_positions = 0
    if reuso_null_docs:
        with closing(_ro_sqlite(paths.quota_catalog_path)) as qc_conn:
            for cand_raw, yr_raw, cal_raw in qc_conn.execute(
                "SELECT candidate, year, calendar_status FROM positions"
            ).fetchall():
                if int(yr_raw) < 2026 and str(cal_raw) == "CALENDAR_ELIGIBLE":
                    cand = str(cand_raw)
                    if cand in reuso_null_docs:
                        reuso_ce_positions += 1
                    if cand in reuso_zero_flag_cids:
                        reuso_zero_flag_ce_positions += 1

    # 2. Un-prepared legacy_pending tracks in catalog.sqlite
    unprepared_pending_by_source: Counter[str] = Counter()
    unprepared_clean_local_by_source: Counter[str] = Counter()
    unprepared_v6_clean_by_source: Counter[str] = Counter()
    for cid_raw, res_raw in song_rows:
        cid = str(cid_raw)
        if not res_raw or cid in ap_ids:
            continue
        res_obj = json.loads(res_raw)
        if res_obj.get("staging_reference") or res_obj.get("status") == "not_found_or_unverified":
            continue
        src = str(res_obj.get("source") or "UNKNOWN").upper()
        unprepared_pending_by_source[src] += 1
        ic = str(res_obj.get("identity_check") or "")
        flags = res_obj.get("text_quality_flags") or []
        raw_tp = res_obj.get("text_path")
        if src in ("LRCLIB", "GENIUS") and ic == "exact_source_metadata" and not flags and raw_tp:
            tp = Path(str(raw_tp))
            if not tp.is_absolute():
                tp = root / tp
            if tp.is_file():
                unprepared_clean_local_by_source[src] += 1
                txt_body = tp.read_text(encoding="utf-8", errors="replace")
                if not prepare_lyric_derivative(txt_body, source=src).flags:
                    unprepared_v6_clean_by_source[src] += 1

    # 3. Do-not-repeat exclusions (batch-19 + closed screens + suspended/blocked sources)
    b19_path = paths.output_root / BATCH_19_SCREEN_ID / "source-screen.json"
    b19_cells: list[str] = []
    b19_screens_count = 0
    if b19_path.is_file():
        b19_obj = _load_json(b19_path)
        screenings = b19_obj.get("screenings", [])
        b19_screens_count = len(screenings)
        b19_cells = sorted(
            {
                f"{s['country']}/{s['year']}"
                for s in screenings
                if isinstance(s, dict) and s.get("country") and s.get("year")
            }
        )

    return {
        "supplemental_provider_series_v58_candidates": {
            "strictly_separate_from_v10_core": True,
            "packets": supplemental_packets,
            "total_confirmed_positions": sum(
                int(p["identity_confirmed_import_rows"]) for p in supplemental_packets
            ),
        },
        "shadow_automatic_prepared_upgrade": {
            "source_db": (
                "outputs/batch-08-final-corpus-reconciliation/staging/reconciled_catalog.sqlite"
            ),
            "verified_diverging_rows": int(ap_rec["diverging"]["count"]),
            "requires_single_writer_promotion": True,
        },
        "lyric_recovery_and_validation_deltas": {
            "pattern": "batch-26 native Spotify metadata proof + v3-strict source-chain",
            "dot_reuso_non_letras_non_quarantined_null_tracks": len(reuso_null_docs),
            "dot_reuso_by_source": dict(sorted(reuso_by_source.items())),
            "dot_reuso_calendar_eligible_positions": reuso_ce_positions,
            "dot_reuso_pg_zero_flag_docs": len(reuso_zero_flag_cids),
            "dot_reuso_pg_zero_flag_calendar_eligible_positions": reuso_zero_flag_ce_positions,
            "unprepared_legacy_pending_tracks": sum(unprepared_pending_by_source.values()),
            "unprepared_legacy_pending_by_source": dict(
                sorted(unprepared_pending_by_source.items())
            ),
            "unprepared_exact_metadata_clean_local_files": dict(
                sorted(unprepared_clean_local_by_source.items())
            ),
            "unprepared_exact_metadata_clean_local_files_total": sum(
                unprepared_clean_local_by_source.values()
            ),
            "unprepared_text_quality_v6_zero_flag_local_files": dict(
                sorted(unprepared_v6_clean_by_source.items())
            ),
            "unprepared_text_quality_v6_zero_flag_local_files_total": sum(
                unprepared_v6_clean_by_source.values()
            ),
        },
        "do_not_repeat_exclusions": {
            "batch_19_screen_id": BATCH_19_SCREEN_ID,
            "batch_19_screens_count": b19_screens_count,
            "batch_19_cells": b19_cells,
            "closed_screen_batches": ["batch-09..19", "batch-27..50"],
            "excluded_sources": ["LETRAS", "SPOTIFY_KAGGLE_V85"],
            "already_imported_batch_26": BATCH_26_NATIVE_ID,
        },
    }


def run_vertex_readiness_audit(
    paths: M5Paths,
    idempotency_db_path: Path,
    *,
    strict_production_counts: bool = True,
) -> dict[str, Any]:
    """Run fail-closed prepare_vertex, canonical planner, ClassificationGate, and PG cap audit."""
    root = paths.project_root.resolve()
    probe_dir = idempotency_db_path.parent / "_vertex_probe"
    try:
        if probe_dir.exists():
            shutil.rmtree(probe_dir)
        probe_dir.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(idempotency_db_path)) as clone_conn:
            clone_conn.row_factory = sqlite3.Row
            pv_report = final_pipeline.prepare_vertex(  # type: ignore[no-untyped-call]
                clone_conn, probe_dir, root
            )
            sample_rows = clone_conn.execute(
                "SELECT id, result FROM songs WHERE result IS NOT NULL LIMIT 25"
            ).fetchall()
    finally:
        if probe_dir.exists():
            shutil.rmtree(probe_dir)

    # Check canonical_vertex_requests fail-closed behavior on catalog.sqlite non-UUID IDs
    sample_records: list[dict[str, Any]] = []
    for cid_raw, _res_raw in sample_rows:
        sample_records.append(
            {
                "candidate_id": str(cid_raw),
                "canonical_track_id": str(cid_raw),
                "memberships": [
                    {
                        "country_code": "US",
                        "year": 2024,
                        "platform": "SPOTIFY",
                        "position": 1,
                        "selection_status": "CALENDAR_ELIGIBLE",
                    }
                ],
                "canonical_identity_verified": False,
                "version_evidence_verified": False,
                "source_authorized": False,
                "formal_vertex_eligible": False,
            }
        )
    canon_plan = plan_canonical_vertex_requests(
        sample_records, analysis_version="research-26-topics-v1"
    )

    # Check ClassificationGate fail-closed on synthetic document without rights/adjudication
    gate = ClassificationGate.load(paths.quarantine_json_path)
    syn_text = "Synthetic fail-closed verification line one\nSynthetic fail-closed line two"
    syn_doc = LyricDocument(
        id=uuid5(_UUID_NAMESPACE, "m5-gate-probe-doc"),
        canonical_track_id=uuid5(_UUID_NAMESPACE, "m5-gate-probe-track"),
        language_code="en",
        source="LRCLIB",
        source_version="m5-probe",
        rights_status="UNVERIFIED",
        content_sha256=_sha256_text(syn_text),
        text=syn_text,
        metadata_json={},
    )
    gate_decision = gate.assess(syn_doc)

    # Query PG 55433 strictly read-only when available
    pg_audit: dict[str, Any] = {"skipped": paths.database_url is None}
    if paths.database_url is not None:
        dsn = (
            make_url(paths.database_url)
            .set(drivername="postgresql", query={})
            .render_as_string(hide_password=False)
        )
        with psycopg.connect(
            dsn,
            connect_timeout=15,
            options="-c default_transaction_read_only=on -c timezone=UTC",
        ) as pg_conn:
            tx_ro = str(_pg_scalar(pg_conn, "SHOW transaction_read_only"))
            if tx_ro != "on":
                raise RuntimeError(
                    f"PostgreSQL session is not read-only: transaction_read_only={tx_ro!r}"
                )
            alembic_ver = str(_pg_scalar(pg_conn, "SELECT version_num FROM alembic_version"))
            rights_profiles = int(_pg_scalar(pg_conn, "SELECT count(*) FROM rights_profiles"))
            rights_grants = int(_pg_scalar(pg_conn, "SELECT count(*) FROM rights_grants"))
            platform_items = int(_pg_scalar(pg_conn, "SELECT count(*) FROM platform_items"))
            canon_tracks = int(_pg_scalar(pg_conn, "SELECT count(*) FROM canonical_tracks"))
            lyric_docs = int(_pg_scalar(pg_conn, "SELECT count(*) FROM lyric_documents"))
            letras_docs = int(
                _pg_scalar(
                    pg_conn,
                    "SELECT count(*) FROM lyric_documents WHERE UPPER(source) = 'LETRAS'",
                )
            )
            adj_table_exists = bool(
                _pg_scalar(
                    pg_conn,
                    "SELECT EXISTS ("
                    "SELECT 1 FROM information_schema.tables "
                    "WHERE table_schema='public' AND table_name='classification_adjudication'"
                    ")",
                )
            )
            adj_meta_count = int(
                _pg_scalar(
                    pg_conn,
                    "SELECT count(*) FROM lyric_documents "
                    "WHERE metadata_json::jsonb ? 'classification_adjudication'",
                )
            )
            batch_items_cnt = int(
                _pg_scalar(pg_conn, "SELECT count(*) FROM lyric_classification_batch_items")
            )
            snapshots_cnt = int(
                _pg_scalar(pg_conn, "SELECT count(*) FROM lyric_classification_snapshots")
            )
            unique_prior_vertex_tracks = int(
                _pg_scalar(
                    pg_conn,
                    """
                    SELECT count(DISTINCT canonical_track_id) FROM (
                        SELECT canonical_track_id FROM lyric_classification_batch_items
                        UNION
                        SELECT canonical_track_id FROM lyric_classification_snapshots
                        WHERE execution_mode <> 'local'
                    ) t
                    """,
                )
            )

        if strict_production_counts:
            assert alembic_ver == "0015_gemini_batch"
            assert rights_profiles == 0 and rights_grants == 0 and platform_items == 0
            assert not adj_table_exists and adj_meta_count == 0
            assert unique_prior_vertex_tracks == EXPECTED_M5_COUNTS["pg_prior_vertex_unique_tracks"]
            assert unique_prior_vertex_tracks > MAX_UNIQUE_VERTEX_EVALUATIONS

        pg_audit = {
            "skipped": False,
            "transaction_read_only": tx_ro,
            "alembic_version": alembic_ver,
            "alembic_lt_0017": alembic_ver < "0017",
            "rights_profiles": rights_profiles,
            "rights_grants": rights_grants,
            "platform_items": platform_items,
            "classification_adjudication_table_exists": adj_table_exists,
            "lyric_documents_with_adjudication_metadata": adj_meta_count,
            "canonical_tracks": canon_tracks,
            "lyric_documents_total": lyric_docs,
            "lyric_documents_letras": letras_docs,
            "lyric_classification_batch_items": batch_items_cnt,
            "lyric_classification_snapshots": snapshots_cnt,
            "historical_unique_vertex_canonical_tracks": unique_prior_vertex_tracks,
            "max_unique_vertex_evaluations_cap": MAX_UNIQUE_VERTEX_EVALUATIONS,
            "historical_reservation_cap_exceeded": (
                unique_prior_vertex_tracks > MAX_UNIQUE_VERTEX_EVALUATIONS
            ),
            "cap_overage_tracks": max(
                0, unique_prior_vertex_tracks - MAX_UNIQUE_VERTEX_EVALUATIONS
            ),
        }

    if (
        int(pv_report["prepared_songs"]) != 0
        or pv_report["dispatch_allowed"] is not False
        or int(pv_report["paid_calls"]) != 0
        or len(canon_plan.ready_requests) != 0
        or gate_decision.eligible is not False
    ):
        raise RuntimeError("Vertex readiness audit failed closed-gate invariant!")

    failure_reasons = sorted(
        {
            str(r)
            for item in canon_plan.review_items
            for r in item.get("reasons", [])
            if r
        }
    )

    return {
        "schema_version": "m5-vertex-readiness-audit-v1",
        "batch_id": M5_BATCH_ID,
        "generated_at_utc": utc_now_iso(),
        "dispatch_allowed": False,
        "vertex_ready": 0,
        "vertex_calls_made": 0,
        "cost_usd": 0.0,
        "final_pipeline_prepare_vertex": {
            "prepared_songs": int(pv_report["prepared_songs"]),
            "reserved_total": int(pv_report["reserved_total"]),
            "paid_calls": int(pv_report["paid_calls"]),
            "ready": bool(pv_report["ready"]),
            "dispatch_allowed": bool(pv_report["dispatch_allowed"]),
            "reason": pv_report["reason"],
        },
        "canonical_vertex_requests_probe": {
            "sample_input_rows": len(sample_records),
            "ready_requests": len(canon_plan.ready_requests),
            "review_items": len(canon_plan.review_items),
            "max_unique_requests_cap": MAX_UNIQUE_REQUESTS,
            "failure_reasons": failure_reasons,
            "failure_reason": failure_reasons[0] if failure_reasons else None,
        },
        "classification_gate_probe": {
            "eligible": gate_decision.eligible,
            "reason": gate_decision.reason,
        },
        "postgres_55433_audit": pg_audit,
        "echo_reconciliation": _audit_vertex_echo_and_cap_barriers(paths, pg_audit),
    }


def run_m5_final_reconciliation(
    paths: M5Paths,
    *,
    shard_count: int = 10,
    strict_production_counts: bool = True,
) -> dict[str, Any]:
    """Execute complete M5 final corpus reconciliation and isolated verification."""
    out = paths.output_root / M5_BATCH_ID
    staging_dir = out / "staging"
    out.mkdir(parents=True, exist_ok=True)
    staging_dir.mkdir(parents=True, exist_ok=True)

    pre_digests = _canonical_input_digests(paths)
    with closing(_ro_sqlite(paths.catalog_db_path)) as pre_cat_conn:
        live_counts_pre = cbr._catalog_counts(pre_cat_conn)

    # 1. Verify all M1-M4 SHA256SUMS.txt
    sha_verification = verify_all_milestone_sha256sums(paths.output_root, shard_count=shard_count)
    if not sha_verification["all_passed"]:
        raise RuntimeError(f"M1-M4 SHA256SUMS verification failed: {sha_verification}")

    # 2. R1 Whole-Corpus Reconciliation
    corpus_rec = reconcile_r1_whole_corpus(
        paths,
        sha_verification,
        shard_count=shard_count,
        strict_production_counts=strict_production_counts,
    )
    corpus_rec_path = out / "corpus_reconciliation.json"
    cbr._write_json(corpus_rec_path, corpus_rec)

    # 3. automatic_prepared Reconciliation & Shadow DB
    reconciled_db_path = staging_dir / "reconciled_catalog.sqlite"
    ap_rec = reconcile_automatic_prepared_and_shadow_db(
        paths,
        reconciled_db_path,
        strict_production_counts=strict_production_counts,
    )
    ap_rec_path = out / "automatic_prepared_reconciliation.json"
    cbr._write_json(ap_rec_path, ap_rec)

    # 4. Catalog Hygiene Audit
    hygiene_audit = run_catalog_hygiene_audit(
        paths, shard_count=shard_count, strict_production_counts=strict_production_counts
    )
    hygiene_path = out / "catalog_hygiene_audit.json"
    cbr._write_json(hygiene_path, hygiene_audit)

    # 5. Single-Writer Lock & Idempotency Verification
    idempotency_db_path = staging_dir / "idempotency-check-catalog.sqlite"
    idempotency_audit = run_idempotency_audit(
        paths, idempotency_db_path, shard_count=shard_count
    )
    idempotency_path = out / "idempotency_audit.json"
    cbr._write_json(idempotency_path, idempotency_audit)

    # 6. Vertex Readiness & Cap Audit
    vertex_audit = run_vertex_readiness_audit(
        paths,
        idempotency_db_path,
        strict_production_counts=strict_production_counts,
    )
    vertex_path = out / "vertex_readiness_audit.json"
    cbr._write_json(vertex_path, vertex_audit)

    # Confirm canonical inputs and live catalog.sqlite remained untouched
    post_digests = _canonical_input_digests(paths)
    if post_digests != pre_digests:
        raise RuntimeError("Canonical input SHA-256 changed during M5 reconciliation!")
    with closing(_ro_sqlite(paths.catalog_db_path)) as post_cat_conn:
        live_counts_post = cbr._catalog_counts(post_cat_conn)
    if live_counts_post != live_counts_pre:
        raise RuntimeError("Live catalog.sqlite counts changed during M5 reconciliation!")
    if strict_production_counts:
        assert live_counts_post["memberships"] == EXPECTED_M5_COUNTS["memberships"]
        assert live_counts_post["replacement_ledger"] == EXPECTED_M5_COUNTS["replacement_ledger"]

    pg_audit = vertex_audit["postgres_55433_audit"]
    echo_rec = vertex_audit["echo_reconciliation"]
    post_batch26_rec = _audit_batch_26_post_import(
        paths, live_counts_post, hygiene_audit, ap_rec
    )
    codex_27_30_rec = _audit_codex_batches_27_to_30(paths)
    if (
        codex_27_30_rec["batches_27_48_core_writes"] > 0
        or codex_27_30_rec["batches_27_50_core_writes"] > 0
        or codex_27_30_rec["batches_27_48_sha256sums_failures"] > 0
        or codex_27_30_rec["batches_27_50_sha256sums_failures"] > 0
        or not codex_27_30_rec["batches_27_50_sha256sums_all_ok"]
        or codex_27_30_rec["sha256sums_failures"] > 0
        or codex_27_30_rec["manifest_file_hashes_failures"] > 0
        or codex_27_30_rec["unhashed_files_count"] > 0
        or codex_27_30_rec["batches_27_30_new_eligible_positions"] != 0
    ):
        raise RuntimeError(
            f"Codex batch-27..50 integrity/0-core-write check failed: {codex_27_30_rec}"
        )
    next_delta_rec = _discover_next_importable_delta(paths, ap_rec)

    pg_fields_summary: dict[str, Any] = {
        "institutional_context_only": INSTITUTIONAL_CONTEXT_REF,
        "pg_55433.alembic_version": pg_audit.get("alembic_version", "skipped"),
        "pg_55433.classification_adjudication_table_exists": pg_audit.get(
            "classification_adjudication_table_exists", False
        ),
        "pg_55433.rights_profiles": pg_audit.get("rights_profiles", 0),
        "pg_55433.rights_grants": pg_audit.get("rights_grants", 0),
        "pg_55433.platform_items": pg_audit.get("platform_items", 0),
        "pg_55433.historical_unique_vertex_tracks": pg_audit.get(
            "historical_unique_vertex_canonical_tracks", 0
        ),
        "max_unique_vertex_evaluations_cap": MAX_UNIQUE_VERTEX_EVALUATIONS,
    }

    receipt_paths = {
        "corpus_reconciliation_json": str(corpus_rec_path),
        "automatic_prepared_reconciliation_json": str(ap_rec_path),
        "reconciled_catalog_sqlite": str(reconciled_db_path),
        "catalog_hygiene_audit_json": str(hygiene_path),
        "idempotency_audit_json": str(idempotency_path),
        "idempotency_check_catalog_sqlite": str(idempotency_db_path),
        "vertex_readiness_audit_json": str(vertex_path),
        "checkpoint_md": str(out / "CHECKPOINT.md"),
        "manifest_json": str(out / "manifest.json"),
        "sha256sums_txt": str(out / "SHA256SUMS.txt"),
    }

    blocked_by_reason: dict[str, Any] = {
        "vertex_missing_rights_and_adjudication": {
            "count_positions": corpus_rec["calendar_eligible_core_reconciliation"][
                "core_admitted_positions_total"
            ],
            "count_distinct_tracks": live_counts_post["songs_with_result"],
            "missing_files": [
                "Item-level rights_grants evidence",
                "Human/official ClassificationAdjudication records",
                "Alembic migrations 0016 & 0017 applied via authorized migration workflow",
            ],
            "missing_fields": pg_fields_summary,
            "missing_permission": (
                "Explicit item-level rights_grants + ClassificationAdjudication required; "
                "institutional certificate MG.202652246900 is context only"
            ),
            "reason": (
                "Fail-closed ClassificationGate: PG 55433 has rights_profiles=0, rights_grants=0, "
                "platform_items=0, classification_adjudication=None, alembic=0015_gemini_batch"
            ),
        },
        "vertex_historical_evaluation_cap_exceeded": {
            "count_unique_tracks": pg_audit.get("historical_unique_vertex_canonical_tracks", 0),
            "cap_limit": MAX_UNIQUE_VERTEX_EVALUATIONS,
            "overage_tracks": pg_audit.get("cap_overage_tracks", 0),
            "echo_only_unique_tracks": echo_rec["echo_only_unique_uuids"],
            "conservative_capacity_released": echo_rec["capacity_released"],
            "missing_files": [
                "Prioritized <=150,000 canonical_track_id selection / cap resolution decision",
                "Remote Vertex BatchPredictionJob state/completion_stats/billing reconciliation",
            ],
            "missing_fields": ["lyric_vertex_evaluation_reservations backfill reconciliation"],
            "missing_permission": (
                "0016_vertex_evaluation_cap.py enforces MAX_UNIQUE_VERTEX_EVALUATIONS=150,000; "
                "new canonical_track_ids fail closed with EvaluationCapExceeded; 90,262 echo-only "
                "UUIDs without remote job/billing proof do NOT release capacity"
            ),
            "reason": (
                "PG 55433 already records 159,080 unique canonical_track_ids across "
                "lyric_classification_batch_items + non-local snapshots (> 150,000 cap); "
                "90,262 echo-only UUIDs on failed runs lack responseId/billing proof"
            ),
        },
        "automatic_prepared_live_divergences_shadow_only": {
            "count_diverging_rows": ap_rec["diverging"]["count"],
            "count_m3_union": ap_rec["diverging"]["by_cohort_bucket"].get(
                "m3_union_incl_m1_overlap", 0
            ),
            "count_m2_only": ap_rec["diverging"]["by_cohort_bucket"].get("m2_overlay_v2_only", 0),
            "count_no_ledger_direct_lrclib": len(
                ap_rec["diverging"]["no_ledger_direct_lrclib_recording_ids"]
            ),
            "missing_files": [],
            "missing_fields": ["single-writer automatic_prepared live migration authorization"],
            "missing_permission": (
                f"M5 preserves live catalog.sqlite immutable "
                f"({pre_digests['catalog_sqlite'][:8]}...); all 9,389 "
                "reconciliations are materialized and verified in staging/reconciled_catalog.sqlite"
            ),
            "reason": (
                "automatic_preparation.register() enforces monotonic write-once; M5 reconciled all "
                "9,389 divergences in isolated shadow catalog without mutating live catalog.sqlite"
            ),
        },
        "catalog_hygiene_legacy_excluded_from_vertex": {
            "count_legacy_staged_letras": hygiene_audit["vertex_exclusion_flags"][
                "legacy_staged_letras_count"
            ],
            "count_azlyrics": hygiene_audit["vertex_exclusion_flags"]["azlyrics_total"],
            "count_lyrics_ovh": hygiene_audit["vertex_exclusion_flags"]["lyrics_ovh_total"],
            "count_pending_validation": hygiene_audit["legacy_direct_audit"][
                "total_pending_validation"
            ],
            "count_not_found_or_unverified": hygiene_audit["legacy_direct_audit"][
                "not_found_or_unverified_count"
            ],
            "missing_files": [
                "Verified clean non-LETRAS/non-quarantined v3-strict source evidence"
            ],
            "missing_fields": ["automated_overall == passed"],
            "missing_permission": "LETRAS suspended; unvalidated/legacy sources barred from Vertex",
            "reason": (
                "101 legacy pre-M1 LETRAS staging_references (0 in automatic_prepared, "
                "0 in M1-M3), 74 AZLYRICS, 7 LYRICS_OVH, 4,527 *_pending_validation, and "
                "43 not_found_or_unverified are strictly excluded from Vertex dispatch"
            ),
        },
        "m3b_r2_and_held_strata_summary": {
            "count_positions": corpus_rec["m3b_blocked_breakdown"]["total_blocked_positions"],
            "count_r2_positions": corpus_rec["m3b_blocked_breakdown"]["r2_blocked_positions"],
            "count_r2_distinct_tracks": corpus_rec["m3b_blocked_breakdown"][
                "r2_blocked_distinct_tracks_union"
            ],
            "r2_buckets": corpus_rec["m3b_blocked_breakdown"]["r2_buckets"],
            "count_tr_held": corpus_rec["m3b_blocked_breakdown"][
                "zenodo_spotify_tr_held_positions"
            ],
            "count_yt_held": corpus_rec["m3b_blocked_breakdown"]["zenodo_youtube_held_positions"],
            "missing_files": ["Clean non-LETRAS lyrics or daily civil-year compatible rankings"],
            "missing_fields": ["automated_overall == passed", "civil-year daily parity"],
            "missing_permission": "Weekly TR/YT and R2-blocked items cannot be promoted to core",
            "reason": (
                "Full M3B 9,230 blocked positions (7,157 R2 across 6 buckets + 1,252 TR + 821 YT)"
            ),
        },
        "m4_segregated_strata_and_open_gaps": {
            "provisional_and_ipf_positions": corpus_rec["quota_catalog_partition"][
                "provisional_and_ipf_2018_2025"
            ],
            "partial_2026_positions": corpus_rec["quota_catalog_partition"]["partial_2026"],
            "unfilled_allocated_slots": corpus_rec["allocation_ceiling"]["unfilled_slots"],
            "unfilled_allocated_cells": corpus_rec["allocation_ceiling"]["unfilled_cells"],
            "tophit_ru_2025_supplemental": corpus_rec["segregated_and_held_strata"][
                "tophit_ru_2025_supplemental"
            ],
            "yt_crosswalk_unoccupied_rows": corpus_rec["segregated_and_held_strata"][
                "yt_crosswalk_unoccupied_rows"
            ],
            "missing_files": [
                "Complete 365/366 daily captures for provisional cells & end-of-2026 civil year",
                "First-party civil-year ranked sources for 1,555 vacant ALLOCATED cells",
            ],
            "missing_fields": ["human IPF period-binding proof", "closed_civil_year_2026"],
            "missing_permission": "R1 strictly segregates provisional/2026/TopHit/video-ref strata",
            "reason": "Non-core strata and unfilled slots remain strictly isolated (0 core writes)",
        },
    }

    manifest: dict[str, Any] = {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "batch_id": M5_BATCH_ID,
        "generated_at_utc": utc_now_iso(),
        "network_calls_made": 0,
        "dispatch_allowed": False,
        "vertex_calls_made": 0,
        "cost_usd": 0.0,
        # R5 incremental counts (M5 performs reconciliation only: 0 new live core writes)
        "positions_admitted": 0,
        "distinct_tracks": 0,
        "lyrics_reused": 0,
        "lyrics_newly_imported": 0,
        "lyrics_validated": 0,
        "vertex_ready": 0,
        "zero_count_explanations": {
            "positions_admitted": (
                "0 new positions admitted by M5; M5 reconciles the 42,403 core-admitted positions "
                "already incorporated across M1-M3 without double-counting."
            ),
            "distinct_tracks": (
                "0 new distinct tracks incorporated by M5; live catalog.sqlite remains immutable "
                f"({live_counts_post['songs']:,} songs / "
                f"{live_counts_post['songs_with_result']:,} with result)."
            ),
            "lyrics_reused": "0 new reuse imports executed in M5 reconciliation.",
            "lyrics_newly_imported": "0 new lyric imports executed in M5 reconciliation.",
            "lyrics_validated": "0 new live validations executed in M5 reconciliation.",
            "vertex_ready": (
                "0: fail-closed ClassificationGate (PG 55433 rights_profiles=0, rights_grants=0, "
                "platform_items=0, classification_adjudication=None, alembic=0015_gemini_batch) "
                "and 159,080 > 150,000 historical Vertex reservation cap."
            ),
        },
        "corpus_totals": {
            "allocation_cap_slots": corpus_rec["allocation_ceiling"]["allocated_cap_slots"],
            "occupied_positions": corpus_rec["allocation_ceiling"]["occupied_positions"],
            "unfilled_slots": corpus_rec["allocation_ceiling"]["unfilled_slots"],
            "calendar_eligible_2018_2025": corpus_rec["quota_catalog_partition"][
                "calendar_eligible_2018_2025"
            ],
            "core_positions_admitted": corpus_rec["calendar_eligible_core_reconciliation"][
                "core_admitted_positions_total"
            ],
            "core_double_counting_count": corpus_rec["calendar_eligible_core_reconciliation"][
                "double_counting_count"
            ],
            "automatic_prepared_total": ap_rec["total_automatic_prepared_rows"],
            "automatic_prepared_matching": ap_rec["matching"]["count"],
            "automatic_prepared_diverging_reconciled_in_shadow": ap_rec["diverging"]["count"],
            "shadow_remaining_divergences": ap_rec["shadow_verification"][
                "remaining_divergences"
            ],
            "legacy_staged_letras_flagged": hygiene_audit["vertex_exclusion_flags"][
                "legacy_staged_letras_count"
            ],
            "idempotency_pass1_imported": idempotency_audit["pass1_imported_total"],
            "idempotency_pass2_imported": idempotency_audit["pass2_imported_total"],
            "m1_m4_sha256_directories_verified": sha_verification["directories_verified"],
            "m1_m4_sha256_files_checked": sha_verification["files_checked_total"],
            "m1_m4_sha256_failures": sha_verification["failures_total"],
            "songs_total": live_counts_post["songs"],
            "songs_with_result": live_counts_post["songs_with_result"],
            "songs_without_result": live_counts_post["songs_without_result"],
            "staging_reference_total": hygiene_audit["staging_reference_audit"][
                "total_staging_references"
            ],
            "staging_databases_total": hygiene_audit["staging_reference_audit"][
                "staging_databases_dereferenced"
            ],
        },
        "post_batch26_reconciliation": post_batch26_rec,
        "codex_batches_27_to_30_summary": codex_27_30_rec,
        "vertex_echo_reconciliation": echo_rec,
        "next_importable_delta": next_delta_rec,
        "blocked_by_reason": blocked_by_reason,
        "canonical_inputs_sha256_pre_run": pre_digests,
        "canonical_inputs_sha256_post_run": post_digests,
        "live_catalog_counts_invariant": live_counts_post,
        "receipt_paths": receipt_paths,
        "institutional_context_only": INSTITUTIONAL_CONTEXT_REF,
        "concrete_next_action": (
            f"Preserve live catalog.sqlite ({live_counts_post['songs_with_result']:,} results / "
            f"{live_counts_post['memberships']:,} memberships) and PG 55433 "
            "read-only; via single-writer post-M5, (1) promote supplemental v58+ series "
            "(batch-25 HDU HR 80 pos + batch-26-ormax IN 39 pos, separate from v10 core) and "
            "9,389 shadow automatic_prepared rows from staging/reconciled_catalog.sqlite, and "
            "(2) run batch-26-style native Spotify proof + v3-strict source-chain recovery on "
            "170 non-LETRAS dot-reuso NULL tracks and 2,336 un-prepared legacy_pending tracks "
            "WITHOUT repeating batch-19 or batch-27..50; keep Vertex dispatch at 0 until "
            "159,080 conservative cap / 90,262 echo-only reconciliation, Alembic 0016/0017, "
            "rights_grants, and ClassificationAdjudication are resolved."
        ),
    }
    cbr._write_json(out / "manifest.json", manifest)

    hyg_refs = hygiene_audit["staging_reference_audit"]["total_staging_references"]
    hyg_dbs = hygiene_audit["staging_reference_audit"]["staging_databases_dereferenced"]
    hyg_letras = hygiene_audit["vertex_exclusion_flags"]["legacy_staged_letras_count"]
    b26_ledger = post_batch26_rec["live_catalog_post_batch26"]["replacement_ledger"]
    c27_man_ok = (
        codex_27_30_rec["manifest_file_hashes_checked"]
        - codex_27_30_rec["manifest_file_hashes_failures"]
    )
    c27_man_tot = codex_27_30_rec["manifest_file_hashes_checked"]
    c27_sha_ok = (
        codex_27_30_rec["sha256sums_entries_checked"] - codex_27_30_rec["sha256sums_failures"]
    )
    c27_sha_tot = codex_27_30_rec["sha256sums_entries_checked"]
    supp_tot = next_delta_rec["supplemental_provider_series_v58_candidates"][
        "total_confirmed_positions"
    ]
    lrd = next_delta_rec["lyric_recovery_and_validation_deltas"]
    dnr = next_delta_rec["do_not_repeat_exclusions"]
    ckpt_lines = [
        f"# CHECKPOINT — {M5_BATCH_ID}",
        "",
        f"- **Generated (UTC)**: `{manifest['generated_at_utc']}`",
        "- **Mode**: `read-only whole-corpus reconciliation + isolated shadow verification`",
        "- **Network calls**: `0` | **Vertex calls**: `0` | **Cost USD**: `0.0` | "
        "**Dispatch allowed**: `false`",
        "",
        "## Separated Counts (R5)",
        "- `positions_admitted` (new by M5): `0` (reconciled corpus core total: "
        f"`{manifest['corpus_totals']['core_positions_admitted']}` across M1 `17` + M2A `155` + "
        "M2B `818` + M3A `106` + M3B `41,307`; `0` double-counting)",
        "- `distinct_tracks` (new by M5): `0` (live `catalog.sqlite`: "
        f"`{live_counts_post['songs']}` songs / "
        f"`{live_counts_post['songs_with_result']}` with result)",
        "- `lyrics_reused`: `0` | `lyrics_newly_imported`: `0` | `lyrics_validated`: `0`",
        "- `vertex_ready`: `0` (fail-closed `ClassificationGate` + PG `55433` "
        f"`{pg_audit.get('historical_unique_vertex_canonical_tracks', 0)}` > `150,000` cap)",
        "",
        "## Whole-Corpus Reconciliation Summary",
        f"- **150k Ceiling**: `{manifest['corpus_totals']['occupied_positions']}` occupied + "
        f"`{manifest['corpus_totals']['unfilled_slots']}` unfilled = "
        f"`{manifest['corpus_totals']['allocation_cap_slots']}`",
        f"- **`automatic_prepared`**: `{ap_rec['total_automatic_prepared_rows']}` total = "
        f"`{ap_rec['matching']['count']}` matching (`{ap_rec['matching']['non_core_only_count']}` "
        f"non-core only) + `{ap_rec['diverging']['count']}` diverging (`0` remaining in "
        "`staging/reconciled_catalog.sqlite`)",
        f"- **Catalog Hygiene**: `{hyg_refs}` staging refs (`0` missing/mismatch/quarantine "
        f"hits), `{hyg_letras}` legacy `LETRAS` flagged "
        "(`0` in `automatic_prepared`, `0` in M1-M3)",
        "- **Idempotency & Lock**: "
        f"`owner_lock_enforced={idempotency_audit['owner_lock_contention_enforced']}`, "
        f"`pass1={idempotency_audit['pass1_imported_total']}`, "
        f"`pass2={idempotency_audit['pass2_imported_total']}` across "
        f"`{idempotency_audit['staging_dbs_tested']}` staging DBs",
        f"- **M1-M4 SHA256SUMS**: `{sha_verification['files_checked_total']}` files across "
        f"`{sha_verification['directories_verified']}` dirs, "
        f"`{sha_verification['failures_total']}` failures",
        "",
        "## Post-Batch-26 Live Catalog Reconciliation",
        f"- **Batch-26 Present**: `{post_batch26_rec['batch26_present']}` (`+49` imported: "
        f"`{post_batch26_rec.get('staging_sources', {})}`, "
        f"`replay={post_batch26_rec.get('replay_idempotent_return', 0)}`, "
        f"`excluded={post_batch26_rec.get('excluded_cases_count', 0)}`, "
        f"`rights={post_batch26_rec.get('rights_status', 'UNVERIFIED')}`, `vertex=0`)",
        f"- **Live Catalog State**: `results={live_counts_post['songs_with_result']}`, "
        f"`songs_without_result={live_counts_post['songs_without_result']}`, "
        f"`memberships={live_counts_post['memberships']}`, "
        f"`replacement_ledger={b26_ledger}`, "
        f"`staging_reference={hyg_refs}` across `{hyg_dbs}` DBs, "
        f"`automatic_prepared={ap_rec['total_automatic_prepared_rows']}`",
        "",
        "## Codex Batches 27-30 (& Post-15:17Z) Integrity Summary",
        f"- **Batches 27-30 Present**: `{codex_27_30_rec['batches_27_30_present']}` | "
        f"`new_eligible_positions={codex_27_30_rec['batches_27_30_new_eligible_positions']}` | "
        f"Manifest-linked hashes: `{c27_man_ok}/{c27_man_tot}` | "
        f"SHA256SUMS entries: `{c27_sha_ok}/{c27_sha_tot}`",
        f"- **Batches 27-50 Verified**: `{codex_27_30_rec['batches_27_50_present']}` dirs "
        f"(`{codex_27_30_rec['batches_27_48_present']}` in 27-48, "
        f"`{codex_27_30_rec['batches_49_50_present']}` in 49-50), "
        f"`{codex_27_30_rec['batches_27_50_core_writes']}` core writes, "
        f"`{codex_27_30_rec['batches_27_50_sha256sums_checked']}` SHA256SUMS entries "
        f"(`{codex_27_30_rec['batches_27_50_sha256sums_failures']}` failures), "
        f"`{codex_27_30_rec['unhashed_files_count']}` unhashed files",
        "",
        "## Vertex Eligibility & Echo Reconciliation Barriers",
        f"- **Conservative Historical Cap**: `{echo_rec['conservative_historical_unique_uuids']}` "
        f"unique UUIDs vs `{echo_rec['max_unique_vertex_evaluations_cap']}` cap "
        f"(`+{echo_rec['cap_overage_tracks']}` overage, "
        f"headroom=`{echo_rec['conservative_headroom']}`)",
        f"- **Echo-Only Subset**: `{echo_rec['echo_only_unique_uuids']}` echo-only UUIDs on failed "
        "runs (`41934591-...` / `9361b92b-...`) without `responseId`/remote job/billing proof "
        f"(`capacity_released={echo_rec['capacity_released']}`, "
        f"`vertex_dispatch={echo_rec['vertex_calls_made']}`)",
        f"- **Gates**: `alembic={echo_rec['alembic_version']}` "
        f"(`lt_0017={echo_rec['alembic_lt_0017']}`), "
        f"`rights_profiles={echo_rec['rights_profiles']}`, "
        f"`rights_grants={echo_rec['rights_grants']}`, "
        f"`platform_items={echo_rec['platform_items']}`, "
        f"`rights={echo_rec['rights_status']}`, "
        f"`gcloud_active_or_adc={echo_rec['gcloud_active_account_or_adc']}`",
        "",
        "## Next Importable Delta (Without Repeating batch-19 or batch-26)",
        f"- **Supplemental Series (v58+ only, non-v10)**: `{supp_tot}` "
        "confirmed positions across staged `batch-25` (HDU HR) + `batch-26-ormax` (Ormax IN)",
        f"- **Shadow `automatic_prepared` Upgrade**: "
        f"`{next_delta_rec['shadow_automatic_prepared_upgrade']['verified_diverging_rows']}` "
        "verified rows in `staging/reconciled_catalog.sqlite` via single-writer",
        "- **Next Lyric Recovery/Validation Deltas**: "
        f"`{lrd['dot_reuso_non_letras_non_quarantined_null_tracks']}` "
        "non-LETRAS non-quarantined `dot-reuso` NULL tracks "
        f"(`{lrd['dot_reuso_pg_zero_flag_docs']}` zero-flag PG docs covering "
        f"`{lrd['dot_reuso_pg_zero_flag_calendar_eligible_positions']}` "
        "`CALENDAR_ELIGIBLE` positions) + "
        f"`{lrd['unprepared_legacy_pending_tracks']}` un-prepared `legacy_pending` tracks "
        f"(`{lrd['unprepared_exact_metadata_clean_local_files_total']}` "
        "exact-metadata clean local files)",
        f"- **Do-Not-Repeat Exclusions**: `{BATCH_19_SCREEN_ID}` "
        f"(`{len(dnr['batch_19_cells'])}` cells / `{dnr['batch_19_screens_count']}` screens), "
        "`batch-27..50`, `LETRAS`, `SPOTIFY_KAGGLE_V85`, `batch-26`",
        "",
        "## Exact Receipt Paths",
        *[f"- `{k}`: `{v}`" for k, v in sorted(receipt_paths.items())],
        "",
        "## Next Concrete Action",
        manifest["concrete_next_action"],
        "",
    ]
    (out / "CHECKPOINT.md").write_text("\n".join(ckpt_lines), encoding="utf-8")

    # Run prepare_vertex + read-only query, then switch clone to DELETE journal mode
    with closing(
        sqlite3.connect(idempotency_db_path, timeout=30.0, isolation_level=None)
    ) as flush_conn:
        flush_conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        flush_conn.execute("PRAGMA journal_mode=DELETE")
    for suffix in ("-wal", "-shm"):
        for base_db in (reconciled_db_path, idempotency_db_path):
            sidecar = Path(f"{base_db}{suffix}")
            if sidecar.exists():
                sidecar.unlink()

    # Emit and self-verify SHA256SUMS.txt
    cbr._emit_sha256sums(out)
    self_check = verify_sha256sums_dir(out)
    if not self_check["ok"]:
        raise RuntimeError(f"M5 output SHA256SUMS self-check failed: {self_check}")

    return {
        "batch_id": M5_BATCH_ID,
        "output_dir": str(out),
        "positions_admitted": 0,
        "core_positions_admitted_reconciled": manifest["corpus_totals"][
            "core_positions_admitted"
        ],
        "automatic_prepared_divergences_reconciled": ap_rec["diverging"]["count"],
        "shadow_remaining_divergences": ap_rec["shadow_verification"]["remaining_divergences"],
        "legacy_staged_letras_flagged": hygiene_audit["vertex_exclusion_flags"][
            "legacy_staged_letras_count"
        ],
        "idempotency_pass1": idempotency_audit["pass1_imported_total"],
        "idempotency_pass2": idempotency_audit["pass2_imported_total"],
        "vertex_ready": 0,
        "vertex_calls_made": 0,
        "cost_usd": 0.0,
        "dispatch_allowed": False,
        "m1_m4_sha256_failures": sha_verification["failures_total"],
        "m5_sha256_files_verified": self_check["files_checked"],
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--project-root",
        type=Path,
        default=REPO_ROOT,
        help="Repository root directory.",
    )
    parser.add_argument(
        "--output-root",
        type=Path,
        default=None,
        help="Output root directory (defaults to <project-root>/outputs).",
    )
    parser.add_argument(
        "--shard-count",
        type=int,
        default=10,
        help="Number of M3B shards to verify and reconcile.",
    )
    parser.add_argument(
        "--skip-pg",
        action="store_true",
        help="Skip PostgreSQL 55433 read-only queries (for synthetic/offline runs).",
    )
    parser.add_argument(
        "--no-strict-counts",
        action="store_true",
        help="Disable exact production count assertions (for synthetic fixtures).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    paths = default_m5_paths(
        args.project_root,
        output_root=args.output_root,
        skip_pg=args.skip_pg,
    )
    summary = run_m5_final_reconciliation(
        paths,
        shard_count=args.shard_count,
        strict_production_counts=not args.no_strict_counts,
    )
    sys.stdout.write(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
