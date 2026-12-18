"""Run exact single-source annual positions through the certified lyric gates."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from contextlib import closing
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import run_screened_m2_batch as screened
from chart_observatory import certified_batch_runner as cbr


BATCH_ID = "batch-02b-certified-single-source-exact-20261126T1304BRT-v1"
RESERVED_CELLS = {
    ("NG", 2019),
    ("RU", 2024),
    ("PK", 2020),
    ("ET", 2025),
}


def discover_cells(base: cbr.BatchRunConfig) -> tuple[cbr.CellSpec, ...]:
    excluded = RESERVED_CELLS | {(cell.country_code, cell.year) for cell in base.cells}
    uri = base.overlay_v2_path.resolve().as_uri() + "?mode=ro"
    with closing(cbr.sqlite3.connect(uri, uri=True)) as conn:
        rows = conn.execute(
            """
            SELECT DISTINCT country_code, year
            FROM overlay_positions
            WHERE distinct_source_count = 1
              AND calendar_status = 'CALENDAR_ELIGIBLE'
              AND year <= 2025
              AND v10_provider = 'KAGGLE_GONZALOPEZGIL_V151'
            ORDER BY country_code, year
            """
        ).fetchall()
    return tuple(
        cbr.CellSpec(country, int(year))
        for country, year in rows
        if (country, int(year)) not in excluded
    )


def restrict_r1_to_exact_single_source(
    r1_all: dict[str, object], config: cbr.BatchRunConfig
) -> dict[str, object]:
    positions = [
        pos
        for pos in r1_all["positions"]
        if pos["distinct_source_count"] == 1
        and pos["provider"] == "KAGGLE_GONZALOPEZGIL_V151"
        and pos["year"] <= 2025
    ]
    candidate_ids = list(dict.fromkeys(pos["v10_candidate_id"] for pos in positions))
    by_cell = {cell.label(): 0 for cell in config.cells}
    quota_by_cell: dict[str, int] = {}
    memberships: dict[str, list[dict[str, object]]] = {}
    for pos in positions:
        cell = f"{pos['country_code']}/{pos['year']}"
        by_cell[cell] = by_cell.get(cell, 0) + 1
        quota_by_cell[cell] = int(pos["quota"])
        memberships.setdefault(pos["v10_candidate_id"], []).append(
            {
                "country_code": pos["country_code"],
                "year": pos["year"],
                "position": pos["rank"],
                "platform": "SPOTIFY",
                "selection_status": pos["calendar_status"],
            }
        )
    shared = {cid: rows for cid, rows in memberships.items() if len(rows) > 1}
    r1 = dict(r1_all)
    r1.update(
        {
            "batch_id": BATCH_ID,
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
            "shared_tracks_in_batch": shared,
            "memberships_by_candidate": memberships,
            "year_2026_positions_in_batch": 0,
            "batch_tracks_2026_segregated_memberships": {
                cid: rows
                for cid, rows in r1_all["batch_tracks_2026_segregated_memberships"].items()
                if cid in set(candidate_ids)
            },
        }
    )
    return r1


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

    screened.BATCH_ID = BATCH_ID
    base = cbr.default_m1_config(project_root, apply_catalog=True)
    cells = discover_cells(base)
    config_live = replace(
        base,
        batch_id=BATCH_ID,
        output_dir=output_dir,
        cells=cells,
        min_distinct_sources=1,
        apply_catalog=True,
        expected_positions=None,
        expected_distinct_tracks=None,
        expected_quotas=None,
        agy_handoff_path=None,
    )
    state: dict[str, object] = {"selected_cells": len(cells), "batch_id": BATCH_ID}
    stage = "R1 exact single-source selection"
    try:
        r1_all = cbr.run_r1_discover(config_live)
        r1_full = restrict_r1_to_exact_single_source(r1_all, config_live)
        r1_full["selection_rule"] = {
            "distinct_source_count": "exactly 1",
            "calendar_status": "CALENDAR_ELIGIBLE",
            "provider": "KAGGLE_GONZALOPEZGIL_V151",
            "year_max_inclusive": 2025,
            "reserved_cells_excluded": [f"{country}/{year}" for country, year in sorted(RESERVED_CELLS)],
            "m1_cells_excluded": [cell.label() for cell in base.cells],
            "Zenodo_alternate_provider_positions_excluded": 8,
        }
        state.update(
            {
                "positions_reverified": r1_full["positions_count"],
                "distinct_candidate_ids": r1_full["distinct_tracks_count"],
                "r1_all_kgl_positions_before_exact_source_filter": r1_all["positions_count"],
            }
        )
        if r1_full["positions_count"] != 1005:
            raise RuntimeError(
                "Current exact KGL single-source count changed: expected 1005 "
                f"positions from read-only preflight, got {r1_full['positions_count']}"
            )
        if len({(p["country_code"], p["year"], p["rank"]) for p in r1_full["positions"]}) != r1_full["positions_count"]:
            raise RuntimeError("Duplicate country/year/position key in exact single-source R1")
        screened.write_json(output_dir / "r1_discovery_receipt.json", r1_full)
        screened.write_json(
            output_dir / "r1_cell_scan_receipt.json",
            {
                "cells_scanned": len(cells),
                "r1_rows_at_minimum_source_count_1": r1_all["positions_count"],
                "r1_rows_retained_exactly_source_count_1": r1_full["positions_count"],
                "positions_by_cell": r1_full["counts_by_cell"],
            },
        )

        stage = "preapply backup and frozen catalog snapshot"
        logical_dir, backup_manifest = screened.make_backup_and_snapshot(
            output_dir=output_dir,
            live_catalog_dir=config_live.catalog_dir,
            project_root=project_root,
        )
        config_read = replace(config_live, catalog_dir=logical_dir, apply_catalog=False)

        stage = "lyric screening"
        screening, safe_ids = screened.screen_candidates(
            r1_full=r1_full,
            catalog_snapshot=logical_dir,
            project_root=project_root,
            output_dir=output_dir,
            config=config_live,
        )
        safe_counts = screening["safe_counts_by_source"]
        screened.write_json(output_dir / "screening_report.json", screening)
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
        state["screening"] = {
            "candidate_ids": r1_full["distinct_tracks_count"],
            "safe_ids": len(safe_ids),
            "safe_positions": screening["safe_position_memberships"],
            "blocked_ids": screening["blocked_ids_count"],
            "blocked_positions": screening["blocked_position_memberships"],
            "safe_counts_by_source": safe_counts,
        }
        r1_safe = screened.filter_r1(r1_full, safe_ids, config_live)
        screened.write_json(output_dir / "screened_r1_positions_receipt.json", r1_safe)

        stage = "R2 provenance and offline staging"
        r2 = cbr.run_r2_provenance_and_staging(config_read, r1_safe)
        screened.write_json(output_dir / "r2_provenance_and_staging_receipt.json", r2)
        state["r2_lrclib_reused"] = r2["lrclib_reused_count"]
        state["r2_genius_reverified"] = r2["genius_reverified_count"]
        if r2["lrclib_reused_count"] != safe_counts.get("LRCLIB", 0):
            raise RuntimeError("R2 LRCLIB count differs from pre-R2 screen")
        if r2["genius_reverified_count"] != safe_counts.get("GENIUS", 0):
            raise RuntimeError("R2 Genius count differs from pre-R2 screen")

        stage = "R3 lyric validation and classification gate"
        r3 = cbr.run_r3_validation_and_gate(config_read, r1_safe, r2)
        screened.write_json(output_dir / "r3_validation_and_gate_receipt.json", r3)
        state["r3_automated_passed"] = r3["total_automated_passed"]
        if r3["batch1_automated_passed"] != len(safe_ids):
            raise RuntimeError("R3 pass count differs from exact-screened safe IDs")

        stage = "pre-R4 guard"
        if cbr._input_digests(config_live) != r1_full["pre_run_input_sha256"]:
            raise RuntimeError("Canonical source inputs changed between R1 and pre-R4")
        live_reports = project_root / "data" / "runtime" / "final-pipeline"
        current_hashes = screened.live_file_hashes(config_live.catalog_dir, live_reports)
        if current_hashes != backup_manifest["source_hashes_before_copy"]:
            raise RuntimeError("Live catalog or paired reports changed after the preapply backup")
        screened.probe_catalog_lock(config_live.catalog_dir / "owner.lock")
        auto_before = screened.automatic_prepared_digest(config_live.catalog_dir / "catalog.sqlite")
        if auto_before != (
            backup_manifest["automatic_prepared"]["rows_sha256"],
            backup_manifest["automatic_prepared"]["count"],
        ):
            raise RuntimeError("automatic_prepared changed since the preapply backup")

        stage = "R4 single canonical consolidator"
        r4 = cbr.run_r4_staging_and_incorporation(config_live, r1_safe, r2, r3)
        screened.write_json(output_dir / "r4_staging_and_vertex_receipt.json", r4)
        live = r4["live_catalog_incorporation"]
        if not live["applied"] or not live["idempotency_verified"] or live["pass2_imported_total"] != 0:
            raise RuntimeError("R4 apply or idempotency receipt failed")
        if live["pass1_imported_agy"] != 0:
            raise RuntimeError("Unexpected AGY handoff was included in single-source batch")
        auto_after = screened.automatic_prepared_digest(config_live.catalog_dir / "catalog.sqlite")
        if auto_after != auto_before:
            raise RuntimeError("R4 changed automatic_prepared rows")

        stage = "R5 batch checkpoint"
        screened.write_json(
            output_dir / "r2_r3_validation_receipt.json",
            {"r2_provenance_and_staging": r2, "r3_validation_and_gate": r3},
        )
        manifest: dict[str, object] = {
            "schema_version": "screened-single-source-certified-batch-v1",
            "batch_id": BATCH_ID,
            "generated_at_brt": datetime.now(ZoneInfo("America/Sao_Paulo")).isoformat(),
            "source_method": {
                "overlay": "v10 annual certificate overlay v2",
                "position_filters": [
                    "distinct_source_count = 1 exactly",
                    "calendar_status = CALENDAR_ELIGIBLE",
                    "year <= 2025",
                    "provider = KAGGLE_GONZALOPEZGIL_V151",
                    "exact country/year/rank/candidate/title/artist/provider match against quota_catalog",
                ],
                "m1_cells_excluded": [cell.label() for cell in base.cells],
                "other_front_reservations_excluded": [f"{country}/{year}" for country, year in sorted(RESERVED_CELLS)],
                "alternate_provider_held_separately": {
                    "ZENODO_23645386_SPOTIFY_positions": 8,
                    "note": "They match quota_catalog, but the certified R1 provider gate is KGL; route separately without mixing provider series.",
                },
            },
            "selection": {
                "cells": len(cells),
                "positions_reverified_existing": r1_full["positions_count"],
                "positions_new_quota_slots": 0,
                "additional_evidence_at_existing_position": 0,
                "position_keys_unique": True,
                "position_memberships_with_lyric_clearance": r1_safe["positions_count"],
                "position_memberships_held_with_lyric_review": screening["blocked_position_memberships"],
                "positions_by_cell": r1_full["counts_by_cell"],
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
                "newly_imported_pass1": live["pass1_imported_total"],
                "newly_imported_genius": live["pass1_imported_genius"],
                "newly_imported_agy": live["pass1_imported_agy"],
                "validated_automatically": r3["total_automated_passed"],
                "blocked_ids_in_review": screening["blocked_ids_count"],
                "blocked_memberships_in_review": screening["blocked_position_memberships"],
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
                "applied": live["applied"],
                "mode": live["mode"],
                "pass1_imported": live["pass1_imported_total"],
                "pass2_imported": live["pass2_imported_total"],
                "idempotency_verified": live["idempotency_verified"],
                "automatic_prepared_rows_unchanged": True,
                "automatic_prepared_count": auto_after[1],
                "automatic_prepared_sha256": auto_after[0],
                "preapply_backup": str(output_dir / "preapply-backup"),
            },
            "network_calls_made": 0,
            "canonical_inputs_sha256": r1_full["pre_run_input_sha256"],
            "receipt_paths": {
                "r1_full": str(output_dir / "r1_discovery_receipt.json"),
                "r1_cell_scan": str(output_dir / "r1_cell_scan_receipt.json"),
                "screening": str(output_dir / "screening_report.json"),
                "review_queue": str(output_dir / "screening_review_queue.jsonl"),
                "r2": str(output_dir / "r2_provenance_and_staging_receipt.json"),
                "r3": str(output_dir / "r3_validation_and_gate_receipt.json"),
                "r4": str(output_dir / "r4_staging_and_vertex_receipt.json"),
                "backup_manifest": str(output_dir / "preapply-backup" / "backup_manifest.json"),
            },
        }
        screened.write_json(output_dir / "manifest.json", manifest)
        safe_source_summary = ", ".join(f"{k} {v}" for k, v in sorted(safe_counts.items()))
        checkpoint = [
            f"# CHECKPOINT — {BATCH_ID}",
            "",
            f"- Gerado (BRT): `{manifest['generated_at_brt']}`.",
            "- Fonte consultada: overlay anual v2 + quota_catalog; provedor KGL v151, uma fonte por posição, calendário anual elegível, anos fechados até 2025.",
            f"- Vagas novas: `0`; posições existentes revalidadas: `{r1_full['positions_count']}` em `{len(cells)}` células; chaves únicas país/ano/posição.",
            f"- Memberships de posição com letra liberada: `{r1_safe['positions_count']}`; memberships em revisão: `{screening['blocked_position_memberships']}` de `{screening['blocked_ids_count']}` IDs.",
            f"- Letras novas descobertas por rede: `0`; LRCLIB reutilizadas: `{r2['lrclib_reused_count']}`; Genius reextraídas offline: `{r2['genius_reverified_count']}`.",
            f"- IDs liberados por origem: `{safe_source_summary}`; letras importadas (R4 pass 1): `{live['pass1_imported_total']}`; validadas (R3): `{r3['total_automated_passed']}`.",
            f"- Vertex: `0` prontas, `0` chamadas, dispatch `false`, custo `$0`; `automatic_prepared` inalterada.",
            f"- Consolidador: `{live['mode']}`; pass 2 `{live['pass2_imported_total']}`; idempotência verificada.",
            "",
            "## Fontes e decisões",
            "- R1 compara cada cota, posição, candidate ID, título, artista, provider e calendar status com quota_catalog; 2026 foi segregado.",
            "- A tabela de cotas tem `1,005` posições KGL com distinct_source_count=1 no overlay atual; o checkpoint M1 estimava `1,009` antes da atualização dos certificados.",
            "- O overlay tem mais 8 posições TR de ZENODO_23645386_SPOTIFY com cota/candidate exatos; ficaram fora desta série KGL para revisão/importação separada por provider.",
            "- O backup pré-R4 preserva catálogo físico e sidecars, relatórios associados e snapshot lógico; relatórios vivos não foram sobrescritos.",
            "",
            "## Pendências e próxima ação executável",
            f"- Revisar `{screening['blocked_ids_count']}` IDs na fila local; não importar sem resolver correspondência, completude, quarentena ou fonte suspensa.",
            "- Fazer lote separado para os 8 registros Zenodo TR, com gate de provider próprio e mesma conferência exata da cota; não reclassificá-los como KGL.",
            "- Prosseguir depois para células sem posição elegível em M1/M2 e rotas nacionais de evidência anual; preservar reservas de NG/2019, RU/2024, PK/2020 e ET/2025.",
            "- Não executar no Vertex sem autorização específica.",
            "",
            "## Recibos",
            f"- Manifest: `{output_dir / 'manifest.json'}`",
            f"- Lote R1-R4: `{output_dir}`",
            "",
        ]
        (output_dir / "CHECKPOINT.md").write_text("\n".join(checkpoint), encoding="utf-8")
        cbr._emit_sha256sums(output_dir)
        print(
            json.dumps(
                {
                    "batch_id": BATCH_ID,
                    "positions_reverified": r1_full["positions_count"],
                    "candidate_ids": r1_full["distinct_tracks_count"],
                    "safe_ids": len(safe_ids),
                    "blocked_ids": screening["blocked_ids_count"],
                    "lyrics_imported": live["pass1_imported_total"],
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
                state["live_catalog_counts_after_r4_error"] = screened.catalog_counts(
                    config_live.catalog_dir / "catalog.sqlite"
                )
                state["automatic_prepared_after_r4_error"] = screened.automatic_prepared_digest(
                    config_live.catalog_dir / "catalog.sqlite"
                )
            except Exception as probe_error:
                state["post_error_probe_error"] = str(probe_error)
        screened.write_failure_checkpoint(output_dir, stage, exc, state)
        raise


if __name__ == "__main__":
    raise SystemExit(main())
