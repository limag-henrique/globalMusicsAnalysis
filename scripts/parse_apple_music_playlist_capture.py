#!/usr/bin/env python3
"""Validate ranked rows or explicit playlist order from a captured Apple Music page."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from bs4 import BeautifulSoup

PLAYLIST_ID_PATTERN = re.compile(r"^pl\.[a-f0-9]{32}$")
APPLE_SONG_ID_PATTERN = re.compile(r"^\d+$")
ORDERING_SEMANTICS = {"published_rank", "playlist_order"}


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected JSON object: {path}")
    return value


def playlist_items(payload: dict[str, Any]) -> list[dict[str, Any]]:
    data = payload.get("data")
    if not isinstance(data, list) or len(data) != 1 or not isinstance(data[0], dict):
        raise ValueError("Apple serialized payload must contain one playlist page")
    page = data[0].get("data")
    sections = page.get("sections") if isinstance(page, dict) else None
    if not isinstance(sections, list):
        raise ValueError("Apple playlist sections are missing")
    matching = [
        section.get("items")
        for section in sections
        if isinstance(section, dict)
        and isinstance(section.get("items"), list)
        and section.get("items")
        and all(
            isinstance(item, dict)
            and isinstance(item.get("id"), str)
            and item["id"].startswith("track-lockup - ")
            for item in section["items"]
        )
    ]
    if len(matching) != 1:
        raise ValueError(f"Expected one track-lockup section, found {len(matching)}")
    return matching[0]


def song_id_from_item(item: dict[str, Any]) -> str:
    descriptor = item.get("contentDescriptor")
    identifiers = descriptor.get("identifiers") if isinstance(descriptor, dict) else None
    song_id = identifiers.get("storeAdamID") if isinstance(identifiers, dict) else None
    if not isinstance(song_id, str) or not APPLE_SONG_ID_PATTERN.fullmatch(song_id):
        raise ValueError("Track is missing a numeric Apple song ID")
    return song_id


def song_url_from_item(item: dict[str, Any], song_id: str) -> str:
    descriptor = item.get("contentDescriptor")
    url = descriptor.get("url") if isinstance(descriptor, dict) else None
    parsed_url = urlparse(url) if isinstance(url, str) else None
    query = parse_qs(parsed_url.query) if parsed_url is not None else {}
    if (
        parsed_url is None
        or parsed_url.scheme != "https"
        or parsed_url.hostname != "music.apple.com"
        or query.get("i") != [song_id]
    ):
        raise ValueError("Track URL must be an HTTPS Apple Music URL bound to its song ID")
    return url


def song_id_from_jsonld(track: dict[str, Any]) -> str:
    url = track.get("url")
    parsed_url = urlparse(url) if isinstance(url, str) else None
    if (
        parsed_url is None
        or parsed_url.scheme != "https"
        or parsed_url.hostname != "music.apple.com"
    ):
        raise ValueError("JSON-LD track URL must be an HTTPS Apple Music page")
    path = parsed_url.path
    match = re.search(r"/song/[^/]+/(\d+)$", path)
    if not match:
        raise ValueError("JSON-LD track is missing an Apple song URL")
    return match.group(1)


def parse_capture_bytes(
    capture_bytes: bytes,
    raw: bytes,
    *,
    expected_title: str | None = "Top Songs of 2024: Russia",
    market_name: str = "Russia",
    market_code: str = "RU",
    period_year: int = 2024,
    expected_depth: int = 100,
    ordering_semantics: str = "published_rank",
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    capture = json.loads(capture_bytes)
    if not isinstance(capture, dict):
        raise ValueError("Capture manifest must be a JSON object")
    body_sha = sha256_bytes(raw)
    if (
        type(capture.get("status_code")) is not int
        or capture["status_code"] != 200
        or body_sha != capture.get("body_sha256")
    ):
        raise ValueError("Capture must be HTTP 200 and match its recorded body hash")
    if (
        capture.get("body_path") != "response-body.bin"
        or type(capture.get("body_bytes")) is not int
        or capture["body_bytes"] != len(raw)
    ):
        raise ValueError("Capture body path or byte count does not match")
    if (
        not isinstance(market_name, str)
        or not market_name.strip()
        or not re.fullmatch(r"[A-Z]{2}", market_code)
        or type(period_year) is not int
        or period_year < 2000
        or period_year > 2100
        or type(expected_depth) is not int
        or expected_depth < 1
        or ordering_semantics not in ORDERING_SEMANTICS
    ):
        raise ValueError("Expected market, year, code, depth, or ordering semantics is invalid")

    url = capture.get("url")
    parsed_url = urlparse(url) if isinstance(url, str) else None
    if (
        parsed_url is None
        or parsed_url.scheme != "https"
        or parsed_url.hostname != "music.apple.com"
    ):
        raise ValueError("Capture URL must be an HTTPS Apple Music page")
    playlist_id = parsed_url.path.rstrip("/").split("/")[-1]
    if not PLAYLIST_ID_PATTERN.fullmatch(playlist_id):
        raise ValueError("Capture URL does not end in a valid Apple playlist ID")
    trace = capture.get("trace")
    if (
        not isinstance(trace, list)
        or len(trace) != 1
        or not isinstance(trace[0], dict)
        or trace[0].get("url") != url
        or type(trace[0].get("status")) is not int
        or trace[0]["status"] != 200
        or trace[0].get("body_sha256") != body_sha
        or trace[0].get("raw_bytes_preserved") is not True
    ):
        raise ValueError("Capture trace does not bind one preserved HTTP 200 response")

    soup = BeautifulSoup(raw, "html.parser")
    jsonld_node = soup.find("script", id="schema:music-playlist")
    serialized_node = soup.find("script", id="serialized-server-data")
    if jsonld_node is None or serialized_node is None:
        raise ValueError("Apple playlist structured data is missing")
    jsonld = json.loads(jsonld_node.string or jsonld_node.get_text())
    serialized = json.loads(serialized_node.string or serialized_node.get_text())
    title = jsonld.get("name")
    declared_count = jsonld.get("numTracks")
    structured_tracks = jsonld.get("track")
    items = playlist_items(serialized)
    if (
        not isinstance(title, str)
        or (expected_title is not None and title != expected_title)
        or str(period_year) not in title
        or market_name.casefold() not in title.casefold()
        or type(declared_count) is not int
        or declared_count != expected_depth
        or not isinstance(structured_tracks, list)
        or len(structured_tracks) != declared_count
        or len(items) != declared_count
    ):
        raise ValueError("Playlist title or declared/observed track depth changed")
    if ordering_semantics == "playlist_order" and not re.search(
        rf"\bTop\s+{expected_depth}\b", title, flags=re.IGNORECASE
    ):
        raise ValueError("Playlist-order mode requires an explicit matching Top N title")

    rows: list[dict[str, Any]] = []
    song_ids: set[str] = set()
    positions: list[int] = []
    explicit_rank_count = 0
    missing_durations = 0
    for index, (item, structured_track) in enumerate(
        zip(items, structured_tracks, strict=True), start=1
    ):
        title_text = item.get("title")
        artist_credit = item.get("artistName")
        rank_label = item.get("rankingText")
        if not isinstance(title_text, str) or not title_text.strip():
            raise ValueError(f"Playlist row {index} has no track title")
        if not isinstance(artist_credit, str) or not artist_credit.strip():
            raise ValueError(f"Playlist row {index} has no artist credit")
        if ordering_semantics == "published_rank":
            if not isinstance(rank_label, str):
                raise ValueError(f"Playlist row {index} has no explicit numeric rankingText")
            if rank_label != str(index):
                raise ValueError(
                    f"Apple rankingText is not the exact decimal label for source row {index}: "
                    f"{rank_label}"
                )
            published_rank: int | str = index
            rank_evidence_field: str | None = "rankingText"
            explicit_rank_count += 1
        else:
            if rank_label is not None:
                raise ValueError(
                    f"Playlist row {index} has rankingText; playlist-order-only mode requires "
                    "no publisher rank labels"
                )
            published_rank = f"playlist_order:{index}"
            rank_evidence_field = None
        song_id = song_id_from_item(item)
        item_id_parts = item.get("id", "").split(" - ")
        if (
            len(item_id_parts) != 3
            or item_id_parts[1] != playlist_id
            or item_id_parts[2] != song_id
        ):
            raise ValueError(f"Apple playlist or song ID differs from row identity at row {index}")
        if song_id != song_id_from_jsonld(structured_track):
            raise ValueError(f"Apple song ID differs between page representations at row {index}")
        song_url = song_url_from_item(item, song_id)
        if structured_track.get("name") != title_text:
            raise ValueError(f"Track title differs between page representations at row {index}")
        if song_id in song_ids:
            raise ValueError(f"Duplicate Apple song ID in playlist: {song_id}")
        song_ids.add(song_id)
        positions.append(index)
        duration = item.get("duration")
        if not isinstance(duration, int) or isinstance(duration, bool) or duration <= 0:
            duration = None
            missing_durations += 1
        row = {
                "provider": "APPLE_MUSIC",
                "provider_playlist_id": playlist_id,
                "playlist_title": title,
                "chart_market": market_code,
                "period_year": period_year,
                "period_start": None,
                "period_end": None,
                "position": index,
                "published_rank_label": rank_label,
                "rank_evidence_field": rank_evidence_field,
                "apple_song_id": song_id,
                "apple_song_url": song_url,
                "title": title_text,
                "artist_credit": artist_credit,
                "duration_ms": duration,
                "source_url": url,
                "source_capture_sha256": body_sha,
                "scientifically_verified": False,
                "classification_ready": False,
            }
        if ordering_semantics == "playlist_order":
            row["published_rank"] = published_rank
            row["ordering_semantics"] = ordering_semantics
        rows.append(row)

    if positions != list(range(1, declared_count + 1)) or len(song_ids) != declared_count:
        raise ValueError("Playlist positions are incomplete or song IDs are not unique")

    summary = {
        "schema_version": "apple-music-playlist-capture-audit-v1",
        "captured_at_utc": capture.get("captured_at_utc"),
        "capture_url": url,
        "playlist_id": playlist_id,
        "playlist_title": title,
        "market_evidence": (
            f"provider playlist title explicitly names {market_name}; "
            "storefront code is not used as market evidence"
        ),
        "period_evidence": (
            f"playlist title names {period_year}; exact day-level boundaries are not published "
            "in this page capture"
        ),
        "expected_market_code": market_code,
        "expected_market_name": market_name,
        "period_year": period_year,
        "expected_track_count": expected_depth,
        "period_start": None,
        "period_end": None,
        "declared_track_count": declared_count,
        "observed_track_count": len(rows),
        "explicit_ranking_text_count": explicit_rank_count,
        "positions_contiguous": positions == list(range(1, declared_count + 1)),
        "unique_apple_song_ids": len(song_ids),
        "missing_duration_count": missing_durations,
        "raw_page_body_sha256": body_sha,
        "raw_page_body_bytes": len(raw),
        "capture_trace": capture.get("trace"),
        "methodology": (
            "provider-specific Apple Music annual playlist; list order is represented as "
            "playlist_order only when requested and no rankingText is present; no plays, tie "
            "rules, or exact day boundaries are inferred"
            if ordering_semantics == "playlist_order"
            else "provider-specific Apple Music annual playlist; no plays, tie rules, or exact "
            "day boundaries are inferred"
        ),
        "paid_ai_calls": 0,
        "catalog_mutation": False,
        "formal_vertex_ready": 0,
    }
    if ordering_semantics == "playlist_order":
        summary.update(
            {
                "reported_depth": expected_depth,
                "ordering_semantics": "playlist_order",
                "observed_ranked_entries": 0,
                "observed_playlist_order_entries": len(rows),
            }
        )
    return rows, summary


def parse_capture(
    capture_dir: Path,
    **expected: Any,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    capture_bytes = (capture_dir / "capture.json").read_bytes()
    raw = (capture_dir / "response-body.bin").read_bytes()
    return parse_capture_bytes(capture_bytes, raw, **expected)


def write_packet(
    capture_dir: Path,
    output_dir: Path,
    project_root: Path,
    **expected: Any,
) -> dict[str, Any]:
    capture_dir = capture_dir.resolve()
    output_dir = output_dir.resolve()
    project_root = project_root.resolve()
    if not capture_dir.is_relative_to(project_root) or not output_dir.is_relative_to(project_root):
        raise ValueError("Capture and output paths must stay inside the project")
    if output_dir.exists():
        raise FileExistsError(f"Refusing to overwrite existing packet: {output_dir}")
    rows, summary = parse_capture(capture_dir, **expected)
    jsonl = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows).encode("utf-8")
    summary["positions_jsonl_sha256"] = sha256_bytes(jsonl)
    summary_bytes = (json.dumps(summary, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    manifest = {
        "schema_version": "apple-music-playlist-source-manifest-v1",
        "input_capture_manifest": capture_dir.relative_to(project_root).as_posix()
        + "/capture.json",
        "input_capture_manifest_sha256": sha256_file(capture_dir / "capture.json"),
        "input_raw_page": capture_dir.relative_to(project_root).as_posix() + "/response-body.bin",
        "input_raw_page_sha256": summary["raw_page_body_sha256"],
        "positions_jsonl_sha256": summary["positions_jsonl_sha256"],
        "audit_summary_sha256": sha256_bytes(summary_bytes),
        "row_count": len(rows),
        "position_min": rows[0]["position"],
        "position_max": rows[-1]["position"],
        "no_catalog_mutation": True,
        "no_vertex_submission": True,
    }
    manifest_bytes = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=f".{output_dir.name}.", dir=output_dir.parent))
    try:
        (temporary / "positions.jsonl").write_bytes(jsonl)
        (temporary / "audit-summary.json").write_bytes(summary_bytes)
        (temporary / "manifest.json").write_bytes(manifest_bytes)
        (temporary / "manifest.sha256").write_text(
            f"{sha256_bytes(manifest_bytes)}  manifest.json\n", encoding="ascii"
        )
        os.replace(temporary, output_dir)
    except Exception:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--project-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--market-name", default="Russia")
    parser.add_argument("--market-code", default="RU")
    parser.add_argument("--period-year", type=int, default=2024)
    parser.add_argument("--expected-depth", type=int, default=100)
    parser.add_argument("--expected-title")
    parser.add_argument(
        "--ordering-semantics",
        choices=sorted(ORDERING_SEMANTICS),
        default="published_rank",
    )
    args = parser.parse_args()
    result = write_packet(
        args.capture_dir,
        args.output_dir,
        args.project_root,
        expected_title=args.expected_title,
        market_name=args.market_name,
        market_code=args.market_code,
        period_year=args.period_year,
        expected_depth=args.expected_depth,
        ordering_semantics=args.ordering_semantics,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
