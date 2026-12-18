"""Build a provenance-bound, review-only Pro-Música/BMAT Brazil 2023 series."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import tempfile
import unicodedata
from dataclasses import dataclass
from datetime import date
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import pdfplumber

from chart_observatory.sources.promusica import ProMusicaPdfParser

RANKING_URL = (
    "https://pro-musicabr.org.br/wp-content/uploads/2024/03/"
    "TOP-200-Chart-de-Streaming-Janeiro-a-Dezembro-de-2023-com-marcacao-nas-linhas.pdf"
)
MARKET_REPORT_URL = (
    "https://pro-musicabr.org.br/wp-content/uploads/2024/03/Mercado-Brasileiro-em-2023.pdf"
)
TOP_200_SHORT_URL = "https://tinyurl.com/top-200-chart-streaming"
PINNED_CAPTURE_MANIFEST_SHA256 = {
    "ranking": "ccf96de2525e2375ce7d7df6e0e4cf515f8c9461828fa12f7173c77d9baf7b3a",
    "market_report": "55d2fa1137d635b06111e12d3efa76865f1376bf82773b8f617261a4152ac74c",
    "link_probe": "d4e434d856e34d97d61390ed9c4b3bad6cd39d107968a5c64996c4050d4d025b",
}
PINNED_CAPTURE_BODY_SHA256 = {
    "ranking": "9fb5c49c275aeffa3a0d063c320ec9744ca862087e31d27b2a61241d421c4f6d",
    "market_report": "058f1d5c8575dd9bd816c7305097e3c5031dd3038f45bfa5e96d492949a44316",
    "link_probe": "3e55de698e66521e779681b62d0c1e6f6dcd923884605f7e8e261f22902040b3",
}


@dataclass(frozen=True)
class CaptureBundle:
    capture: dict[str, Any]
    capture_bytes: bytes
    body: bytes
    manifest_bytes: bytes
    manifest_sidecar_bytes: bytes
    manifest_sha256: str
    files: dict[str, bytes]


def sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def parse_json_object(raw: bytes, label: str) -> dict[str, Any]:
    value = json.loads(raw.decode("utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object: {label}")
    return value


def valid_manifest_sidecar(raw: bytes, manifest_sha256: str) -> bool:
    line = f"{manifest_sha256}  manifest.json".encode("ascii")
    return raw in (line + b"\n", line + b"\r\n")


def verify_bundle_snapshots(
    snapshots: dict[str, bytes], *, expected_manifest_sha256: str
) -> CaptureBundle:
    try:
        manifest_bytes = snapshots["manifest.json"]
        manifest_sidecar_bytes = snapshots["manifest.sha256"]
    except KeyError as exc:
        raise ValueError(f"Capture bundle is missing {exc.args[0]}") from exc
    manifest_sha256 = sha256_bytes(manifest_bytes)
    if manifest_sha256 != expected_manifest_sha256:
        raise ValueError("Capture manifest does not match its pinned SHA-256")
    if not valid_manifest_sidecar(manifest_sidecar_bytes, manifest_sha256):
        raise ValueError("Capture manifest sidecar mismatch")

    manifest = parse_json_object(manifest_bytes, "capture manifest")
    if manifest.get("schema_version") != "pro-musica-capture-manifest-v1":
        raise ValueError("Unexpected capture manifest schema")
    if type(manifest.get("status_code")) is not int:
        raise ValueError("Capture manifest status code must be an integer")
    files = manifest.get("files")
    if not isinstance(files, dict) or set(files) != {"capture.json", "response-body.bin"}:
        raise ValueError("Capture manifest must bind capture.json and response-body.bin")
    for relative, expected_hash in files.items():
        if not isinstance(relative, str) or not isinstance(expected_hash, str):
            raise ValueError("Capture manifest file map must contain string paths and hashes")
        actual = snapshots.get(relative)
        if actual is None:
            raise ValueError(f"Capture artifact is missing from its snapshot: {relative}")
        if sha256_bytes(actual) != expected_hash:
            raise ValueError(f"Capture artifact hash mismatch: {relative}")

    capture_bytes = snapshots["capture.json"]
    body = snapshots["response-body.bin"]
    capture = parse_json_object(capture_bytes, "capture metadata")
    if (
        type(capture.get("status_code")) is not int
        or capture["status_code"] != manifest["status_code"]
    ):
        raise ValueError("Capture metadata status code differs from its manifest snapshot")
    if capture.get("body_sha256") != sha256_bytes(body):
        raise ValueError("Captured response body hash mismatch")
    return CaptureBundle(
        capture=capture,
        capture_bytes=capture_bytes,
        body=body,
        manifest_bytes=manifest_bytes,
        manifest_sidecar_bytes=manifest_sidecar_bytes,
        manifest_sha256=manifest_sha256,
        files={name: snapshots[name] for name in files},
    )


def read_capture_bundle(root: Path, *, expected_manifest_sha256: str) -> CaptureBundle:
    root = root.resolve(strict=True)
    manifest_path = root / "manifest.json"
    manifest_bytes = manifest_path.read_bytes()
    manifest_sha256 = sha256_bytes(manifest_bytes)
    if manifest_sha256 != expected_manifest_sha256:
        raise ValueError(f"Capture manifest does not match its pinned SHA-256: {root}")
    sidecar_bytes = (root / "manifest.sha256").read_bytes()
    if not valid_manifest_sidecar(sidecar_bytes, manifest_sha256):
        raise ValueError(f"Capture manifest sidecar mismatch: {root}")

    manifest = parse_json_object(manifest_bytes, str(manifest_path))
    files = manifest.get("files")
    if not isinstance(files, dict) or set(files) != {"capture.json", "response-body.bin"}:
        raise ValueError(f"Capture manifest has no file map: {root}")
    snapshots = {"manifest.json": manifest_bytes, "manifest.sha256": sidecar_bytes}
    for relative, expected_hash in files.items():
        if not isinstance(relative, str) or not isinstance(expected_hash, str):
            raise ValueError(f"Invalid capture manifest file map: {root}")
        candidate = Path(relative)
        if candidate.is_absolute() or "\\" in relative or ".." in candidate.parts:
            raise ValueError(f"Capture artifact path is unsafe: {relative}")
        path = (root / candidate).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise ValueError(f"Capture artifact is missing or outside its root: {relative}")
        snapshots[relative] = path.read_bytes()
    return verify_bundle_snapshots(snapshots, expected_manifest_sha256=expected_manifest_sha256)


def verify_pdf_capture(
    root: Path, expected_url: str, *, expected_manifest_sha256: str, expected_body_sha256: str
) -> CaptureBundle:
    bundle = read_capture_bundle(root, expected_manifest_sha256=expected_manifest_sha256)
    capture, body = bundle.capture, bundle.body
    if capture.get("requested_url") != expected_url:
        raise ValueError(f"Unexpected source URL in capture: {capture.get('requested_url')}")
    if capture.get("response_url") != expected_url:
        raise ValueError("PDF capture followed a redirect or changed its URL")
    if type(capture.get("status_code")) is not int or capture["status_code"] != 200:
        raise ValueError("PDF capture status code is not the expected integer 200")
    if not body.startswith(b"%PDF-"):
        raise ValueError("Official PDF response was not a successful PDF")
    if not str(capture.get("content_type", "")).lower().startswith("application/pdf"):
        raise ValueError("Official PDF response has an unexpected content type")
    if capture.get("body_sha256") != expected_body_sha256:
        raise ValueError("PDF body does not match its pinned SHA-256")
    parsed = urlparse(expected_url)
    if parsed.scheme != "https" or parsed.hostname != "pro-musicabr.org.br":
        raise ValueError("Source PDF is not hosted on the official Pro-Música domain")
    trace = capture.get("pacedhttp_trace")
    if (
        not isinstance(trace, list)
        or len(trace) != 1
        or type(trace[0].get("status")) is not int
        or trace[0]["status"] != 200
        or trace[0].get("body_sha256") != capture.get("body_sha256")
        or trace[0].get("raw_bytes_preserved") is not True
    ):
        raise ValueError("Capture lacks one matching PacedHTTP response event")
    return bundle


def normalize_heading(value: str | None) -> str:
    decomposed = unicodedata.normalize("NFKD", (value or "").casefold())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def normalize_text(value: str) -> str:
    return " ".join(value.split())


def report_top_50(raw: bytes) -> dict[int, tuple[str, str]]:
    """Read the top 50 from the linked Brazilian market report's chart pages."""

    result: dict[int, tuple[str, str]] = {}
    with pdfplumber.open(BytesIO(raw)) as pdf:
        report_text = "\n".join(page.extract_text() or "" for page in pdf.pages)
        normalized_report = normalize_heading(report_text)
        if "mercado brasileiro" not in normalized_report or "2023" not in normalized_report:
            raise ValueError("Market-context report does not identify the Brazilian 2023 report")

        for page in pdf.pages:
            text = page.extract_text() or ""
            normalized_page = normalize_heading(text)
            if "top 200" not in normalized_page or "posicao musica artista" not in normalized_page:
                continue
            words = page.extract_words(x_tolerance=2, y_tolerance=2)
            anchors = sorted(
                [
                    (int(word["text"]), float(word["top"]))
                    for word in words
                    if 450 <= word["x0"] < 510
                    and re.fullmatch(r"[0-9]{1,3}", word["text"])
                    and 1 <= int(word["text"]) <= 50
                ],
                key=lambda item: item[1],
            )
            for index, (rank, top) in enumerate(anchors):
                if rank in result:
                    raise ValueError(f"Duplicate rank {rank} in market-context report")
                bottom = anchors[index + 1][1] - 3 if index + 1 < len(anchors) else top + 80
                row_words = [
                    word for word in words if top - 3 <= word["top"] < bottom and word["x0"] >= 600
                ]
                ordered = sorted(row_words, key=lambda word: (word["top"], word["x0"]))
                title = normalize_text(
                    " ".join(word["text"] for word in ordered if 600 <= word["x0"] < 1190)
                )
                artist = normalize_text(
                    " ".join(word["text"] for word in ordered if 1190 <= word["x0"] < 1850)
                )
                if not title or not artist:
                    raise ValueError(
                        f"Could not extract both title and artist for report rank {rank}"
                    )
                result[rank] = (title, artist)

    if sorted(result) != list(range(1, 51)):
        raise ValueError(
            "Market-context report must publish exactly ranks 1–50; "
            f"observed ranks {sorted(result)}"
        )
    return result


