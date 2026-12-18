"""Independently audit a frozen offline lyric review batch without printing lyrics."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import sqlite3
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from chart_observatory.lyrics.source_chain import verify_source_chain  # noqa: E402


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def json_file(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def contained_file(root: Path, relative: str) -> Path | None:
    path = (root / relative).resolve()
    return path if path.is_relative_to(root.resolve()) and path.is_file() else None


def prior_item_ids_and_hashes(packet: dict[str, Any]) -> tuple[set[str], set[str]]:
    ids: set[str] = set()
    hashes: set[str] = set()
    rows = packet.get("items", packet.get("candidates", []))
    if not isinstance(rows, list):
        return ids, hashes
    for item in rows:
        if not isinstance(item, dict):
            continue
        for key in ("song_id", "candidate_id"):
            value = item.get(key)
            if isinstance(value, str) and value:
                ids.add(value)
        for key in ("stored_text_sha256", "text_sha256", "lyrics_sha256"):
            value = item.get(key)
            if isinstance(value, str) and len(value) == 64:
                hashes.add(value)
        proposed = item.get("proposed_lyrics")
        if isinstance(proposed, str) and proposed:
            hashes.add(hashlib.sha256(proposed.encode("utf-8")).hexdigest())
    return ids, hashes


def audit(batch_dir: Path) -> dict[str, Any]:
    base = batch_dir.resolve()
    manifest_path = base / "batch-manifest.json"
    batch = json_file(manifest_path)
    packet_manifest_paths = sorted(base.glob("frozen-acquired-unverified-*/manifest.json"))
    if len(packet_manifest_paths) != 1:
        raise ValueError("expected exactly one frozen acquired-unverified packet manifest")
    packet_manifest_path = packet_manifest_paths[0]
    packet_manifest_relative = packet_manifest_path.relative_to(base).as_posix()
    packet_manifest = json_file(packet_manifest_path)
    checks: list[dict[str, Any]] = []

    def record(name: str, passed: bool, detail: Any = None) -> None:
        checks.append({"check": name, "ok": bool(passed), "detail": detail})

    artifact_errors = []
    artifacts = batch.get("artifact_sha256", {})
    for relative, expected in artifacts.items():
        path = contained_file(base, relative)
        if path is None:
            artifact_errors.append({"path": relative, "error": "missing_or_outside_batch"})
            continue
        if sha256_file(path) != expected.get("sha256") or path.stat().st_size != expected.get("bytes"):
            artifact_errors.append({"path": relative, "error": "hash_or_size_mismatch"})
    record("all_listed_artifacts_match_sha256_and_size", not artifact_errors, {
        "artifact_count": len(artifacts), "errors": artifact_errors[:20]
    })

    expected_files = set(artifacts) | {"batch-manifest.json", "batch-manifest.json.sha256"}
    post_build_prefixes = (
        "blind-review-",
        "reviewer-",
        "reconciliation-",
        "independent-audit-",
        "current-parser-replay-",
        "targeted-source-adjudication-",
    )
    unexpected = []
    for path in base.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(base).as_posix()
        if relative in expected_files:
            continue
        # Independent assessments are written after the packet is frozen and
        # are checked separately by their own packet-pinned receipts.
        if path.relative_to(base).parts[0].startswith(post_build_prefixes):
            continue
        unexpected.append(relative)
    record("no_unlisted_files_in_frozen_batch", not unexpected, {"paths": unexpected[:20]})

    def required_hash(relative: str, expected: str | None) -> bool:
        path = contained_file(base, relative)
        return bool(path and expected and sha256_file(path) == expected)

    receipt_checks = {
        "packet": required_hash(packet_manifest["packet_path"], batch.get("packet_sha256")),
        "packet_manifest": required_hash(
            packet_manifest_relative,
            batch.get("packet_manifest_sha256"),
        ),
        "selection_manifest": required_hash("selection-manifest.json", batch.get("selection_manifest_sha256")),
        "selection_report": required_hash("selection-report.json", batch.get("selection_report_sha256")),
        "replay_report": required_hash("offline-replay-report.json", batch.get("replay_report_sha256")),
        "input_snapshot_manifest": required_hash(
            "input-snapshots/manifest.json", batch.get("input_snapshot_manifest_sha256")
        ),
        "audit_manifest": required_hash(
            "input-snapshots/audit-v01/manifest.json", batch.get("audit_manifest_sha256")
        ),
    }
    batch_sidecar = base / "batch-manifest.json.sha256"
    if batch_sidecar.is_file():
        sidecar_sha = batch_sidecar.read_text(encoding="utf-8").strip().split()[0]
        receipt_checks["batch_manifest_sidecar"] = sidecar_sha == sha256_file(manifest_path)
    record("top_level_manifest_receipts", all(receipt_checks.values()), receipt_checks)

    packet_manifest_sidecar = packet_manifest_path.with_name("manifest.sha256")
    sidecar_value = packet_manifest_sidecar.read_text(encoding="utf-8").strip().split()[0]
    record("packet_manifest_sidecar", sidecar_value == sha256_file(packet_manifest_path), {
        "manifest_sha256": sha256_file(packet_manifest_path), "sidecar_sha256": sidecar_value
    })

    packet_path = base / packet_manifest["packet_path"]
    packet = json_file(packet_path)
    items = packet.get("items", [])
    current_ids = {item.get("song_id") for item in items if item.get("song_id")}
    current_hashes = {item.get("stored_text_sha256") for item in items if item.get("stored_text_sha256")}
    expected_count = batch.get("selected_count")
    cardinality_ok = (
        len(items) == expected_count
        and len(current_ids) == len(items)
        and len(current_hashes) == len(items)
        and packet_manifest.get("unique_song_ids") == len(items)
        and packet_manifest.get("unique_text_hashes") == len(items)
    )
    record("packet_cardinality_and_uniqueness", cardinality_ok, {
        "rows": len(items), "unique_song_ids": len(current_ids), "unique_text_hashes": len(current_hashes)
    })

    no_external_actions = all(
        batch.get(key) in (0, False)
        for key in ("network_requests", "paid_calls", "imports", "promotions", "catalog_mutations", "vertex_dispatch")
    ) and packet_manifest.get("catalog_mutations") == 0 and packet_manifest.get("vertex_dispatch") is False
    record("offline_and_no_catalog_or_vertex_mutation", no_external_actions)

    body_sidecars = {row["sha256"]: row for row in packet_manifest.get("source_body_sidecars", [])}
    cache_sidecars = {row["sha256"]: row for row in packet_manifest.get("source_cache_sidecars", [])}
    text_sidecars = {row["sha256"]: row for row in packet_manifest.get("verified_text_sidecars", [])}
    sidecar_errors = []
    for kind, mapping in (("body", body_sidecars), ("cache", cache_sidecars), ("text", text_sidecars)):
        for checksum, row in mapping.items():
            path = contained_file(base, row["path"])
            if path is None:
                sidecar_errors.append({"kind": kind, "sha256": checksum, "error": "missing_or_outside_batch"})
                continue
            if sha256_file(path) != checksum or path.stat().st_size != row.get("bytes"):
                sidecar_errors.append({"kind": kind, "sha256": checksum, "error": "hash_or_size_mismatch"})
    record("source_and_text_sidecar_hashes", not sidecar_errors, {
        "body_count": len(body_sidecars), "cache_count": len(cache_sidecars),
        "text_count": len(text_sidecars), "errors": sidecar_errors[:20]
    })

    item_errors = []
    for item in items:
        song_id = item["song_id"]
        text_hash = item["stored_text_sha256"]
        text_row = text_sidecars.get(text_hash)
        if text_row is None:
            item_errors.append({"song_id": song_id, "error": "verified_text_sidecar_missing"})
            continue
        text_path = contained_file(base, text_row["path"])
        lyric_bytes = item.get("lyric_text", "").encode("utf-8")
        if text_path is None or text_path.read_bytes() != lyric_bytes or hashlib.sha256(lyric_bytes).hexdigest() != text_hash:
            item_errors.append({"song_id": song_id, "error": "packet_text_sidecar_mismatch"})
        item_hashes = packet_manifest.get("item_hashes", {}).get(song_id, {})
        if (
            item_hashes.get("text_sha256") != text_hash
            or item_hashes.get("source_replay_body_sha256") != item.get("source_replay_body_sha256")
        ):
            item_errors.append({"song_id": song_id, "error": "packet_manifest_item_mismatch"})
        if (
            item.get("source_replay_status") != "source_chain_matched"
            or item.get("provider_replay_exact") is not True
            or item.get("audit_context", {}).get("quality_flags") != []
        ):
            item_errors.append({"song_id": song_id, "error": "source_or_quality_selection_state_mismatch"})
        events = [item.get("provider_event"), *item.get("provider_events", [])]
        for event in filter(None, events):
            body_hash = event.get("body_sha256")
            cache_hash = event.get("cache_file_sha256")
            if body_hash not in body_sidecars or cache_hash not in cache_sidecars:
                item_errors.append({"song_id": song_id, "error": "provider_event_sidecar_missing"})
                continue
            body_path = contained_file(base, body_sidecars[body_hash]["path"])
            cache_path = contained_file(base, cache_sidecars[cache_hash]["path"])
            if not body_path or not cache_path:
                item_errors.append({"song_id": song_id, "error": "provider_event_sidecar_unreadable"})
                continue
            raw_body = body_path.read_bytes()
            cached = json_file(cache_path)
            cached_body = (
                base64.b64decode(cached["body_base64"], validate=True)
                if "body_base64" in cached
                else cached.get("body", "").encode(cached.get("encoding") or "utf-8")
            )
            if (
                raw_body != cached_body
                or hashlib.sha256(raw_body).hexdigest() != body_hash
                or cached.get("body_sha256") != body_hash
                or (cached.get("url") is not None and event.get("url") != cached.get("url"))
            ):
                item_errors.append({"song_id": song_id, "error": "cached_response_body_mismatch"})
    record("each_packet_text_binds_to_its_preserved_source", not item_errors, {
        "item_count": len(items), "errors": item_errors[:20]
    })

    # Use the pinned local SQLite snapshots, never live databases or network access.
    lyrics_db = base / "input-snapshots/supplemental-lyrics.sqlite"
    catalog_db = base / "input-snapshots/supplemental-catalog-v56.sqlite"
    lyrics_conn = sqlite3.connect(f"file:{lyrics_db.resolve().as_posix()}?mode=ro", uri=True)
    catalog_conn = sqlite3.connect(f"file:{catalog_db.resolve().as_posix()}?mode=ro", uri=True)
    parser_counts: Counter[str] = Counter()
    parser_errors = []
    parser_rows = []
    for item in items:
        song_id = item["song_id"]
        lyric_row = lyrics_conn.execute(
            "SELECT text_sha256,result_json FROM supplemental_lyrics WHERE song_id=?", (song_id,)
        ).fetchone()
        song_row = catalog_conn.execute(
            "SELECT title,artist_credit FROM supplemental_songs WHERE song_id=?", (song_id,)
        ).fetchone()
        if lyric_row is None or song_row is None:
            parser_errors.append({"song_id": song_id, "error": "pinned_snapshot_row_missing"})
            continue
        text_hash, result_json = lyric_row
        result = json.loads(result_json)
        for event in result.get("http_evidence", []):
            cache_hash = event.get("cache_file_sha256")
            if cache_hash in cache_sidecars:
                event["cache_path"] = str((base / cache_sidecars[cache_hash]["path"]).resolve())
        verified_text = contained_file(base, text_sidecars[text_hash]["path"])
        if verified_text is None:
            parser_errors.append({"song_id": song_id, "error": "parser_text_sidecar_missing"})
            continue
        outcome = verify_source_chain(
            {"title": song_row[0], "artist": song_row[1]},
            result,
            verified_text.read_text(encoding="utf-8"),
            text_hash,
            ROOT,
        )
        status = outcome.get("status", "missing")
        parser_counts[status] += 1
        parser_rows.append({
            "song_id": song_id,
            "stored_text_sha256": text_hash,
            "source_body_sha256": outcome.get("evidence_sha256"),
            "status": status,
            "exact_text_hash_match": outcome.get("exact_text_hash_match"),
            "metadata_flags": outcome.get("metadata_flags", []),
            "parser_errors": outcome.get("errors", []),
        })
        if status != "source_chain_matched" or outcome.get("exact_text_hash_match") is not True or outcome.get("metadata_flags"):
            parser_errors.append({
                "song_id": song_id, "status": status,
                "exact_text_hash_match": outcome.get("exact_text_hash_match"),
                "metadata_flags": outcome.get("metadata_flags"),
                "errors": outcome.get("errors"),
            })
    lyrics_conn.close()
    catalog_conn.close()
    record("current_source_parser_replay", len(parser_rows) == len(items) and not parser_errors, {
        "rows": len(parser_rows), "status_counts": dict(parser_counts), "errors": parser_errors[:20]
    })

    selection_manifest = json_file(base / "selection-manifest.json")
    prior_errors = []
    prior_ids: set[str] = set()
    prior_hashes: set[str] = set()
    for prior in selection_manifest.get("prior_packet_inventory", []):
        prior_path = (ROOT / prior["path"]).resolve()
        if not prior_path.is_relative_to(ROOT) or not prior_path.is_file():
            prior_errors.append({"path": prior["path"], "error": "missing_or_outside_workspace"})
            continue
        if sha256_file(prior_path) != prior.get("packet_sha256"):
            prior_errors.append({"path": prior["path"], "error": "packet_hash_mismatch"})
            continue
        prior_packet = json_file(prior_path)
        prior_items = prior_packet.get("items", prior_packet.get("candidates", []))
        if len(prior_items) != prior.get("item_count"):
            prior_errors.append({"path": prior["path"], "error": "packet_row_count_mismatch"})
        ids, hashes = prior_item_ids_and_hashes(prior_packet)
        prior_ids.update(ids)
        prior_hashes.update(hashes)
    id_overlap = current_ids & prior_ids
    hash_overlap = current_hashes & prior_hashes
    record("prior_packet_integrity_and_deduplication", not prior_errors and not id_overlap and not hash_overlap, {
        "prior_packet_count": len(selection_manifest.get("prior_packet_inventory", [])),
        "prior_errors": prior_errors[:20], "prior_unique_ids": len(prior_ids),
        "prior_unique_text_hashes": len(prior_hashes),
        "overlap_ids": len(id_overlap), "overlap_text_hashes": len(hash_overlap),
    })

    return {
        "schema_version": "independent-offline-lyrics-batch-audit-v1",
        "batch": batch.get("batch"),
        "created_at_utc": datetime.now(UTC).isoformat(),
        "packet_sha256": batch.get("packet_sha256"),
        "batch_manifest_sha256": sha256_file(manifest_path),
        "packet_manifest_sha256": sha256_file(packet_manifest_path),
        "checks": checks,
        "all_checks_passed": all(row["ok"] for row in checks),
        "current_parser_rows": parser_rows,
        "summary": {
            "candidate_count": len(items),
            "source_replay_status_counts": dict(parser_counts),
            "lyric_text_written_to_audit": False,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    report = audit(args.batch_dir)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    receipt = hashlib.sha256(output.read_bytes()).hexdigest()
    output.with_suffix(output.suffix + ".sha256").write_text(
        f"{receipt}  {output.name}\n", encoding="ascii"
    )
    print(json.dumps({
        "all_checks_passed": report["all_checks_passed"],
        "batch": report["batch"],
        "packet_sha256": report["packet_sha256"],
        "checks": [{"check": row["check"], "ok": row["ok"]} for row in report["checks"]],
        "failed_details": {row["check"]: row["detail"] for row in report["checks"] if not row["ok"]},
        "audit_sha256": receipt,
        "audit_path": str(output),
    }, ensure_ascii=False))
    return 0 if report["all_checks_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
