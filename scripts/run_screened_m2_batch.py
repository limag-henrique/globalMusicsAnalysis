"""Run M2 through R1-R4 while holding blocked lyric identities out of import."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sqlite3
import traceback
from collections import Counter
from contextlib import closing
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from chart_observatory import certified_batch_runner as cbr
from chart_observatory import final_pipeline


BATCH_ID = "batch-02a-certified-multisource-screened-20261126T1253BRT-v3"
EXPECTED_DISCOVERY = {
    "cells": 78,
    "positions": 183,
    "candidate_ids": 115,
    "lrclib_source_records": 50,
    "genius_source_records": 63,
    "genius_raw_reextractable": 58,
}
PAIRED_REPORTS = (
    "lyrics-report.json",
    "lyric-review-queue.jsonl",
    "rankings-report.json",
    "vertex-report.json",
)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_json(value: object) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def write_json(path: Path, payload: object) -> None:
    cbr._write_json(path, payload)


def probe_catalog_lock(lock_path: Path) -> None:
    """Probe the same byte-range lock used by final_pipeline.catalog()."""
    import msvcrt

    if not lock_path.exists():
        raise FileNotFoundError(f"Expected canonical writer lock file: {lock_path}")
    with lock_path.open("r+b") as handle:
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise RuntimeError("another final pipeline operation owns this catalog") from exc
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def live_file_hashes(catalog_dir: Path, final_pipeline_dir: Path) -> dict[str, str | None]:
    result: dict[str, str | None] = {}
    for name in ("catalog.sqlite", "catalog.sqlite-wal", "catalog.sqlite-shm", "owner.lock"):
        path = catalog_dir / name
        result[f"catalog/{name}"] = sha256_file(path) if path.is_file() else None
    for name in PAIRED_REPORTS:
        path = final_pipeline_dir / name
        result[f"reports/{name}"] = sha256_file(path) if path.is_file() else None
    return result


def automatic_prepared_digest(catalog_path: Path) -> tuple[str, int]:
    with closing(cbr._ro_sqlite(catalog_path)) as conn:
        rows = conn.execute(
            "SELECT recording_id, request_id, text_hash "
            "FROM automatic_prepared ORDER BY recording_id"
        ).fetchall()
    serial = [list(row) for row in rows]
    return sha256_json(serial), len(serial)


def catalog_counts(catalog_path: Path) -> dict[str, int]:
    with closing(cbr._ro_sqlite(catalog_path)) as conn:
        return cbr._catalog_counts(conn)


def discover_cells(base: cbr.BatchRunConfig) -> tuple[cbr.CellSpec, ...]:
    excluded = {(cell.country_code, cell.year) for cell in base.cells}
    uri = base.overlay_v2_path.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        rows = conn.execute(
            """
            SELECT DISTINCT country_code, year
            FROM overlay_positions
            WHERE distinct_source_count >= 2
              AND calendar_status = 'CALENDAR_ELIGIBLE'
              AND year <= 2025
            ORDER BY country_code, year
            """
        ).fetchall()
    return tuple(
        cbr.CellSpec(country, int(year))
        for country, year in rows
        if (country, int(year)) not in excluded
    )


def make_backup_and_snapshot(
    *, output_dir: Path, live_catalog_dir: Path, project_root: Path
) -> tuple[Path, dict[str, object]]:
    backup_dir = output_dir / "preapply-backup"
    physical_dir = backup_dir / "live-catalog-physical"
    reports_dir = backup_dir / "paired-reports"
    logical_dir = backup_dir / "logical-snapshot"
    for path in (physical_dir, reports_dir, logical_dir):
        path.mkdir(parents=True, exist_ok=False)

    final_pipeline_dir = project_root / "data" / "runtime" / "final-pipeline"
    before = live_file_hashes(live_catalog_dir, final_pipeline_dir)
    probe_catalog_lock(live_catalog_dir / "owner.lock")

    physical_entries: dict[str, object] = {}
    for name in ("catalog.sqlite", "catalog.sqlite-wal", "catalog.sqlite-shm", "owner.lock"):
        source = live_catalog_dir / name
        target = physical_dir / name
        if source.is_file():
            shutil.copy2(source, target)
            physical_entries[name] = {
                "status": "copied",
                "bytes": target.stat().st_size,
                "sha256": sha256_file(target),
            }
        else:
            physical_entries[name] = {"status": "absent"}

    report_entries: dict[str, object] = {}
    for name in PAIRED_REPORTS:
        source = final_pipeline_dir / name
        target = reports_dir / name
        if source.is_file():
            shutil.copy2(source, target)
            report_entries[name] = {
                "status": "copied",
                "bytes": target.stat().st_size,
                "sha256": sha256_file(target),
            }
        else:
            report_entries[name] = {"status": "absent"}

    after_copy = live_file_hashes(live_catalog_dir, final_pipeline_dir)
    if before != after_copy:
        raise RuntimeError("Catalog or paired report changed during preapply backup")

    logical_snapshot = logical_dir / "catalog.sqlite"
    cbr._snapshot_sqlite_ro(live_catalog_dir / "catalog.sqlite", logical_snapshot)
    logical_counts = catalog_counts(logical_snapshot)
    source_counts = catalog_counts(live_catalog_dir / "catalog.sqlite")
    if logical_counts != source_counts:
        raise RuntimeError("Logical catalog snapshot counts differ from live catalog")
    auto_digest, auto_count = automatic_prepared_digest(logical_snapshot)
    backup_manifest: dict[str, object] = {
        "created_at_brt": datetime.now(ZoneInfo("America/Sao_Paulo")).isoformat(),
        "canonical_writer_lock_probe": "free_before_snapshot",
        "source_hashes_before_copy": before,
        "source_hashes_after_copy": after_copy,
        "physical_catalog_files": physical_entries,
        "paired_reports": report_entries,
        "logical_snapshot": {
            "path": str(logical_snapshot),
            "sha256": sha256_file(logical_snapshot),
            "counts": logical_counts,
        },
        "automatic_prepared": {"count": auto_count, "rows_sha256": auto_digest},
    }
    write_json(backup_dir / "backup_manifest.json", backup_manifest)
    return logical_dir, backup_manifest


def summarize_validation(validation: dict[str, object]) -> dict[str, object]:
    identity = validation.get("identity") or {}
    completeness = validation.get("completeness") or {}
    source_integrity = validation.get("source_text_integrity") or {}
    language = validation.get("language_identification") or {}
    return {
        "automated_overall": validation.get("automated_overall"),
        "identity_status": identity.get("status"),
        "recording_version_binding": identity.get("recording_version_binding"),
        "completeness_status": completeness.get("status"),
        "source_chain_status": source_integrity.get("source_chain_status"),
        "language_code": language.get("language_code"),
    }


def screen_candidates(
    *,
    r1_full: dict[str, object],
    catalog_snapshot: Path,
    project_root: Path,
    output_dir: Path,
    config: cbr.BatchRunConfig,
) -> tuple[dict[str, object], set[str]]:
    safe_ids: set[str] = set()
    source_counts: Counter[str] = Counter()
    safe_by_source: Counter[str] = Counter()
    blockers: list[dict[str, object]] = []
    observations: list[dict[str, object]] = []
    genius_records: list[dict[str, object]] = []
    genius_texts: dict[str, str] = {}
    genius_prevalidation: dict[str, dict[str, object]] = {}
    safe_details: dict[str, dict[str, object]] = {}
    catalog_path = catalog_snapshot / "catalog.sqlite"

    with closing(cbr._ro_sqlite(catalog_path)) as conn:
        for cid in r1_full["distinct_candidate_ids"]:  # type: ignore[index]
            row = conn.execute("SELECT payload, result FROM songs WHERE id=?", (cid,)).fetchone()
            if row is None or not row[1]:
                blockers.append(
                    {
                        "candidate_id": cid,
                        "source": "CATALOG",
                        "reason": "catalog_result_missing_or_null",
                    }
                )
                observations.append({"candidate_id": cid, "status": "blocked"})
                continue

            payload = json.loads(row[0])
            result_obj = json.loads(row[1])
            try:
                sr, current_body, audit = final_pipeline.read_result(result_obj, project_root)
                if current_body is None:
                    raise ValueError("saved lyrics body unavailable")
                validation = final_pipeline.validate_text(
                    payload, result_obj, project_root, preloaded=(sr, current_body, audit)
                )
            except Exception as exc:
                blockers.append(
                    {
                        "candidate_id": cid,
                        "source": "CATALOG",
                        "reason": "cached_text_or_validation_unavailable",
                        "detail": str(exc),
                    }
                )
                observations.append({"candidate_id": cid, "status": "blocked"})
                continue

            source = str(sr.get("source") or "UNKNOWN").upper()
            source_counts[source] += 1
            validation_summary = summarize_validation(validation)
            if source == "LRCLIB":
                if validation.get("automated_overall") == "passed":
                    safe_ids.add(cid)
                    safe_by_source[source] += 1
                    safe_details[cid] = {
                        "source": source,
                        "text_sha256": result_obj.get("text_sha256"),
                        **validation_summary,
                    }
                    observations.append(
                        {
                            "candidate_id": cid,
                            "source": source,
                            "status": "safe_reuse",
                            "text_sha256": result_obj.get("text_sha256"),
                            **validation_summary,
                        }
                    )
                else:
                    blockers.append(
                        {
                            "candidate_id": cid,
                            "source": source,
                            "reason": "lrclib_identity_or_completeness_validation_failed",
                            **validation_summary,
                        }
                    )
                    observations.append({"candidate_id": cid, "source": source, "status": "blocked", **validation_summary})
                continue

            if source == "GENIUS":
                chain_status = ((validation.get("source_text_integrity") or {}).get("source_chain_status"))
                already_verified = (
                    chain_status == "source_chain_matched"
                    and validation.get("automated_overall") == "passed"
                )
                if chain_status != "source_text_difference" and not already_verified:
                    blockers.append(
                        {
                            "candidate_id": cid,
                            "source": source,
                            "reason": "genius_source_chain_unresolved",
                            **validation_summary,
                        }
                    )
                    observations.append({"candidate_id": cid, "source": source, "status": "blocked", **validation_summary})
                    continue
                try:
                    text, new_sr, audit = cbr.reextract_genius_from_evidence(
                        payload, sr, project_root
                    )
                    text_hash = cbr.sha256_text(text)
                    raw_hash = (audit.get("technical_verification") or {}).get(
                        "raw_response_sha256"
                    )
                    if not text or not text_hash or not raw_hash:
                        raise ValueError("offline Genius evidence did not produce complete text/hash")
                except Exception as exc:
                    blockers.append(
                        {
                            "candidate_id": cid,
                            "source": source,
                            "reason": "genius_raw_evidence_unresolved",
                            "detail": str(exc),
                            **validation_summary,
                        }
                    )
                    observations.append({"candidate_id": cid, "source": source, "status": "blocked", **validation_summary})
                    continue
                text_digest, text_path = cbr._write_text_blob(
                    output_dir / "staging" / "screened-texts", text
                )
                if text_digest != text_hash:
                    raise ValueError(f"screened Genius text hash mismatch for {cid}")
                new_sr["text_path"] = str(text_path.resolve())
                genius_records.append(
                    {
                        "candidate_id": cid,
                        "text_sha256": text_hash,
                        "acquisition_status": "reextracted_offline_genius_header_fix",
                        "payload": payload,
                        "source_result": new_sr,
                        "audit": audit,
                    }
                )
                genius_texts[text_hash] = text
                genius_prevalidation[cid] = {
                    "source": source,
                    "text_sha256": text_hash,
                    "raw_response_sha256": raw_hash,
                    "text_length": len(text),
                    "already_verified": already_verified,
                    "extracted_source": new_sr.get("source"),
                    **validation_summary,
                }
                continue

            blockers.append(
                {
                    "candidate_id": cid,
                    "source": source,
                    "reason": "unrecognized_cached_lyric_source",
                }
            )
            observations.append({"candidate_id": cid, "source": source, "status": "blocked"})

    genius_validation_report: list[dict[str, object]] = []
    if genius_records:
        from sqlalchemy import create_engine

        genius_db_path = output_dir / "staging" / "genius-screen-validation.sqlite"
        genius_db_path.parent.mkdir(parents=True, exist_ok=True)
        genius_engine = create_engine(f"sqlite:///{genius_db_path}")
        try:
            stage_manifest = {
                "schema_version": cbr.GENIUS_STAGING_SCHEMA_VERSION,
                "batch_id": f"{BATCH_ID}-screening",
                "parent_staging_run_id": cbr.BATCH1_STAGING_RUN_ID,
            }
            stage_result = cbr.persist_lyric_staging(
                genius_engine, stage_manifest, genius_records, genius_texts
            )
        finally:
            genius_engine.dispose()
        genius_run_id = stage_result["run_id"]
        for rec in genius_records:
            cid = rec["candidate_id"]
            result_ref = {
                "text_sha256": rec["text_sha256"],
                "staging_reference": {
                    "database": str(genius_db_path.resolve()),
                    "run_id": genius_run_id,
                    "candidate_id": cid,
                },
            }
            validation = final_pipeline.validate_text(rec["payload"], result_ref, project_root)
            summary = summarize_validation(validation)
            prevalidation = genius_prevalidation[cid]
            if validation.get("automated_overall") == "passed":
                safe_ids.add(cid)
                safe_by_source["GENIUS"] += 1
                safe_details[cid] = prevalidation
                status = "safe_offline_reextract_and_staging_validation"
            else:
                blockers.append(
                    {
                        "candidate_id": cid,
                        "source": "GENIUS",
                        "reason": "genius_reextract_validation_pending_or_failed",
                        **prevalidation,
                        "reextracted_validation": summary,
                    }
                )
                status = "blocked_reextract_validation"
            genius_validation_report.append(
                {
                    "candidate_id": cid,
                    "status": status,
                    **prevalidation,
                    "reextracted_validation": summary,
                }
            )
            observations.append(
                {
                    "candidate_id": cid,
                    "source": "GENIUS",
                    "status": status,
                    **prevalidation,
                    "reextracted_validation": summary,
                }
            )

    # Match R3's fail-closed quarantine/suspended-source gate before R2/R4.
    safe_spotify_ids = {cid.split(":", 1)[1] for cid in safe_ids if ":" in cid}
    provenance_map = cbr.load_provenance_index(config.provenance_jsonl_path, safe_spotify_ids)
    quarantine_entries = cbr.load_quarantine_entries(config.quarantine_path)
    quarantined_hashes = {entry.lyrics_hash for entry in quarantine_entries}
    quarantined_doc_ids = {str(entry.lyric_document_id) for entry in quarantine_entries}
    quarantined_track_ids = {str(entry.canonical_track_id) for entry in quarantine_entries}
    suspended_sources = cbr.load_suspended_sources(config.quarantine_path)
    quarantine_blockers: list[dict[str, object]] = []
    for cid in sorted(tuple(safe_ids)):
        spotify_id = cid.split(":", 1)[1]
        detail = safe_details[cid]
        prov = provenance_map.get(spotify_id) or {}
        canonical_uuid = (
            cbr.UUID(prov["canonical_track_id"])
            if prov.get("canonical_track_id")
            else cbr.uuid5(cbr._DRYRUN_UUID_NAMESPACE, cid)
        )
        document_uuid = cbr.uuid5(
            cbr._DRYRUN_UUID_NAMESPACE, f"{cid}:{detail['text_sha256']}"
        )
        quarantine_hit = (
            detail["text_sha256"] in quarantined_hashes
            or str(document_uuid) in quarantined_doc_ids
            or str(canonical_uuid) in quarantined_track_ids
            or prov.get("document_id") in quarantined_doc_ids
            or prov.get("historical_content_sha256") in quarantined_hashes
        )
        suspended_hit = str(detail["source"]).upper() in suspended_sources
        if not quarantine_hit and not suspended_hit:
            continue
        safe_ids.remove(cid)
        safe_by_source[str(detail["source"])] -= 1
        blocker = {
            "candidate_id": cid,
            "source": detail["source"],
            "reason": "identity_quarantine_or_suspended_source",
            "quarantine_hit": quarantine_hit,
            "suspended_source_hit": suspended_hit,
            "text_sha256": detail["text_sha256"],
            "historical_document_id": prov.get("document_id"),
            "historical_content_sha256": prov.get("historical_content_sha256"),
        }
        blockers.append(blocker)
        quarantine_blockers.append(blocker)
        for obs in observations:
            if obs.get("candidate_id") == cid:
                obs["status"] = "blocked_quarantine_or_suspended_source"
                obs["quarantine_hit"] = quarantine_hit
                obs["suspended_source_hit"] = suspended_hit
                break

    safe_positions = [
        pos
        for pos in r1_full["positions"]  # type: ignore[index]
        if pos["v10_candidate_id"] in safe_ids
    ]
    blocked_ids = {item["candidate_id"] for item in blockers}
    blocked_positions = [
        pos
        for pos in r1_full["positions"]  # type: ignore[index]
        if pos["v10_candidate_id"] in blocked_ids
    ]
    for blocker in blockers:
        blocker["positions"] = [
            {
                "country_code": pos["country_code"],
                "year": pos["year"],
                "position": pos["rank"],
            }
            for pos in r1_full["positions"]  # type: ignore[index]
            if pos["v10_candidate_id"] == blocker["candidate_id"]
        ]

    report: dict[str, object] = {
        "screened_candidate_ids": len(r1_full["distinct_candidate_ids"]),  # type: ignore[arg-type,index]
        "source_counts": dict(sorted(source_counts.items())),
        "safe_ids": sorted(safe_ids),
        "safe_counts_by_source": dict(sorted(safe_by_source.items())),
        "genius_raw_reextractable_count": len(genius_records),
        "genius_staging_validation": {
            "database": str(output_dir / "staging" / "genius-screen-validation.sqlite"),
            "run_id": genius_run_id if genius_records else None,
            "records": genius_validation_report,
        },
        "quarantine_screen": {
            "quarantine_hits": sum(bool(item["quarantine_hit"]) for item in quarantine_blockers),
            "suspended_source_hits": sum(bool(item["suspended_source_hit"]) for item in quarantine_blockers),
            "blocked_ids": quarantine_blockers,
        },
        "safe_position_memberships": len(safe_positions),
        "blocked_ids_count": len(blocked_ids),
        "blocked_position_memberships": len(blocked_positions),
        "blockers_by_reason": dict(
            sorted(Counter(item["reason"] for item in blockers).items())
        ),
        "blockers": blockers,
        "observations": observations,
    }
    return report, safe_ids


def filter_r1(r1_full: dict[str, object], safe_ids: set[str], config: cbr.BatchRunConfig) -> dict[str, object]:
    r1 = dict(r1_full)
    positions = [pos for pos in r1_full["positions"] if pos["v10_candidate_id"] in safe_ids]  # type: ignore[index]
    candidate_ids = [cid for cid in r1_full["distinct_candidate_ids"] if cid in safe_ids]  # type: ignore[index]
    by_candidate: dict[str, list[dict[str, object]]] = {
        cid: list(r1_full["memberships_by_candidate"][cid])  # type: ignore[index]
        for cid in candidate_ids
    }
    by_cell = {cell.label(): 0 for cell in config.cells}
    quota_by_cell: dict[str, int] = {}
    by_candidate_positions: dict[str, list[dict[str, object]]] = {}
    for pos in positions:
        cell = f"{pos['country_code']}/{pos['year']}"
        by_cell[cell] = by_cell.get(cell, 0) + 1
        quota_by_cell[cell] = int(pos["quota"])
        by_candidate_positions.setdefault(pos["v10_candidate_id"], []).append(
            {
                "country_code": pos["country_code"],
                "year": pos["year"],
                "position": pos["rank"],
                "platform": "SPOTIFY",
                "selection_status": pos["calendar_status"],
            }
        )
    r1.update(
        {
            "positions": positions,
            "positions_count": len(positions),
            "distinct_candidate_ids": candidate_ids,
            "distinct_tracks_count": len(candidate_ids),
            "counts_by_cell": by_cell,
            "quotas_by_cell": quota_by_cell,
            "ordered_quotas": [
                quota_by_cell[cell.label()]
                for cell in config.cells
                if cell.label() in quota_by_cell
            ],
            "memberships_by_candidate": by_candidate,
            "shared_tracks_in_batch": {
                cid: occs for cid, occs in by_candidate_positions.items() if len(occs) > 1
            },
            "batch_tracks_2026_segregated_memberships": {
                cid: rows
                for cid, rows in r1_full["batch_tracks_2026_segregated_memberships"].items()  # type: ignore[union-attr,index]
                if cid in safe_ids
            },
        }
    )
    return r1


def write_failure_checkpoint(
    output_dir: Path, stage: str, error: BaseException, state: dict[str, object]
) -> None:
    failure = {
        "batch_id": BATCH_ID,
        "stage": stage,
        "status": "halted_without_retry",
        "exception": f"{type(error).__name__}: {error}",
        "traceback": traceback.format_exc(),
        "state": state,
        "updated_at_brt": datetime.now(ZoneInfo("America/Sao_Paulo")).isoformat(),
    }
    write_json(output_dir / "failure.json", failure)
    lines = [
        f"# CHECKPOINT — {BATCH_ID}",
        "",
        f"- Status: halted at `{stage}`; no automatic retry was made.",
        f"- Error: `{type(error).__name__}: {error}`",
        f"- State: `{output_dir / 'failure.json'}`",
        "- Canonical catalog writes are not claimed unless R4 receipt says `applied=true`.",
        "- Vertex dispatch and paid Vertex calls: `0`.",
        "",
        "## Next action",
        "Inspect `failure.json` and preserved staging; resume only in a fresh output directory after resolving the recorded cause.",
        "",
    ]
    (output_dir / "CHECKPOINT.md").write_text("\n".join(lines), encoding="utf-8")
    cbr._emit_sha256sums(output_dir)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output-dir", type=Path, default=None)
    args = parser.parse_args()
    project_root = args.project_root.resolve()
    output_dir = (args.output_dir or project_root / "outputs" / BATCH_ID).resolve()
    if output_dir.exists() and any(output_dir.iterdir()):
        raise SystemExit(f"Refusing to overwrite non-empty batch output: {output_dir}")
    output_dir.mkdir(parents=True, exist_ok=True)

    base = cbr.default_m1_config(project_root, apply_catalog=True)
    cells = discover_cells(base)
    config_live = replace(
        base,
        batch_id=BATCH_ID,
        output_dir=output_dir,
        cells=cells,
        apply_catalog=True,
        expected_positions=None,
        expected_distinct_tracks=None,
        expected_quotas=None,
        agy_handoff_path=None,
    )
    state: dict[str, object] = {"selected_cells": len(cells), "batch_id": BATCH_ID}
    stage = "R1 discovery"

    try:
        r1_full = cbr.run_r1_discover(config_live)
        write_json(output_dir / "r1_discovery_receipt.json", r1_full)
        state.update(
            {
                "r1_positions": r1_full["positions_count"],
                "r1_distinct_tracks": r1_full["distinct_tracks_count"],
                "r1_input_sha256": r1_full["pre_run_input_sha256"],
            }
        )

        stage = "preapply backup and frozen catalog snapshot"
        logical_dir, backup_manifest = make_backup_and_snapshot(
            output_dir=output_dir,
            live_catalog_dir=config_live.catalog_dir,
            project_root=project_root,
        )
        config_read = replace(config_live, catalog_dir=logical_dir, apply_catalog=False)

        stage = "lyric screening"
        screening, safe_ids = screen_candidates(
            r1_full=r1_full,
            catalog_snapshot=logical_dir,
            project_root=project_root,
            output_dir=output_dir,
            config=config_live,
        )
        source_counts = screening["safe_counts_by_source"]
        screened_summary = {
            "cells": len(cells),
            "positions": r1_full["positions_count"],
            "candidate_ids": r1_full["distinct_tracks_count"],
            "lrclib_source_records": screening["source_counts"].get("LRCLIB", 0),
            "genius_source_records": screening["source_counts"].get("GENIUS", 0),
            "genius_raw_reextractable": screening["genius_raw_reextractable_count"],
        }
        write_json(output_dir / "screening_report.json", screening)
        review_rows = [
            {
                "candidate_id": item["candidate_id"],
                "source": item.get("source"),
                "status": "review_required",
                "reason": item["reason"],
                "positions": item.get("positions", []),
            }
            for item in screening["blockers"]
        ]
        (output_dir / "screening_review_queue.jsonl").write_text(
            "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in review_rows),
            encoding="utf-8",
        )
        state["screening"] = screened_summary
        write_json(output_dir / "screened_r1_positions_receipt.json", filter_r1(r1_full, safe_ids, config_live))
        if screened_summary != EXPECTED_DISCOVERY:
            raise RuntimeError(
                f"Position/source discovery differs from recorded preflight; expected {EXPECTED_DISCOVERY}, got {screened_summary}. Stopped before R2/R4."
            )

        r1_safe = filter_r1(r1_full, safe_ids, config_live)
        if len({(p["country_code"], p["year"], p["rank"]) for p in r1_full["positions"]}) != len(r1_full["positions"]):
            raise RuntimeError("Duplicate country/year/position key in R1 full receipt")

        stage = "R2 provenance and offline staging"
        r2 = cbr.run_r2_provenance_and_staging(config_read, r1_safe)
        write_json(output_dir / "r2_provenance_and_staging_receipt.json", r2)
        state["r2_lrclib_reused"] = r2["lrclib_reused_count"]
        state["r2_genius_reverified"] = r2["genius_reverified_count"]
        if r2["lrclib_reused_count"] != source_counts.get("LRCLIB", 0):
            raise RuntimeError("R2 LRCLIB count differs from safe screen")
        if r2["genius_reverified_count"] != source_counts.get("GENIUS", 0):
            raise RuntimeError("R2 Genius count differs from safe screen")

        stage = "R3 lyric validation and classification gate"
        r3 = cbr.run_r3_validation_and_gate(config_read, r1_safe, r2)
        write_json(output_dir / "r3_validation_and_gate_receipt.json", r3)
        state["r3_automated_passed"] = r3["total_automated_passed"]
        if r3["batch1_automated_passed"] != len(safe_ids):
            raise RuntimeError(
                f"R3 passed {r3['batch1_automated_passed']} of {len(safe_ids)} safe track IDs"
            )

        stage = "pre-R4 guard"
        current_inputs = cbr._input_digests(config_live)
        if current_inputs != r1_full["pre_run_input_sha256"]:
            raise RuntimeError("Canonical source input SHA-256 changed between R1 and pre-R4")
        expected_live_hashes = backup_manifest["source_hashes_before_copy"]
        current_live_hashes = live_file_hashes(
            config_live.catalog_dir, project_root / "data" / "runtime" / "final-pipeline"
        )
        if current_live_hashes != expected_live_hashes:
            raise RuntimeError("Live catalog or paired report changed after preapply backup")
        probe_catalog_lock(config_live.catalog_dir / "owner.lock")
        pre_auto_digest, pre_auto_count = automatic_prepared_digest(
            config_live.catalog_dir / "catalog.sqlite"
        )
        if (
            pre_auto_digest != backup_manifest["automatic_prepared"]["rows_sha256"]
            or pre_auto_count != backup_manifest["automatic_prepared"]["count"]
        ):
            raise RuntimeError("automatic_prepared changed since preapply backup")

        stage = "R4 single canonical consolidator"
        r4 = cbr.run_r4_staging_and_incorporation(config_live, r1_safe, r2, r3)
        write_json(output_dir / "r4_staging_and_vertex_receipt.json", r4)
        live_result = r4["live_catalog_incorporation"]
        if not live_result["applied"]:
            raise RuntimeError("R4 returned without applying the catalog despite apply_catalog=true")
        if not live_result["idempotency_verified"] or live_result["pass2_imported_total"] != 0:
            raise RuntimeError("R4 live-catalog idempotency verification failed")
        if live_result["pass1_imported_agy"] != 0:
            raise RuntimeError("AGY rows unexpectedly appeared in this M2-only batch")
        post_auto_digest, post_auto_count = automatic_prepared_digest(
            config_live.catalog_dir / "catalog.sqlite"
        )
        if (post_auto_digest, post_auto_count) != (pre_auto_digest, pre_auto_count):
            raise RuntimeError("R4 mutated automatic_prepared rows")

        stage = "R5 batch receipt"
        cbr._write_json(
            output_dir / "r2_r3_validation_receipt.json",
            {"r2_provenance_and_staging": r2, "r3_validation_and_gate": r3},
        )
        positions_by_cell = r1_full["counts_by_cell"]
        safe_memberships = r1_safe["positions_count"]
        blocked_memberships = screening["blocked_position_memberships"]
        manifest: dict[str, object] = {
            "schema_version": "screened-m2-certified-batch-v1",
            "batch_id": BATCH_ID,
            "generated_at_brt": datetime.now(ZoneInfo("America/Sao_Paulo")).isoformat(),
            "source_method": {
                "overlay": "v10 annual certificate overlay v2",
                "position_filters": [
                    "distinct_source_count >= 2",
                    "calendar_status = CALENDAR_ELIGIBLE",
                    "year <= 2025",
                    "provider = KAGGLE_GONZALOPEZGIL_V151",
                    "exact country/year/rank matched against quota_catalog",
                ],
                "m1_cells_excluded": [cell.label() for cell in base.cells],
                "agy_handoff_included": False,
            },
            "selection": {
                "cells": len(cells),
                "positions_reverified_existing": r1_full["positions_count"],
                "positions_new_quota_slots": 0,
                "additional_evidence_at_existing_position": 0,
                "position_keys_unique": True,
                "position_memberships_with_lyric_clearance": safe_memberships,
                "position_memberships_held_with_lyric_identity_review": blocked_memberships,
                "positions_by_cell": positions_by_cell,
                "quotas_by_cell": r1_full["quotas_by_cell"],
                "closed_year_upper_bound": 2025,
                "2026_positions_included": 0,
                "quota_catalog_total_positions": r1_full["quota_catalog_total_positions"],
            },
            "lyrics": {
                "candidate_ids_screened": r1_full["distinct_tracks_count"],
                "new_lyric_discoveries_from_network": 0,
                "local_lrclib_texts_reused_and_validated": r2["lrclib_reused_count"],
                "genius_texts_offline_reextracted": r2["genius_reverified_count"],
                "newly_imported_pass1": live_result["pass1_imported_total"],
                "newly_imported_genius": live_result["pass1_imported_genius"],
                "newly_imported_agy": live_result["pass1_imported_agy"],
                "validated_automatically": r3["total_automated_passed"],
                "blocked_ids_in_review": screening["blocked_ids_count"],
                "blocked_memberships_in_review": blocked_memberships,
                "review_queue": str(output_dir / "screening_review_queue.jsonl"),
            },
            "vertex": {
                "vertex_ready": 0,
                "dispatch_allowed": False,
                "vertex_calls_made": 0,
                "cost_usd": 0.0,
                "classification_gate_eligible": r3["classification_gate_eligible_count"],
                "paid_execution_authorized": False,
            },
            "catalog_consolidation": {
                "applied": live_result["applied"],
                "mode": live_result["mode"],
                "pass1_imported": live_result["pass1_imported_total"],
                "pass2_imported": live_result["pass2_imported_total"],
                "idempotency_verified": live_result["idempotency_verified"],
                "automatic_prepared_rows_unchanged": True,
                "automatic_prepared_count": post_auto_count,
                "automatic_prepared_sha256": post_auto_digest,
                "preapply_backup": str(output_dir / "preapply-backup"),
            },
            "network_calls_made": 0,
            "canonical_inputs_sha256": r1_full["pre_run_input_sha256"],
            "receipt_paths": {
                "r1_full": str(output_dir / "r1_discovery_receipt.json"),
                "screening": str(output_dir / "screening_report.json"),
                "review_queue": str(output_dir / "screening_review_queue.jsonl"),
                "r2": str(output_dir / "r2_provenance_and_staging_receipt.json"),
                "r3": str(output_dir / "r3_validation_and_gate_receipt.json"),
                "r4": str(output_dir / "r4_staging_and_vertex_receipt.json"),
                "backup_manifest": str(output_dir / "preapply-backup" / "backup_manifest.json"),
            },
        }
        write_json(output_dir / "manifest.json", manifest)
        (output_dir / "CHECKPOINT.md").write_text(
            "\n".join(
                [
                    f"# CHECKPOINT — {BATCH_ID}",
                    "",
                    f"- Gerado (BRT): `{manifest['generated_at_brt']}`.",
                    "- Fonte consultada: overlay anual v2 + quota_catalog; lote offline com LRCLIB/Genius já armazenados no catálogo.",
                    f"- Vagas novas: `0`; posições existentes com evidência anual multi-fonte revalidadas: `{r1_full['positions_count']}` em `{len(cells)}` células.",
                    f"- Posições com letra liberada para o fluxo: `{safe_memberships}`; memberships em revisão junto a `{screening['blocked_ids_count']}` IDs: `{blocked_memberships}`.",
                    f"- Letras descobertas em novas fontes: `0`; LRCLIB reutilizadas: `{r2['lrclib_reused_count']}`; Genius reextraídas offline: `{r2['genius_reverified_count']}`.",
                    f"- Importadas no catálogo (R4 pass 1): `{live_result['pass1_imported_total']}`; validadas automaticamente (R3): `{r3['total_automated_passed']}`.",
                    f"- Vertex: `0` prontas, `0` chamadas, dispatch `false`, custo `$0`; bloqueio por direitos/adjudicação e vínculo de edição preservado.",
                    f"- Consolidador: `{live_result['mode']}`; pass 2 `{live_result['pass2_imported_total']}`; idempotência verificada; `automatic_prepared` inalterada.",
                    "",
                    "## Fontes, artefatos e decisões",
                    "- `r1_discovery_receipt.json`: todos os 183 pares país/ano/posição únicos; quota e identidade conferidas entre overlay e quota_catalog; 2026 excluído.",
                    f"- `screening_report.json` e `screening_review_queue.jsonl`: `{len(safe_ids)}` IDs liberados (`{source_counts.get('LRCLIB', 0)}` LRCLIB + `{source_counts.get('GENIUS', 0)}` Genius com evidência local); `{screening['blocked_ids_count']}` IDs/`{blocked_memberships}` memberships retidos com motivo.",
                    "- `preapply-backup/`: cópia física do catálogo e sidecars existentes, quatro relatórios associados e snapshot lógico, com hashes.",
                    "- Nenhum relatório vivo foi sobrescrito. Nenhuma rota de rede ou chamada paga foi utilizada.",
                    "",
                    "## Pendências e próxima ação executável",
                    f"- Revisar os `{screening['blocked_ids_count']}` IDs listados na fila local; não promover sem resolver identidade, edição, quarentena ou evidência bruta.",
                    "- Continuar o lote de 1.009 posições de fonte única indicado pelo checkpoint M2 em diretório novo; aplicar filtro exato `distinct_source_count = 1` e excluir novamente as células M1, sem usar o preset `>= 1` como se fosse exato.",
                    "- Não executar no Vertex sem autorização específica; a preparação local segue fail-closed.",
                    "",
                    "## Recibos",
                    f"- Manifest: `{output_dir / 'manifest.json'}`",
                    f"- Lote R1-R4: `{output_dir}`",
                    "",
                ]
            ),
            encoding="utf-8",
        )
        cbr._emit_sha256sums(output_dir)
        print(
            json.dumps(
                {
                    "batch_id": BATCH_ID,
                    "positions_reverified": r1_full["positions_count"],
                    "positions_new": 0,
                    "safe_ids": len(safe_ids),
                    "blocked_ids": screening["blocked_ids_count"],
                    "lyrics_imported": live_result["pass1_imported_total"],
                    "lyrics_validated": r3["total_automated_passed"],
                    "vertex_ready": 0,
                    "checkpoint": str(output_dir / "CHECKPOINT.md"),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    except Exception as exc:
        if stage == "R4 single canonical consolidator":
            try:
                state["live_catalog_counts_after_r4_error"] = catalog_counts(
                    config_live.catalog_dir / "catalog.sqlite"
                )
                state["automatic_prepared_after_r4_error"] = automatic_prepared_digest(
                    config_live.catalog_dir / "catalog.sqlite"
                )
            except Exception as probe_error:
                state["post_error_probe_error"] = str(probe_error)
        write_failure_checkpoint(output_dir, stage, exc, state)
        raise


if __name__ == "__main__":
    raise SystemExit(main())
