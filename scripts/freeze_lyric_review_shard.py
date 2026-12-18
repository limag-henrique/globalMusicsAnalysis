#!/usr/bin/env python3
"""Freeze a source-replayable, read-only lyric review shard.

The packet is created atomically and is tied to the exact text and provider
response hashes. It never writes to the lyric catalog or changes validation
status. Reviewers should write decisions to a separate staging directory.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from chart_observatory.lyrics.quota_acquisition import extract_html, lrclib_text

DEFAULT_ROOT = Path(__file__).resolve().parents[1]


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def connect_read_only(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path.resolve().as_posix()}?mode=ro", uri=True)


def resolve_source_cache_path(path: str | Path, project_root: Path) -> Path:
    cache_path = Path(path)
    return cache_path if cache_path.is_absolute() else project_root / cache_path


def cached_body_bytes(cache: dict[str, Any]) -> bytes | None:
    if "body_base64" in cache:
        encoded = cache.get("body_base64")
        if not isinstance(encoded, str):
            return None
        return base64.b64decode(encoded, validate=True)
    body = cache.get("body")
    return body.encode("utf-8") if isinstance(body, str) else None


def source_event_matches_provider(
    source: str,
    event: dict[str, Any],
    cache: dict[str, Any],
    metadata: dict[str, Any],
) -> bool:
    event_url = urlparse(event.get("url") or "")
    if source == "LRCLIB":
        return event_url.hostname == "lrclib.net"
    if source != "AZLYRICS":
        return False

    target_url = urlparse(metadata.get("url") or "")
    final_url = urlparse(cache.get("final_url") or event.get("url") or "")
    allowed_hosts = {"azlyrics.com", "www.azlyrics.com"}
    return (
        target_url.hostname in allowed_hosts
        and final_url.hostname in allowed_hosts
        and target_url.path in {event_url.path, final_url.path}
    )


def replay_source_text(
    source: str,
    body: str,
    metadata: dict[str, Any],
    text_bytes: bytes,
) -> dict[str, Any] | None:
    if source == "LRCLIB":
        payload = json.loads(body)
        rows = payload if isinstance(payload, list) else [payload]
        records = [
            item
            for item in rows
            if isinstance(item, dict)
            and metadata.get("id") is not None
            and str(item.get("id")) == str(metadata["id"])
        ]
        if len(records) != 1:
            return None
        representation = metadata.get("lyric_representation", "plain")
        plain_text = records[0].get("plainLyrics")
        if representation == "plain":
            if not isinstance(plain_text, str) or not plain_text.strip():
                return None
        elif representation == "timestamped_lrc":
            if plain_text:
                return None
        else:
            return None
        provider_text = lrclib_text(records[0])
        if not isinstance(provider_text, str) or provider_text.encode("utf-8") != text_bytes:
            return None
        return records[0]

    if source == "AZLYRICS":
        title = metadata.get("observed_title")
        artist = metadata.get("observed_artist")
        if not isinstance(title, str) or not title.strip():
            return None
        if not isinstance(artist, str) or not artist.strip():
            return None
        provider_text = extract_html(body, source, title, artist)
        if not isinstance(provider_text, str) or provider_text.encode("utf-8") != text_bytes:
            return None
        return {
            "url": metadata.get("url"),
            "observed_title": title,
            "observed_artist": artist,
            "extracted_text_sha256": sha256_bytes(provider_text.encode("utf-8")),
        }
    raise ValueError(f"Unsupported lyric provider for frozen review: {source}")


def load_candidate(
    song_id: str,
    *,
    lyrics_db: Path,
    catalog_db: Path,
    text_roots: tuple[Path, ...],
    repo_root: Path,
) -> dict[str, Any]:
    with connect_read_only(lyrics_db) as lyrics_conn, connect_read_only(catalog_db) as catalog_conn:
        lyrics_conn.row_factory = sqlite3.Row
        catalog_conn.row_factory = sqlite3.Row
        row = lyrics_conn.execute(
            "SELECT * FROM supplemental_lyrics WHERE song_id = ?", (song_id,)
        ).fetchone()
        if row is None:
            raise ValueError(f"No supplemental lyric row for {song_id}")
        lyric = dict(row)
        if not lyric.get("text_sha256"):
            raise ValueError(f"Candidate has no text hash: {song_id}")
        text_paths = [
            text_root / f"{lyric['text_sha256']}.txt"
            for text_root in text_roots
            if (text_root / f"{lyric['text_sha256']}.txt").is_file()
        ]
        if not text_paths:
            raise FileNotFoundError(
                f"No verified text file found for {song_id} in configured text roots"
            )
        text_payloads = [path.read_bytes() for path in text_paths]
        if any(sha256_bytes(payload) != lyric["text_sha256"] for payload in text_payloads):
            raise ValueError(f"Stored lyric hash mismatch in a configured root: {song_id}")
        if len(set(text_payloads)) != 1:
            raise ValueError(f"Conflicting copies of the same lyric hash: {song_id}")
        text_bytes = text_payloads[0]
        text = text_bytes.decode("utf-8", errors="strict")
        text_hash = sha256_bytes(text_bytes)
        if text_hash != lyric["text_sha256"]:
            raise ValueError(f"Stored lyric hash mismatch: {song_id}")

        result = json.loads(lyric["result_json"])
        source = lyric.get("source")
        if source not in {"LRCLIB", "AZLYRICS"}:
            raise ValueError(f"Unsupported lyric provider for frozen review: {source}")
        metadata = result.get("source_metadata") or {}
        events = result.get("http_evidence") or []
        matching_events = [
            event
            for event in events
            if event.get("source") in {None, source}
            and event.get("status") == 200
            and event.get("cache_path")
            and event.get("body_sha256")
        ]
        if not matching_events:
            raise ValueError(f"No successful cached source response: {song_id}")

        source_record: dict[str, Any] | None = None
        selected_event: dict[str, Any] | None = None
        cache_hash: str | None = None
        for event in matching_events:
            try:
                cache_path = resolve_source_cache_path(event["cache_path"], repo_root).resolve()
                if not cache_path.is_relative_to(repo_root.resolve()) or not cache_path.is_file():
                    continue
                cache_bytes = cache_path.read_bytes()
                cache = json.loads(cache_bytes.decode("utf-8", errors="strict"))
                if not isinstance(cache, dict):
                    continue
                body_bytes = cached_body_bytes(cache)
                if body_bytes is None:
                    continue
                body_hash = sha256_bytes(body_bytes)
                if body_hash != event["body_sha256"] or body_hash != cache.get("body_sha256"):
                    continue
                if not source_event_matches_provider(source, event, cache, metadata):
                    continue
                body = body_bytes.decode(cache.get("encoding") or "utf-8", errors="strict")
                source_record = replay_source_text(source, body, metadata, text_bytes)
                if source_record is None:
                    continue
            except (OSError, UnicodeError, LookupError, ValueError, TypeError, KeyError):
                continue
            selected_event = event
            cache_hash = sha256_bytes(cache_bytes)
            break
        if source_record is None or selected_event is None:
            raise ValueError(
                "Could not replay exact stored text from a hash-verified provider response: "
                f"{song_id}"
            )

        native = catalog_conn.execute(
            "SELECT * FROM supplemental_songs WHERE song_id = ?", (song_id,)
        ).fetchone()
        native_metadata = dict(native) if native else {}
        if source == "LRCLIB":
            provider_record = {
                key: source_record.get(key)
                for key in (
                    "id",
                    "name",
                    "trackName",
                    "artistName",
                    "albumName",
                    "duration",
                    "instrumental",
                    "hasWordSync",
                    "plainLyrics",
                    "syncedLyrics",
                )
                if key in source_record
            }
        else:
            provider_record = source_record

    lines = text.splitlines()
    return {
        "song_id": song_id,
        "language_code": lyric.get("language_code"),
        "native_title": native_metadata.get("title"),
        "native_artist_credit": native_metadata.get("artist_credit"),
        "matched_canonical_id": lyric.get("matched_canonical_id"),
        "stored_text_sha256": text_hash,
        "stored_text_bytes": len(text_bytes),
        "stored_text_characters": len(text),
        "stored_text_line_count": len(lines),
        "provider": lyric.get("source"),
        "provider_event": {
            "url": selected_event.get("url"),
            "status": selected_event.get("status"),
            "acquisition_stage": selected_event.get("acquisition_stage"),
            "body_sha256": selected_event.get("body_sha256"),
            "cache_file_sha256": cache_hash,
            "raw_bytes_preserved": selected_event.get("raw_bytes_preserved"),
            "retrieved_at": cache.get("retrieved_at"),
        },
        "provider_record": provider_record,
        "provider_replay_exact": True,
        "lyric_text": text,
    }


def freeze(args: argparse.Namespace) -> dict[str, Any]:
    root = Path(args.root).resolve()
    queue_path = Path(args.queue).resolve()
    lyrics_db = Path(args.lyrics_db).resolve()
    catalog_db = Path(args.catalog_db).resolve()
    text_roots = tuple(
        dict.fromkeys(
            Path(path).resolve()
            for path in (
                args.text_root
                or [DEFAULT_ROOT / "data/runtime/supplemental-lyrics-20261118-01/texts"]
            )
        )
    )
    output_dir = Path(args.output_dir).resolve()
    if output_dir.exists():
        raise FileExistsError(f"Refusing to overwrite existing shard: {output_dir}")
    if not args.candidate:
        raise ValueError("At least one --candidate is required")
    if len(args.candidate) != len(set(args.candidate)):
        raise ValueError("Candidate IDs must be unique")

    queue_rows: dict[str, dict[str, Any]] = {}
    for _line_number, line in enumerate(queue_path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        item = json.loads(line)
        queue_rows[item["song_id"]] = item
    strict_audit = Path(args.strict_audit).resolve()
    items = [
        load_candidate(
            song_id,
            lyrics_db=lyrics_db,
            catalog_db=catalog_db,
            text_roots=text_roots,
            repo_root=root,
        )
        for song_id in args.candidate
    ]
    for item in items:
        queue = queue_rows.get(item["song_id"])
        item["queue_context"] = (
            {
                "state_at_queue_build": queue.get("state"),
                "memberships_count": queue.get("memberships_count"),
                "best_rank": queue.get("best_rank"),
            }
            if queue
            else None
        )

    packet = {
        "schema_version": "lyric-review-packet-v1",
        "purpose": "Independent, read-only human/AI quality review of exact provider text imports.",
        "review_policy": {
            "do_not_rewrite_or_complete_text": True,
            "do_not_use_memory_or_generate_missing_lyrics": True,
            "judge_only_text_completeness_and_import_quality": True,
            "provider_replay_is_not_audio_transcription_proof": True,
            "review_does_not_grant_scientific_or_vertex_approval": True,
        },
        "items": items,
    }
    packet_bytes = (json.dumps(packet, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    manifest = {
        "schema_version": "lyric-review-manifest-v1",
        "created_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "read_only_inputs": {
            "queue_path": str(queue_path),
            "queue_sha256": sha256_file(queue_path),
            "strict_audit_path": str(strict_audit),
            "strict_audit_sha256": sha256_file(strict_audit),
            "lyrics_db_path": str(lyrics_db),
            "catalog_db_path": str(catalog_db),
            "text_roots": [str(path) for path in text_roots],
        },
        "candidate_ids": list(args.candidate),
        "item_hashes": {
            item["song_id"]: {
                "text_sha256": item["stored_text_sha256"],
                "source_body_sha256": item["provider_event"]["body_sha256"],
                "source_cache_sha256": item["provider_event"]["cache_file_sha256"],
                "source_replay_exact": item["provider_replay_exact"],
            }
            for item in items
        },
        "packet_sha256": sha256_bytes(packet_bytes),
        "no_catalog_mutation": True,
        "reviewer_output_path": "review-decisions.json",
    }
    manifest_bytes = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")

    output_dir.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=f".{output_dir.name}.", dir=output_dir.parent))
    try:
        (temporary / "review-packet.json").write_bytes(packet_bytes)
        (temporary / "manifest.json").write_bytes(manifest_bytes)
        (temporary / "manifest.sha256").write_text(
            sha256_bytes(manifest_bytes) + "  manifest.json\n", encoding="ascii"
        )
        os.replace(temporary, output_dir)
    except Exception:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    return manifest


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument(
        "--queue",
        type=Path,
        default=DEFAULT_ROOT
        / "data/runtime/supplemental-lyric-queue-20261123-01/supplemental-lyric-queue.jsonl",
    )
    parser.add_argument(
        "--strict-audit",
        type=Path,
        default=DEFAULT_ROOT
        / "data/runtime/priority-full-verification-20261118-16-post-promotion/decisions.jsonl",
    )
    parser.add_argument(
        "--lyrics-db",
        type=Path,
        default=DEFAULT_ROOT
        / "data/runtime/supplemental-lyrics-20261118-01/supplemental-lyrics.sqlite",
    )
    parser.add_argument(
        "--catalog-db",
        type=Path,
        default=DEFAULT_ROOT
        / "data/derived/annual_revision/provider_series/supplemental-catalog.sqlite",
    )
    parser.add_argument(
        "--text-root",
        type=Path,
        action="append",
        help="Directory containing SHA-256-named text files; repeat for multiple roots.",
    )
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--candidate", action="append", required=True)
    return parser.parse_args()


if __name__ == "__main__":
    result = freeze(parse_args())
    print(json.dumps(result, ensure_ascii=False, indent=2))
