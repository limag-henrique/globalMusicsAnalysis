"""Build an isolated v58 candidate from a provider-validated annual-series packet."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

from verify_promusica_bmat_2023_provider_series import verify_packet

from chart_observatory.provider_series_revision import (
    ACTIVE_MARKER,
    PROVIDER_ROOT,
    build_provider_series_v58_candidate,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PACKET = (
    PROVIDER_ROOT
    / "pro-musica-brasil-bmat-2023-annual-reverified-20261124"
)
DEFAULT_OUTPUT = (
    PROVIDER_ROOT
    / "revisions"
    / "provider-series-v58-candidate-promusica-bmat-br-2023-20261124-01"
)
VALIDATOR_PATH = "scripts/verify_promusica_bmat_2023_provider_series.py"


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def make_validation_receipt(
    project_root: Path,
    packet_dir: Path,
    verification: dict[str, Any],
) -> dict[str, Any]:
    manifest = json.loads((packet_dir / "manifest.json").read_text(encoding="utf-8"))
    manifest_series = manifest["series"]
    rows_by_series: dict[str, list[dict[str, Any]]] = {}
    for line in (packet_dir / "rankings.jsonl").read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        series_id = row.get("series_id")
        if series_id is None and len(manifest_series) == 1:
            series_id = manifest_series[0]["series_id"]
        if not isinstance(series_id, str):
            raise ValueError("Rankings rows cannot be mapped to the manifest series")
        rows_by_series.setdefault(series_id, []).append(row)
    series = [
        {
            "series_id": metadata["series_id"],
            "row_count": len(rows_by_series[metadata["series_id"]]),
            "ordered_positions": [
                row["position"] for row in rows_by_series[metadata["series_id"]]
            ],
        }
        for metadata in manifest["series"]
    ]
    return {
        "schema_version": "provider-series-validation-receipt-v1",
        "status": verification["status"],
        "validator_path": VALIDATOR_PATH,
        "validator_sha256": sha256_file(project_root / VALIDATOR_PATH),
        "packet_manifest_sha256": verification["packet_manifest_sha256"],
        "source_rankings_sha256": verification["source_rankings_sha256"],
        "ranked_entry_count": verification["ranked_entry_count"],
        "series": series,
        "core_selection_merged": verification["core_selection_merged"],
        "vertex_eligible": verification["vertex_eligible"],
        "source_validation": verification,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, default=PROJECT_ROOT)
    parser.add_argument("--parent-marker", type=Path, default=ACTIVE_MARKER)
    parser.add_argument("--parent-candidate", type=Path)
    parser.add_argument("--provider-packet", type=Path, default=DEFAULT_PACKET)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    project_root = args.project_root.resolve(strict=True)
    packet_dir = args.provider_packet
    if not packet_dir.is_absolute():
        packet_dir = project_root / packet_dir
    packet_dir = packet_dir.resolve(strict=True)

    # The provider-specific verifier independently re-parses the source PDF and
    # validates the packet before its receipt is handed to the generic builder.
    verification = verify_packet(packet_dir)
    validation_receipt = make_validation_receipt(
        project_root,
        packet_dir,
        verification,
    )
    result = build_provider_series_v58_candidate(
        project_root=project_root,
        parent_marker_path=args.parent_marker,
        parent_candidate_dir=args.parent_candidate,
        provider_packet_dir=packet_dir,
        provider_validation_receipt=validation_receipt,
        output_dir=args.output_dir,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
