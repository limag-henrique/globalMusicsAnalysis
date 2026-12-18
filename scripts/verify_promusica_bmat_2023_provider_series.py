"""Verify a Pro-Música/BMAT annual packet from one read-only byte snapshot."""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import date
from pathlib import Path
from typing import Any

from build_promusica_bmat_2023_provider_series import (
    MARKET_REPORT_URL,
    PINNED_CAPTURE_BODY_SHA256,
    PINNED_CAPTURE_MANIFEST_SHA256,
    RANKING_URL,
    TOP_200_SHORT_URL,
    CaptureBundle,
    make_rankings,
    parse_json_object,
    report_top_50,
    series_metadata,
    valid_manifest_sidecar,
    verify_bundle_snapshots,
)

from chart_observatory.sources.promusica import ProMusicaPdfParser


def sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def json_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()


def packet_snapshots(root: Path) -> dict[str, bytes]:
    root = root.resolve(strict=True)
    snapshots: dict[str, bytes] = {}
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        resolved = path.resolve(strict=True)
        if path.is_symlink() or not resolved.is_relative_to(root):
            raise ValueError(f"Packet contains a symlink or file outside its root: {path}")
        snapshots[path.relative_to(root).as_posix()] = path.read_bytes()
    return snapshots


def capture_from_packet(
    snapshots: dict[str, bytes],
    *,
    prefix: str,
    name: str,
    expected_url: str,
    expected_status: int,
) -> CaptureBundle:
    bundle_prefix = f"source-captures/{prefix}/"
    bundle_snapshots = {
        relative[len(bundle_prefix) :]: raw
        for relative, raw in snapshots.items()
        if relative.startswith(bundle_prefix)
    }
    bundle = verify_bundle_snapshots(
        bundle_snapshots,
        expected_manifest_sha256=PINNED_CAPTURE_MANIFEST_SHA256[name],
    )
    capture = bundle.capture
    if capture.get("requested_url") != expected_url:
        raise ValueError(f"Unexpected captured request URL for {name}")
    if type(capture.get("status_code")) is not int or capture["status_code"] != expected_status:
        raise ValueError(f"Unexpected captured status code for {name}")
    if capture.get("body_sha256") != PINNED_CAPTURE_BODY_SHA256[name]:
        raise ValueError(f"Captured response for {name} differs from its pinned body SHA-256")
    trace = capture.get("pacedhttp_trace")
    if (
        not isinstance(trace, list)
        or len(trace) != 1
        or not isinstance(trace[0], dict)
        or trace[0].get("url") != expected_url
        or type(trace[0].get("status")) is not int
        or trace[0]["status"] != expected_status
        or ("body_sha256" in trace[0] and trace[0]["body_sha256"] != capture["body_sha256"])
        or ("raw_bytes_preserved" in trace[0] and trace[0]["raw_bytes_preserved"] is not True)
    ):
        raise ValueError(f"PacedHTTP capture trace did not validate for {name}")
    return bundle