def make_rankings(
    observations: tuple[Any, ...],
    *,
    retrieved_at: str,
    source_hash: str,
    source_url: str,
) -> bytes:
    rows = []
    for observation in observations:
        row = {
            "album_title": None,
            "artist_credit": observation.artist,
            "chart_category": "all_songs",
            "chart_category_native": None,
            "chart_family": "Top 200 Streaming",
            "chart_market_code": "BR",
            "metric_value": None,
            "native_id_namespace": None,
            "native_metric": None,
            "native_song_id": None,
            "origin_platform": "MULTI_PLATFORM_AGGREGATE",
            "period_end": "2023-12-31",
            "period_label": "January–December 2023",
            "period_start": "2023-01-01",
            "position": observation.rank,
            "provider_code": "PRO_MUSICA_BRASIL",
            "provider_name": "Pro-Música Brasil / BMAT",
            "published_rank": observation.rank,
            "publisher_country_code": "BR",
            "rank": observation.rank,
            "ranking_basis": (
                "The official Pro-Música Brasil chart lists the Top 200 most accessed "
                "streaming songs "
                "in 2023, credits BMAT as chart compiler, and names Spotify, Apple Music, Napster, "
                "Deezer, Amazon Music, and YouTube as sources. Per-platform weights, "
                "raw access counts, "
                "and exact daily measurement cutoffs are not published."
            ),
            "reporting_year": 2023,
            "score": None,
            "source_artifact": "full-ranking.pdf",
            "source_asset_url": source_url,
            "source_reference": (
                "Official Pro-Música Brasil / BMAT Top 200 streaming chart, January–December 2023"
            ),
            "source_retrieved_at_utc": retrieved_at,
            "source_sha256": source_hash,
            "source_url": source_url,
            "strict_calendar_year_binding": True,
            "title": observation.track_title,
            "transcription_method": (
                "ProMusicaPdfParser using pdfplumber table extraction; the official Brazilian 2023 "
                "market report independently repeats and matches positions 1–50."
            ),
        }
        rows.append(json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    return ("\n".join(rows) + "\n").encode("utf-8")


def series_metadata() -> dict[str, Any]:
    return {
        "series_id": "PRO_MUSICA_BRASIL_BMAT_TOP_200_BR_2023",
        "chart_category": "all_songs",
        "reported_depth": 200,
        "observed_ranked_entries": 200,
        "positions": list(range(1, 201)),
        "ties_or_gaps_as_published": [],
        "ranking_file": "rankings.jsonl",
        "ranking_basis": (
            "The source publishes positions 1–200 for the most accessed streaming songs "
            "in 2023. BMAT is named as chart compiler and six services are listed "
            "as sources; the aggregation formula, per-platform weights, raw counts, "
            "and exact daily cutoffs are not disclosed."
        ),
        "score_values_published": False,
        "period_label": "January–December 2023",
        "period_start": "2023-01-01",
        "period_end": "2023-12-31",
        "source_artifact": "full-ranking.pdf",
        "source_url": RANKING_URL,
        "strict_calendar_year_binding": True,
    }


def build(args: argparse.Namespace) -> dict[str, Any]:
    ranking_root = Path(args.ranking_capture).resolve()
    report_root = Path(args.market_report_capture).resolve()
    link_root = Path(args.link_probe_capture).resolve()
    output_dir = Path(args.output_dir).resolve()
    if output_dir.exists():
        raise FileExistsError(f"Refusing to overwrite existing provider series: {output_dir}")

    ranking_bundle = verify_pdf_capture(
        ranking_root,
        RANKING_URL,
        expected_manifest_sha256=PINNED_CAPTURE_MANIFEST_SHA256["ranking"],
        expected_body_sha256=PINNED_CAPTURE_BODY_SHA256["ranking"],
    )
    report_bundle = verify_pdf_capture(
        report_root,
        MARKET_REPORT_URL,
        expected_manifest_sha256=PINNED_CAPTURE_MANIFEST_SHA256["market_report"],
        expected_body_sha256=PINNED_CAPTURE_BODY_SHA256["market_report"],
    )
    link_bundle = read_capture_bundle(
        link_root,
        expected_manifest_sha256=PINNED_CAPTURE_MANIFEST_SHA256["link_probe"],
    )
    ranking_capture, ranking_pdf = ranking_bundle.capture, ranking_bundle.body
    report_capture, report_pdf = report_bundle.capture, report_bundle.body
    link_capture = link_bundle.capture
    if link_capture.get("requested_url") != TOP_200_SHORT_URL:
        raise ValueError("Unexpected official Top 200 link-probe URL")
    if type(link_capture.get("status_code")) is not int or link_capture["status_code"] != 301:
        raise ValueError("Official report link probe status code is not integer 301")
    if link_capture.get("location") != RANKING_URL:
        raise ValueError(
            "Official report link does not resolve directly to the captured Top 200 PDF"
        )
    if link_capture.get("body_sha256") != PINNED_CAPTURE_BODY_SHA256["link_probe"]:
        raise ValueError("Official report link response does not match its pinned SHA-256")
    link_trace = link_capture.get("pacedhttp_trace")
    if (
        not isinstance(link_trace, list)
        or len(link_trace) != 1
        or not isinstance(link_trace[0], dict)
        or link_trace[0].get("url") != TOP_200_SHORT_URL
        or type(link_trace[0].get("status")) is not int
        or link_trace[0]["status"] != 301
        or (
            "body_sha256" in link_trace[0]
            and link_trace[0]["body_sha256"] != link_capture.get("body_sha256")
        )
        or (
            "raw_bytes_preserved" in link_trace[0]
            and link_trace[0]["raw_bytes_preserved"] is not True
        )
    ):
        raise ValueError("Official report link probe is not a single preserved PacedHTTP redirect")

    observations = ProMusicaPdfParser().parse(
        ranking_pdf,
        period_start=date(2023, 1, 1),
        period_end=date(2023, 12, 31),
        chart_type="TOP_200_STREAMING_ANNUAL",
        source_document="full-ranking.pdf",
        expected_depth=200,
    )
    ranking_rows = {row.rank: (row.track_title, row.artist) for row in observations}
    context_rows = report_top_50(report_pdf)
    differences = [rank for rank, row in context_rows.items() if ranking_rows.get(rank) != row]
    if differences:
        raise ValueError(f"Top 200 PDF differs from the market report at ranks: {differences}")

    rankings_bytes = make_rankings(
        observations,
        retrieved_at=ranking_capture["retrieved_at_utc"],
        source_hash=ranking_capture["body_sha256"],
        source_url=RANKING_URL,
    )
    retrieved_at = ranking_capture["retrieved_at_utc"]
    capture_bundles = {
        "full-ranking": ranking_bundle,
        "market-report": report_bundle,
        "official-top200-link": link_bundle,
    }
    artifacts = {
        "full-ranking.pdf": ranking_pdf,
        "market-report.pdf": report_pdf,
    }
    for prefix, bundle in capture_bundles.items():
        for name, raw in {
            **bundle.files,
            "manifest.json": bundle.manifest_bytes,
            "manifest.sha256": bundle.manifest_sidecar_bytes,
        }.items():
            artifacts[f"source-captures/{prefix}/{name}"] = raw
    source_artifacts = [
        {
            "local_path": "full-ranking.pdf",
            "url": RANKING_URL,
            "sha256": sha256_bytes(ranking_pdf),
            "bytes": len(ranking_pdf),
            "retrieved_at_utc": retrieved_at,
            "role": "official_ranked_chart_pdf",
            "capture_bundle": "source-captures/full-ranking",
            "capture_manifest_sha256": ranking_bundle.manifest_sha256,
            "capture_metadata_sha256": sha256_bytes(ranking_bundle.capture_bytes),
        },
        {
            "local_path": "market-report.pdf",
            "url": MARKET_REPORT_URL,
            "sha256": sha256_bytes(report_pdf),
            "bytes": len(report_pdf),
            "retrieved_at_utc": report_capture["retrieved_at_utc"],
            "role": "official_market_scope_and_top50_context",
            "capture_bundle": "source-captures/market-report",
            "capture_manifest_sha256": report_bundle.manifest_sha256,
            "capture_metadata_sha256": sha256_bytes(report_bundle.capture_bytes),
        },
        {
            "local_path": "source-captures/official-top200-link/response-body.bin",
            "url": TOP_200_SHORT_URL,
            "sha256": sha256_bytes(link_bundle.body),
            "bytes": len(link_bundle.body),
            "retrieved_at_utc": link_capture["retrieved_at_utc"],
            "role": "official_report_link_redirect_to_full_ranking_pdf",
            "capture_bundle": "source-captures/official-top200-link",
            "capture_manifest_sha256": link_bundle.manifest_sha256,
            "capture_metadata_sha256": sha256_bytes(link_bundle.capture_bytes),
        },
    ]
    artifact_files = {**artifacts, "rankings.jsonl": rankings_bytes}
    summary = {
        "schema_version": "pro-musica-bmat-annual-build-summary-v1",
        "provider_series_id": "PRO_MUSICA_BRASIL_BMAT_TOP_200_BR_2023",
        "ranked_entry_count": 200,
        "rank_range": [1, 200],
        "unique_rank_count": len(set(ranking_rows)),
        "report_context_positions_verified": len(context_rows),
        "report_context_exact_matches": 50,
        "source_body_sha256": ranking_capture["body_sha256"],
        "ranking_sha256": sha256_bytes(rankings_bytes),
        "aggregate_formula_published": False,
        "core_selection_merged": False,
        "vertex_eligible": False,
    }
    summary_bytes = (
        json.dumps(summary, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    ).encode()
    artifact_files["build-summary.json"] = summary_bytes
    file_hashes = {name: sha256_bytes(raw) for name, raw in artifact_files.items()}

    manifest = {
        "schema_version": "annual-provider-series-v1",
        "provider_code": "PRO_MUSICA_BRASIL",
        "provider_name": "Pro-Música Brasil / BMAT",
        "publisher_country_code": "BR",
        "chart_family": "Top 200 Streaming",
        "chart_market_code": "BR",
        "market_scope_basis": (
            "The official source is linked from Pro-Música Brasil's report titled "
            "Mercado Brasileiro "
            "em 2023; that report repeats positions 1–50, and its embedded Top 200 link redirects "
            "directly to the captured full-ranking PDF."
        ),
        "market_coverage_note": (
            "Official Brazilian multi-platform aggregate annual ranking. Kept separate from "
            "Spotify-only and YouTube-only series."
        ),
        "reporting_year": 2023,
        "source_type": "official_association_annual_chart_pdf",
        "evidence_status": "primary_source_verified",
        "series": [series_metadata()],
        "ranked_entry_count": 200,
        "annual_aggregation_note": (
            "The linked full chart is named January–December 2023 and the market report labels "
            "it as the 2023 Brazilian streaming top 200. Per-platform weights, raw counts, "
            "and daily cutoffs "
            "are not published; no missing metrics are inferred."
        ),
        "source_artifacts": source_artifacts,
        "capture_integrity_note": (
            "Input capture manifest and response body SHA-256 values are pinned in the builder "
            "and copied with their PacedHTTP metadata. These local pins provide reproducibility "
            "but are not digital signatures or an external trust service."
        ),
        "selection_policy": (
            "Keep this BMAT multi-platform aggregate series separate from Spotify and YouTube "
            "ranks. Do not merge it into the core annual selection until the accepted-provider "
            "policy explicitly allows aggregate charts."
        ),
        "retrieved_at_utc": retrieved_at,
        "ranking_file": "rankings.jsonl",
        "ranking_sha256": file_hashes["rankings.jsonl"],
        "artifacts": {
            "files": file_hashes,
            "official_top50_crosscheck": {
                "source_report": MARKET_REPORT_URL,
                "positions_compared": 50,
                "exact_title_artist_matches": 50,
            },
            "capture_method": "PacedHTTP",
            "pinned_capture_manifest_sha256": PINNED_CAPTURE_MANIFEST_SHA256,
        },
    }
    if summary["ranking_sha256"] != file_hashes["rankings.jsonl"]:
        raise ValueError("Build summary ranking SHA-256 does not match serialized rankings")

    output_dir.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=f".{output_dir.name}.", dir=output_dir.parent))
    try:
        for name, raw in artifact_files.items():
            artifact_path = temporary / name
            artifact_path.parent.mkdir(parents=True, exist_ok=True)
            artifact_path.write_bytes(raw)
        manifest_bytes = (
            json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
        ).encode()
        (temporary / "manifest.json").write_bytes(manifest_bytes)
        (temporary / "manifest.sha256").write_bytes(
            f"{sha256_bytes(manifest_bytes)}  manifest.json\n".encode("ascii")
        )
        os.replace(temporary, output_dir)
    except Exception:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    return summary | {"output_dir": str(output_dir)}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--ranking-capture",
        type=Path,
        default=Path("data/runtime/pro-musica-brasil-bmat-top200-2023-capture-20261124-01"),
    )
    parser.add_argument(
        "--market-report-capture",
        type=Path,
        default=Path("data/runtime/pro-musica-brasil-2023-market-report-capture-20261124-01"),
    )
    parser.add_argument(
        "--link-probe-capture",
        type=Path,
        default=Path("data/runtime/pro-musica-brasil-top200-link-probe-20261124-01"),
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path(
            "data/derived/annual_revision/provider_series/pro-musica-brasil-bmat-2023-annual-verified"
        ),
    )
    return parser.parse_args()


if __name__ == "__main__":
    print(json.dumps(build(parse_args()), ensure_ascii=False, indent=2))
