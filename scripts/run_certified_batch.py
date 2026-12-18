"""CLI entrypoint for executing an offline, idempotent certified batch (R1-R5)."""

from __future__ import annotations

import argparse
import json
import sqlite3
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path

from chart_observatory.certified_batch_runner import (
    BatchRunConfig,
    CellSpec,
    default_m1_config,
    emit_m2_reconciliation_batch,
    parse_cell_specs,
    run_certified_batch,
)


def _overlay_remaining_multisource_cells(
    overlay_path: Path, exclude: tuple[CellSpec, ...]
) -> tuple[CellSpec, ...]:
    excluded = {(c.country_code, c.year) for c in exclude}
    with closing(sqlite3.connect(overlay_path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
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
        CellSpec(country, int(year))
        for country, year in rows
        if (country, int(year)) not in excluded
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--project-root",
        type=Path,
        default=Path(__file__).resolve().parents[1],
        help="Repository root directory.",
    )
    parser.add_argument(
        "--batch-id",
        default="batch-01-certified-multisource-core-17pos-16tracks",
        help="Batch identifier and default output directory name.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Explicit output directory (defaults to <project-root>/outputs/<batch-id>).",
    )
    parser.add_argument(
        "--cell",
        action="append",
        default=[],
        help="Country/year cell filter like CO/2018 (repeatable).",
    )
    parser.add_argument(
        "--cells-preset",
        choices=["m1", "overlay-v2-multisource-remaining", "m2-reconciliation"],
        default="m1",
        help="Preset cell selection when --cell is not given.",
    )
    parser.add_argument(
        "--min-distinct-sources",
        type=int,
        default=2,
        help="Minimum distinct_source_count in overlay_v2.",
    )
    parser.add_argument(
        "--agy-handoff",
        type=Path,
        default=None,
        help=(
            "Explicit Antigravity handoff JSON path "
            "(defaults to M1 handoff only for --cells-preset m1)."
        ),
    )
    parser.add_argument(
        "--no-agy-handoff",
        action="store_true",
        help="Skip Antigravity handoff adapter.",
    )
    parser.add_argument(
        "--apply-catalog",
        action="store_true",
        help="After isolated staging passes, incorporate via single-writer msvcrt lock.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    project_root = args.project_root.resolve()
    base = default_m1_config(project_root, apply_catalog=args.apply_catalog)

    if args.cells_preset == "m2-reconciliation" and not args.cell:
        batch_id = (
            args.batch_id
            if args.batch_id != "batch-01-certified-multisource-core-17pos-16tracks"
            else "batch-02c-agy-lrclib-conflicts-and-zenodo-tr-reconciliation"
        )
        output_dir = (args.output_dir or (project_root / "outputs" / batch_id)).resolve()
        manifest = emit_m2_reconciliation_batch(
            project_root,
            batch_id=batch_id,
            output_dir=output_dir,
            overlay_v2_path=base.overlay_v2_path,
            quota_catalog_path=base.quota_catalog_path,
            catalog_db_path=base.catalog_dir / "catalog.sqlite",
            provenance_jsonl_path=base.provenance_jsonl_path,
            quarantine_path=base.quarantine_path,
            review_evidence_path=base.review_evidence_path,
            revision_registry_path=base.revision_registry_path,
            agy_handoff_path=(
                args.agy_handoff.resolve()
                if args.agy_handoff is not None
                else base.agy_handoff_path
            ),
            database_url=base.database_url,
        )
        summary = {
            "batch_id": manifest["batch_id"],
            "mode": manifest["mode"],
            "network_calls_made": manifest["network_calls_made"],
            "dispatch_allowed": manifest["dispatch_allowed"],
            "vertex_calls_made": manifest["vertex_calls_made"],
            "cost_usd": manifest["cost_usd"],
            "positions_admitted": manifest["positions_admitted"],
            "distinct_tracks": manifest["distinct_tracks"],
            "vertex_ready": manifest["vertex_ready"],
            "live_catalog_applied": manifest["live_catalog_incorporation"]["applied"],
            "live_catalog_pass1": manifest["live_catalog_incorporation"]["pass1_imported_total"],
            "live_catalog_pass2": manifest["live_catalog_incorporation"]["pass2_imported_total"],
            "m2_unified_reconciliation": manifest["m2_unified_reconciliation"],
            "manifest_path": str(output_dir / "manifest.json"),
        }
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0

    if args.cell:
        cells = parse_cell_specs(args.cell)
        expected_positions = None
        expected_distinct = None
        expected_quotas = None
    elif args.cells_preset == "overlay-v2-multisource-remaining":
        cells = _overlay_remaining_multisource_cells(base.overlay_v2_path, base.cells)
        expected_positions = None
        expected_distinct = None
        expected_quotas = None
    else:
        cells = base.cells
        expected_positions = base.expected_positions
        expected_distinct = base.expected_distinct_tracks
        expected_quotas = base.expected_quotas

    if args.no_agy_handoff:
        agy_handoff_path = None
    elif args.agy_handoff is not None:
        agy_handoff_path = args.agy_handoff.resolve()
    elif args.cell or args.cells_preset != "m1":
        agy_handoff_path = None
    else:
        agy_handoff_path = base.agy_handoff_path

    output_dir = (args.output_dir or (project_root / "outputs" / args.batch_id)).resolve()
    config = BatchRunConfig(
        project_root=project_root,
        batch_id=args.batch_id,
        output_dir=output_dir,
        cells=cells,
        quota_catalog_path=base.quota_catalog_path,
        overlay_v2_path=base.overlay_v2_path,
        catalog_dir=base.catalog_dir,
        provenance_jsonl_path=base.provenance_jsonl_path,
        quarantine_path=base.quarantine_path,
        review_evidence_path=base.review_evidence_path,
        revision_registry_path=base.revision_registry_path,
        agy_handoff_path=agy_handoff_path,
        min_distinct_sources=args.min_distinct_sources,
        database_url=base.database_url,
        apply_catalog=args.apply_catalog,
        expected_positions=expected_positions,
        expected_distinct_tracks=expected_distinct,
        expected_quotas=expected_quotas,
    )
    manifest = run_certified_batch(config)
    summary = {
        "batch_id": manifest["batch_id"],
        "network_calls_made": manifest["network_calls_made"],
        "dispatch_allowed": manifest["dispatch_allowed"],
        "vertex_calls_made": manifest["vertex_calls_made"],
        "cost_usd": manifest["cost_usd"],
        "positions_admitted": manifest["positions_admitted"],
        "agy_handoff_positions_admitted_2018_2025": manifest[
            "agy_handoff_positions_admitted_2018_2025"
        ],
        "distinct_tracks": manifest["distinct_tracks"],
        "lyrics_reused": manifest["lyrics_reused"],
        "lyrics_newly_imported": manifest["lyrics_newly_imported"],
        "lyrics_validated": manifest["lyrics_validated"],
        "vertex_ready": manifest["vertex_ready"],
        "isolated_staging_pass1": manifest["isolated_staging_catalog_counts"]["pass1_imported"],
        "isolated_staging_pass2": manifest["isolated_staging_catalog_counts"]["pass2_imported"],
        "live_catalog_applied": manifest["live_catalog_incorporation"]["applied"],
        "live_catalog_pass1": manifest["live_catalog_incorporation"]["pass1_imported_total"],
        "live_catalog_pass2": manifest["live_catalog_incorporation"]["pass2_imported_total"],
        "manifest_path": str(output_dir / "manifest.json"),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
