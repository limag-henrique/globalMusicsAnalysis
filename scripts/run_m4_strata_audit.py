"""Milestone M4 isolated strata, supplemental series, open-gap, and quarantine audit (R1-R5).

Strictly read-only across ``quota_catalog.sqlite``, ``overlay_v2.sqlite``,
``catalog.sqlite``, ``supplemental-catalog-20261118-42-ordered.sqlite``,
``revision-registry.sqlite``, ``mgd.sqlite3``, ``config/final_pipeline.json``
stores/staging SQLites, and PostgreSQL ``55433`` (``default_transaction_read_only=on``).

Performs zero network/HTTP/MusicBrainz/Genius/Vertex calls ($0.0 cost), never
mutates historical ``lyric_documents`` or core catalogs, and never writes raw
lyric bodies to output files or stdout.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import csv
import hashlib
import json
import os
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
from chart_observatory.config import Settings
from chart_observatory.db.models.corpus import LyricDocument
from chart_observatory.lyrics.classification_gate import ClassificationGate
from chart_observatory.lyrics.identity_quarantine import (
    EXCLUDED_DECISIONS,
    load_quarantine_entries,
    load_quarantined_source_signatures,
    load_suspended_sources,
)
from chart_observatory.lyrics.text_quality import (
    TEXT_QUALITY_VERSION,
    prepare_lyric_derivative,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
MANIFEST_SCHEMA_VERSION = "certified-batch-manifest-v1"
INSTITUTIONAL_CONTEXT_REF = "MG.202652246900"
BATCH1_STAGING_RUN_ID = cbr.BATCH1_STAGING_RUN_ID
_UUID_NAMESPACE = UUID("6ba7b810-9dad-11d1-80b4-00c04fd430c8")

QUARANTINE_V10_TRACK_IDS: tuple[str, ...] = (
    "62aP9fBQKYKxi7PDXwcUAS",
    "7rwX0O3RlxqqIjQM8evm5E",
    "1yoMvmasuxZfqHEipJhRbp",
    "1Sym1HsTqsa2pYKhYL1j15",
    "05bfbizlM5AX6Mf1RRyMho",
)

BATCH_IDS: dict[str, str] = {
    "4": "batch-04-provisional-and-ipf-stratum",
    "5": "batch-05-2026-partial-stratum",
    "6": "batch-06-tophit-ru2025-and-supplemental",
    "7": "batch-07-open-gaps-and-yt-crosswalk",
    "quarantine": "batch-quarantine-cohort",
}


@dataclass(frozen=True, slots=True)
class M4AuditPaths:
    project_root: Path
    output_root: Path
    quota_catalog_path: Path
    overlay_v2_path: Path
    catalog_db_path: Path
    provenance_jsonl_path: Path
    quarantine_json_path: Path
    triage_receipt_path: Path
    v5_source_coverage_path: Path
    ipf_period_evidence_path: Path
    final_pipeline_config_path: Path
    allocation_csv_path: Path
    tophit_crosswalk_csv_path: Path
    tophit_followup_manifest_path: Path
    supplemental_v42_db_path: Path
    radio_supplemental_db_path: Path
    radio_supplemental_manifest_path: Path
    promusica_br2024_dir: Path
    promusica_br2025_dir: Path
    free_slot_inventory_csv_path: Path
    yt_268_crosswalk_jsonl_path: Path
    v1_freeze_audit_json_path: Path
    batch03_source_review_json_path: Path
    ru2018_audit_json_path: Path
    open_cell_probe_json_path: Path
    revision_registry_db_path: Path
    mgd_db_path: Path
    mb_cache_dir: Path
    mb_import_glob_parent: Path
    mb_probe_json_path: Path
    database_url: str | None = None


def default_paths(
    project_root: Path,
    *,
    output_root: Path | None = None,
    skip_pg: bool = False,
) -> M4AuditPaths:
    root = project_root.resolve()
    db_url: str | None = None
    if not skip_pg:
        try:
            db_url = Settings.load(root).database_url
        except Exception:
            db_url = None
    return M4AuditPaths(
        project_root=root,
        output_root=(output_root.resolve() if output_root else root / "outputs"),
        quota_catalog_path=(
            root / "outputs/dot-corpus-quota-v10-20261125T205734Z/quota_catalog.sqlite"
        ),
        overlay_v2_path=(
            root
            / "outputs/v10-annual-certificate-overlay-v2-20261126-01"
            / "v10-annual-certificate-overlay-v2.sqlite"
        ),
        catalog_db_path=root / "data/runtime/final-pipeline/catalog.sqlite",
        provenance_jsonl_path=(
            root
            / "outputs/dot-reuso-proveniencia-corpus-20261126-v1/historical-spotify-lyrics.jsonl"
        ),
        quarantine_json_path=root / "config/lyrics_identity_quarantine.json",
        triage_receipt_path=(
            root / "outputs/dot-lyric-v1-human-triage-20261126-v1/quarantine-receipt.json"
        ),
        v5_source_coverage_path=(
            root
            / "data/derived/annual_revision"
            / "global-rescan-2018-2026-20261115-v5-published-provisional-0003"
            / "source_coverage.json"
        ),
        ipf_period_evidence_path=(
            root
            / "data/derived/annual_revision"
            / "ipf-si-calendar-documented-2018-2025-20261115-0002"
            / "period-evidence.json"
        ),
        final_pipeline_config_path=root / "config/final_pipeline.json",
        allocation_csv_path=(
            root
            / "data/derived/annual_revision"
            / "population-total-150k-2018-2026-20261116-v10-archives"
            / "allocation.csv"
        ),
        tophit_crosswalk_csv_path=(
            root
            / "outputs/dot-tophit-recording-version-crosswalk-ru-2025-20261126-v1/crosswalk.csv"
        ),
        tophit_followup_manifest_path=(
            root
            / "outputs/dot-tophit-ru2025-isrc-crosswalk-followup-20261126T113306Z-v2/manifest.json"
        ),
        supplemental_v42_db_path=(
            root
            / "data/runtime/supplemental-provider-snapshot-history-20261118-v42"
            / "supplemental-catalog-20261118-42-ordered.sqlite"
        ),
        radio_supplemental_db_path=(
            root / "outputs/dot-supplemental-radio-20261125T210015Z/supplemental.sqlite"
        ),
        radio_supplemental_manifest_path=(
            root / "outputs/dot-supplemental-radio-20261125T210015Z/manifest.json"
        ),
        promusica_br2024_dir=(
            root / "outputs/dot-front-br2024-promusica-source-capture-20261126T102022BRT-v1"
        ),
        promusica_br2025_dir=(
            root / "outputs/dot-front-br2025-promusica-layout-review-20261126T103039BRT-v1"
        ),
        free_slot_inventory_csv_path=(
            root
            / "outputs/antigravity-verifiable-batch-20261126T0920BRT-v1"
            / "01_free_slot_provider_series_inventory.csv"
        ),
        yt_268_crosswalk_jsonl_path=(
            root
            / "outputs/dot-reuso-proveniencia-corpus-20261126-v1"
            / "legacy-youtube-full-map-crosswalk.jsonl"
        ),
        v1_freeze_audit_json_path=(
            root / "outputs/dot-v1-annual-position-import-audit-20261126T121054Z-v1/audit.json"
        ),
        batch03_source_review_json_path=(
            root
            / "outputs/batch-03-position-source-audit-20261126T135646-BRT-v1/source-review.json"
        ),
        ru2018_audit_json_path=(
            root
            / "outputs/dot-front-ru2018-spotify-daily-annual-20261126T110947BRT-v1"
            / "coverage-and-selection.json"
        ),
        open_cell_probe_json_path=(
            root / "outputs/dot-v10-open-cell-probe-20261126-v1/cell-audit.json"
        ),
        revision_registry_db_path=root / "data/derived/annual_revision/revision-registry.sqlite",
        mgd_db_path=root / "data/runtime/mgd.sqlite3",
        mb_cache_dir=root / "data/runtime/musicbrainz-recording-metadata-cache",
        mb_import_glob_parent=root / "data/runtime",
        mb_probe_json_path=(
            root
            / "data/derived/annual_revision/missing-native-identity-20261031/musicbrainz-probe.json"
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
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def _write_jsonl(path: Path, rows: Sequence[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def _emit_sha256sums(output_dir: Path) -> Path:
    all_files = sorted(
        (p for p in output_dir.rglob("*") if p.is_file() and p.name != "SHA256SUMS.txt"),
        key=lambda p: str(p.relative_to(output_dir)).replace("\\", "/"),
    )
    lines = []
    for path in all_files:
        rel = str(path.relative_to(output_dir)).replace("\\", "/")
        lines.append(f"{_sha256_file(path)}  {rel}")
    sha_path = output_dir / "SHA256SUMS.txt"
    sha_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return sha_path


def canonical_input_digests(paths: M4AuditPaths) -> dict[str, str]:
    targets = {
        "allocation_csv": paths.allocation_csv_path,
        "catalog_sqlite": paths.catalog_db_path,
        "overlay_v2_sqlite": paths.overlay_v2_path,
        "provenance_jsonl": paths.provenance_jsonl_path,
        "quarantine_json": paths.quarantine_json_path,
        "quota_catalog_sqlite": paths.quota_catalog_path,
        "revision_registry_sqlite": paths.revision_registry_db_path,
        "supplemental_v42_sqlite": paths.supplemental_v42_db_path,
    }
    return {key: _sha256_file(path) for key, path in sorted(targets.items()) if path.is_file()}


def _zero_count_explanations_template(batch_label: str) -> dict[str, str]:
    return {
        "positions_admitted": (
            f"0: {batch_label} is strictly read-only audit/stratum isolation; "
            "no positions promoted into core."
        ),
        "distinct_tracks": (
            "0: no new core tracks incorporated into catalog.sqlite or PG lyric_documents."
        ),
        "lyrics_reused": (
            "0: no core lyric incorporations executed in M4; "
            "offline evaluations logged separately in stratum_audit_counts."
        ),
        "lyrics_newly_imported": (
            "0: no new lyrics written to catalog.sqlite or PG lyric_documents."
        ),
        "lyrics_validated": (
            "0: core-admitted count is 0; offline R3 validation verdicts are "
            "reported separately in stratum_audit_counts."
        ),
        "vertex_ready": (
            "0: fail-closed ClassificationGate (PG 55433 rights_profiles=0, "
            "rights_grants=0, classification_adjudication=None)."
        ),
    }


def _pg_scalar(conn: psycopg.Connection[Any], query: str, params: tuple[Any, ...] = ()) -> Any:
    row = (conn.execute(query, params) if params else conn.execute(query)).fetchone()
    if row is None:
        raise RuntimeError(f"Expected scalar row from PostgreSQL query: {query}")
    return row[0]


def fetch_pg_read_only_bundle(
    database_url: str | None,
    *,
    target_candidate_ids: Sequence[str],
    triage_hashes: Sequence[str],
    pending_isrcs: Sequence[str],
) -> dict[str, Any]:
    """Single read-only PostgreSQL 55433 query bundle (default_transaction_read_only=on)."""
    if not database_url:
        return {
            "available": False,
            "reason": "database_url_not_configured_or_skipped",
            "transaction_read_only": "skipped",
            "alembic_version": None,
            "rights_profiles_count": 0,
            "rights_grants_count": 0,
            "platform_items_count": 0,
            "classification_adjudication_table_exists": False,
            "letras_document_count": None,
            "triage_hash_document_count": None,
            "pending_isrc_hits": {},
            "staging_candidates_by_cid": {},
            "blobs_by_sha": {},
        }
    url = make_url(database_url)
    dsn = url.set(drivername="postgresql", query={}).render_as_string(hide_password=False)
    try:
        with psycopg.connect(
            dsn, connect_timeout=10, options="-c default_transaction_read_only=on"
        ) as conn:
            ro_mode = _pg_scalar(conn, "SHOW transaction_read_only")
            if ro_mode != "on":
                raise RuntimeError("PostgreSQL session is not read-only")
            alembic_ver = _pg_scalar(conn, "SELECT version_num FROM alembic_version")
            rights_profiles = int(_pg_scalar(conn, "SELECT count(*) FROM rights_profiles"))
            rights_grants = int(_pg_scalar(conn, "SELECT count(*) FROM rights_grants"))
            platform_items = int(_pg_scalar(conn, "SELECT count(*) FROM platform_items"))
            adj_table = _pg_scalar(conn, "SELECT to_regclass('public.classification_adjudication')")
            letras_count = int(
                _pg_scalar(conn, "SELECT count(*) FROM lyric_documents WHERE source = 'LETRAS'")
            )
            triage_lower = [h.strip().lower() for h in triage_hashes if h]
            triage_doc_count = (
                int(
                    _pg_scalar(
                        conn,
                        "SELECT count(*) FROM lyric_documents "
                        "WHERE lower(content_sha256) = ANY(%s)",
                        (triage_lower,),
                    )
                )
                if triage_lower
                else 0
            )
            triage_hash_rows = (
                conn.execute(
                    """
                    SELECT lower(content_sha256), count(*), array_agg(DISTINCT source)
                    FROM lyric_documents
                    WHERE lower(content_sha256) = ANY(%s)
                    GROUP BY lower(content_sha256)
                    """,
                    (triage_lower,),
                ).fetchall()
                if triage_lower
                else []
            )
            triage_by_hash = {
                row[0]: {"count": int(row[1]), "sources": sorted(row[2] or [])}
                for row in triage_hash_rows
            }

            isrc_hits: dict[str, int] = {}
            if pending_isrcs:
                norm_variants: list[str] = []
                for isrc in pending_isrcs:
                    clean = isrc.replace("-", "").strip().upper()
                    norm_variants.append(clean)
                    if len(clean) == 12:
                        norm_variants.append(f"{clean[:2]}-{clean[2:5]}-{clean[5:7]}-{clean[7:]}")
                ext_claims = int(
                    _pg_scalar(
                        conn,
                        "SELECT count(*) FROM external_id_claims "
                        "WHERE upper(raw_value) = ANY(%s) "
                        "OR upper(normalized_value) = ANY(%s)",
                        (norm_variants, norm_variants),
                    )
                )
                plat_items_tophit = int(
                    _pg_scalar(
                        conn,
                        "SELECT count(*) FROM platform_items WHERE platform_code ILIKE %s",
                        ("%TOPHIT%",),
                    )
                )
                stg_tophit = int(
                    _pg_scalar(
                        conn,
                        """
                        SELECT count(*) FROM quota_lyric_staging_candidates
                        WHERE candidate_id LIKE %s
                           OR candidate_id = ANY(%s)
                        """,
                        ("TOPHIT:%", [f"ISRC:{v}" for v in norm_variants]),
                    )
                )
                isrc_hits = {
                    "external_id_claims": ext_claims,
                    "platform_items_tophit": plat_items_tophit,
                    "staging_candidates_tophit_or_isrc": stg_tophit,
                }

            staging_by_cid: dict[str, list[dict[str, Any]]] = {}
            needed_shas: set[str] = set()
            unique_cids = sorted(set(target_candidate_ids))
            if unique_cids:
                rows = conn.execute(
                    """
                    SELECT c.run_id, c.candidate_id, c.text_sha256, c.acquisition_status,
                           c.payload::text, c.source_result::text, c.audit::text,
                           c.classification_ready, c.identity_validated, c.completeness_validated,
                           r.created_at
                    FROM quota_lyric_staging_candidates c
                    JOIN quota_lyric_staging_runs r ON r.id = c.run_id
                    WHERE c.candidate_id = ANY(%s)
                    ORDER BY
                        (c.run_id = %s) DESC,
                        r.created_at DESC
                    """,
                    (unique_cids, BATCH1_STAGING_RUN_ID),
                ).fetchall()
                for row in rows:
                    sr = row[5] if isinstance(row[5], dict) else json.loads(row[5] or "{}")
                    audit = row[6] if isinstance(row[6], dict) else json.loads(row[6] or "{}")
                    payload = row[4] if isinstance(row[4], dict) else json.loads(row[4] or "{}")
                    sha = (row[2] or "").strip().lower()
                    if sha:
                        needed_shas.add(sha)
                    staging_by_cid.setdefault(row[1], []).append(
                        {
                            "origin": "pg_staging",
                            "run_id": row[0],
                            "candidate_id": row[1],
                            "text_sha256": sha,
                            "acquisition_status": row[3],
                            "source": (sr.get("source") or "").strip().upper(),
                            "payload": payload,
                            "source_result": sr,
                            "audit": audit,
                            "stored_auto_overall": audit.get("automated_overall"),
                            "classification_ready": bool(row[7]),
                            "identity_validated": bool(row[8]),
                            "completeness_validated": bool(row[9]),
                        }
                    )

            blobs_by_sha: dict[str, str] = {}
            if needed_shas:
                sha_list = sorted(needed_shas)
                for i in range(0, len(sha_list), 2000):
                    chunk = sha_list[i : i + 2000]
                    for sha, body in conn.execute(
                        "SELECT lower(sha256), body FROM quota_lyric_staging_blobs "
                        "WHERE lower(sha256) = ANY(%s)",
                        (chunk,),
                    ).fetchall():
                        if body is not None:
                            blobs_by_sha[sha] = body

            return {
                "available": True,
                "transaction_read_only": ro_mode,
                "alembic_version": alembic_ver,
                "rights_profiles_count": rights_profiles,
                "rights_grants_count": rights_grants,
                "platform_items_count": platform_items,
                "classification_adjudication_table_exists": adj_table is not None,
                "letras_document_count": letras_count,
                "triage_hash_document_count": triage_doc_count,
                "triage_by_hash": triage_by_hash,
                "pending_isrc_hits": isrc_hits,
                "staging_candidates_by_cid": staging_by_cid,
                "blobs_by_sha": blobs_by_sha,
            }
    except psycopg.OperationalError as exc:
        return {
            "available": False,
            "reason": f"{type(exc).__name__}: {exc}",
            "transaction_read_only": "error",
            "alembic_version": None,
            "rights_profiles_count": 0,
            "rights_grants_count": 0,
            "platform_items_count": 0,
            "classification_adjudication_table_exists": False,
            "letras_document_count": None,
            "triage_hash_document_count": None,
            "pending_isrc_hits": {},
            "staging_candidates_by_cid": {},
            "blobs_by_sha": {},
        }


def _evaluate_candidate_task(task: tuple[Any, ...]) -> dict[str, Any]:
    """Pure offline R3 evaluation for one (candidate_id, source, text_sha256) version."""
    (
        candidate_id,
        source,
        text_sha256,
        origin,
        origin_ref,
        payload,
        source_result,
        audit,
        body,
        project_root_str,
    ) = task[:10]
    q_hashes: frozenset[str] = frozenset(task[10]) if len(task) > 10 else frozenset()
    q_signatures: frozenset[tuple[str, str]] = (
        frozenset(task[11]) if len(task) > 11 else frozenset()
    )
    susp_sources: frozenset[str] = frozenset(task[12]) if len(task) > 12 else frozenset()
    root = Path(project_root_str)
    sr = dict(source_result or {})
    if source and not sr.get("source"):
        sr["source"] = source
    if text_sha256 and not sr.get("text_sha256"):
        sr["text_sha256"] = text_sha256
    aud = dict(audit or {})

    deriv = prepare_lyric_derivative(body, source or "UNKNOWN")
    val = final_pipeline.validate_text(  # type: ignore[no-untyped-call]
        payload, sr, root, preloaded=(sr, body, aud)
    )
    evaluated_sha = (text_sha256 or _sha256_text(body)).lower()
    reextracted = False
    reextract_error: str | None = None
    quarantined_after_reextract = False
    suspended_after_reextract = False
    eval_flags = sorted(set(deriv.flags))
    eval_text_len = len(body)
    eval_line_count = len(body.splitlines())

    chain_status = (val.get("source_text_integrity") or {}).get("source_chain_status")
    if (
        (source or "").upper() == "GENIUS"
        and val.get("automated_overall") != "passed"
        and sr.get("http_evidence")
    ):
        try:
            new_txt, new_sr, new_audit = cbr.reextract_genius_from_evidence(payload, sr, root)
            new_deriv = prepare_lyric_derivative(new_txt, "GENIUS")
            new_sha = _sha256_text(new_txt).lower()
            reextracted = True
            evaluated_sha = new_sha
            eval_flags = sorted(set(new_deriv.flags))
            eval_text_len = len(new_txt)
            eval_line_count = len(new_txt.splitlines())
            is_q = new_sha in q_hashes or ("GENIUS", new_sha) in q_signatures
            is_s = "GENIUS" in susp_sources
            if is_q or is_s:
                quarantined_after_reextract = is_q
                suspended_after_reextract = is_s
            else:
                new_sr["text_sha256"] = new_sha
                new_val = final_pipeline.validate_text(  # type: ignore[no-untyped-call]
                    payload, new_sr, root, preloaded=(new_sr, new_txt, new_audit)
                )
                val = new_val
                chain_status = (val.get("source_text_integrity") or {}).get("source_chain_status")
        except Exception as exc:
            reextract_error = f"{type(exc).__name__}: {exc}"

    lang_info = val.get("language_identification") or {}
    ident_info = val.get("identity") or val.get("identity_validation") or {}
    comp_info = val.get("completeness") or val.get("completeness_validation") or {}
    ident_reasons = sorted(
        {
            str(r)
            for r in (
                *(ident_info.get("provider_identity_reasons") or ()),
                *(ident_info.get("blocking_quality_flags") or ()),
                *(ident_info.get("reasons") or ()),
            )
            if r
        }
    )
    comp_reasons = sorted(
        {
            str(r)
            for r in (
                *(comp_info.get("blocking_quality_flags") or ()),
                *(comp_info.get("reasons") or ()),
            )
            if r
        }
    )
    if not comp_reasons and comp_info.get("status") not in (None, "passed"):
        if comp_info.get("provider_declares_complete") is False and comp_info.get("basis"):
            comp_reasons.append(str(comp_info["basis"]))
        elif chain_status and chain_status != "source_chain_matched":
            comp_reasons.append(str(chain_status))
    automated_overall = (
        val.get("automated_overall") or val.get("overall_status") or "pending_review"
    )
    ident_status = ident_info.get("status")
    comp_status = comp_info.get("status")
    if quarantined_after_reextract:
        automated_overall = "quarantined_after_reextraction"
        ident_status = "failed"
        comp_status = "failed"
        if "quarantined_lyric_hash" not in comp_reasons:
            comp_reasons.append("quarantined_lyric_hash")
    elif suspended_after_reextract:
        automated_overall = "suspended_after_reextraction"
        ident_status = "failed"
        comp_status = "failed"
        if "suspended_lyric_source" not in comp_reasons:
            comp_reasons.append("suspended_lyric_source")
    return {
        "candidate_id": candidate_id,
        "source": (source or "UNKNOWN").upper(),
        "origin": origin,
        "origin_ref": origin_ref,
        "original_sha256": (text_sha256 or "").lower(),
        "evaluated_sha256": evaluated_sha,
        "reextracted": reextracted,
        "reextract_error": reextract_error,
        "quarantined": quarantined_after_reextract,
        "suspended": suspended_after_reextract,
        "automated_overall": automated_overall,
        "identity_status": ident_status,
        "identity_reasons": ident_reasons,
        "completeness_status": comp_status,
        "completeness_reasons": comp_reasons,
        "source_chain_status": chain_status,
        "exact_text_hash_match": (val.get("source_text_integrity") or {}).get(
            "exact_text_hash_match"
        ),
        "text_quality_version": TEXT_QUALITY_VERSION,
        "v6_flags": eval_flags,
        "language_code": lang_info.get("language_code"),
        "text_length": eval_text_len,
        "line_count": eval_line_count,
    }


class OfflineCorpusIndex:
    """Shared strictly read-only offline lookup & cached R3 evaluator across M4 batches."""

    def __init__(
        self,
        paths: M4AuditPaths,
        pg_bundle: dict[str, Any],
        target_cids: set[str],
        *,
        workers: int = 1,
    ) -> None:
        self.paths = paths
        self.pg_bundle = pg_bundle
        self.workers = max(1, workers)
        self.quarantine_entries = load_quarantine_entries(paths.quarantine_json_path)
        excluded_entries = [
            e for e in self.quarantine_entries if e.decision in EXCLUDED_DECISIONS
        ]
        self.quarantined_doc_ids = {
            str(e.lyric_document_id).strip().lower()
            for e in excluded_entries
            if e.lyric_document_id
        }
        self.quarantined_hashes = frozenset(
            e.lyrics_hash.strip().lower() for e in excluded_entries
        )
        self.quarantined_signatures = frozenset(
            (src.strip().upper(), sha.strip().lower())
            for src, sha in load_quarantined_source_signatures(paths.quarantine_json_path)
        )
        self.suspended_sources = load_suspended_sources(paths.quarantine_json_path)
        self.gate = ClassificationGate.load(paths.quarantine_json_path)

        # Stream provenance JSONL once for all Spotify IDs in target_cids
        target_spotify = {cid.split(":", 1)[1] for cid in target_cids if cid.startswith("SPOTIFY:")}
        self.provenance_by_sid: dict[str, dict[str, Any]] = {}
        if paths.provenance_jsonl_path.is_file() and target_spotify:
            with paths.provenance_jsonl_path.open("r", encoding="utf-8") as handle:
                for line in handle:
                    if not line.strip():
                        continue
                    row = json.loads(line)
                    sid = row.get("spotify_track_id")
                    if sid in target_spotify:
                        self.provenance_by_sid[sid] = row

        # Batch-load catalog.sqlite songs (?mode=ro)
        self.catalog_songs: dict[str, dict[str, Any]] = {}
        if paths.catalog_db_path.is_file() and target_cids:
            with closing(_ro_sqlite(paths.catalog_db_path)) as conn:
                cid_list = sorted(target_cids)
                for i in range(0, len(cid_list), 900):
                    chunk = cid_list[i : i + 900]
                    ph = ",".join("?" for _ in chunk)
                    for cid, payload_raw, result_raw in conn.execute(
                        f"SELECT id, payload, result FROM songs WHERE id IN ({ph})",
                        chunk,
                    ).fetchall():
                        payload = json.loads(payload_raw) if payload_raw else {}
                        result = json.loads(result_raw) if result_raw else None
                        self.catalog_songs[cid] = {"payload": payload, "result": result}

        # Batch-load config/final_pipeline.json stores (?mode=ro)
        self.store_hits: dict[str, list[dict[str, Any]]] = {}
        if paths.final_pipeline_config_path.is_file() and target_cids:
            fp_cfg = json.loads(paths.final_pipeline_config_path.read_text(encoding="utf-8"))
            for store_rel in fp_cfg.get("stores", []):
                db_path = (paths.project_root / store_rel / "acquisition.sqlite").resolve()
                if not db_path.is_file():
                    continue
                with closing(_ro_sqlite(db_path)) as sconn:
                    cid_list = sorted(target_cids)
                    for i in range(0, len(cid_list), 900):
                        chunk = cid_list[i : i + 900]
                        ph = ",".join("?" for _ in chunk)
                        rows = sconn.execute(
                            f"SELECT identity, payload, status, result FROM tasks "
                            f"WHERE status='candidate_pending_validation' AND identity IN ({ph})",
                            chunk,
                        ).fetchall()
                        for cid, payload_raw, _status, result_raw in rows:
                            res = json.loads(result_raw) if result_raw else {}
                            if not res:
                                continue
                            self.store_hits.setdefault(cid, []).append(
                                {
                                    "origin": "store",
                                    "store_path": str(store_rel).replace("\\", "/"),
                                    "candidate_id": cid,
                                    "text_sha256": (res.get("text_sha256") or "").strip().lower(),
                                    "source": (res.get("source") or "").strip().upper(),
                                    "payload": json.loads(payload_raw) if payload_raw else {},
                                    "source_result": res,
                                    "audit": {},
                                }
                            )

        self._ro_staging_conns: dict[Path, sqlite3.Connection] = {}
        self.eval_cache: dict[tuple[str, str, str], dict[str, Any]] = {}

    def close(self) -> None:
        for conn in self._ro_staging_conns.values():
            conn.close()
        self._ro_staging_conns.clear()

    def _is_quarantined_or_suspended(self, source: str, sha: str) -> tuple[bool, bool]:
        src = (source or "").strip().upper()
        h = (sha or "").strip().lower()
        is_susp = src in self.suspended_sources
        is_quar = bool(
            (h and h in self.quarantined_hashes)
            or (src and h and (src, h) in self.quarantined_signatures)
        )
        return is_quar, is_susp

    def _resolve_catalog_candidate(self, cid: str) -> dict[str, Any] | None:
        entry = self.catalog_songs.get(cid)
        if not entry or not entry.get("result"):
            return None
        res = entry["result"]
        payload = entry["payload"]
        ref = res.get("staging_reference")
        if ref:
            db_path = Path(ref["database"]).resolve()
            if db_path.is_file():
                conn = self._ro_staging_conns.get(db_path)
                if conn is None:
                    conn = _ro_sqlite(db_path)
                    self._ro_staging_conns[db_path] = conn
                row = conn.execute(
                    "SELECT c.source_result, c.audit, c.text_sha256, b.body "
                    "FROM quota_lyric_staging_candidates c "
                    "JOIN quota_lyric_staging_blobs b ON b.sha256 = c.text_sha256 "
                    "WHERE c.run_id = ? AND c.candidate_id = ?",
                    (ref["run_id"], ref["candidate_id"]),
                ).fetchone()
                if row is not None:
                    sr = json.loads(row[0])
                    aud = json.loads(row[1])
                    sha = (row[2] or "").strip().lower()
                    sr["text_sha256"] = sha
                    return {
                        "origin": "catalog_sqlite",
                        "origin_ref": f"staging:{ref['run_id'][:12]}",
                        "candidate_id": cid,
                        "text_sha256": sha,
                        "source": (sr.get("source") or "").strip().upper(),
                        "payload": payload,
                        "source_result": sr,
                        "audit": aud,
                        "body": row[3],
                    }
            # Fallback to PG staging_reference if local staging file not present
            for pg_row in self.pg_bundle["staging_candidates_by_cid"].get(cid, []):
                if pg_row["run_id"] == ref.get("run_id"):
                    body = self.pg_bundle["blobs_by_sha"].get(pg_row["text_sha256"])
                    if body is not None:
                        return {
                            "origin": "catalog_sqlite_pg_ref",
                            "origin_ref": f"pg:{pg_row['run_id'][:12]}",
                            "candidate_id": cid,
                            "text_sha256": pg_row["text_sha256"],
                            "source": pg_row["source"],
                            "payload": pg_row["payload"] or payload,
                            "source_result": pg_row["source_result"],
                            "audit": pg_row["audit"],
                            "body": body,
                        }
            return None

        text_path_str = res.get("text_path")
        if text_path_str:
            tp = Path(text_path_str)
            if not tp.is_absolute():
                tp = self.paths.project_root / tp
            tp = tp.resolve()
            if tp.is_relative_to(self.paths.project_root) and tp.is_file():
                body = tp.read_text(encoding="utf-8")
                sha = (res.get("text_sha256") or _sha256_text(body)).strip().lower()
                return {
                    "origin": "catalog_sqlite",
                    "origin_ref": "text_path",
                    "candidate_id": cid,
                    "text_sha256": sha,
                    "source": (res.get("source") or "").strip().upper(),
                    "payload": payload,
                    "source_result": res,
                    "audit": {},
                    "body": body,
                }
        return None

    def collect_clean_versions(self, cid: str) -> dict[str, Any]:
        """Return ordered unique clean candidate versions plus quarantine/suspended hit tallies."""
        seen_keys: set[tuple[str, str, str]] = set()
        clean_versions: list[dict[str, Any]] = []
        quar_hits = 0
        susp_hits = 0
        prov_quar_hit = False
        prov_susp_hit = False

        if cid.startswith("SPOTIFY:"):
            sid = cid.split(":", 1)[1]
            prov = self.provenance_by_sid.get(sid)
            if prov:
                psrc = (prov.get("historical_source") or "").strip().upper()
                psha = (prov.get("content_sha256") or "").strip().lower()
                pdoc = str(prov.get("document_id") or "").strip().lower()
                pq, ps = self._is_quarantined_or_suspended(psrc, psha)
                if (pdoc and pdoc in self.quarantined_doc_ids) or pq:
                    prov_quar_hit = True
                if ps:
                    prov_susp_hit = True

        def _consider(ver: dict[str, Any] | None) -> None:
            nonlocal quar_hits, susp_hits
            if ver is None or ver.get("body") is None:
                return
            src = (ver.get("source") or "").strip().upper()
            sha = (ver.get("text_sha256") or "").strip().lower()
            is_q, is_s = self._is_quarantined_or_suspended(src, sha)
            if is_q:
                quar_hits += 1
                return
            if is_s:
                susp_hits += 1
                return
            key = (cid, src, sha)
            if key not in seen_keys:
                seen_keys.add(key)
                clean_versions.append(ver)

        # 1. catalog.sqlite
        _consider(self._resolve_catalog_candidate(cid))

        # 2. PG 55433 staging runs (already ordered: 43eebd / passed / newest first,
        #    so prefer newer passed LRCLIB runs first, then 43eebd, then others)
        pg_rows = self.pg_bundle["staging_candidates_by_cid"].get(cid, [])
        ordered_pg = sorted(
            pg_rows,
            key=lambda r: (
                0 if r.get("stored_auto_overall") == "passed" else 1,
                0
                if r.get("run_id") != BATCH1_STAGING_RUN_ID and r.get("source") == "LRCLIB"
                else 1,
                0 if r.get("run_id") == BATCH1_STAGING_RUN_ID else 1,
            ),
        )
        for pg_row in ordered_pg:
            sha = pg_row["text_sha256"]
            body = self.pg_bundle["blobs_by_sha"].get(sha)
            if body is None:
                continue
            _consider(
                {
                    "origin": "pg_staging",
                    "origin_ref": f"pg:{pg_row['run_id'][:12]}",
                    "candidate_id": cid,
                    "text_sha256": sha,
                    "source": pg_row["source"],
                    "payload": pg_row["payload"],
                    "source_result": pg_row["source_result"],
                    "audit": pg_row["audit"],
                    "body": body,
                }
            )

        # 3. config/final_pipeline.json stores
        for st_row in self.store_hits.get(cid, []):
            res = st_row["source_result"]
            tp_str = res.get("text_path")
            if not tp_str:
                continue
            tp = Path(tp_str)
            if not tp.is_absolute():
                tp = self.paths.project_root / tp
            tp = tp.resolve()
            if not tp.is_relative_to(self.paths.project_root) or not tp.is_file():
                continue
            body = tp.read_text(encoding="utf-8")
            sha = (st_row["text_sha256"] or _sha256_text(body)).strip().lower()
            _consider(
                {
                    "origin": "store",
                    "origin_ref": st_row["store_path"],
                    "candidate_id": cid,
                    "text_sha256": sha,
                    "source": st_row["source"],
                    "payload": st_row["payload"],
                    "source_result": res,
                    "audit": {},
                    "body": body,
                }
            )

        return {
            "clean_versions": clean_versions,
            "candidate_quarantined_hits": quar_hits,
            "candidate_suspended_hits": susp_hits,
            "provenance_quarantined_hit": prov_quar_hit,
            "provenance_suspended_hit": prov_susp_hit,
        }

    def check_gate_fail_closed(self, cid: str, eval_res: dict[str, Any]) -> tuple[bool, str]:
        doc = LyricDocument(
            id=uuid5(_UUID_NAMESPACE, f"m4-gate:{cid}:{eval_res['evaluated_sha256']}"),
            canonical_track_id=uuid5(_UUID_NAMESPACE, cid),
            source=eval_res["source"],
            source_version="m4-offline-eval",
            rights_status="NONE",
            language_code=eval_res.get("language_code"),
            text=None,
            content_sha256=eval_res["evaluated_sha256"],
            metadata_json={},
        )
        decision = self.gate.assess(doc)
        return decision.eligible, decision.reason

    def evaluate_candidates(
        self,
        candidate_ids: Sequence[str],
        *,
        evaluate_all_versions: bool = False,
    ) -> dict[str, dict[str, Any]]:
        """Evaluate clean candidates using shared cache keyed by (cid, source, text_sha256)."""
        collected = {cid: self.collect_clean_versions(cid) for cid in candidate_ids}
        results: dict[str, dict[str, Any]] = {}

        # Wave-based evaluation: wave 0 tries primary version per uncached cid;
        # wave k tries next clean version if not yet passed (or all versions).
        remaining_cids = list(candidate_ids)
        version_evals_by_cid: dict[str, list[dict[str, Any]]] = {cid: [] for cid in candidate_ids}
        extra_quar_hits: Counter[str] = Counter()
        extra_susp_hits: Counter[str] = Counter()
        wave_idx = 0
        while remaining_cids:
            uncached_tasks: list[tuple[Any, ...]] = []
            scheduled_keys: set[tuple[str, str, str]] = set()

            for cid in remaining_cids:
                versions = collected[cid]["clean_versions"]
                if wave_idx >= len(versions):
                    continue
                ver = versions[wave_idx]
                key = (cid, ver["source"], ver["text_sha256"])
                if key not in self.eval_cache and key not in scheduled_keys:
                    scheduled_keys.add(key)
                    uncached_tasks.append(
                        (
                            cid,
                            ver["source"],
                            ver["text_sha256"],
                            ver["origin"],
                            ver["origin_ref"],
                            ver["payload"],
                            ver["source_result"],
                            ver["audit"],
                            ver["body"],
                            str(self.paths.project_root),
                            self.quarantined_hashes,
                            self.quarantined_signatures,
                            self.suspended_sources,
                        )
                    )

            if uncached_tasks:
                if self.workers > 1 and len(uncached_tasks) > 50:
                    with concurrent.futures.ProcessPoolExecutor(max_workers=self.workers) as pool:
                        for ev in pool.map(_evaluate_candidate_task, uncached_tasks, chunksize=16):
                            k = (ev["candidate_id"], ev["source"], ev["original_sha256"])
                            self.eval_cache[k] = ev
                else:
                    for task in uncached_tasks:
                        ev = _evaluate_candidate_task(task)
                        k = (ev["candidate_id"], ev["source"], ev["original_sha256"])
                        self.eval_cache[k] = ev

            next_wave_cids: list[str] = []
            for cid in remaining_cids:
                versions = collected[cid]["clean_versions"]
                if wave_idx >= len(versions):
                    continue
                ver = versions[wave_idx]
                key = (cid, ver["source"], ver["text_sha256"])
                ev = self.eval_cache[key]
                is_q, is_s = self._is_quarantined_or_suspended(
                    ev["source"], ev["evaluated_sha256"]
                )
                if is_q or is_s:
                    ev_marked = dict(ev)
                    ev_marked["quarantined"] = is_q
                    ev_marked["suspended"] = is_s
                    ev_marked["automated_overall"] = (
                        "quarantined_after_reextraction"
                        if is_q
                        else "suspended_after_reextraction"
                    )
                    self.eval_cache[key] = ev_marked
                    if is_q:
                        extra_quar_hits[cid] += 1
                    if is_s:
                        extra_susp_hits[cid] += 1
                else:
                    version_evals_by_cid[cid].append(ev)

                if (
                    evaluate_all_versions
                    or is_q
                    or is_s
                    or ev["automated_overall"] != "passed"
                ) and (wave_idx + 1 < len(versions)):
                    next_wave_cids.append(cid)

            remaining_cids = next_wave_cids
            wave_idx += 1

        for cid in candidate_ids:
            info = collected[cid]
            evals = [
                e
                for e in version_evals_by_cid[cid]
                if not e.get("quarantined")
                and not e.get("suspended")
                and not any(self._is_quarantined_or_suspended(e["source"], e["evaluated_sha256"]))
            ]
            best = next((e for e in evals if e["automated_overall"] == "passed"), None)
            if best is None and evals:
                best = evals[0]
            gate_eligible = False
            gate_reason = "no_clean_candidate"
            if best is not None:
                gate_eligible, gate_reason = self.check_gate_fail_closed(cid, best)
            results[cid] = {
                "candidate_id": cid,
                "best_evaluation": best,
                "all_evaluations": evals,
                "gate_eligible": gate_eligible,
                "gate_reason": gate_reason,
                "candidate_quarantined_hits": info["candidate_quarantined_hits"]
                + extra_quar_hits[cid],
                "candidate_suspended_hits": info["candidate_suspended_hits"] + extra_susp_hits[cid],
                "provenance_quarantined_hit": info["provenance_quarantined_hit"],
                "provenance_suspended_hit": info["provenance_suspended_hit"],
                "has_provenance_hit": (
                    cid.startswith("SPOTIFY:") and cid.split(":", 1)[1] in self.provenance_by_sid
                ),
            }
        return results


def _pg_gate_missing_fields(pg_bundle: dict[str, Any]) -> dict[str, Any]:
    return {
        "institutional_context_only": INSTITUTIONAL_CONTEXT_REF,
        "pg_55433.alembic_version": pg_bundle.get("alembic_version"),
        "pg_55433.rights_profiles": pg_bundle.get("rights_profiles_count", 0),
        "pg_55433.rights_grants": pg_bundle.get("rights_grants_count", 0),
        "pg_55433.platform_items": pg_bundle.get("platform_items_count", 0),
        "pg_55433.classification_adjudication_table_exists": pg_bundle.get(
            "classification_adjudication_table_exists", False
        ),
    }


def _classify_b4_cell(
    country: str,
    year: int,
    calendar_status: str,
    provider: str,
    sc_row: dict[str, Any] | None,
    ipf_by_year: dict[int, dict[str, Any]],
) -> tuple[str, str]:
    if calendar_status == "PROVISIONAL_SOURCE_PERIOD_BINDING_REVIEW_REQUIRED" or provider == "IPF":
        ipf_note = ipf_by_year.get(year, {})
        rule_doc = ipf_note.get("rule_document", "rules.pdf")
        return (
            "ipf_documentary_inference_period_binding",
            f"IPF annual table lacks inline dates ({rule_doc} documentary inference; "
            "scientific_approval=false)",
        )
    if provider == "ZENODO_23645386_YOUTUBE":
        obs = (
            f"{sc_row.get('collected_periods')}/{sc_row.get('expected_periods')}"
            if sc_row
            else "partial"
        )
        obs_start = sc_row.get("observed_start") if sc_row else "unknown"
        return (
            "youtube_incomplete_weeks",
            f"Weekly YouTube coverage incomplete ({obs} weeks; observed_start={obs_start})",
        )
    if sc_row is None:
        return ("missing_v5_source_coverage", "No v5 source_coverage.json record found")
    exp = int(sc_row.get("expected_periods") or 0)
    col = int(sc_row.get("collected_periods") or 0)
    shortfall = int(sc_row.get("depth_shortfall_periods") or 0)
    min_depth = int(sc_row.get("minimum_depth") or 0)
    cov_status = sc_row.get("coverage_status")
    if col < exp:
        return (
            "spotify_missing_calendar_days",
            f"Missing calendar days ({col}/{exp} collected; coverage_status={cov_status})",
        )
    if shortfall > 0:
        return (
            "spotify_daily_depth_shortfall_lt200",
            f"All {col}/{exp} days present but depth_shortfall_periods={shortfall} "
            f"(minimum_depth={min_depth} < 200)",
        )
    return ("other_provisional", f"coverage_status={cov_status}")


def run_batch_04_provisional_ipf(
    paths: M4AuditPaths,
    evaluator: OfflineCorpusIndex,
    pg_bundle: dict[str, Any],
    pre_digests: dict[str, str],
    *,
    strict_production_counts: bool = True,
) -> dict[str, Any]:
    """Batch 4: 2018-2025 PROVISIONAL_OBSERVED_PERIODS + IPF stratum."""
    batch_id = BATCH_IDS["4"]
    out = paths.output_root / batch_id
    staging_dir = out / "staging"
    out.mkdir(parents=True, exist_ok=True)
    staging_dir.mkdir(parents=True, exist_ok=True)

    with closing(_ro_sqlite(paths.quota_catalog_path)) as qc:
        rows = qc.execute(
            """
            SELECT country, year, pos, quota, candidate, calendar_status, provider
            FROM positions
            WHERE year <= 2025
              AND calendar_status IN (
                'PROVISIONAL_OBSERVED_PERIODS',
                'PROVISIONAL_SOURCE_PERIOD_BINDING_REVIEW_REQUIRED'
              )
            ORDER BY country, year, pos
            """
        ).fetchall()
        ce_cells = {
            (r[0], int(r[1]))
            for r in qc.execute(
                "SELECT DISTINCT country, year FROM positions "
                "WHERE year <= 2025 AND calendar_status = 'CALENDAR_ELIGIBLE'"
            ).fetchall()
        }
        y2026_cells = {
            (r[0], int(r[1]))
            for r in qc.execute(
                "SELECT DISTINCT country, year FROM positions WHERE year = 2026"
            ).fetchall()
        }
        ru2025_rows = int(
            qc.execute(
                "SELECT count(*) FROM positions "
                "WHERE (country='RU' AND year=2025) OR provider='TOPHIT'"
            ).fetchone()[0]
        )

    overlay_cells: set[tuple[str, int]] = set()
    if paths.overlay_v2_path.is_file():
        with closing(_ro_sqlite(paths.overlay_v2_path)) as ov:
            overlay_cells = {
                (r[0], int(r[1]))
                for r in ov.execute(
                    "SELECT DISTINCT country_code, year FROM overlay_positions"
                ).fetchall()
            }

    b4_cells = sorted({(r[0], int(r[1])) for r in rows})
    b4_cell_set = set(b4_cells)
    overlap_ce = len(b4_cell_set & ce_cells)
    overlap_2026 = len(b4_cell_set & y2026_cells)
    overlap_overlay = len(b4_cell_set & overlay_cells)
    if overlap_ce != 0 or overlap_2026 != 0 or overlap_overlay != 0:
        raise ValueError(
            f"Batch 4 cell overlap detected: CE={overlap_ce}, "
            f"2026={overlap_2026}, overlay={overlap_overlay}"
        )

    status_counts = Counter(r[5] for r in rows)
    distinct_cids = sorted({r[4] for r in rows})
    prefix_counts = Counter(cid.split(":", 1)[0] for cid in distinct_cids)
    countries = sorted({r[0] for r in rows})

    if strict_production_counts:
        assert len(rows) == 9416, f"Expected 9416 Batch 4 positions, got {len(rows)}"
        assert status_counts["PROVISIONAL_OBSERVED_PERIODS"] == 9184
        assert status_counts["PROVISIONAL_SOURCE_PERIOD_BINDING_REVIEW_REQUIRED"] == 232
        assert len(b4_cells) == 127, f"Expected 127 Batch 4 cells, got {len(b4_cells)}"
        assert len(countries) == 44, f"Expected 44 countries, got {len(countries)}"
        assert len(distinct_cids) == 4902, f"Expected 4902 candidates, got {len(distinct_cids)}"

    # Join source_coverage.json + IPF period-evidence.json
    sc_list = json.loads(paths.v5_source_coverage_path.read_text(encoding="utf-8"))
    sc_by_key: dict[tuple[str, int, str], dict[str, Any]] = {
        (r["country_code"], int(r["year"]), r["provider"]): r for r in sc_list
    }
    ipf_data = json.loads(paths.ipf_period_evidence_path.read_text(encoding="utf-8"))
    ipf_by_year = {int(t["year"]): t for t in ipf_data.get("tables", [])}

    cell_pos_counts = Counter((r[0], int(r[1]), r[5], r[6]) for r in rows)
    cell_ledger_rows: list[dict[str, Any]] = []
    blocker_cat_counts: Counter[str] = Counter()
    complete_local_proof_count = 0
    for (country, year, cal_status, provider), pos_count in sorted(cell_pos_counts.items()):
        sc_row = sc_by_key.get((country, year, provider))
        if sc_row and sc_row.get("coverage_status") == "COMPLETE":
            complete_local_proof_count += 1
        cat, detail = _classify_b4_cell(country, year, cal_status, provider, sc_row, ipf_by_year)
        blocker_cat_counts[cat] += 1
        cell_ledger_rows.append(
            {
                "country_code": country,
                "year": year,
                "positions": pos_count,
                "calendar_status": cal_status,
                "provider": provider,
                "v5_coverage_status": sc_row.get("coverage_status") if sc_row else None,
                "expected_periods": sc_row.get("expected_periods") if sc_row else None,
                "collected_periods": sc_row.get("collected_periods") if sc_row else None,
                "depth_shortfall_periods": sc_row.get("depth_shortfall_periods")
                if sc_row
                else None,
                "minimum_depth": sc_row.get("minimum_depth") if sc_row else None,
                "blocker_category": cat,
                "blocker_detail": detail,
            }
        )

    if complete_local_proof_count != 0:
        raise ValueError(
            f"Batch 4 unexpectedly found {complete_local_proof_count} COMPLETE v5 coverage cells"
        )
    if strict_production_counts:
        assert blocker_cat_counts["spotify_daily_depth_shortfall_lt200"] == 104
        assert blocker_cat_counts["spotify_missing_calendar_days"] == 14
        assert blocker_cat_counts["youtube_incomplete_weeks"] == 1
        assert blocker_cat_counts["ipf_documentary_inference_period_binding"] == 8

    cell_csv_path = out / "cell_coverage_ledger.csv"
    with cell_csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "country_code",
                "year",
                "positions",
                "calendar_status",
                "provider",
                "v5_coverage_status",
                "expected_periods",
                "collected_periods",
                "depth_shortfall_periods",
                "minimum_depth",
                "blocker_category",
                "blocker_detail",
            ],
        )
        writer.writeheader()
        writer.writerows(cell_ledger_rows)

    # Offline R3 evaluation across all distinct Batch 4 candidates
    eval_map = evaluator.evaluate_candidates(distinct_cids, evaluate_all_versions=False)
    eval_receipts: list[dict[str, Any]] = []
    cand_ledger_rows: list[dict[str, Any]] = []
    offline_passed = 0
    offline_pending = 0
    offline_no_candidate = 0
    reextracted_genius_passed = 0
    quar_hits = 0
    susp_hits = 0
    prov_hits = 0
    vertex_ready = 0

    for cid in distinct_cids:
        rec = eval_map[cid]
        best = rec["best_evaluation"]
        if rec["has_provenance_hit"]:
            prov_hits += 1
        quar_hits += rec["candidate_quarantined_hits"] + (
            1 if rec["provenance_quarantined_hit"] else 0
        )
        susp_hits += rec["candidate_suspended_hits"] + (1 if rec["provenance_suspended_hit"] else 0)
        if rec["gate_eligible"]:
            vertex_ready += 1
        if best is None:
            offline_no_candidate += 1
        else:
            if best["automated_overall"] == "passed":
                offline_passed += 1
                if best["reextracted"] and best["source"] == "GENIUS":
                    reextracted_genius_passed += 1
            else:
                offline_pending += 1
            eval_receipts.append(best)
        cand_ledger_rows.append(
            {
                "candidate_id": cid,
                "has_provenance_hit": rec["has_provenance_hit"],
                "provenance_quarantined_hit": rec["provenance_quarantined_hit"],
                "provenance_suspended_hit": rec["provenance_suspended_hit"],
                "candidate_quarantined_hits": rec["candidate_quarantined_hits"],
                "candidate_suspended_hits": rec["candidate_suspended_hits"],
                "best_source": best["source"] if best else None,
                "best_origin": best["origin"] if best else None,
                "evaluated_sha256": best["evaluated_sha256"] if best else None,
                "reextracted_genius": best["reextracted"] if best else False,
                "automated_overall": best["automated_overall"] if best else "no_clean_candidate",
                "source_chain_status": best["source_chain_status"] if best else None,
                "v6_flags": best["v6_flags"] if best else [],
                "gate_eligible": rec["gate_eligible"],
                "gate_reason": rec["gate_reason"],
            }
        )

    if vertex_ready != 0:
        raise ValueError(
            f"ClassificationGate must fail closed in Batch 4, got vertex_ready={vertex_ready}"
        )

    staging_receipt_path = staging_dir / "r3_evaluation_receipts.jsonl"
    cand_ledger_path = out / "candidate_audit_ledger.jsonl"
    _write_jsonl(staging_receipt_path, eval_receipts)
    _write_jsonl(cand_ledger_path, cand_ledger_rows)

    post_digests = canonical_input_digests(paths)
    if post_digests != pre_digests:
        raise ValueError("Canonical input SHA-256 changed during Batch 4 audit!")

    blocked_by_reason = {
        "provisional_depth_shortfall_lt200": {
            "count_cells": blocker_cat_counts["spotify_daily_depth_shortfall_lt200"],
            "count_positions": sum(
                r["positions"]
                for r in cell_ledger_rows
                if r["blocker_category"] == "spotify_daily_depth_shortfall_lt200"
            ),
            "reason": (
                "Full calendar days observed, but >=1 day has <200 tracks "
                "in v5 source_coverage.json"
            ),
            "missing_files": [
                "Primary full-depth (>=200/day) official chart proof for affected cells"
            ],
            "missing_fields": ["depth_shortfall_periods == 0"],
            "missing_permission": "None; methodological completeness threshold unmet",
        },
        "provisional_missing_calendar_days": {
            "count_cells": blocker_cat_counts["spotify_missing_calendar_days"],
            "count_positions": sum(
                r["positions"]
                for r in cell_ledger_rows
                if r["blocker_category"] == "spotify_missing_calendar_days"
            ),
            "reason": "Missing daily chart dates in KAGGLE_GONZALOPEZGIL_V151",
            "missing_files": ["Complete 365/366 daily chart observations"],
            "missing_fields": ["collected_periods == expected_periods"],
            "missing_permission": "None; incomplete civil-year coverage",
        },
        "youtube_zw_2018_incomplete_weeks": {
            "count_cells": blocker_cat_counts["youtube_incomplete_weeks"],
            "count_positions": sum(
                r["positions"]
                for r in cell_ledger_rows
                if r["blocker_category"] == "youtube_incomplete_weeks"
            ),
            "reason": (
                "ZW/2018 ZENODO_23645386_YOUTUBE covers only 35/52 weeks (2018-05-03..2018-12-27)"
            ),
            "missing_files": ["Weeks 1..17 (2018-01-01..2018-04-26) YouTube chart captures"],
            "missing_fields": ["collected_periods == 52"],
            "missing_permission": "None; partial-year weekly series",
        },
        "ipf_si_period_binding_documentary_inference": {
            "count_cells": blocker_cat_counts["ipf_documentary_inference_period_binding"],
            "count_positions": sum(
                r["positions"]
                for r in cell_ledger_rows
                if r["blocker_category"] == "ipf_documentary_inference_period_binding"
            ),
            "reason": (
                "IPF SI/2018..2025 PDF tables omit inline calendar dates; binding relies on "
                "AI documentary inference without human adjudication"
            ),
            "missing_files": ["Human-adjudicated IPF SI period-binding proof"],
            "missing_fields": ["explicit inline table calendar bounds", "scientific_approval"],
            "missing_permission": (
                "Human period-binding adjudication required before core promotion"
            ),
        },
        "offline_r3_pending_or_missing_clean_candidate": {
            "count_distinct_tracks": offline_pending + offline_no_candidate,
            "count_pending_review": offline_pending,
            "count_no_clean_candidate": offline_no_candidate,
            "reason": (
                "Candidates either failed strict v3-strict/source_chain/v6 checks or lacked a "
                "clean non-LETRAS/non-quarantined local lyric candidate"
            ),
            "missing_files": ["Verified clean cached/sourced lyric text for pending/missing items"],
            "missing_fields": ["automated_overall == passed"],
            "missing_permission": "LETRAS suspended & quarantined hashes excluded",
        },
        "vertex_missing_rights_and_adjudication": {
            "count_positions": len(rows),
            "count_distinct_tracks": len(distinct_cids),
            "reason": (
                "Fail-closed ClassificationGate: no item-level rights_grants "
                "or ClassificationAdjudication"
            ),
            "missing_files": [],
            "missing_fields": _pg_gate_missing_fields(pg_bundle),
            "missing_permission": (
                "Explicit item-level rights_grants + ClassificationAdjudication required"
            ),
        },
    }

    receipt_paths = {
        "manifest_json": str((out / "manifest.json").resolve()),
        "checkpoint_md": str((out / "CHECKPOINT.md").resolve()),
        "sha256sums_txt": str((out / "SHA256SUMS.txt").resolve()),
        "cell_coverage_ledger_csv": str(cell_csv_path.resolve()),
        "candidate_audit_ledger_jsonl": str(cand_ledger_path.resolve()),
        "staging_r3_evaluation_receipts_jsonl": str(staging_receipt_path.resolve()),
    }

    manifest = {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "batch_id": batch_id,
        "generated_at_utc": utc_now_iso(),
        "network_calls_made": 0,
        "dispatch_allowed": False,
        "vertex_calls_made": 0,
        "cost_usd": 0.0,
        "institutional_context_only": INSTITUTIONAL_CONTEXT_REF,
        "positions_admitted": 0,
        "distinct_tracks": 0,
        "lyrics_reused": 0,
        "lyrics_newly_imported": 0,
        "lyrics_validated": 0,
        "vertex_ready": 0,
        "quarantined_hits": quar_hits,
        "suspended_source_hits": susp_hits,
        "year_2026_positions_in_batch": 0,
        "tophit_ru_2025_rows": ru2025_rows,
        "stratum_audit_counts": {
            "provisional_positions_audited": len(rows),
            "provisional_observed_periods_positions": status_counts["PROVISIONAL_OBSERVED_PERIODS"],
            "ipf_binding_review_positions": status_counts[
                "PROVISIONAL_SOURCE_PERIOD_BINDING_REVIEW_REQUIRED"
            ],
            "distinct_cells_audited": len(b4_cells),
            "distinct_countries_audited": len(countries),
            "distinct_candidates_audited": len(distinct_cids),
            "candidate_id_prefixes": dict(sorted(prefix_counts.items())),
            "overlap_with_calendar_eligible_cells": overlap_ce,
            "overlap_with_2026_cells": overlap_2026,
            "overlap_with_overlay_v2_cells": overlap_overlay,
            "v5_complete_local_proof_cells": complete_local_proof_count,
            "cell_blocker_categories": dict(sorted(blocker_cat_counts.items())),
            "provenance_jsonl_hits": prov_hits,
            "offline_r3_evaluated_candidates": offline_passed + offline_pending,
            "offline_r3_passed_candidates": offline_passed,
            "offline_r3_reextracted_genius_passed": reextracted_genius_passed,
            "offline_r3_pending_candidates": offline_pending,
            "offline_r3_no_clean_candidate": offline_no_candidate,
        },
        "zero_count_explanations": _zero_count_explanations_template(
            "Batch 4 (2018-2025 provisional & IPF stratum)"
        ),
        "blocked_by_reason": blocked_by_reason,
        "canonical_inputs_sha256_pre_run": pre_digests,
        "canonical_inputs_sha256_post_run": post_digests,
        "receipt_paths": receipt_paths,
        "concrete_next_action": (
            "Keep all 127 provisional/IPF cells (9,416 positions) outside CALENDAR_ELIGIBLE core "
            "until human IPF period-binding adjudication (SI/2018..2025) or primary "
            "full-year/full-depth (>=200/day) source proofs are supplied; "
            "proceed to M5 reconciliation with this stratum isolated."
        ),
    }
    _write_json(out / "manifest.json", manifest)

    b4_shortfall = blocker_cat_counts["spotify_daily_depth_shortfall_lt200"]
    b4_missing_days = blocker_cat_counts["spotify_missing_calendar_days"]
    b4_yt_weeks = blocker_cat_counts["youtube_incomplete_weeks"]
    b4_ipf = blocker_cat_counts["ipf_documentary_inference_period_binding"]
    checkpoint_lines: list[str] = [
        f"# CHECKPOINT — {batch_id}",
        "",
        f"- **Generated (UTC)**: `{manifest['generated_at_utc']}`",
        "- **Mode**: `read_only_stratum_audit`",
        (
            "- **Network calls**: `0` | **Vertex calls**: `0` | **Cost USD**: `0.0` "
            "| **Dispatch allowed**: `false`"
        ),
        "",
        "## Separated Counts (R5)",
        (
            f"- `positions_admitted` (core): `0` (`provisional_positions_audited`: `{len(rows)}` "
            f"= `{status_counts['PROVISIONAL_OBSERVED_PERIODS']}` `PROVISIONAL_OBSERVED_PERIODS` "
            f"+ `{status_counts['PROVISIONAL_SOURCE_PERIOD_BINDING_REVIEW_REQUIRED']}` `IPF`)"
        ),
        (
            f"- `distinct_tracks` (core): `0` (`distinct_candidates_audited`: "
            f"`{len(distinct_cids)}` across `{len(b4_cells)}` cells / `{len(countries)}` countries)"
        ),
        (
            "- `lyrics_reused` (core): `0` | `lyrics_newly_imported` (core): `0` "
            "| `lyrics_validated` (core): `0`"
        ),
        (
            "- `offline_r3_passed_candidates` (isolated audit only, NOT core import): "
            f"`{offline_passed}` (`{reextracted_genius_passed}` offline Genius re-extracted; "
            f"`{offline_pending}` pending; `{offline_no_candidate}` missing clean candidate)"
        ),
        (
            f"- `quarantined_hits`: `{quar_hits}` | `suspended_source_hits`: `{susp_hits}` "
            "| `vertex_ready`: `0`"
        ),
        "",
        "## Decisions Made",
        (
            "- Verified `0` cell overlap with `CALENDAR_ELIGIBLE`, `year=2026`, "
            "or `overlay_v2.sqlite`."
        ),
        (
            "- Joined `v5/source_coverage.json` and "
            "`ipf-si-calendar-documented-2018-2025-20261115-0002/period-evidence.json`: "
            f"`{b4_shortfall}` depth-shortfall `<200`, `{b4_missing_days}` missing days, "
            f"`{b4_yt_weeks}` `ZW/2018` (`35/52` weeks), `{b4_ipf}` `SI/2018..2025` IPF "
            "documentary inference (`0` local primary full-year proof)."
        ),
        (
            f"- Evaluated all `{len(distinct_cids)}` candidates offline (`v6` + "
            "`verify_source_chain` + `v3-strict` + offline Genius HTML re-extraction) into "
            "`staging/r3_evaluation_receipts.jsonl` without mutating `catalog.sqlite` or PG "
            "`lyric_documents`, strictly excluding `LETRAS` and quarantined hashes/signatures."
        ),
        "",
        "## Blockers",
        f"- `provisional_depth_shortfall_lt200`: `{b4_shortfall}` cells",
        f"- `provisional_missing_calendar_days`: `{b4_missing_days}` cells",
        f"- `youtube_zw_2018_incomplete_weeks`: `{b4_yt_weeks}` cell (`ZW/2018`)",
        f"- `ipf_si_period_binding_documentary_inference`: `{b4_ipf}` cells (`SI/2018..2025`)",
        (
            "- `vertex_missing_rights_and_adjudication`: PG `rights_profiles=0`, "
            "`rights_grants=0`, `classification_adjudication=None`"
        ),
        "",
        "## Exact Receipt Paths",
        *[f"- `{k}`: `{v}`" for k, v in sorted(receipt_paths.items())],
        "",
        "## Concrete Next Executable Action",
        str(manifest["concrete_next_action"]),
        "",
    ]
    (out / "CHECKPOINT.md").write_text("\n".join(checkpoint_lines), encoding="utf-8")
    _emit_sha256sums(out)
    return manifest


def run_batch_05_2026_partial(
    paths: M4AuditPaths,
    evaluator: OfflineCorpusIndex,
    pg_bundle: dict[str, Any],
    pre_digests: dict[str, str],
    *,
    strict_production_counts: bool = True,
) -> dict[str, Any]:
    """Batch 5: 2026 partial-year stratum (strictly segregated from 2018-2025 closed years)."""
    batch_id = BATCH_IDS["5"]
    out = paths.output_root / batch_id
    staging_dir = out / "staging"
    out.mkdir(parents=True, exist_ok=True)
    staging_dir.mkdir(parents=True, exist_ok=True)

    with closing(_ro_sqlite(paths.quota_catalog_path)) as qc:
        rows = qc.execute(
            """
            SELECT country, year, pos, quota, candidate, calendar_status, provider
            FROM positions
            WHERE year = 2026
            ORDER BY country, pos
            """
        ).fetchall()
        y2018_2025_cells = {
            (r[0], int(r[1]))
            for r in qc.execute(
                "SELECT DISTINCT country, year FROM positions WHERE year <= 2025"
            ).fetchall()
        }
        ru2025_rows = int(
            qc.execute(
                "SELECT count(*) FROM positions "
                "WHERE (country='RU' AND year=2025) OR provider='TOPHIT'"
            ).fetchone()[0]
        )

    overlay_2026 = 0
    if paths.overlay_v2_path.is_file():
        with closing(_ro_sqlite(paths.overlay_v2_path)) as ov:
            overlay_2026 = int(
                ov.execute("SELECT count(*) FROM overlay_positions WHERE year = 2026").fetchone()[0]
            )

    b5_cells = sorted({(r[0], int(r[1])) for r in rows})
    overlap_closed = len(set(b5_cells) & y2018_2025_cells)
    if overlap_closed != 0 or overlay_2026 != 0:
        raise ValueError(
            f"Batch 5 overlap violation: closed={overlap_closed}, overlay_2026={overlay_2026}"
        )

    status_counts = Counter(r[5] for r in rows)
    provider_counts = Counter(r[6] for r in rows)
    distinct_cids = sorted({r[4] for r in rows})
    prefix_counts = Counter(cid.split(":", 1)[0] for cid in distinct_cids)
    markets = sorted({r[0] for r in rows})

    if strict_production_counts:
        assert len(rows) == 7742, f"Expected 7742 Batch 5 positions, got {len(rows)}"
        assert status_counts["PARTIAL_YEAR"] == 7373
        assert status_counts["PROVISIONAL_OBSERVED_PERIODS"] == 369
        assert len(markets) == 71, f"Expected 71 markets, got {len(markets)}"
        assert len(distinct_cids) == 5013, f"Expected 5013 candidates, got {len(distinct_cids)}"
        assert prefix_counts == {"SPOTIFY": 5013}

    # Market summary CSV
    market_pos = Counter((r[0], r[5], r[6]) for r in rows)
    market_rows = [
        {
            "country_code": country,
            "year": 2026,
            "positions": cnt,
            "calendar_status": cal_status,
            "provider": provider,
            "closed_year_eligible": False,
        }
        for (country, cal_status, provider), cnt in sorted(market_pos.items())
    ]
    market_csv_path = out / "market_summary.csv"
    with market_csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "country_code",
                "year",
                "positions",
                "calendar_status",
                "provider",
                "closed_year_eligible",
            ],
        )
        writer.writeheader()
        writer.writerows(market_rows)

    eval_map = evaluator.evaluate_candidates(distinct_cids, evaluate_all_versions=False)
    eval_receipts: list[dict[str, Any]] = []
    cand_ledger_rows: list[dict[str, Any]] = []
    offline_passed = 0
    offline_pending = 0
    offline_no_candidate = 0
    reextracted_genius_passed = 0
    quar_hits = 0
    susp_hits = 0
    prov_hits = 0
    vertex_ready = 0

    for cid in distinct_cids:
        rec = eval_map[cid]
        best = rec["best_evaluation"]
        if rec["has_provenance_hit"]:
            prov_hits += 1
        quar_hits += rec["candidate_quarantined_hits"] + (
            1 if rec["provenance_quarantined_hit"] else 0
        )
        susp_hits += rec["candidate_suspended_hits"] + (1 if rec["provenance_suspended_hit"] else 0)
        if rec["gate_eligible"]:
            vertex_ready += 1
        if best is None:
            offline_no_candidate += 1
        else:
            if best["automated_overall"] == "passed":
                offline_passed += 1
                if best["reextracted"] and best["source"] == "GENIUS":
                    reextracted_genius_passed += 1
            else:
                offline_pending += 1
            eval_receipts.append(best)
        cand_ledger_rows.append(
            {
                "candidate_id": cid,
                "has_provenance_hit": rec["has_provenance_hit"],
                "provenance_quarantined_hit": rec["provenance_quarantined_hit"],
                "provenance_suspended_hit": rec["provenance_suspended_hit"],
                "candidate_quarantined_hits": rec["candidate_quarantined_hits"],
                "candidate_suspended_hits": rec["candidate_suspended_hits"],
                "best_source": best["source"] if best else None,
                "best_origin": best["origin"] if best else None,
                "evaluated_sha256": best["evaluated_sha256"] if best else None,
                "reextracted_genius": best["reextracted"] if best else False,
                "automated_overall": best["automated_overall"] if best else "no_clean_candidate",
                "source_chain_status": best["source_chain_status"] if best else None,
                "v6_flags": best["v6_flags"] if best else [],
                "gate_eligible": rec["gate_eligible"],
                "gate_reason": rec["gate_reason"],
            }
        )

    if vertex_ready != 0:
        raise ValueError(
            f"ClassificationGate must fail closed in Batch 5, got vertex_ready={vertex_ready}"
        )

    staging_receipt_path = staging_dir / "r3_evaluation_receipts.jsonl"
    cand_ledger_path = out / "candidate_audit_ledger.jsonl"
    _write_jsonl(staging_receipt_path, eval_receipts)
    _write_jsonl(cand_ledger_path, cand_ledger_rows)

    post_digests = canonical_input_digests(paths)
    if post_digests != pre_digests:
        raise ValueError("Canonical input SHA-256 changed during Batch 5 audit!")

    blocked_by_reason = {
        "year_2026_partial_civil_year_isolation": {
            "count_positions": len(rows),
            "count_markets": len(markets),
            "count_partial_year": status_counts["PARTIAL_YEAR"],
            "count_provisional_observed_periods": status_counts["PROVISIONAL_OBSERVED_PERIODS"],
            "reason": (
                "2026 is an incomplete calendar year; R1 forbids counting 2026 positions "
                "toward 2018-2025 closed civil years"
            ),
            "missing_files": ["Full civil-year 2026-01-01..2026-12-31 primary observations"],
            "missing_fields": ["closed_civil_year_2026"],
            "missing_permission": (
                "Partial-year stratum must remain strictly segregated from 2018-2025 core"
            ),
        },
        "offline_r3_pending_or_missing_clean_candidate": {
            "count_distinct_tracks": offline_pending + offline_no_candidate,
            "count_pending_review": offline_pending,
            "count_no_clean_candidate": offline_no_candidate,
            "reason": (
                "2026 tracks either failed strict v3-strict/source_chain/v6 checks or lacked a "
                "clean non-LETRAS/non-quarantined local lyric candidate"
            ),
            "missing_files": ["Verified clean cached/sourced lyric text for pending/missing items"],
            "missing_fields": ["automated_overall == passed"],
            "missing_permission": "LETRAS suspended & quarantined hashes excluded",
        },
        "vertex_missing_rights_and_adjudication": {
            "count_positions": len(rows),
            "count_distinct_tracks": len(distinct_cids),
            "reason": (
                "Fail-closed ClassificationGate: no item-level rights_grants "
                "or ClassificationAdjudication"
            ),
            "missing_files": [],
            "missing_fields": _pg_gate_missing_fields(pg_bundle),
            "missing_permission": (
                "Explicit item-level rights_grants + ClassificationAdjudication required"
            ),
        },
    }

    receipt_paths = {
        "manifest_json": str((out / "manifest.json").resolve()),
        "checkpoint_md": str((out / "CHECKPOINT.md").resolve()),
        "sha256sums_txt": str((out / "SHA256SUMS.txt").resolve()),
        "market_summary_csv": str(market_csv_path.resolve()),
        "candidate_audit_ledger_jsonl": str(cand_ledger_path.resolve()),
        "staging_r3_evaluation_receipts_jsonl": str(staging_receipt_path.resolve()),
    }

    manifest = {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "batch_id": batch_id,
        "generated_at_utc": utc_now_iso(),
        "network_calls_made": 0,
        "dispatch_allowed": False,
        "vertex_calls_made": 0,
        "cost_usd": 0.0,
        "institutional_context_only": INSTITUTIONAL_CONTEXT_REF,
        "positions_admitted": 0,
        "distinct_tracks": 0,
        "lyrics_reused": 0,
        "lyrics_newly_imported": 0,
        "lyrics_validated": 0,
        "vertex_ready": 0,
        "quarantined_hits": quar_hits,
        "suspended_source_hits": susp_hits,
        "year_2026_positions_in_batch": len(rows),
        "tophit_ru_2025_rows": ru2025_rows,
        "stratum_audit_counts": {
            "positions_2026_partial_audited": len(rows),
            "positions_2026_counted_toward_2018_2025": 0,
            "partial_year_positions": status_counts["PARTIAL_YEAR"],
            "provisional_observed_periods_positions": status_counts["PROVISIONAL_OBSERVED_PERIODS"],
            "providers": dict(sorted(provider_counts.items())),
            "distinct_markets": len(markets),
            "distinct_candidates_audited": len(distinct_cids),
            "candidate_id_prefixes": dict(sorted(prefix_counts.items())),
            "overlap_with_2018_2025_cells": overlap_closed,
            "overlap_with_overlay_v2_2026": overlay_2026,
            "provenance_jsonl_hits": prov_hits,
            "offline_r3_evaluated_candidates": offline_passed + offline_pending,
            "offline_r3_passed_candidates": offline_passed,
            "offline_r3_reextracted_genius_passed": reextracted_genius_passed,
            "offline_r3_pending_candidates": offline_pending,
            "offline_r3_no_clean_candidate": offline_no_candidate,
        },
        "zero_count_explanations": _zero_count_explanations_template(
            "Batch 5 (2026 partial-year stratum)"
        ),
        "blocked_by_reason": blocked_by_reason,
        "canonical_inputs_sha256_pre_run": pre_digests,
        "canonical_inputs_sha256_post_run": post_digests,
        "receipt_paths": receipt_paths,
        "concrete_next_action": (
            "Preserve all 7,742 year=2026 positions strictly segregated from 2018-2025 closed "
            "civil years; await end-of-2026 full-calendar coverage before any annual "
            "certification, and await PG rights_grants + ClassificationAdjudication before "
            "any Vertex preparation."
        ),
    }
    _write_json(out / "manifest.json", manifest)

    checkpoint_lines: list[str] = [
        f"# CHECKPOINT — {batch_id}",
        "",
        f"- **Generated (UTC)**: `{manifest['generated_at_utc']}`",
        "- **Mode**: `read_only_stratum_audit`",
        (
            "- **Network calls**: `0` | **Vertex calls**: `0` | **Cost USD**: `0.0` "
            "| **Dispatch allowed**: `false`"
        ),
        "",
        "## Separated Counts (R5)",
        (
            f"- `positions_admitted` (core `2018-2025`): `0` (`year_2026_positions_in_batch`: "
            f"`{len(rows)}` = `{status_counts['PARTIAL_YEAR']}` `PARTIAL_YEAR` + "
            f"`{status_counts['PROVISIONAL_OBSERVED_PERIODS']}` `PROVISIONAL_OBSERVED_PERIODS` "
            f"across `{len(markets)}` markets; `0` counted toward `2018-2025`)"
        ),
        (
            f"- `distinct_tracks` (core): `0` (`distinct_candidates_audited`: "
            f"`{len(distinct_cids)}` `SPOTIFY:` tracks)"
        ),
        (
            "- `lyrics_reused` (core): `0` | `lyrics_newly_imported` (core): `0` "
            "| `lyrics_validated` (core): `0`"
        ),
        (
            "- `offline_r3_passed_candidates` (isolated audit only, NOT core import): "
            f"`{offline_passed}` (`{reextracted_genius_passed}` offline Genius re-extracted; "
            f"`{offline_pending}` pending; `{offline_no_candidate}` missing clean candidate)"
        ),
        (
            f"- `quarantined_hits`: `{quar_hits}` | `suspended_source_hits`: `{susp_hits}` "
            "| `vertex_ready`: `0`"
        ),
        "",
        "## Decisions Made",
        "- Confirmed `0` position/cell overlap with `2018-2025` or `overlay_v2.sqlite`.",
        (
            f"- Cross-checked all `{len(distinct_cids)}` candidates against "
            "`historical-spotify-lyrics.jsonl`, PG `55433` (`43eebd...` + other runs), "
            "`config/final_pipeline.json` stores, `catalog.sqlite`, and "
            "`lyrics_identity_quarantine.json` (`LETRAS` & quarantined excluded)."
        ),
        (
            "- Evaluated candidates offline (`v6` + `verify_source_chain` + `v3-strict` + "
            "offline Genius HTML re-extraction) into `staging/r3_evaluation_receipts.jsonl` "
            "without mutating `catalog.sqlite` or PG `lyric_documents`."
        ),
        "",
        "## Blockers",
        (
            f"- `year_2026_partial_civil_year_isolation`: `{len(rows)}` positions "
            f"across `{len(markets)}` markets"
        ),
        (
            "- `offline_r3_pending_or_missing_clean_candidate`: "
            f"`{offline_pending + offline_no_candidate}` tracks "
            f"(`{offline_pending}` pending + `{offline_no_candidate}` missing clean candidate)"
        ),
        (
            "- `vertex_missing_rights_and_adjudication`: PG `rights_profiles=0`, "
            "`rights_grants=0`, `classification_adjudication=None`"
        ),
        "",
        "## Exact Receipt Paths",
        *[f"- `{k}`: `{v}`" for k, v in sorted(receipt_paths.items())],
        "",
        "## Concrete Next Executable Action",
        str(manifest["concrete_next_action"]),
        "",
    ]
    (out / "CHECKPOINT.md").write_text("\n".join(checkpoint_lines), encoding="utf-8")
    _emit_sha256sums(out)
    return manifest


def _scan_local_isrc_hits(
    paths: M4AuditPaths, pending_isrcs: Sequence[str], pg_bundle: dict[str, Any]
) -> dict[str, Any]:
    """Verify locally (0 HTTP calls) that pending TopHit ISRCs have 0 hits across caches/DBs."""
    variants: set[str] = set()
    for isrc in pending_isrcs:
        clean = isrc.replace("-", "").strip().upper()
        variants.add(clean)
        if len(clean) == 12:
            variants.add(f"{clean[:2]}-{clean[2:5]}-{clean[5:7]}-{clean[7:]}")

    cache_hits = 0
    if paths.mb_cache_dir.is_dir():
        for fpath in paths.mb_cache_dir.rglob("*.json"):
            text = fpath.read_text(encoding="utf-8", errors="ignore").upper()
            if any(v in text for v in variants):
                cache_hits += 1

    import_hits = 0
    for imp_dir in sorted(
        paths.mb_import_glob_parent.glob("musicbrainz-recording-metadata-import-20261125-*")
    ):
        if not imp_dir.is_dir():
            continue
        for fpath in imp_dir.rglob("*"):
            if not fpath.is_file():
                continue
            if fpath.suffix in {".json", ".jsonl", ".md"}:
                text = fpath.read_text(encoding="utf-8", errors="ignore").upper()
                if any(v in text for v in variants):
                    import_hits += 1
            elif fpath.suffix == ".sqlite":
                with closing(_ro_sqlite(fpath)) as dconn:
                    tables = [
                        r[0]
                        for r in dconn.execute(
                            "SELECT name FROM sqlite_master WHERE type='table'"
                        ).fetchall()
                    ]
                    for tbl in tables:
                        cols = [r[1] for r in dconn.execute(f"PRAGMA table_info({tbl})").fetchall()]
                        if any("isrc" in c.lower() for c in cols):
                            for row in dconn.execute(f"SELECT * FROM {tbl}").fetchall():
                                joined = " ".join(str(x or "") for x in row).upper()
                                if any(v in joined for v in variants):
                                    import_hits += 1

    probe_hits = 0
    if paths.mb_probe_json_path.is_file():
        ptext = paths.mb_probe_json_path.read_text(encoding="utf-8", errors="ignore").upper()
        if any(v in ptext for v in variants):
            probe_hits += 1

    rev_hits = 0
    rev_counts: dict[str, int] = {}
    if paths.revision_registry_db_path.is_file():
        with closing(_ro_sqlite(paths.revision_registry_db_path)) as rconn:
            for tbl in (
                "recordings",
                "textual_editions",
                "edition_recording_links",
                "platform_identity_claims",
            ):
                rev_counts[tbl] = int(rconn.execute(f"SELECT count(*) FROM {tbl}").fetchone()[0])
            if variants:
                ph = ",".join("?" for _ in variants)
                rev_hits = int(
                    rconn.execute(
                        "SELECT count(*) FROM platform_identity_claims "
                        f"WHERE upper(coalesce(isrc,'')) IN ({ph})",
                        sorted(variants),
                    ).fetchone()[0]
                )

    mgd_hits = 0
    if paths.mgd_db_path.is_file():
        with closing(_ro_sqlite(paths.mgd_db_path)) as mconn:
            mgd_tables = {
                r[0]
                for r in mconn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            if "external_id_claims" in mgd_tables and variants:
                ph = ",".join("?" for _ in variants)
                sorted_vars = sorted(variants)
                mgd_hits = int(
                    mconn.execute(
                        "SELECT count(*) FROM external_id_claims "
                        f"WHERE upper(coalesce(raw_value,'')) IN ({ph}) "
                        f"OR upper(coalesce(normalized_value,'')) IN ({ph})",
                        sorted_vars + sorted_vars,
                    ).fetchone()[0]
                )

    return {
        "pending_isrc_count": len(pending_isrcs),
        "mb_cache_dir_hits": cache_hits,
        "mb_import_dirs_hits": import_hits,
        "mb_probe_json_hits": probe_hits,
        "revision_registry_hits": rev_hits,
        "revision_registry_counts": rev_counts,
        "mgd_sqlite_hits": mgd_hits,
        "pg_55433_hits": pg_bundle.get("pending_isrc_hits") or {},
        "total_local_hits": (
            cache_hits
            + import_hits
            + probe_hits
            + rev_hits
            + mgd_hits
            + sum((pg_bundle.get("pending_isrc_hits") or {}).values())
        ),
    }


def run_batch_06_tophit_supplemental(
    paths: M4AuditPaths,
    pg_bundle: dict[str, Any],
    pre_digests: dict[str, str],
    *,
    strict_production_counts: bool = True,
) -> dict[str, Any]:
    """Batch 6: TopHit RU/2025 & supplemental strata audit (0 core transfer)."""
    batch_id = BATCH_IDS["6"]
    out = paths.output_root / batch_id
    out.mkdir(parents=True, exist_ok=True)

    # 1. Confirm 0 RU/2025, TOPHIT, SUPP: in core catalogs
    with closing(_ro_sqlite(paths.quota_catalog_path)) as qc:
        qc_ru2025 = int(
            qc.execute(
                "SELECT count(*) FROM positions WHERE country='RU' AND year=2025"
            ).fetchone()[0]
        )
        qc_tophit = int(
            qc.execute(
                "SELECT count(*) FROM positions WHERE provider LIKE '%TOPHIT%' "
                "OR candidate LIKE 'TOPHIT:%' OR candidate LIKE 'SUPP:%'"
            ).fetchone()[0]
        )
    with closing(_ro_sqlite(paths.catalog_db_path)) as cat:
        cat_tophit = int(
            cat.execute(
                "SELECT count(*) FROM songs WHERE id LIKE 'TOPHIT:%' OR id LIKE 'SUPP:%'"
            ).fetchone()[0]
        )
        cat_ru2025 = int(
            cat.execute(
                "SELECT count(*) FROM memberships WHERE country='RU' AND period LIKE '2025%'"
            ).fetchone()[0]
        )
    if qc_ru2025 != 0 or qc_tophit != 0 or cat_tophit != 0 or cat_ru2025 != 0:
        raise ValueError(
            f"Unexpected core contamination: qc_ru2025={qc_ru2025}, qc_tophit={qc_tophit}, "
            f"cat_tophit={cat_tophit}, cat_ru2025={cat_ru2025}"
        )

    # 2. Verify v42 supplemental catalog holds TOPHIT_TOP_ALL_INTERNET_HITS_RU_2025 (200 rows)
    with closing(_ro_sqlite(paths.supplemental_v42_db_path)) as sup:
        v42_total_series = int(
            sup.execute("SELECT count(*) FROM supplemental_series").fetchone()[0]
        )
        v42_total_memberships = int(
            sup.execute("SELECT count(*) FROM supplemental_memberships").fetchone()[0]
        )
        tophit_internet_rows = int(
            sup.execute(
                "SELECT count(*) FROM supplemental_memberships "
                "WHERE series_id = 'TOPHIT_TOP_ALL_INTERNET_HITS_RU_2025'"
            ).fetchone()[0]
        )
        promusica_v42_series = int(
            sup.execute(
                "SELECT count(*) FROM supplemental_series WHERE provider_code LIKE '%PROMUSICA%'"
            ).fetchone()[0]
        )

    # 3. Parse TopHit crosswalk.csv + followup manifest
    crosswalk_rows: list[dict[str, Any]] = []
    with paths.tophit_crosswalk_csv_path.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            crosswalk_rows.append(dict(row))

    res_counts = Counter(r["resolution_status"] for r in crosswalk_rows)
    confirmed_mbids = [
        r
        for r in crosswalk_rows
        if r["resolution_status"] == "EXACT_ISRC_TO_UNIQUE_MUSICBRAINZ_MBID"
    ]
    pending_isrc_rows = [
        r
        for r in crosswalk_rows
        if r["resolution_status"]
        in {"ISRC_LOOKUP_BLOCKED_503", "ISRC_LOOKUP_NOT_ATTEMPTED_AFTER_503"}
    ]
    pending_isrcs = [r["publisher_isrc"] for r in pending_isrc_rows if r.get("publisher_isrc")]
    yt_exact_count = res_counts["EXACT_YOUTUBE_VIDEO_ID_TITLE_ARTIST_CROSSWALK"]
    yt_ambig_count = res_counts["SHARED_VIDEO_ID_METADATA_VARIANT_REVIEW"]
    idless_count = res_counts["NO_EXACT_LOCAL_VIDEO_OR_MBID_CROSSWALK"]

    followup_manifest = json.loads(paths.tophit_followup_manifest_path.read_text(encoding="utf-8"))
    local_isrc_audit = _scan_local_isrc_hits(paths, pending_isrcs, pg_bundle)
    if local_isrc_audit["total_local_hits"] != 0:
        raise ValueError(f"Expected 0 local hits for 14 pending ISRCs, got {local_isrc_audit}")

    # 4. Radio supplemental.sqlite
    with closing(_ro_sqlite(paths.radio_supplemental_db_path)) as rconn:
        radio_rows = rconn.execute(
            "SELECT provider, exact_calendar, v10_slot_empty, numerically_in_quota, "
            "eligible_for_core, count(*) "
            "FROM supplemental GROUP BY provider, exact_calendar, v10_slot_empty, "
            "numerically_in_quota, eligible_for_core"
        ).fetchall()
    radio_total = sum(int(r[5]) for r in radio_rows)
    radio_by_provider: Counter[str] = Counter()
    radio_exact_calendar = 0
    radio_in_empty_core = 0
    radio_eligible_core = 0
    for prov, ex_cal, empty_slot, num_in_quota, elig, cnt in radio_rows:
        radio_by_provider[prov] += cnt
        if ex_cal:
            radio_exact_calendar += cnt
            if empty_slot and num_in_quota:
                radio_in_empty_core += cnt
        if elig:
            radio_eligible_core += cnt
    radio_manifest = json.loads(paths.radio_supplemental_manifest_path.read_text(encoding="utf-8"))

    # 5. Pro-Música BR 2024 & 2025
    br2024_manifest = json.loads(
        (paths.promusica_br2024_dir / "MANIFEST.json").read_text(encoding="utf-8")
    )
    br2025_manifest = json.loads(
        (paths.promusica_br2025_dir / "MANIFEST.json").read_text(encoding="utf-8")
    )
    br2024_count = int(br2024_manifest["counts"]["supplemental_review_rank_rows_observed"])
    br2025_count = int(br2025_manifest["counts"]["supplemental_review_rank_rows_observed"])

    # 6. Free-slot provider series inventory
    free_slot_rows: list[dict[str, Any]] = []
    with paths.free_slot_inventory_csv_path.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            free_slot_rows.append(dict(row))
    gross_free_slot_positions = sum(int(r["unfilled_v10_positions"]) for r in free_slot_rows)
    distinct_free_cells: dict[tuple[str, int], int] = {}
    for r in free_slot_rows:
        distinct_free_cells[(r["country_code"], int(r["civil_year"]))] = int(
            r["unfilled_v10_positions"]
        )
    dedup_free_slot_positions = sum(distinct_free_cells.values())
    free_slot_by_provider = Counter(r["provider_code"] for r in free_slot_rows)

    if strict_production_counts:
        assert tophit_internet_rows == 200
        assert len(crosswalk_rows) == 200
        assert len(confirmed_mbids) == 1
        assert confirmed_mbids[0]["publisher_isrc"].replace("-", "") == "FR59R1738523"
        assert (
            confirmed_mbids[0]["musicbrainz_recording_mbid"]
            == "5327be86-07ef-4907-87f1-e1726fe9e1c3"
        )
        assert len(pending_isrcs) == 14
        assert yt_exact_count == 34
        assert yt_ambig_count == 6
        assert idless_count == 145
        assert radio_total == 719
        assert radio_by_provider == {"HDU_1PLAYED": 640, "CHARTMETRIC": 79}
        assert radio_exact_calendar == 200
        assert radio_in_empty_core == 82
        assert radio_eligible_core == 0
        assert br2024_count == 50 and br2025_count == 50
        assert promusica_v42_series == 0
        assert len(free_slot_rows) == 64
        assert len(distinct_free_cells) == 52
        assert gross_free_slot_positions == 14903

    tophit_ledger_path = out / "tophit_ru2025_crosswalk_ledger.jsonl"
    _write_jsonl(
        tophit_ledger_path,
        [
            {
                "market_code": r["market_code"],
                "reporting_year": int(r["reporting_year"]),
                "source_rank": int(r["source_rank"]),
                "tophit_native_id": r["tophit_native_id"],
                "title": r["tophit_title"],
                "artist_credit": r["tophit_artist_credit"],
                "publisher_isrc": r["publisher_isrc"] or None,
                "musicbrainz_lookup_state": r["musicbrainz_lookup_state"],
                "musicbrainz_recording_mbid": r["musicbrainz_recording_mbid"] or None,
                "youtube_video_id": r["youtube_video_id"] or None,
                "youtube_native_map_candidate_id": r["youtube_native_map_candidate_id"] or None,
                "resolution_status": r["resolution_status"],
                "versioning_assessment": r["versioning_assessment"],
                "canonical_recording_uuid_assigned": bool(r["canonical_recording_uuid"]),
            }
            for r in crosswalk_rows
        ],
    )

    summary_json_path = out / "supplemental_strata_summary.json"
    summary_payload = {
        "core_contamination_check": {
            "quota_catalog_ru_2025_rows": qc_ru2025,
            "quota_catalog_tophit_or_supp_rows": qc_tophit,
            "catalog_sqlite_tophit_or_supp_songs": cat_tophit,
            "catalog_sqlite_ru_2025_memberships": cat_ru2025,
        },
        "tophit_ru_2025": {
            "v42_supplemental_series_total": v42_total_series,
            "v42_supplemental_memberships_total": v42_total_memberships,
            "v42_tophit_internet_ru_2025_rows": tophit_internet_rows,
            "crosswalk_rows": len(crosswalk_rows),
            "resolution_status_counts": dict(sorted(res_counts.items())),
            "confirmed_mbid_rows": [
                {
                    "rank": int(r["source_rank"]),
                    "tophit_native_id": r["tophit_native_id"],
                    "publisher_isrc": r["publisher_isrc"],
                    "musicbrainz_recording_mbid": r["musicbrainz_recording_mbid"],
                }
                for r in confirmed_mbids
            ],
            "followup_stop_reason": followup_manifest.get("stop_reason"),
            "pending_isrcs": pending_isrcs,
            "local_isrc_reverification": local_isrc_audit,
        },
        "radio_supplemental": {
            "total_rows": radio_total,
            "by_provider": dict(sorted(radio_by_provider.items())),
            "exact_calendar_rows": radio_exact_calendar,
            "exact_calendar_in_empty_core_slots": radio_in_empty_core,
            "eligible_for_core": radio_eligible_core,
            "core_delta": int(radio_manifest.get("core_delta", 0)),
        },
        "promusica_br": {
            "br_2024_observed_rows": br2024_count,
            "br_2025_observed_rows": br2025_count,
            "v42_canonical_supplemental_series": promusica_v42_series,
            "core_positions_new": 0,
        },
        "free_slot_provider_series_inventory": {
            "series_count": len(free_slot_rows),
            "distinct_cells": len(distinct_free_cells),
            "gross_unfilled_positions_sum": gross_free_slot_positions,
            "deduplicated_unfilled_positions": dedup_free_slot_positions,
            "by_provider": dict(sorted(free_slot_by_provider.items())),
        },
    }
    _write_json(summary_json_path, summary_payload)

    post_digests = canonical_input_digests(paths)
    if post_digests != pre_digests:
        raise ValueError("Canonical input SHA-256 changed during Batch 6 audit!")

    blocked_by_reason = {
        "tophit_composite_methodology_and_no_core_transfer": {
            "count_positions": tophit_internet_rows,
            "reason": (
                "TopHit All Internet Hits RU/2025 uses undisclosed composite weighting across "
                "airs, YouTube, and Spotify; R1 forbids automatic core transfer"
            ),
            "missing_files": [],
            "missing_fields": ["disclosed core-compatible single-platform methodology"],
            "missing_permission": (
                "Core selection policy restricts core to Spotify/YouTube methodology"
            ),
        },
        "tophit_pending_isrc_musicbrainz_503_and_no_local_cache": {
            "count_tracks": len(pending_isrcs),
            "pending_isrcs": pending_isrcs,
            "reason": (
                "MusicBrainz lookup stopped on HTTP 503 at rank #188 (FR10S1961856); 0 local "
                "hits across caches, revision-registry, mgd, catalog, quota_catalog, and PG 55433"
            ),
            "missing_files": ["Successful offline/cached MusicBrainz ISRC recording responses"],
            "missing_fields": ["musicbrainz_recording_mbid", "canonical_recording_uuid"],
            "missing_permission": "Zero live MusicBrainz HTTP calls permitted during offline audit",
        },
        "tophit_youtube_video_crosswalk_missing_recording_bridge": {
            "count_tracks": yt_exact_count + yt_ambig_count,
            "count_exact_yt_crosswalk": yt_exact_count,
            "count_ambiguous_video_links": yt_ambig_count,
            "reason": (
                "YOUTUBE_METADATA media-item crosswalks are not canonical recording UUIDs "
                "or verified editions"
            ),
            "missing_files": [],
            "missing_fields": ["revision_registry.recordings bridge", "canonical_recording_uuid"],
            "missing_permission": "Video references cannot prove recording edition",
        },
        "tophit_missing_isrc_and_video_map": {
            "count_tracks": idless_count,
            "reason": (
                "Rows carry neither publisher ISRC nor local YouTube native-identity-map match"
            ),
            "missing_files": [],
            "missing_fields": ["publisher_isrc", "youtube_native_map_candidate_id"],
            "missing_permission": "None",
        },
        "radio_supplemental_non_core_repertoire": {
            "count_positions": radio_total,
            "reason": (
                "HDU_1PLAYED (640) and CHARTMETRIC (79) radio series are separate non-core "
                "strata (0 eligible_for_core)"
            ),
            "missing_files": [],
            "missing_fields": ["core streaming platform methodology"],
            "missing_permission": "Radio repertoire excluded from core streaming corpus",
        },
        "promusica_bmat_aggregate_weights_and_ids_missing": {
            "count_positions": br2024_count + br2025_count,
            "reason": (
                "Pro-Música/BMAT Top 50 BR/2024 & BR/2025 omit aggregate weights, raw counts, "
                "exact cutoffs, and recording IDs; held review-only (0 in v42)"
            ),
            "missing_files": [],
            "missing_fields": [
                "weights_or_formula",
                "raw_platform_counts",
                "exact_daily_cutoffs",
                "recording_ids",
            ],
            "missing_permission": "Aggregate-series promotion policy unapproved",
        },
        "deferred_free_slot_provider_series": {
            "count_series": len(free_slot_rows),
            "count_distinct_cells": len(distinct_free_cells),
            "reason": (
                "64 provider-specific or unbound-civil-year series across 52 vacant cells "
                "marked DEFERRED_PROVIDER_SPECIFIC_OR_UNBOUND_CIVIL_YEAR"
            ),
            "missing_files": [],
            "missing_fields": ["core-compatible Spotify/YouTube full-year methodology"],
            "missing_permission": "Non-core provider series must stay independent",
        },
        "vertex_missing_rights_and_adjudication": {
            "count_positions": 0,
            "reason": (
                "Fail-closed ClassificationGate: no item-level rights_grants "
                "or ClassificationAdjudication"
            ),
            "missing_files": [],
            "missing_fields": _pg_gate_missing_fields(pg_bundle),
            "missing_permission": (
                "Explicit item-level rights_grants + ClassificationAdjudication required"
            ),
        },
    }

    receipt_paths = {
        "manifest_json": str((out / "manifest.json").resolve()),
        "checkpoint_md": str((out / "CHECKPOINT.md").resolve()),
        "sha256sums_txt": str((out / "SHA256SUMS.txt").resolve()),
        "tophit_ru2025_crosswalk_ledger_jsonl": str(tophit_ledger_path.resolve()),
        "supplemental_strata_summary_json": str(summary_json_path.resolve()),
    }

    manifest = {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "batch_id": batch_id,
        "generated_at_utc": utc_now_iso(),
        "network_calls_made": 0,
        "dispatch_allowed": False,
        "vertex_calls_made": 0,
        "cost_usd": 0.0,
        "institutional_context_only": INSTITUTIONAL_CONTEXT_REF,
        "positions_admitted": 0,
        "distinct_tracks": 0,
        "lyrics_reused": 0,
        "lyrics_newly_imported": 0,
        "lyrics_validated": 0,
        "vertex_ready": 0,
        "quarantined_hits": 0,
        "suspended_source_hits": 0,
        "year_2026_positions_in_batch": 0,
        "tophit_ru_2025_rows": tophit_internet_rows,
        "stratum_audit_counts": {
            "tophit_ru_2025_supplemental_rows": tophit_internet_rows,
            "tophit_ru_2025_core_rows": qc_ru2025,
            "tophit_confirmed_mbids": len(confirmed_mbids),
            "tophit_pending_isrcs": len(pending_isrcs),
            "tophit_pending_isrc_local_hits": local_isrc_audit["total_local_hits"],
            "tophit_exact_yt_crosswalks": yt_exact_count,
            "tophit_ambiguous_video_links": yt_ambig_count,
            "tophit_idless_rows": idless_count,
            "radio_supplemental_rows": radio_total,
            "radio_exact_calendar_rows": radio_exact_calendar,
            "radio_in_empty_core_slots": radio_in_empty_core,
            "promusica_br_observed_rows": br2024_count + br2025_count,
            "promusica_br_v42_promoted_series": promusica_v42_series,
            "deferred_free_slot_series_count": len(free_slot_rows),
            "deferred_free_slot_distinct_cells": len(distinct_free_cells),
            "deferred_free_slot_gross_positions": gross_free_slot_positions,
            "deferred_free_slot_deduplicated_positions": dedup_free_slot_positions,
        },
        "zero_count_explanations": _zero_count_explanations_template(
            "Batch 6 (TopHit RU/2025 & supplemental strata)"
        ),
        "blocked_by_reason": blocked_by_reason,
        "canonical_inputs_sha256_pre_run": pre_digests,
        "canonical_inputs_sha256_post_run": post_digests,
        "receipt_paths": receipt_paths,
        "concrete_next_action": (
            "Keep TopHit RU/2025 (200), Radio (719), Pro-Música BR (100 review-only), and the "
            "64 deferred provider series strictly outside core; resume MusicBrainz ISRC lookup "
            "only for the 14 pending TopHit RU/2025 ISRCs once MusicBrainz recovers from HTTP 503."
        ),
    }
    _write_json(out / "manifest.json", manifest)

    checkpoint_lines: list[str] = [
        f"# CHECKPOINT — {batch_id}",
        "",
        f"- **Generated (UTC)**: `{manifest['generated_at_utc']}`",
        "- **Mode**: `read_only_stratum_audit`",
        (
            "- **Network calls**: `0` | **Vertex calls**: `0` | **Cost USD**: `0.0` "
            "| **Dispatch allowed**: `false`"
        ),
        "",
        "## Separated Counts (R5)",
        (
            f"- `positions_admitted` (core): `0` | `tophit_ru_2025_rows` (supplemental only): "
            f"`{tophit_internet_rows}` (`0` in `quota_catalog.sqlite`, `0` in `catalog.sqlite`)"
        ),
        (
            f"- TopHit RU/2025 crosswalk partition (`200`): `{len(confirmed_mbids)}` MBID "
            f"(`FR59R1738523` -> `5327be86-07ef-4907-87f1-e1726fe9e1c3`), `{len(pending_isrcs)}` "
            f"pending ISRCs (`0` local hits), `{yt_exact_count}` exact YT crosswalks, "
            f"`{yt_ambig_count}` ambiguous video links, `{idless_count}` ID-less"
        ),
        (
            f"- Radio supplemental: `{radio_total}` rows (`HDU_1PLAYED="
            f"{radio_by_provider['HDU_1PLAYED']}`, `CHARTMETRIC="
            f"{radio_by_provider['CHARTMETRIC']}`, `{radio_exact_calendar}` exact-calendar, "
            f"`{radio_in_empty_core}` in empty core slots, `0` core delta)"
        ),
        (
            f"- Pro-Música BR: `{br2024_count}` (`BR/2024`) + `{br2025_count}` (`BR/2025`) "
            "review-only (`0` in `v42` supplemental or core)"
        ),
        (
            f"- Deferred free-slot provider series: `{len(free_slot_rows)}` series / "
            f"`{len(distinct_free_cells)}` distinct cells / `{gross_free_slot_positions}` "
            f"gross rows (`{dedup_free_slot_positions}` deduplicated)"
        ),
        "- `vertex_ready`: `0`",
        "",
        "## Decisions Made",
        (
            "- Verified `0` `RU/2025`, `TOPHIT`, or `SUPP:` leakage into "
            "`quota_catalog.sqlite` or `catalog.sqlite`."
        ),
        (
            "- Re-verified locally with `0` HTTP calls across MusicBrainz caches/imports, "
            "`revision-registry.sqlite`, `mgd.sqlite3`, `catalog.sqlite`, `quota_catalog.sqlite`, "
            f"and PG `55433` that all `{len(pending_isrcs)}` pending ISRCs have `0` local hits."
        ),
        "",
        "## Blockers",
        f"- `tophit_pending_isrc_musicbrainz_503_and_no_local_cache`: `{len(pending_isrcs)}` ISRCs",
        f"- `tophit_composite_methodology_and_no_core_transfer`: `{tophit_internet_rows}` rows",
        f"- `radio_supplemental_non_core_repertoire`: `{radio_total}` rows",
        (
            "- `promusica_bmat_aggregate_weights_and_ids_missing`: "
            f"`{br2024_count + br2025_count}` rows"
        ),
        (
            f"- `deferred_free_slot_provider_series`: `{len(free_slot_rows)}` series / "
            f"`{len(distinct_free_cells)}` distinct cells"
        ),
        "",
        "## Exact Receipt Paths",
        *[f"- `{k}`: `{v}`" for k, v in sorted(receipt_paths.items())],
        "",
        "## Concrete Next Executable Action",
        str(manifest["concrete_next_action"]),
        "",
    ]
    (out / "CHECKPOINT.md").write_text("\n".join(checkpoint_lines), encoding="utf-8")
    _emit_sha256sums(out)
    return manifest


def _scan_dot_front_artifacts(outputs_dir: Path) -> list[dict[str, Any]]:
    artifacts: list[dict[str, Any]] = []
    if not outputs_dir.is_dir():
        return artifacts
    for folder in sorted(outputs_dir.iterdir()):
        if not folder.is_dir() or not folder.name.startswith("dot-front-"):
            continue
        manifest_file = next(
            (
                folder / name
                for name in ("MANIFEST.json", "manifest.json")
                if (folder / name).is_file()
            ),
            None,
        )
        summary: dict[str, Any] = {
            "artifact_id": folder.name,
            "path": str(folder.resolve()),
        }
        if manifest_file is not None:
            try:
                mdata = json.loads(manifest_file.read_text(encoding="utf-8"))
                summary["counts"] = mdata.get("counts") or mdata.get("output_counts")
            except Exception:
                summary["counts"] = None
        artifacts.append(summary)
    return artifacts


def _open_cell_blocker_category(
    country: str,
    year: int,
    status: str,
    free_slot_providers: dict[tuple[str, int], list[str]],
    screened_notes: dict[tuple[str, int], str],
) -> tuple[str, str]:
    if status == "POPULATION_UNRESOLVED_OR_UNINHABITED":
        return (
            "uninhabited_or_population_unresolved",
            "Uninhabited or population unresolved territory",
        )
    if (country, year) in screened_notes:
        return ("screened_primary_source_blocked_or_empty", screened_notes[(country, year)])
    if (country, year) in free_slot_providers:
        provs = ",".join(sorted(set(free_slot_providers[(country, year)])))
        return (
            "deferred_provider_specific_series_only",
            f"Only deferred non-core/unbound provider series observed ({provs})",
        )
    if year == 2026:
        return (
            "year_2026_partial_unfilled_cell",
            "Ongoing 2026 partial year without eligible primary series",
        )
    return (
        "no_eligible_primary_annual_source",
        "No eligible full civil-year primary Spotify/YouTube source",
    )


def run_batch_07_open_gaps_yt_crosswalk(
    paths: M4AuditPaths,
    pg_bundle: dict[str, Any],
    pre_digests: dict[str, str],
    *,
    strict_production_counts: bool = True,
) -> dict[str, Any]:
    """Batch 7: 1,555 open cells (80,968 slots), 268 YT crosswalks, v1.0 freeze & R1 gaps."""
    batch_id = BATCH_IDS["7"]
    out = paths.output_root / batch_id
    out.mkdir(parents=True, exist_ok=True)

    # 1. Cross-join allocation.csv vs quota_catalog.sqlite
    allocated_cells: dict[tuple[str, int], int] = {}
    uninhabited_cells: list[tuple[str, int]] = []
    with paths.allocation_csv_path.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            c = row["country_code"]
            y = int(row["year"])
            st = row["status"]
            if st == "ALLOCATED":
                allocated_cells[(c, y)] = int(row["quota"])
            elif st == "POPULATION_UNRESOLVED_OR_UNINHABITED":
                uninhabited_cells.append((c, y))

    with closing(_ro_sqlite(paths.quota_catalog_path)) as qc:
        qc_cells = {
            (r[0], int(r[1])): (int(r[2]), int(r[3]))
            for r in qc.execute(
                "SELECT country, year, COUNT(*), MAX(quota) FROM positions GROUP BY country, year"
            ).fetchall()
        }
        qc_total_positions = int(qc.execute("SELECT count(*) FROM positions").fetchone()[0])
        qc_il2025 = int(
            qc.execute(
                "SELECT count(*) FROM positions WHERE country='IL' AND year=2025"
            ).fetchone()[0]
        )
        qc_ru2025 = int(
            qc.execute(
                "SELECT count(*) FROM positions WHERE country='RU' AND year=2025"
            ).fetchone()[0]
        )

    with closing(_ro_sqlite(paths.catalog_db_path)) as cat:
        cat_il2025 = int(
            cat.execute(
                "SELECT count(*) FROM memberships WHERE country='IL' AND period LIKE '2025%'"
            ).fetchone()[0]
        )
        cat_ru2025 = int(
            cat.execute(
                "SELECT count(*) FROM memberships WHERE country='RU' AND period LIKE '2025%'"
            ).fetchone()[0]
        )

    if qc_il2025 != 0 or qc_ru2025 != 0 or cat_il2025 != 0 or cat_ru2025 != 0:
        raise ValueError(
            f"Unexpected IL/2025 or RU/2025 core promotion: "
            f"qc=({qc_il2025},{qc_ru2025}), cat=({cat_il2025},{cat_ru2025})"
        )

    partial_cells = [k for k, (cnt, q) in qc_cells.items() if cnt != q]
    if partial_cells:
        raise ValueError(
            f"Expected 0 partial cells in quota_catalog.sqlite, got {partial_cells[:5]}"
        )

    unfilled_cells = {k: q for k, q in allocated_cells.items() if k not in qc_cells}
    unfilled_2018_2025 = {k: q for k, q in unfilled_cells.items() if k[1] <= 2025}
    unfilled_2026 = {k: q for k, q in unfilled_cells.items() if k[1] == 2026}

    allocated_ceiling = sum(allocated_cells.values())
    unfilled_slots = sum(unfilled_cells.values())
    unfilled_2018_2025_slots = sum(unfilled_2018_2025.values())
    unfilled_2026_slots = sum(unfilled_2026.values())

    if strict_production_counts:
        assert len(allocated_cells) == 2178
        assert allocated_ceiling == 150000
        assert len(uninhabited_cells) == 72
        assert len(qc_cells) == 623
        assert qc_total_positions == 69032
        assert len(unfilled_cells) == 1555
        assert unfilled_slots == 80968
        assert len(unfilled_2018_2025) == 1384
        assert unfilled_2018_2025_slots == 72044
        assert len(unfilled_2026) == 171
        assert unfilled_2026_slots == 8924

    # 2. Audit 268 YT crosswalk rows
    yt_rows: list[dict[str, Any]] = []
    with paths.yt_268_crosswalk_jsonl_path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                yt_rows.append(json.loads(line))

    yt_by_cell = Counter((r["country"], int(r["year"])) for r in yt_rows)
    yt_with_videos = sum(1 for r in yt_rows if r.get("video_ids"))
    distinct_video_ids = sorted({vid for r in yt_rows for vid in (r.get("video_ids") or [])})
    yt_validated_count = sum(1 for r in yt_rows if r.get("recording_validated"))
    yt_statuses = Counter(r.get("status") for r in yt_rows)

    if strict_production_counts:
        assert len(yt_rows) == 268
        assert yt_by_cell == {("IL", 2025): 68, ("RU", 2025): 200}
        assert yt_with_videos == 256
        assert len(distinct_video_ids) == 258
        assert yt_validated_count == 0

    # 3. Audit v1.0 freeze & screened R1 gap evidence
    v1_audit = json.loads(paths.v1_freeze_audit_json_path.read_text(encoding="utf-8"))
    b03_review = json.loads(paths.batch03_source_review_json_path.read_text(encoding="utf-8"))
    ru2018_audit = json.loads(paths.ru2018_audit_json_path.read_text(encoding="utf-8"))
    probe_audit = json.loads(paths.open_cell_probe_json_path.read_text(encoding="utf-8"))
    dot_fronts = _scan_dot_front_artifacts(paths.project_root / "outputs")

    free_slot_providers: dict[tuple[str, int], list[str]] = {}
    with paths.free_slot_inventory_csv_path.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            free_slot_providers.setdefault(
                (row["country_code"], int(row["civil_year"])), []
            ).append(row["provider_code"])

    screened_notes: dict[tuple[str, int], str] = {
        ("AD", 2020): "batch-03: Kaggle v85 Viral 50 null metric; 0 Top 200 STREAMS",
        ("AD", 2021): "batch-03: Kaggle v85 Viral 50 null metric; 0 Top 200 STREAMS",
        (
            "CN",
            2024,
        ): "batch-03: TME annual module lacks ordinal ranks and exact civil-year coverage",
        (
            "CN",
            2025,
        ): "batch-03: QQ Music Top 10 alphabetical; TME annual lacks full numbered ranks",
        ("RU", 2018): "dot-front-ru2018: Kaggle v151 0/365 days; 0 new quota slots",
        ("CN", 2019): "dot-v10-open-cell-probe: QQ Music event page lacks ranked rows/dates",
        (
            "IN",
            2018,
        ): "dot-v10-open-cell-probe: Apple Music India editorial playlist unranked (99 songs)",
        ("RU", 2024): "dot-v10-open-cell-probe: TopHit annual inaccessible/403; Yandex unranked",
        (
            "IL",
            2025,
        ): "dot-reuso/dot-front-il2025: 68 YT video refs REVIEW_ONLY; reCAPTCHA/edition unverified",
        (
            "RU",
            2025,
        ): (
            "dot-tophit/dot-reuso: 200 TopHit supplemental / YT video refs REVIEW_ONLY; "
            "0 core promotion"
        ),
    }

    open_ledger_rows: list[dict[str, Any]] = []
    blocker_cat_counts: Counter[str] = Counter()
    for (country, year), quota in sorted(unfilled_cells.items()):
        cat_name, detail = _open_cell_blocker_category(
            country, year, "ALLOCATED", free_slot_providers, screened_notes
        )
        blocker_cat_counts[cat_name] += 1
        open_ledger_rows.append(
            {
                "country_code": country,
                "year": year,
                "allocation_status": "ALLOCATED",
                "quota": quota,
                "occupied_positions": 0,
                "unfilled_slots": quota,
                "blocker_category": cat_name,
                "blocker_detail": detail,
            }
        )
    for country, year in sorted(uninhabited_cells):
        cat_name, detail = _open_cell_blocker_category(
            country,
            year,
            "POPULATION_UNRESOLVED_OR_UNINHABITED",
            free_slot_providers,
            screened_notes,
        )
        blocker_cat_counts[cat_name] += 1
        open_ledger_rows.append(
            {
                "country_code": country,
                "year": year,
                "allocation_status": "POPULATION_UNRESOLVED_OR_UNINHABITED",
                "quota": 0,
                "occupied_positions": 0,
                "unfilled_slots": 0,
                "blocker_category": cat_name,
                "blocker_detail": detail,
            }
        )

    open_cells_csv_path = out / "open_cells_ledger.csv"
    with open_cells_csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "country_code",
                "year",
                "allocation_status",
                "quota",
                "occupied_positions",
                "unfilled_slots",
                "blocker_category",
                "blocker_detail",
            ],
        )
        writer.writeheader()
        writer.writerows(open_ledger_rows)

    yt_ledger_path = out / "yt_268_crosswalk_ledger.jsonl"
    _write_jsonl(yt_ledger_path, yt_rows)

    b03_sources: list[dict[str, Any]] = b03_review.get("sources_consulted") or []
    additions_entry: dict[str, Any] = next(
        (s for s in b03_sources if "additions.csv" in str(s.get("source_file", ""))), {}
    )
    ru2018_pf = ru2018_audit.get("coverage_preflight") or {}

    gap_summary_path = out / "screened_gap_blockers_summary.json"
    gap_summary = {
        "allocation_vs_quota_catalog": {
            "allocated_cells_total": len(allocated_cells),
            "allocated_ceiling_total": allocated_ceiling,
            "occupied_cells": len(qc_cells),
            "occupied_slots": qc_total_positions,
            "partial_cells": len(partial_cells),
            "unfilled_allocated_cells": len(unfilled_cells),
            "unfilled_allocated_slots": unfilled_slots,
            "unfilled_2018_2025_cells": len(unfilled_2018_2025),
            "unfilled_2018_2025_slots": unfilled_2018_2025_slots,
            "unfilled_2026_cells": len(unfilled_2026),
            "unfilled_2026_slots": unfilled_2026_slots,
            "uninhabited_or_unresolved_cells": len(uninhabited_cells),
            "open_cell_blocker_categories": dict(sorted(blocker_cat_counts.items())),
        },
        "yt_268_crosswalk": {
            "total_rows": len(yt_rows),
            "by_cell": {f"{c}/{y}": cnt for (c, y), cnt in sorted(yt_by_cell.items())},
            "rows_with_video_refs": yt_with_videos,
            "distinct_video_ids": len(distinct_video_ids),
            "recording_validated_count": yt_validated_count,
            "statuses": dict(sorted(yt_statuses.items())),
            "core_promotion_count": qc_il2025 + qc_ru2025 + cat_il2025 + cat_ru2025,
        },
        "v1_annual_freeze_audit": {
            "source_path": str(paths.v1_freeze_audit_json_path.resolve()),
            "corpus_v1_status": (v1_audit.get("selected_version") or {}).get("corpus_v1_status"),
            "source_catalog_rows": (v1_audit.get("selected_version") or {}).get(
                "source_catalog_rows"
            ),
            "v1_mgd_observations": (v1_audit.get("selected_version") or {}).get(
                "v1_mgd_observations"
            ),
            "annual_top80_selection_rows": (v1_audit.get("annual_top80_20261021") or {}).get(
                "selection_rows"
            ),
            "eligible_import_rows": 0,
            "core_import_rows": (v1_audit.get("active_v10") or {}).get("core_import_rows", 0),
        },
        "referenced_r1_screens": {
            "batch_03_position_source_audit": {
                "path": str(paths.batch03_source_review_json_path.resolve()),
                "additions_csv_rows": additions_entry.get("rows"),
                "additions_csv_surviving_anti_join": additions_entry.get(
                    "exact_country_year_position_anti_join_new_quota_slots"
                ),
                "selected_cells": b03_review.get("selected_cells"),
            },
            "ru2018_spotify_daily_annual": {
                "path": str(paths.ru2018_audit_json_path.resolve()),
                "source_rows_scanned": ru2018_pf.get("source_rows_scanned"),
                "observed_dates": ru2018_pf.get("observed_dates"),
                "expected_dates": ru2018_pf.get("expected_dates"),
            },
            "dot_v10_open_cell_probe": {
                "path": str(paths.open_cell_probe_json_path.resolve()),
                "counts": probe_audit.get("counts"),
                "reviewed_cells": [
                    f"{r.get('country_code')}/{r.get('year')}:{r.get('decision')}"
                    for r in probe_audit.get("source_reviews", [])
                ],
            },
            "dot_front_artifacts_count": len(dot_fronts),
            "dot_front_artifact_ids": [a["artifact_id"] for a in dot_fronts],
        },
    }
    _write_json(gap_summary_path, gap_summary)

    post_digests = canonical_input_digests(paths)
    if post_digests != pre_digests:
        raise ValueError("Canonical input SHA-256 changed during Batch 7 audit!")

    blocked_by_reason = {
        "open_cells_missing_eligible_primary_annual_source": {
            "count_cells": len(unfilled_cells),
            "count_slots": unfilled_slots,
            "count_2018_2025_cells": len(unfilled_2018_2025),
            "count_2018_2025_slots": unfilled_2018_2025_slots,
            "count_2026_cells": len(unfilled_2026),
            "count_2026_slots": unfilled_2026_slots,
            "reason": (
                "Unfilled ALLOCATED cells lack eligible full civil-year primary Spotify/YouTube "
                "source (incl. RU/2018 0/365, AD/2020-2021 Viral 50 null metric, CN/2019-2024-2025 "
                "unranked, IN/2018 playlist, additions.csv 101,247->0)"
            ),
            "missing_files": ["Primary civil-year ranked chart captures for vacant cells"],
            "missing_fields": ["eligible annual rank, market, and Jan 1-Dec 31 coverage"],
            "missing_permission": (
                "R1 forbids filling gaps from incompatible markets/periods/methodologies"
            ),
        },
        "legacy_youtube_video_refs_review_only": {
            "count_rows": len(yt_rows),
            "count_rows_with_video_refs": yt_with_videos,
            "count_distinct_video_ids": len(distinct_video_ids),
            "reason": (
                "268 unoccupied historical YouTube crosswalk rows (IL/2025 68 + RU/2025 200) are "
                "REVIEW_ONLY; video IDs do not prove recording edition or full civil-year rank"
            ),
            "missing_files": [],
            "missing_fields": ["recording_validated=true", "exact annual rank & edition binding"],
            "missing_permission": (
                "R1 forbids treating 256 video refs as recording edition or civil-year proof"
            ),
        },
        "v1_freeze_source_artifacts_only": {
            "count_source_catalog_rows": gap_summary["v1_annual_freeze_audit"][
                "source_catalog_rows"
            ],
            "count_annual_top80_rows": gap_summary["v1_annual_freeze_audit"][
                "annual_top80_selection_rows"
            ],
            "reason": (
                "Frozen v1.0 source catalog (47.43M obs) has no materialized annual rank table; "
                "annual_top80_20261021 uses weekly end-year and lacks native track/edition IDs"
            ),
            "missing_files": [],
            "missing_fields": ["materialized annual rank table", "native track/edition ID"],
            "missing_permission": "Capture-level source grant & PG load pending",
        },
        "uninhabited_or_population_unresolved": {
            "count_cells": len(uninhabited_cells),
            "reason": (
                "8 uninhabited/population-unresolved territories x 9 years "
                "(AQ, BV, GS, HM, IO, SJ, TF, UM)"
            ),
            "missing_files": [],
            "missing_fields": ["resolved population quota"],
            "missing_permission": "Excluded from 150,000-slot ALLOCATED ceiling",
        },
        "vertex_missing_rights_and_adjudication": {
            "count_positions": 0,
            "reason": (
                "Fail-closed ClassificationGate: no item-level rights_grants "
                "or ClassificationAdjudication"
            ),
            "missing_files": [],
            "missing_fields": _pg_gate_missing_fields(pg_bundle),
            "missing_permission": (
                "Explicit item-level rights_grants + ClassificationAdjudication required"
            ),
        },
    }

    receipt_paths = {
        "manifest_json": str((out / "manifest.json").resolve()),
        "checkpoint_md": str((out / "CHECKPOINT.md").resolve()),
        "sha256sums_txt": str((out / "SHA256SUMS.txt").resolve()),
        "open_cells_ledger_csv": str(open_cells_csv_path.resolve()),
        "yt_268_crosswalk_ledger_jsonl": str(yt_ledger_path.resolve()),
        "screened_gap_blockers_summary_json": str(gap_summary_path.resolve()),
        "referenced_batch03_source_review_json": str(
            paths.batch03_source_review_json_path.resolve()
        ),
        "referenced_ru2018_audit_json": str(paths.ru2018_audit_json_path.resolve()),
    }

    manifest = {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "batch_id": batch_id,
        "generated_at_utc": utc_now_iso(),
        "network_calls_made": 0,
        "dispatch_allowed": False,
        "vertex_calls_made": 0,
        "cost_usd": 0.0,
        "institutional_context_only": INSTITUTIONAL_CONTEXT_REF,
        "positions_admitted": 0,
        "distinct_tracks": 0,
        "lyrics_reused": 0,
        "lyrics_newly_imported": 0,
        "lyrics_validated": 0,
        "vertex_ready": 0,
        "quarantined_hits": 0,
        "suspended_source_hits": 0,
        "year_2026_positions_in_batch": 0,
        "tophit_ru_2025_rows": 0,
        "stratum_audit_counts": {
            "allocated_cells_total": len(allocated_cells),
            "allocated_ceiling_total": allocated_ceiling,
            "occupied_cells": len(qc_cells),
            "occupied_slots": qc_total_positions,
            "unfilled_allocated_cells": len(unfilled_cells),
            "unfilled_allocated_slots": unfilled_slots,
            "unfilled_2018_2025_cells": len(unfilled_2018_2025),
            "unfilled_2018_2025_slots": unfilled_2018_2025_slots,
            "unfilled_2026_cells": len(unfilled_2026),
            "unfilled_2026_slots": unfilled_2026_slots,
            "uninhabited_or_unresolved_cells": len(uninhabited_cells),
            "yt_crosswalk_unoccupied_rows": len(yt_rows),
            "yt_crosswalk_rows_with_video_refs": yt_with_videos,
            "yt_crosswalk_distinct_video_ids": len(distinct_video_ids),
            "v1_freeze_source_rows": gap_summary["v1_annual_freeze_audit"]["source_catalog_rows"],
            "v1_freeze_eligible_import_rows": 0,
            "referenced_dot_front_artifacts": len(dot_fronts),
        },
        "zero_count_explanations": _zero_count_explanations_template(
            "Batch 7 (Open gaps, 268 YT crosswalks & v1.0 freeze)"
        ),
        "blocked_by_reason": blocked_by_reason,
        "canonical_inputs_sha256_pre_run": pre_digests,
        "canonical_inputs_sha256_post_run": post_digests,
        "receipt_paths": receipt_paths,
        "concrete_next_action": (
            "Preserve all 1,555 unfilled cells (80,968 slots) and 268 YT crosswalks (256 video "
            "refs) as REVIEW_ONLY until first-party full civil-year ranked chart evidence is "
            "supplied for a vacant cell; do not re-screen already-closed dot-front-* or batch-03 "
            "routes."
        ),
    }
    _write_json(out / "manifest.json", manifest)

    v1_rows = gap_summary["v1_annual_freeze_audit"]["source_catalog_rows"]
    checkpoint_lines = [
        f"# CHECKPOINT — {batch_id}",
        "",
        f"- **Generated (UTC)**: `{manifest['generated_at_utc']}`",
        "- **Mode**: `read_only_stratum_audit`",
        (
            "- **Network calls**: `0` | **Vertex calls**: `0` | **Cost USD**: `0.0` "
            "| **Dispatch allowed**: `false`"
        ),
        "",
        "## Separated Counts (R5)",
        (
            f"- `positions_admitted` (core): `0` | `allocated_ceiling_total`: "
            f"`{allocated_ceiling}` (`{len(allocated_cells)}` `ALLOCATED` cells + "
            f"`{len(uninhabited_cells)}` uninhabited)"
        ),
        (
            f"- `occupied_slots`: `{qc_total_positions}` (`{len(qc_cells)}` full cells, "
            f"`0` partial) | `unfilled_allocated_slots`: `{unfilled_slots}` "
            f"(`{len(unfilled_cells)}` empty cells: `{len(unfilled_2018_2025)}` / "
            f"`{unfilled_2018_2025_slots}` in `2018-2025` + `{len(unfilled_2026)}` / "
            f"`{unfilled_2026_slots}` in `2026`)"
        ),
        (
            f"- `yt_crosswalk_unoccupied_rows`: `{len(yt_rows)}` (`IL/2025`: `68`, "
            f"`RU/2025`: `200`; `{yt_with_videos}` rows with `{len(distinct_video_ids)}` "
            "distinct video IDs, `0` promoted)"
        ),
        (
            f"- `v1_freeze_source_rows`: `{v1_rows}` (`0` eligible) | "
            f"`referenced_dot_front_artifacts`: `{len(dot_fronts)}` + "
            "`batch-03-position-source-audit` + `dot-v10-open-cell-probe`"
        ),
        "- `vertex_ready`: `0`",
        "",
        "## Decisions Made",
        (
            "- Cross-joined `allocation.csv` against `quota_catalog.sqlite` (`?mode=ro`) "
            "confirming exact partition `69,032 + 80,968 = 150,000` (`623 + 1,555 = 2,178`)."
        ),
        (
            f"- Verified `0` promotion of the `{len(yt_rows)}` unoccupied YT crosswalks "
            f"(`{yt_with_videos}` video refs) or `v1.0` freeze (`47.43M` obs / `7,840` "
            "`annual_top80_20261021`) into `quota_catalog.sqlite` or `catalog.sqlite`."
        ),
        (
            "- Linked `outputs/batch-03-position-source-audit-20261126T135646-BRT-v1/"
            "source-review.json` (`additions.csv` `101,247 -> 0`, `AD/2020`, `AD/2021`, `NG/2025`, "
            "`CN/2024`, `CN/2025`) and "
            "`outputs/dot-front-ru2018-spotify-daily-annual-20261126T110947BRT-v1/` "
            "(`RU/2018` `0/365` days)."
        ),
        "",
        "## Blockers",
        (
            f"- `open_cells_missing_eligible_primary_annual_source`: `{len(unfilled_cells)}` cells "
            f"/ `{unfilled_slots}` slots"
        ),
        (
            f"- `legacy_youtube_video_refs_review_only`: `{len(yt_rows)}` rows "
            f"(`{yt_with_videos}` with video refs)"
        ),
        (
            "- `v1_freeze_source_artifacts_only`: `47,434,073` obs + `7,840` "
            "`annual_top80_20261021` (`0` eligible)"
        ),
        f"- `uninhabited_or_population_unresolved`: `{len(uninhabited_cells)}` cells",
        "",
        "## Exact Receipt Paths",
        *[f"- `{k}`: `{v}`" for k, v in sorted(receipt_paths.items())],
        "",
        "## Concrete Next Executable Action",
        str(manifest["concrete_next_action"]),
        "",
    ]
    (out / "CHECKPOINT.md").write_text("\n".join(checkpoint_lines), encoding="utf-8")
    _emit_sha256sums(out)
    return manifest


def run_batch_quarantine_cohort(
    paths: M4AuditPaths,
    evaluator: OfflineCorpusIndex,
    pg_bundle: dict[str, Any],
    pre_digests: dict[str, str],
    *,
    strict_production_counts: bool = True,
) -> dict[str, Any]:
    """Quarantine Cohort: 12 triage hashes (16 PG rows), LETRAS (26,540), & 5 v10 tracks."""
    batch_id = BATCH_IDS["quarantine"]
    out = paths.output_root / batch_id
    staging_dir = out / "staging"
    out.mkdir(parents=True, exist_ok=True)
    staging_dir.mkdir(parents=True, exist_ok=True)

    q_entries = evaluator.quarantine_entries
    q_hashes = evaluator.quarantined_hashes
    suspended = evaluator.suspended_sources
    triage_receipt = json.loads(paths.triage_receipt_path.read_text(encoding="utf-8"))
    defects = triage_receipt.get("defects", [])
    triage_hashes = {d["sha256"].strip().lower(): d for d in defects}

    # Verify all 12 triage hashes & document IDs remain excluded in quarantine JSON
    manifest_doc_to_hash = {
        str(e.lyric_document_id).strip().lower(): e.lyrics_hash.strip().lower()
        for e in q_entries
    }
    missing_from_manifest = [
        d["document_id"]
        for d in defects
        if manifest_doc_to_hash.get(str(d["document_id"]).strip().lower())
        != d["sha256"].strip().lower()
    ]
    if missing_from_manifest:
        raise ValueError(
            f"Human-triage hashes missing from quarantine manifest: {missing_from_manifest}"
        )

    if strict_production_counts:
        assert len(q_entries) == 764
        assert len(q_hashes) == 23
        assert len(triage_hashes) == 12
        assert "LETRAS" in suspended
        if pg_bundle.get("available"):
            assert pg_bundle["letras_document_count"] == 26540
            assert pg_bundle["triage_hash_document_count"] == 16

    # Query quota_catalog.sqlite for the 5 v10 quarantine-affected tracks
    target_cids = [f"SPOTIFY:{tid}" for tid in QUARANTINE_V10_TRACK_IDS]
    pos_by_cid: dict[str, dict[str, Any]] = {
        cid: {"total": 0, "calendar_eligible": 0, "provisional": 0, "year_2026": 0}
        for cid in target_cids
    }
    with closing(_ro_sqlite(paths.quota_catalog_path)) as qc:
        ph = ",".join("?" for _ in target_cids)
        for cid, year, cal_status in qc.execute(
            f"SELECT candidate, year, calendar_status FROM positions WHERE candidate IN ({ph})",
            target_cids,
        ).fetchall():
            rec = pos_by_cid[cid]
            rec["total"] += 1
            if int(year) == 2026:
                rec["year_2026"] += 1
            elif cal_status == "CALENDAR_ELIGIBLE":
                rec["calendar_eligible"] += 1
            else:
                rec["provisional"] += 1

    total_v10_positions = sum(v["total"] for v in pos_by_cid.values())
    if strict_production_counts:
        assert total_v10_positions == 112

    # Ensure no quarantined hash is stored in catalog.sqlite for those 5 tracks
    cat_quar_leaks = 0
    for cid in target_cids:
        cat_entry = evaluator.catalog_songs.get(cid)
        if cat_entry and cat_entry.get("result"):
            cat_sha = (cat_entry["result"].get("text_sha256") or "").strip().lower()
            if cat_sha in q_hashes:
                cat_quar_leaks += 1
    if cat_quar_leaks != 0:
        raise ValueError(
            f"Quarantined hash leaked into catalog.sqlite for {cat_quar_leaks} tracks!"
        )

    # Evaluate all distinct clean candidate versions for the 5 tracks
    eval_map = evaluator.evaluate_candidates(target_cids, evaluate_all_versions=True)

    track_ledger: list[dict[str, Any]] = []
    staging_eval_receipts: list[dict[str, Any]] = []
    passing_tracks = 0
    passing_positions = 0
    blocked_tracks = 0
    blocked_positions = 0
    year_2026_positions = sum(v["year_2026"] for v in pos_by_cid.values())

    for tid in QUARANTINE_V10_TRACK_IDS:
        cid = f"SPOTIFY:{tid}"
        pos_info = pos_by_cid[cid]
        ev_rec = eval_map[cid]
        best = ev_rec["best_evaluation"]
        all_evals = [
            e
            for e in ev_rec["all_evaluations"]
            if not e.get("quarantined")
            and not e.get("suspended")
            and not any(
                evaluator._is_quarantined_or_suspended(e["source"], e["evaluated_sha256"])
            )
        ]
        staging_eval_receipts.extend(all_evals)

        # Verify best candidate is neither quarantined nor LETRAS
        if best is not None and (
            best["evaluated_sha256"] in q_hashes
            or best["source"] in suspended
            or any(
                evaluator._is_quarantined_or_suspended(best["source"], best["evaluated_sha256"])
            )
        ):
            raise ValueError(f"Best candidate for {cid} violated quarantine/suspension!")

        hist_defect = next((d for d in defects if d["spotify_id"] == tid), None)
        status = best["automated_overall"] if best else "no_clean_candidate"
        if status == "passed":
            passing_tracks += 1
            passing_positions += pos_info["total"]
        else:
            blocked_tracks += 1
            blocked_positions += pos_info["total"]

        track_ledger.append(
            {
                "candidate_id": cid,
                "spotify_track_id": tid,
                "v10_positions": pos_info,
                "historical_quarantined_document_id": hist_defect["document_id"]
                if hist_defect
                else None,
                "historical_quarantined_sha256": hist_defect["sha256"] if hist_defect else None,
                "historical_defect_type": hist_defect["type"] if hist_defect else None,
                "clean_candidates_evaluated": len(all_evals),
                "best_clean_candidate": best,
                "replacement_status": "clean_candidate_passed_offline"
                if status == "passed"
                else "blocked_pending_review",
                "gate_eligible": ev_rec["gate_eligible"],
                "gate_reason": ev_rec["gate_reason"],
            }
        )

    if strict_production_counts:
        assert passing_tracks == 3 and passing_positions == 68
        assert blocked_tracks == 2 and blocked_positions == 44

    ledger_path = out / "quarantine_cohort_ledger.json"
    staging_receipt_path = staging_dir / "quarantine_eval_receipts.json"
    _write_json(
        ledger_path,
        {
            "quarantine_manifest": {
                "path": str(paths.quarantine_json_path.resolve()),
                "entries_count": len(q_entries),
                "distinct_hashes_count": len(q_hashes),
                "suspended_sources": sorted(suspended),
                "re_enabled_count": 0,
            },
            "human_triage_receipt": {
                "path": str(paths.triage_receipt_path.resolve()),
                "defective_hashes": len(triage_hashes),
                "pg_55433_matching_rows": pg_bundle.get("triage_hash_document_count"),
                "pg_55433_by_hash": pg_bundle.get("triage_by_hash"),
                "pg_55433_letras_rows": pg_bundle.get("letras_document_count"),
            },
            "v10_affected_tracks_summary": {
                "tracks_total": len(target_cids),
                "positions_total": total_v10_positions,
                "passing_clean_candidate_tracks": passing_tracks,
                "passing_clean_candidate_positions": passing_positions,
                "blocked_tracks": blocked_tracks,
                "blocked_positions": blocked_positions,
                "catalog_sqlite_quarantined_leaks": cat_quar_leaks,
            },
            "tracks": track_ledger,
        },
    )
    _write_json(staging_receipt_path, {"evaluations": staging_eval_receipts})

    post_digests = canonical_input_digests(paths)
    if post_digests != pre_digests:
        raise ValueError("Canonical input SHA-256 changed during Quarantine Cohort audit!")

    blocked_tracks_detail = [
        t for t in track_ledger if t["replacement_status"] != "clean_candidate_passed_offline"
    ]
    blocked_by_reason = {
        "human_triage_quarantined_hashes_strictly_excluded": {
            "count_hashes": len(triage_hashes),
            "count_pg_rows": pg_bundle.get("triage_hash_document_count") or 0,
            "reason": (
                "12 human-triage defective hashes (11 HUMAN_TRUNCATION, 1 HUMAN_MISMATCH) "
                "matching 16 PG lyric_documents rows are permanently blocked and never re-enabled"
            ),
            "missing_files": [],
            "missing_fields": ["uncorrupted full-text replacement"],
            "missing_permission": "R3 forbids re-enabling any quarantined hash",
        },
        "suspended_source_letras_excluded": {
            "count_pg_rows": pg_bundle.get("letras_document_count") or 0,
            "reason": (
                "Source LETRAS is suspended_pending_validation (26,540 PG docs); 0 re-enabled"
            ),
            "missing_files": [],
            "missing_fields": ["source-level revalidation"],
            "missing_permission": "Suspended source excluded from imports and science",
        },
        "v10_quarantine_tracks_remaining_blocked": {
            "count_distinct_tracks": blocked_tracks,
            "count_positions": blocked_positions,
            "tracks": [
                {
                    "candidate_id": t["candidate_id"],
                    "v10_positions": t["v10_positions"]["total"],
                    "automated_overall": (t["best_clean_candidate"] or {}).get("automated_overall"),
                    "completeness_status": (t["best_clean_candidate"] or {}).get(
                        "completeness_status"
                    ),
                    "completeness_reasons": (t["best_clean_candidate"] or {}).get(
                        "completeness_reasons"
                    ),
                    "v6_flags": (t["best_clean_candidate"] or {}).get("v6_flags"),
                }
                for t in blocked_tracks_detail
            ],
            "reason": (
                "2 of 5 affected v10 tracks remain pending_review even after offline Genius "
                "re-extraction (lyrics_state=None; possible_missing_initial_section + "
                "suspected_refrain_only)"
            ),
            "missing_files": [
                "Complete verified non-truncated lyric evidence for remaining 2 tracks"
            ],
            "missing_fields": ["automated_overall == passed"],
            "missing_permission": "Held out until complete verified source evidence exists",
        },
        "vertex_missing_rights_and_adjudication": {
            "count_positions": total_v10_positions,
            "count_distinct_tracks": len(target_cids),
            "reason": (
                "Fail-closed ClassificationGate: no item-level rights_grants "
                "or ClassificationAdjudication"
            ),
            "missing_files": [],
            "missing_fields": _pg_gate_missing_fields(pg_bundle),
            "missing_permission": (
                "Explicit item-level rights_grants + ClassificationAdjudication required"
            ),
        },
    }

    receipt_paths = {
        "manifest_json": str((out / "manifest.json").resolve()),
        "checkpoint_md": str((out / "CHECKPOINT.md").resolve()),
        "sha256sums_txt": str((out / "SHA256SUMS.txt").resolve()),
        "quarantine_cohort_ledger_json": str(ledger_path.resolve()),
        "staging_quarantine_eval_receipts_json": str(staging_receipt_path.resolve()),
    }

    quar_hits_count = int(pg_bundle.get("triage_hash_document_count") or len(triage_hashes))
    susp_hits_count = int(pg_bundle.get("letras_document_count") or 0)

    manifest = {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "batch_id": batch_id,
        "generated_at_utc": utc_now_iso(),
        "network_calls_made": 0,
        "dispatch_allowed": False,
        "vertex_calls_made": 0,
        "cost_usd": 0.0,
        "institutional_context_only": INSTITUTIONAL_CONTEXT_REF,
        "positions_admitted": 0,
        "distinct_tracks": 0,
        "lyrics_reused": 0,
        "lyrics_newly_imported": 0,
        "lyrics_validated": 0,
        "vertex_ready": 0,
        "quarantined_hits": quar_hits_count,
        "suspended_source_hits": susp_hits_count,
        "year_2026_positions_in_batch": year_2026_positions,
        "tophit_ru_2025_rows": 0,
        "stratum_audit_counts": {
            "quarantine_manifest_entries": len(q_entries),
            "quarantine_distinct_hashes": len(q_hashes),
            "human_triage_defective_hashes": len(triage_hashes),
            "pg_55433_triage_matching_rows": pg_bundle.get("triage_hash_document_count"),
            "pg_55433_letras_suspended_rows": pg_bundle.get("letras_document_count"),
            "quarantined_hashes_reenabled": 0,
            "v10_affected_tracks": len(target_cids),
            "v10_affected_positions": total_v10_positions,
            "clean_candidates_passed_offline_tracks": passing_tracks,
            "clean_candidates_passed_offline_positions": passing_positions,
            "clean_candidates_blocked_tracks": blocked_tracks,
            "clean_candidates_blocked_positions": blocked_positions,
            "catalog_sqlite_quarantined_leaks": cat_quar_leaks,
        },
        "zero_count_explanations": _zero_count_explanations_template(
            "Quarantine Cohort (isolated R3 replacement audit)"
        ),
        "blocked_by_reason": blocked_by_reason,
        "canonical_inputs_sha256_pre_run": pre_digests,
        "canonical_inputs_sha256_post_run": post_digests,
        "receipt_paths": receipt_paths,
        "concrete_next_action": (
            "Keep all 12 human-triage hashes (16 PG rows) and LETRAS (26,540 PG docs) permanently "
            "excluded; incorporate the 3 passing clean replacement candidates "
            "(1Sym1HsTqsa2pYKhYL1j15, 05bfbizlM5AX6Mf1RRyMho, 1yoMvmasuxZfqHEipJhRbp = 68 "
            "positions) only via M3/M5 single-writer after fixing certified_batch_runner.py's "
            "historical-hash check, while holding 7rwX0O3RlxqqIjQM8evm5E and "
            "62aP9fBQKYKxi7PDXwcUAS (44 positions) out for primary lyric completion."
        ),
    }
    _write_json(out / "manifest.json", manifest)

    checkpoint_lines: list[str] = [
        f"# CHECKPOINT — {batch_id}",
        "",
        f"- **Generated (UTC)**: `{manifest['generated_at_utc']}`",
        "- **Mode**: `read_only_quarantine_audit`",
        (
            "- **Network calls**: `0` | **Vertex calls**: `0` | **Cost USD**: `0.0` "
            "| **Dispatch allowed**: `false`"
        ),
        "",
        "## Separated Counts (R5)",
        (
            "- `positions_admitted` (core): `0` | `distinct_tracks` (core): `0` | "
            "`lyrics_reused`: `0` | `lyrics_newly_imported`: `0` | `lyrics_validated`: `0` "
            "| `vertex_ready`: `0`"
        ),
        (
            f"- `quarantined_hits`: `{quar_hits_count}` (`{len(triage_hashes)}` triage hashes "
            f"across `{len(q_entries)}` manifest entries / `{len(q_hashes)}` distinct hashes; "
            "`0` re-enabled)"
        ),
        f"- `suspended_source_hits`: `{susp_hits_count}` (`LETRAS`; `0` re-enabled)",
        (
            f"- `v10_affected_tracks`: `{len(target_cids)}` (`{total_v10_positions}` positions) "
            f"-> `{passing_tracks}` passing clean candidates offline (`{passing_positions}` pos) "
            f"+ `{blocked_tracks}` blocked (`{blocked_positions}` pos)"
        ),
        "",
        "## Decisions Made",
        (
            "- Verified `config/lyrics_identity_quarantine.json` (`764` entries / `23` hashes; "
            "all `12` triage hashes present) and PG `55433` (`16` matching rows, `26,540` "
            "`LETRAS` rows; `0` mutations)."
        ),
        (
            "- Evaluated candidate texts by *candidate* hash/source (not historical quarantined "
            "hash) via `v6` + `verify_source_chain` + `v3-strict` + offline Genius re-extraction "
            "into `staging/quarantine_eval_receipts.json`."
        ),
        (
            f"- Confirmed `{passing_tracks}` passing clean candidates (`1Sym1HsTqsa2pYKhYL1j15`, "
            "`05bfbizlM5AX6Mf1RRyMho`, `1yoMvmasuxZfqHEipJhRbp` = `68` pos) and "
            f"`{blocked_tracks}` remaining `pending_review` (`7rwX0O3RlxqqIjQM8evm5E`, "
            "`62aP9fBQKYKxi7PDXwcUAS` = `44` pos)."
        ),
        "",
        "## Blockers",
        (
            f"- `human_triage_quarantined_hashes_strictly_excluded`: `{len(triage_hashes)}` "
            f"hashes / `{quar_hits_count}` PG rows"
        ),
        f"- `suspended_source_letras_excluded`: `{susp_hits_count}` PG docs",
        (
            f"- `v10_quarantine_tracks_remaining_blocked`: `{blocked_tracks}` tracks / "
            f"`{blocked_positions}` positions"
        ),
        "",
        "## Exact Receipt Paths",
        *[f"- `{k}`: `{v}`" for k, v in sorted(receipt_paths.items())],
        "",
        "## Concrete Next Executable Action",
        manifest["concrete_next_action"],
        "",
    ]
    (out / "CHECKPOINT.md").write_text("\n".join(checkpoint_lines), encoding="utf-8")
    _emit_sha256sums(out)
    return manifest


def run_m4_strata_audit(
    paths: M4AuditPaths,
    *,
    batches: Sequence[str] = ("4", "5", "6", "7", "quarantine"),
    pg_bundle_override: dict[str, Any] | None = None,
    workers: int = 1,
    strict_production_counts: bool = True,
) -> dict[str, dict[str, Any]]:
    """Execute selected M4 strata audits strictly read-only on canonical inputs."""
    selected = tuple(batches)
    pre_digests = canonical_input_digests(paths)

    target_cids: set[str] = set()
    if any(b in selected for b in ("4", "5", "quarantine")):
        with closing(_ro_sqlite(paths.quota_catalog_path)) as qc:
            if "4" in selected:
                target_cids.update(
                    r[0]
                    for r in qc.execute(
                        "SELECT DISTINCT candidate FROM positions WHERE year <= 2025 "
                        "AND calendar_status IN ('PROVISIONAL_OBSERVED_PERIODS', "
                        "'PROVISIONAL_SOURCE_PERIOD_BINDING_REVIEW_REQUIRED')"
                    ).fetchall()
                )
            if "5" in selected:
                target_cids.update(
                    r[0]
                    for r in qc.execute(
                        "SELECT DISTINCT candidate FROM positions WHERE year = 2026"
                    ).fetchall()
                )
        if "quarantine" in selected:
            target_cids.update(f"SPOTIFY:{tid}" for tid in QUARANTINE_V10_TRACK_IDS)

    triage_hashes: list[str] = []
    if paths.triage_receipt_path.is_file():
        triage_data = json.loads(paths.triage_receipt_path.read_text(encoding="utf-8"))
        triage_hashes = [d["sha256"].strip().lower() for d in triage_data.get("defects", [])]

    pending_isrcs: list[str] = []
    if "6" in selected and paths.tophit_crosswalk_csv_path.is_file():
        with paths.tophit_crosswalk_csv_path.open("r", encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                if row.get("resolution_status") in {
                    "ISRC_LOOKUP_BLOCKED_503",
                    "ISRC_LOOKUP_NOT_ATTEMPTED_AFTER_503",
                } and row.get("publisher_isrc"):
                    pending_isrcs.append(row["publisher_isrc"])

    pg_bundle = (
        pg_bundle_override
        if pg_bundle_override is not None
        else fetch_pg_read_only_bundle(
            paths.database_url,
            target_candidate_ids=sorted(target_cids),
            triage_hashes=triage_hashes,
            pending_isrcs=pending_isrcs,
        )
    )
    if pg_bundle_override is None and paths.database_url and not pg_bundle.get("available"):
        raise RuntimeError(f"PostgreSQL 55433 read-only query failed: {pg_bundle.get('reason')}")

    evaluator: OfflineCorpusIndex | None = None
    results: dict[str, dict[str, Any]] = {}
    try:
        if any(b in selected for b in ("4", "5", "quarantine")):
            evaluator = OfflineCorpusIndex(paths, pg_bundle, target_cids, workers=workers)
        if "4" in selected:
            assert evaluator is not None
            results["4"] = run_batch_04_provisional_ipf(
                paths,
                evaluator,
                pg_bundle,
                pre_digests,
                strict_production_counts=strict_production_counts,
            )
        if "5" in selected:
            assert evaluator is not None
            results["5"] = run_batch_05_2026_partial(
                paths,
                evaluator,
                pg_bundle,
                pre_digests,
                strict_production_counts=strict_production_counts,
            )
        if "6" in selected:
            results["6"] = run_batch_06_tophit_supplemental(
                paths,
                pg_bundle,
                pre_digests,
                strict_production_counts=strict_production_counts,
            )
        if "7" in selected:
            results["7"] = run_batch_07_open_gaps_yt_crosswalk(
                paths,
                pg_bundle,
                pre_digests,
                strict_production_counts=strict_production_counts,
            )
        if "quarantine" in selected:
            assert evaluator is not None
            results["quarantine"] = run_batch_quarantine_cohort(
                paths,
                evaluator,
                pg_bundle,
                pre_digests,
                strict_production_counts=strict_production_counts,
            )
    finally:
        if evaluator is not None:
            evaluator.close()

    post_digests = canonical_input_digests(paths)
    if post_digests != pre_digests:
        raise ValueError("Canonical input SHA-256 changed during M4 audit!")
    return results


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
        "--batches",
        default="4,5,6,7,quarantine",
        help="Comma-separated subset of batches: 4,5,6,7,quarantine.",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=max(1, min(6, (os.cpu_count() or 2))),
        help="Parallel read-only worker count for offline R3 text validation.",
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
    batches = [b.strip().lower() for b in args.batches.split(",") if b.strip()]
    unknown = [b for b in batches if b not in BATCH_IDS]
    if unknown:
        raise SystemExit(f"Unsupported batch keys: {unknown}")
    paths = default_paths(
        args.project_root,
        output_root=args.output_root,
        skip_pg=args.skip_pg,
    )
    results = run_m4_strata_audit(
        paths,
        batches=batches,
        workers=args.workers,
        strict_production_counts=not args.no_strict_counts,
    )
    summary = {
        k: {
            "batch_id": v["batch_id"],
            "positions_admitted": v["positions_admitted"],
            "distinct_tracks": v["distinct_tracks"],
            "vertex_ready": v["vertex_ready"],
            "network_calls_made": v["network_calls_made"],
            "cost_usd": v["cost_usd"],
            "stratum_audit_counts": v["stratum_audit_counts"],
        }
        for k, v in results.items()
    }
    sys.stdout.write(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
