#!/usr/bin/env python3
"""Offline quality and source-chain audit of the supplemental lyrics database."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from chart_observatory.lyrics.corpus_quality import QUALITY_AUDIT_VERSION, assess_acquired_lyric
from chart_observatory.lyrics.source_chain import verify_source_chain
from chart_observatory.lyrics.text_quality import (
    TEXT_QUALITY_VERSION,
    mixed_script_lookalike_findings,
)

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_LYRICS_DB = ROOT / "data/runtime/supplemental-lyrics-20261118-01/supplemental-lyrics.sqlite"
DEFAULT_CATALOG_DB = ROOT / "data/derived/annual_revision/provider_series/supplemental-catalog.sqlite"
DEFAULT_TEXT_ROOT = ROOT / "data/runtime/supplemental-lyrics-20261118-01/texts"
DEFAULT_STRICT_AUDIT = ROOT / "data/runtime/priority-full-verification-20261118-16-post-promotion/decisions.jsonl"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def has_cache_reference(event: dict[str, Any]) -> bool:
    cache_path = event.get("cache_path")
    if not cache_path:
        return False
    path = Path(cache_path)
    if not path.is_absolute():
        path = ROOT / path
    return path.is_file()


def open_read_only(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(f"file:{path.resolve().as_posix()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only=ON")
    return connection


def load_strict_audit(path: Path) -> dict[str, dict[str, Any]]:
    rows = {}
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        record = json.loads(line)
        candidate_id = record.get("candidate_id")
        if candidate_id:
            rows[candidate_id] = record
    return rows


def run_audit(args: argparse.Namespace) -> dict[str, Any]:
    output = args.output.resolve()
    if not output.is_relative_to(ROOT / "data/runtime"):
        raise ValueError("output must remain under data/runtime")
    if output.exists():
        raise FileExistsError(f"Refusing to overwrite an existing audit: {output}")
    lyrics_db = args.lyrics_db.resolve()
    catalog_db = args.catalog_db.resolve()
    text_roots = []
    for candidate_root in (args.text_root, *getattr(args, "additional_text_root", [])):
        resolved = candidate_root.resolve()
        if not resolved.is_relative_to(ROOT / "data"):
            raise ValueError("text roots must remain under project data")
        if resolved not in text_roots:
            if not resolved.is_dir():
                raise FileNotFoundError(resolved)
            text_roots.append(resolved)
    text_roots.sort(key=lambda path: path.relative_to(ROOT).as_posix())
    strict_audit_path = args.strict_audit.resolve()
    for path in (lyrics_db, catalog_db, strict_audit_path):
        if not path.is_file():
            raise FileNotFoundError(path)

    inputs_before = {
        "lyrics_db_sha256": sha256_file(lyrics_db),
        "catalog_db_sha256": sha256_file(catalog_db),
        "strict_audit_sha256": sha256_file(strict_audit_path),
    }
    strict_map = load_strict_audit(strict_audit_path)
    output.mkdir(parents=True)
    results_path = output / "results.jsonl.part"
    review_path = output / "independent-review-queue.jsonl.part"
    quality_states = Counter()
    source_states = Counter()
    flags = Counter()
    cache_references = Counter()
    canonical_links = Counter()
    text_root_hits = Counter()
    script_codepoint_rows = Counter()
    script_lookalike_hashes = set()
    verified_text_hashes = set()
    verified_text_rows = 0
    rows_without_stored_text_hash = 0
    rows_with_hash_but_no_verified_file = 0
    count = 0
    hash_mismatches = 0
    errors = 0
    sqlite_checks = {}
    code_hash = hashlib.sha256(
        b"".join(
            path.read_bytes()
            for path in (
                Path(__file__),
                ROOT / "src/chart_observatory/lyrics/corpus_quality.py",
                ROOT / "src/chart_observatory/lyrics/source_chain.py",
                ROOT / "src/chart_observatory/lyrics/quota_discovery.py",
                ROOT / "src/chart_observatory/lyrics/text_quality.py",
            )
        )
    ).hexdigest()

    with open_read_only(lyrics_db) as lyrics, open_read_only(catalog_db) as catalog:
        sqlite_checks["lyrics_db"] = lyrics.execute("PRAGMA quick_check").fetchone()[0]
        sqlite_checks["catalog_db"] = catalog.execute("PRAGMA quick_check").fetchone()[0]
        native_rows = {
            row["song_id"]: dict(row)
            for row in catalog.execute("SELECT * FROM supplemental_songs")
        }
        with results_path.open("x", encoding="utf-8", newline="\n") as results, review_path.open(
            "x", encoding="utf-8", newline="\n"
        ) as review:
            for row in lyrics.execute("SELECT * FROM supplemental_lyrics ORDER BY song_id"):
                record = dict(row)
                song_id = record["song_id"]
                result = json.loads(record["result_json"] or "{}")
                native = native_rows.get(song_id, {})
                payload = {
                    "candidate_id": song_id,
                    "title": native.get("title") or "",
                    "artist": native.get("artist_credit") or "",
                }
                expected_hash = record.get("text_sha256")
                text = None
                actual_hash = None
                text_error = None
                text_path = None
                if not expected_hash:
                    rows_without_stored_text_hash += 1
                    text_error = "stored_text_hash_missing"
                else:
                    if expected_hash:
                        rows_with_hash_but_no_verified_file += 1
                if expected_hash:
                    if not re.fullmatch(r"[0-9a-f]{64}", str(expected_hash)):
                        text_error = "stored_text_hash_malformed"
                        hash_mismatches += 1
                    else:
                        saw_hash_mismatch = False
                        saw_invalid_utf8 = False
                        saw_read_error = False
                        for candidate_root in text_roots:
                            candidate_path = candidate_root / f"{expected_hash}.txt"
                            if candidate_path.is_symlink():
                                saw_read_error = True
                                continue
                            try:
                                raw_text = candidate_path.read_bytes()
                            except FileNotFoundError:
                                continue
                            except OSError:
                                saw_read_error = True
                                continue
                            candidate_hash = hashlib.sha256(raw_text).hexdigest()
                            if candidate_hash != expected_hash:
                                saw_hash_mismatch = True
                                continue
                            try:
                                text = raw_text.decode("utf-8", errors="strict")
                            except UnicodeDecodeError:
                                saw_invalid_utf8 = True
                                continue
                            actual_hash = candidate_hash
                            text_path = candidate_path
                            break
                        if text_path is not None:
                            rows_with_hash_but_no_verified_file -= 1
                            root_key = str(text_path.parent.relative_to(ROOT))
                            text_root_hits[root_key] += 1
                            verified_text_hashes.add(expected_hash)
                            verified_text_rows += 1
                        elif saw_hash_mismatch:
                            text_error = "stored_text_hash_mismatch"
                            hash_mismatches += 1
                        elif saw_invalid_utf8:
                            text_error = "stored_text_invalid_utf8"
                        elif saw_read_error:
                            text_error = "stored_text_read_error"
                        else:
                            text_error = "stored_text_file_missing"

                try:
                    quality = assess_acquired_lyric(payload, result, text, expected_hash)
                    source = (
                        verify_source_chain(payload, result, text, expected_hash, ROOT)
                        if text is not None and expected_hash
                        else {"status": "unavailable", "classification_ready": False}
                    )
                except Exception as exc:
                    quality = {
                        "quality_state": "validator_error",
                        "flags": [type(exc).__name__],
                        "classification_ready": False,
                    }
                    source = {"status": "validator_error", "classification_ready": False}
                    errors += 1

                script_findings = (
                    list(mixed_script_lookalike_findings(text)) if text is not None else []
                )
                if script_findings:
                    script_lookalike_hashes.add(expected_hash)
                    script_codepoint_rows.update(
                        finding["codepoint"] for finding in script_findings
                    )

                events = result.get("http_evidence") or []
                successful_events = [event for event in events if event.get("status") == 200]
                missing_cache = [
                    event
                    for event in successful_events
                    if not has_cache_reference(event)
                ]
                strict = strict_map.get(record.get("matched_canonical_id"))
                validation = json.loads(record.get("validation_json") or "{}")
                quality_states[quality.get("quality_state", "unknown")] += 1
                source_states[source.get("status", "unknown")] += 1
                flags.update(quality.get("flags") or [])
                cache_references["successful_http_responses"] += len(successful_events)
                cache_references["missing_cache_references"] += len(missing_cache)
                canonical_links["matched"] += bool(record.get("matched_canonical_id"))
                canonical_links["strict_audit_found"] += bool(
                    record.get("matched_canonical_id") and strict
                )
                count += 1

                row_result = {
                    "song_id": song_id,
                    "state": record.get("state"),
                    "matched_canonical_id": record.get("matched_canonical_id"),
                    "language_code": record.get("language_code"),
                    "provider": record.get("source"),
                    "stored_text_sha256": expected_hash,
                    "actual_text_sha256": actual_hash,
                    "verified_text_path": (
                        str(text_path.relative_to(ROOT)) if text_path is not None else None
                    ),
                    "mixed_script_findings": script_findings,
                    "text_error": text_error,
                    "quality_state": quality.get("quality_state"),
                    "quality_flags": quality.get("flags", []),
                    "source_replay_status": source.get("status"),
                    "source_replay_exact": source.get("exact_text_hash_match", False),
                    "source_replay_body_sha256": source.get("evidence_sha256"),
                    "source_replay_errors": source.get("errors", []),
                    "successful_http_count": len(successful_events),
                    "missing_http_cache_count": len(missing_cache),
                    "stored_validation_identity": (validation.get("identity") or {}).get("status"),
                    "stored_validation_completeness": (validation.get("completeness") or {}).get("status"),
                    "stored_recording_transcription_proven": (validation.get("effective_proof") or {}).get(
                        "recording_transcription_proven", False
                    ),
                    "canonical_strict_provider_supported": bool(
                        ((strict or {}).get("validation") or {}).get("identity", {}).get("status") == "passed"
                        and ((strict or {}).get("validation") or {}).get("completeness", {}).get("status") == "passed"
                    ),
                    "independent_human_review": "pending",
                    "scientific_approval": False,
                    "vertex_eligible": False,
                    "lyric_text_included": False,
                }
                results.write(json.dumps(row_result, ensure_ascii=False, sort_keys=True) + "\n")
                review.write(
                    json.dumps(
                        {
                            "song_id": song_id,
                            "stored_text_sha256": expected_hash,
                            "language_code": record.get("language_code"),
                            "provider": record.get("source"),
                            "quality_state": quality.get("quality_state"),
                            "quality_flags": quality.get("flags", []),
                            "source_replay_status": source.get("status"),
                            "decision": "pending_independent_review",
                            "lyric_text_included": False,
                        },
                        ensure_ascii=False,
                        sort_keys=True,
                    )
                    + "\n"
                )

    results_path_final = output / "results.jsonl"
    review_path_final = output / "independent-review-queue.jsonl"
    results_path.replace(results_path_final)
    review_path.replace(review_path_final)
    inputs_after = {
        "lyrics_db_sha256": sha256_file(lyrics_db),
        "catalog_db_sha256": sha256_file(catalog_db),
        "strict_audit_sha256": sha256_file(strict_audit_path),
    }
    input_unchanged = inputs_before == inputs_after
    summary = {
        "schema_version": "supplemental-lyrics-offline-audit-v1",
        "observed_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "candidate_count": count,
        "verified_text_rows": verified_text_rows,
        "verified_distinct_text_hashes": len(verified_text_hashes),
        "rows_without_hash_verified_text": count - verified_text_rows,
        "rows_without_stored_text_hash": rows_without_stored_text_hash,
        "rows_with_hash_but_no_verified_file": rows_with_hash_but_no_verified_file,
        "matched_rows_by_text_root": dict(text_root_hits),
        "mixed_script_lookalikes": {
            "distinct_text_hashes": len(script_lookalike_hashes),
            "rows_by_codepoint": dict(script_codepoint_rows),
        },
        "text_roots_searched": [str(path.relative_to(ROOT)) for path in text_roots],
        "quality_states": dict(quality_states),
        "source_replay_states": dict(source_states),
        "quality_flags": dict(flags),
        "http_evidence": dict(cache_references),
        "canonical_links": dict(canonical_links),
        "stored_text_hash_mismatches": hash_mismatches,
        "validator_errors": errors,
        "sqlite_quick_check": sqlite_checks,
        "inputs_unchanged_during_audit": input_unchanged,
        "formal_vertex_ready": 0,
        "scientific_approval": 0,
        "network_requests": 0,
        "paid_calls": 0,
        "catalog_mutations": 0,
        "review_queue_count": count,
        "review_queue_contains_lyrics": False,
        "quality_audit_version": QUALITY_AUDIT_VERSION,
        "text_quality_version": TEXT_QUALITY_VERSION,
        "full_inventory": True,
    }
    summary_path = output / "summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    manifest = {
        "schema_version": "supplemental-lyrics-offline-audit-manifest-v1",
        "inputs_before": inputs_before,
        "inputs_after": inputs_after,
        "inputs_unchanged_during_audit": input_unchanged,
        "strict_audit_version": args.strict_audit_version,
        "text_roots_searched": [str(path.relative_to(ROOT)) for path in text_roots],
        "text_quality_version": TEXT_QUALITY_VERSION,
        "audit_code_sha256": code_hash,
        "artifacts": {
            path.name: {"sha256": sha256_file(path), "bytes": path.stat().st_size}
            for path in (summary_path, results_path_final, review_path_final)
        },
        "network_requests": 0,
        "paid_calls": 0,
        "catalog_mutations": 0,
    }
    (output / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (output / "manifest.sha256").write_text(
        sha256_file(output / "manifest.json") + "  manifest.json\n", encoding="ascii"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if not input_unchanged:
        raise RuntimeError("input database or audit file changed during the read-only audit")
    return summary


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lyrics-db", type=Path, default=DEFAULT_LYRICS_DB)
    parser.add_argument("--catalog-db", type=Path, default=DEFAULT_CATALOG_DB)
    parser.add_argument("--text-root", type=Path, default=DEFAULT_TEXT_ROOT)
    parser.add_argument(
        "--additional-text-root",
        type=Path,
        action="append",
        default=[],
        help="also verify hash-named text files under this local data root (repeatable)",
    )
    parser.add_argument("--strict-audit", type=Path, default=DEFAULT_STRICT_AUDIT)
    parser.add_argument("--strict-audit-version", default="v16")
    parser.add_argument("--output", type=Path, required=True)
    return parser.parse_args()


if __name__ == "__main__":
    run_audit(parse_args())