def verify_packet(root: Path) -> dict[str, Any]:
    snapshots = packet_snapshots(root)
    try:
        manifest_bytes = snapshots["manifest.json"]
        sidecar_bytes = snapshots["manifest.sha256"]
        summary_bytes = snapshots["build-summary.json"]
    except KeyError as exc:
        raise ValueError(f"Packet is missing {exc.args[0]}") from exc

    manifest_sha256 = sha256_bytes(manifest_bytes)
    if not valid_manifest_sidecar(sidecar_bytes, manifest_sha256):
        raise ValueError("Packet manifest sidecar does not match the snapshot")
    manifest = parse_json_object(manifest_bytes, "provider-series manifest")
    summary = parse_json_object(summary_bytes, "build summary")

    artifacts = manifest.get("artifacts")
    file_hashes = artifacts.get("files") if isinstance(artifacts, dict) else None
    if not isinstance(file_hashes, dict):
        raise ValueError("Packet manifest has no artifact hash map")
    if set(file_hashes) != set(snapshots) - {"manifest.json", "manifest.sha256"}:
        raise ValueError("Packet file set differs from the manifest artifact file set")
    for relative, expected_hash in file_hashes.items():
        if not isinstance(expected_hash, str) or sha256_bytes(snapshots[relative]) != expected_hash:
            raise ValueError(f"Packet artifact SHA-256 mismatch: {relative}")

    if manifest.get("schema_version") != "annual-provider-series-v1":
        raise ValueError("Unexpected provider-series manifest schema")
    if manifest.get("provider_code") != "PRO_MUSICA_BRASIL":
        raise ValueError("Unexpected provider code")
    if manifest.get("chart_market_code") != "BR" or manifest.get("publisher_country_code") != "BR":
        raise ValueError("Brazilian chart market scope did not validate")
    if type(manifest.get("reporting_year")) is not int or manifest["reporting_year"] != 2023:
        raise ValueError("Unexpected reporting year")
    if type(manifest.get("ranked_entry_count")) is not int or manifest["ranked_entry_count"] != 200:
        raise ValueError("Unexpected ranked entry count")
    if manifest.get("evidence_status") != "primary_source_verified":
        raise ValueError("Primary-source evidence status is missing")
    if "not digital signatures" not in manifest.get("capture_integrity_note", ""):
        raise ValueError("Packet does not describe the limits of local capture pins")

    ranking_bundle = capture_from_packet(
        snapshots,
        prefix="full-ranking",
        name="ranking",
        expected_url=RANKING_URL,
        expected_status=200,
    )
    report_bundle = capture_from_packet(
        snapshots,
        prefix="market-report",
        name="market_report",
        expected_url=MARKET_REPORT_URL,
        expected_status=200,
    )
    link_bundle = capture_from_packet(
        snapshots,
        prefix="official-top200-link",
        name="link_probe",
        expected_url=TOP_200_SHORT_URL,
        expected_status=301,
    )
    for label, bundle in (("ranking", ranking_bundle), ("market report", report_bundle)):
        capture = bundle.capture
        if capture.get("response_url") != capture.get("requested_url"):
            raise ValueError(f"{label} PDF capture changed URLs")
        if not str(capture.get("content_type", "")).lower().startswith("application/pdf"):
            raise ValueError(f"{label} capture is not labeled as a PDF")
        if not bundle.body.startswith(b"%PDF-"):
            raise ValueError(f"{label} source body is not a PDF")
    if link_bundle.capture.get("location") != RANKING_URL:
        raise ValueError("Official short-link capture does not resolve to the ranking PDF")

    source_artifacts = manifest.get("source_artifacts")
    if not isinstance(source_artifacts, list) or len(source_artifacts) != 3:
        raise ValueError("Packet must describe all three source capture bundles")
    source_by_path = {
        item.get("local_path"): item for item in source_artifacts if isinstance(item, dict)
    }
    expected_source_records = (
        (
            "full-ranking.pdf",
            RANKING_URL,
            "source-captures/full-ranking",
            ranking_bundle,
        ),
        (
            "market-report.pdf",
            MARKET_REPORT_URL,
            "source-captures/market-report",
            report_bundle,
        ),
        (
            "source-captures/official-top200-link/response-body.bin",
            TOP_200_SHORT_URL,
            "source-captures/official-top200-link",
            link_bundle,
        ),
    )
    if len(source_by_path) != 3:
        raise ValueError("Source artifact local paths are missing or duplicated")
    for local_path, source_url, capture_path, bundle in expected_source_records:
        item = source_by_path.get(local_path)
        if (
            item is None
            or item.get("url") != source_url
            or item.get("capture_bundle") != capture_path
            or item.get("sha256") != sha256_bytes(bundle.body)
            or item.get("capture_manifest_sha256") != bundle.manifest_sha256
            or item.get("capture_metadata_sha256") != sha256_bytes(bundle.capture_bytes)
        ):
            raise ValueError(f"Source capture record did not validate: {local_path}")

    ranking_pdf = snapshots.get("full-ranking.pdf")
    report_pdf = snapshots.get("market-report.pdf")
    rankings_bytes = snapshots.get("rankings.jsonl")
    if ranking_pdf != ranking_bundle.body or report_pdf != report_bundle.body:
        raise ValueError("PDF aliases differ from their captured source-body snapshots")
    if rankings_bytes is None:
        raise ValueError("Packet has no rankings.jsonl")

    observations = ProMusicaPdfParser().parse(
        ranking_pdf,
        period_start=date(2023, 1, 1),
        period_end=date(2023, 12, 31),
        chart_type="TOP_200_STREAMING_ANNUAL",
        source_document="full-ranking.pdf",
        expected_depth=200,
    )
    ranking_rows = {row.rank: (row.track_title, row.artist) for row in observations}
    expected_rankings = make_rankings(
        observations,
        retrieved_at=ranking_bundle.capture["retrieved_at_utc"],
        source_hash=ranking_bundle.capture["body_sha256"],
        source_url=RANKING_URL,
    )
    if rankings_bytes != expected_rankings:
        raise ValueError("rankings.jsonl differs byte-for-byte from current parser replay")

    context_rows = report_top_50(report_pdf)
    differences = [rank for rank, row in context_rows.items() if ranking_rows.get(rank) != row]
    if differences:
        raise ValueError(f"Market report Top 50 differs from ranking PDF at ranks {differences}")

    series = manifest.get("series")
    if not isinstance(series, list) or len(series) != 1 or not isinstance(series[0], dict):
        raise ValueError("Packet must contain one annual series")
    ranks = series[0].get("positions")
    if json_bytes(series[0]) != json_bytes(series_metadata()):
        raise ValueError("Annual series metadata differs from the expected full series record")
    if not isinstance(ranks, list) or any(type(rank) is not int for rank in ranks):
        raise ValueError("Annual positions must be a list of integer ranks")
    if ranks != list(range(1, 201)):
        raise ValueError("Annual positions are not contiguous ranks 1–200")
    if series[0].get("series_id") != "PRO_MUSICA_BRASIL_BMAT_TOP_200_BR_2023":
        raise ValueError("Unexpected annual series identifier")
    if series[0].get("ranking_file") != "rankings.jsonl":
        raise ValueError("Annual ranking file reference did not validate")
    if series[0].get("period_start") != "2023-01-01" or series[0].get("period_end") != "2023-12-31":
        raise ValueError("Annual chart period did not validate")
    if series[0].get("strict_calendar_year_binding") is not True:
        raise ValueError("Annual chart does not explicitly bind to calendar year 2023")
    if type(series[0].get("reported_depth")) is not int or series[0]["reported_depth"] != 200:
        raise ValueError("The chart's reported depth did not validate")
    if manifest.get("ranking_sha256") != sha256_bytes(rankings_bytes):
        raise ValueError("Manifest ranking hash does not match the snapshot")
    if manifest.get("ranking_file") != "rankings.jsonl":
        raise ValueError("Manifest ranking file reference did not validate")
    if artifacts.get("pinned_capture_manifest_sha256") != PINNED_CAPTURE_MANIFEST_SHA256:
        raise ValueError("Manifest pinned capture hashes do not match the configured anchors")
    crosscheck = artifacts.get("official_top50_crosscheck")
    if (
        not isinstance(crosscheck, dict)
        or type(crosscheck.get("positions_compared")) is not int
        or crosscheck["positions_compared"] != 50
        or type(crosscheck.get("exact_title_artist_matches")) is not int
        or crosscheck["exact_title_artist_matches"] != 50
        or crosscheck.get("source_report") != MARKET_REPORT_URL
    ):
        raise ValueError("Manifest Top 50 cross-check record did not validate")

    expected_summary = {
        "schema_version": "pro-musica-bmat-annual-build-summary-v1",
        "provider_series_id": "PRO_MUSICA_BRASIL_BMAT_TOP_200_BR_2023",
        "ranked_entry_count": 200,
        "rank_range": [1, 200],
        "unique_rank_count": len(ranking_rows),
        "report_context_positions_verified": len(context_rows),
        "report_context_exact_matches": 50,
        "source_body_sha256": ranking_bundle.capture["body_sha256"],
        "ranking_sha256": sha256_bytes(rankings_bytes),
        "aggregate_formula_published": False,
        "core_selection_merged": False,
        "vertex_eligible": False,
    }
    if summary_bytes != json_bytes(expected_summary):
        raise ValueError("Build summary differs from the reconstructed snapshot summary")
    if summary.get("ranked_entry_count") != 200 or summary.get("unique_rank_count") != 200:
        raise ValueError("Build summary position counts did not validate")
    if summary.get("report_context_exact_matches") != 50:
        raise ValueError("Build summary Top 50 cross-check count did not validate")
    if summary.get("source_body_sha256") != ranking_bundle.capture["body_sha256"]:
        raise ValueError("Build summary source-body hash does not match the snapshot")
    if summary.get("ranking_sha256") != sha256_bytes(rankings_bytes):
        raise ValueError("Build summary ranking hash does not match the snapshot")
    if (
        summary.get("vertex_eligible") is not False
        or summary.get("core_selection_merged") is not False
    ):
        raise ValueError("Provider-specific source must remain outside core/Vertex")

    return {
        "status": "verified",
        "provider_series_id": series[0].get("series_id"),
        "ranked_entry_count": len(observations),
        "position_range": [observations[0].rank, observations[-1].rank],
        "top50_exact_title_artist_matches": len(context_rows),
        "parser_jsonl_byte_exact": True,
        "capture_bundles_verified": 3,
        "pinned_capture_manifest_sha256": PINNED_CAPTURE_MANIFEST_SHA256,
        "packet_manifest_sha256": manifest_sha256,
        "source_rankings_sha256": sha256_bytes(rankings_bytes),
        "core_selection_merged": False,
        "vertex_eligible": False,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packet", type=Path)
    return parser.parse_args()


if __name__ == "__main__":
    print(json.dumps(verify_packet(parse_args().packet), ensure_ascii=False, indent=2))
