"""Independently audit an offline cache-recovery lyric packet and its source chain."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from chart_observatory.lyrics.source_chain import verify_source_chain  # noqa: E402


class Snapshot:
    """Read each input file once so checks share the same bytes."""

    def __init__(self) -> None:
        self.data: dict[Path, bytes] = {}

    def bytes(self, path: Path) -> bytes:
        resolved = path.resolve()
        if resolved not in self.data:
            self.data[resolved] = resolved.read_bytes()
        return self.data[resolved]

    def json(self, path: Path) -> Any:
        return json.loads(self.bytes(path).decode("utf-8"))


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def contained(root: Path, relative: str) -> Path | None:
    candidate = (root / relative).resolve()
    return candidate if candidate.is_relative_to(root.resolve()) and candidate.is_file() else None


def packet_rows(packet: dict[str, Any]) -> list[dict[str, Any]]:
    rows = packet.get("items", [])
    return rows if isinstance(rows, list) and all(isinstance(row, dict) for row in rows) else []


def item_identity_and_hashes(packet: dict[str, Any]) -> tuple[set[str], set[str]]:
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
        for key in ("lyric_text", "proposed_lyrics"):
            value = item.get(key)
            if isinstance(value, str) and value:
                hashes.add(digest(value.encode("utf-8")))
    return ids, hashes


def audit(packet_dir: Path, prior_inventory_path: Path, prior_batch_dir: Path) -> dict[str, Any]:
    base = packet_dir.resolve()
    snap = Snapshot()
    checks: list[dict[str, Any]] = []

    def record(name: str, passed: bool, detail: Any = None) -> None:
        checks.append({"check": name, "ok": bool(passed), "detail": detail})

    def local(path: str) -> Path | None:
        return contained(base, path)

    manifest_path = base / "manifest.json"
    packet_manifest = snap.json(manifest_path)
    packet_path = local(packet_manifest["packet_path"])
    selection_path = local(packet_manifest["selection_report_path"])
    errors: list[dict[str, Any]] = []
    if packet_path is None:
        raise ValueError("packet path escapes directory or is missing")
    if selection_path is None:
        raise ValueError("selection report path escapes directory or is missing")
    packet = snap.json(packet_path)
    selection = snap.json(selection_path)
    rows = packet_rows(packet)

    packet_bytes = snap.bytes(packet_path)
    selection_bytes = snap.bytes(selection_path)
    manifest_bytes = snap.bytes(manifest_path)
    packet_hash = digest(packet_bytes)
    selection_hash = digest(selection_bytes)
    manifest_hash = digest(manifest_bytes)
    record("packet_manifest_binds_packet_and_selection", (
        packet_hash == packet_manifest.get("packet_sha256")
        and selection_hash == packet_manifest.get("selection_report_sha256")
        and selection.get("output_packet_sha256") == packet_hash
        and selection.get("output_packet_path") == packet_manifest.get("packet_path")
    ), {"packet_rows": len(rows), "packet_sha256": packet_hash, "selection_sha256": selection_hash})

    def check_receipt(path: Path, expected_hash: str) -> bool:
        receipt = path.with_name(path.name + ".sha256")
        if not receipt.is_file():
            return False
        receipt_text = snap.bytes(receipt).decode("ascii", errors="replace").strip().split()
        return bool(receipt_text and receipt_text[0] == expected_hash)

    receipt_ok = (
        check_receipt(packet_path, packet_hash)
        and check_receipt(selection_path, selection_hash)
        and check_receipt(manifest_path, manifest_hash)
    )
    record("packet_selection_and_manifest_receipts", receipt_ok)

    integrity_path = base / "integrity-summary.json"
    integrity = snap.json(integrity_path)
    integrity_ok = (
        integrity.get("packet_file") == packet_hash
        and integrity.get("selection_report_file") == selection_hash
        and integrity.get("manifest_file") == manifest_hash
        and integrity.get("copied_artifact_sidecars_checked")
        == integrity.get("copied_artifact_sidecars_passed")
    )
    record("builder_integrity_summary_consistency", integrity_ok, {
        "copied_sidecars_checked": integrity.get("copied_artifact_sidecars_checked"),
        "copied_sidecars_passed": integrity.get("copied_artifact_sidecars_passed"),
    })

    artifact_errors = []
    allowed_files = {"manifest.json", "manifest.json.sha256", "integrity-summary.json", "integrity-summary.json.sha256"}
    artifact_files = packet_manifest.get("artifact_files", [])
    for artifact in artifact_files:
        relative = artifact.get("path")
        sidecar_relative = artifact.get("sidecar_path")
        path = local(relative) if isinstance(relative, str) else None
        sidecar = local(sidecar_relative) if isinstance(sidecar_relative, str) else None
        if path is None or sidecar is None:
            artifact_errors.append({"path": relative, "error": "missing_or_outside_packet"})
            continue
        allowed_files.update((relative, sidecar_relative))
        file_bytes = snap.bytes(path)
        sidecar_bytes = snap.bytes(sidecar)
        sidecar_text = sidecar_bytes.decode("ascii", errors="replace").strip().split()
        if (
            digest(file_bytes) != artifact.get("sha256")
            or not sidecar_text
            or sidecar_text[0] != artifact.get("sha256")
            or digest(sidecar_bytes) != artifact.get("sidecar_sha256")
        ):
            artifact_errors.append({"path": relative, "error": "artifact_or_sidecar_hash_mismatch"})
    actual_files = {p.relative_to(base).as_posix() for p in base.rglob("*") if p.is_file()}
    unlisted_files = sorted(actual_files - allowed_files)
    missing_files = sorted(allowed_files - actual_files)
    record("all_packet_artifacts_and_sidecars_match", not artifact_errors and not unlisted_files and not missing_files, {
        "artifact_entries": len(artifact_files), "actual_files": len(actual_files),
        "errors": artifact_errors[:20], "unlisted_files": unlisted_files[:20], "missing_files": missing_files[:20],
    })

    parser_audit_path = (ROOT / packet_manifest["parser_audit_report_path"]).resolve()
    if not parser_audit_path.is_relative_to(ROOT.resolve()) or not parser_audit_path.is_file():
        raise ValueError("parser audit path escapes workspace or is missing")
    parser_audit_bytes = snap.bytes(parser_audit_path)
    parser_audit = json.loads(parser_audit_bytes.decode("utf-8"))
    parser_audit_rows = {
        row.get("song_id"): row for row in parser_audit.get("candidate_rows", []) if isinstance(row, dict)
    }
    pinned_audit_ok = (
        digest(parser_audit_bytes) == packet_manifest.get("parser_audit_report_sha256")
        and parser_audit.get("pinned_audit_results_sha256") == packet_manifest.get("root_pinned_audit_results_sha256")
        and parser_audit.get("network_requests") == 0
        and parser_audit.get("paid_calls") == 0
        and parser_audit.get("catalog_mutations") == 0
        and parser_audit.get("imports") == 0
        and parser_audit.get("promotions") == 0
        and parser_audit.get("vertex_dispatch") is False
    )
    record("root_current_parser_audit_is_pinned_and_read_only", pinned_audit_ok, {
        "parser_audit_rows": len(parser_audit_rows), "parser_audit_sha256": digest(parser_audit_bytes),
    })

    prior_batch_manifest_path = prior_batch_dir.resolve() / "batch-manifest.json"
    prior_batch_manifest = snap.json(prior_batch_manifest_path)
    inventory = snap.json(prior_inventory_path)
    inventory_relative = prior_inventory_path.resolve().relative_to(ROOT.resolve()).as_posix()
    prior_batch_artifacts = prior_batch_manifest.get("artifact_sha256", {})
    expected_inventory = prior_batch_artifacts.get("prior-packet-inventory.json", {}).get("sha256")
    inventory_hash = digest(snap.bytes(prior_inventory_path))
    prior_integrity_errors = []
    prior_ids: set[str] = set()
    prior_hashes: set[str] = set()
    for prior in inventory.get("packets", []):
        prior_path = (ROOT / prior["path"]).resolve()
        if not prior_path.is_relative_to(ROOT.resolve()) or not prior_path.is_file():
            prior_integrity_errors.append({"path": prior.get("path"), "error": "missing_or_outside_workspace"})
            continue
        prior_bytes = snap.bytes(prior_path)
        if digest(prior_bytes) != prior.get("packet_sha256"):
            prior_integrity_errors.append({"path": prior.get("path"), "error": "packet_hash_mismatch"})
            continue
        prior_packet = json.loads(prior_bytes.decode("utf-8"))
        prior_rows = prior_packet.get("items", prior_packet.get("candidates", []))
        if not isinstance(prior_rows, list) or len(prior_rows) != prior.get("item_count"):
            prior_integrity_errors.append({"path": prior.get("path"), "error": "row_count_mismatch"})
        ids, hashes = item_identity_and_hashes(prior_packet)
        prior_ids.update(ids)
        prior_hashes.update(hashes)
    inventory_consistent = (
        inventory.get("packet_count") == len(inventory.get("packets", []))
        and inventory.get("unique_ids") == len(prior_ids)
        and inventory.get("unique_text_sha256") == len(prior_hashes)
        and set(inventory.get("excluded_ids", [])) == prior_ids
        and set(inventory.get("excluded_text_sha256", [])) == prior_hashes
        and expected_inventory == inventory_hash
        and inventory_relative.endswith("prior-packet-inventory.json")
        and not prior_integrity_errors
    )

    selected_ids = [row.get("song_id") for row in rows]
    selected_hashes = [row.get("stored_text_sha256") for row in rows]
    id_overlap = set(selected_ids) & prior_ids
    text_overlap = set(selected_hashes) & prior_hashes
    selection_exclusion = selection.get("prior_packet_exclusion", {})
    no_overlap = (
        inventory_consistent
        and len(set(selected_ids)) == len(rows)
        and len(set(selected_hashes)) == len(rows)
        and not id_overlap and not text_overlap
        and selection_exclusion.get("prior_packet_count") == len(inventory.get("packets", []))
        and selection_exclusion.get("prior_unique_song_ids") == len(prior_ids)
        and selection_exclusion.get("prior_unique_text_hashes") == len(prior_hashes)
        and selection_exclusion.get("candidate_overlap_song_ids") == 0
        and selection_exclusion.get("candidate_overlap_text_hashes") == 0
    )
    record("prior_packet_inventory_integrity_and_zero_overlap", no_overlap, {
        "prior_packets": len(inventory.get("packets", [])), "prior_unique_ids": len(prior_ids),
        "prior_unique_text_hashes": len(prior_hashes), "prior_errors": prior_integrity_errors[:20],
        "overlap_ids": len(id_overlap), "overlap_text_hashes": len(text_overlap),
    })

    pins = selection.get("replay_file_pins", [])
    pin_map = {row.get("song_id"): row for row in pins if isinstance(row, dict)}
    item_errors = []
    parser_status_counts: Counter[str] = Counter()
    source_body_hashes: set[str] = set()
    source_cache_hashes: set[str] = set()
    missing_optional_events = 0
    for item in rows:
        song_id = item.get("song_id")
        text_hash = item.get("stored_text_sha256")
        text = item.get("lyric_text")
        if not isinstance(text, str) or digest(text.encode("utf-8")) != text_hash:
            item_errors.append({"song_id": song_id, "error": "packet_text_hash_mismatch"})
            continue
        if len(text.encode("utf-8")) != item.get("text_utf8_bytes") or len(text) != item.get("text_unicode_characters"):
            item_errors.append({"song_id": song_id, "error": "packet_text_length_mismatch"})
        pin = pin_map.get(song_id, {})
        replay_rel = item.get("source_replay", {}).get("replay_file")
        replay_path = (ROOT / replay_rel).resolve() if isinstance(replay_rel, str) else ROOT
        replay_safe = replay_path.is_relative_to(ROOT.resolve()) and replay_path.is_file()
        if not replay_safe:
            item_errors.append({"song_id": song_id, "error": "replay_file_missing_or_outside_workspace"})
            continue
        replay_bytes = snap.bytes(replay_path)
        replay_hash = digest(replay_bytes)
        replay = json.loads(replay_bytes.decode("utf-8"))
        if (
            replay_hash != item.get("source_replay", {}).get("replay_file_sha256")
            or replay_hash != pin.get("replay_file_sha256")
            or replay_rel != pin.get("replay_file")
            or pin.get("song_id") != song_id
            or pin.get("text_sha256") != text_hash
            or replay.get("result", {}).get("text") != text
            or digest(replay.get("result", {}).get("text", "").encode("utf-8")) != text_hash
            or replay.get("payload", {}).get("title") != item.get("title")
            or replay.get("payload", {}).get("artist") != item.get("artist")
            or replay.get("payload", {}).get("recording_id") != item.get("canonical_track_id")
        ):
            item_errors.append({"song_id": song_id, "error": "replay_packet_pin_or_metadata_mismatch"})

        audit_row = parser_audit_rows.get(song_id, {})
        if (
            audit_row.get("text_sha256") != text_hash
            or audit_row.get("source_body_sha256") != item.get("source_body_sha256")
            or audit_row.get("replay_file_sha256") != replay_hash
            or audit_row.get("current_parser_status") != "source_chain_matched"
            or audit_row.get("current_parser_exact_text_hash_match") is not True
            or item.get("source_replay", {}).get("parser_status") != "source_chain_matched"
            or item.get("source_replay", {}).get("parser_exact_text_hash_match") is not True
        ):
            item_errors.append({"song_id": song_id, "error": "root_parser_audit_row_mismatch"})

        event_map: dict[tuple[str, str], dict[str, Any]] = {}
        for event in item.get("source_events", []):
            body_hash = event.get("source_body_sha256") or event.get("response_body_sha256")
            if isinstance(body_hash, str):
                event_map[(event.get("url", ""), body_hash)] = event
            body_rel = event.get("response_body_path")
            cache_rel = event.get("cache_record_path")
            if not body_rel or not cache_rel:
                missing_optional_events += 1
                continue
            body_file = local(body_rel)
            cache_file = local(cache_rel)
            if body_file is None or cache_file is None:
                item_errors.append({"song_id": song_id, "error": "source_sidecar_missing_or_outside_packet"})
                continue
            body_bytes = snap.bytes(body_file)
            cache_bytes = snap.bytes(cache_file)
            expected_body_hash = event.get("response_body_sha256") or event.get("source_body_sha256")
            expected_cache_hash = event.get("cache_record_sha256")
            if digest(body_bytes) != expected_body_hash or digest(cache_bytes) != expected_cache_hash:
                item_errors.append({"song_id": song_id, "error": "source_sidecar_hash_mismatch"})
                continue
            try:
                cache = json.loads(cache_bytes.decode("utf-8"))
                cache_body = (
                    base64.b64decode(cache["body_base64"], validate=True)
                    if "body_base64" in cache
                    else cache["body"].encode(cache.get("encoding") or "utf-8")
                )
            except (ValueError, KeyError, TypeError, UnicodeError):
                item_errors.append({"song_id": song_id, "error": "source_cache_record_invalid"})
                continue
            if (
                cache_body != body_bytes
                or cache.get("body_sha256") != expected_body_hash
                or (cache.get("url") is not None and cache.get("url") != event.get("url"))
            ):
                item_errors.append({"song_id": song_id, "error": "source_cache_body_binding_mismatch"})
            source_body_hashes.add(expected_body_hash)
            source_cache_hashes.add(expected_cache_hash)

        matched = [
            event for (url, body_hash), event in event_map.items()
            if body_hash == item.get("source_body_sha256")
        ]
        if not matched:
            item_errors.append({"song_id": song_id, "error": "selected_source_body_event_missing"})
        for event in matched:
            if not event.get("response_body_path") or not event.get("cache_record_path"):
                item_errors.append({"song_id": song_id, "error": "selected_source_body_cache_missing"})

        # Re-run the production source parser using only the packet's preserved cache records.
        parser_result = replay.get("result", {})
        local_events = []
        for event in parser_result.get("http_evidence", []):
            local_event = dict(event)
            packet_event = event_map.get((event.get("url", ""), event.get("body_sha256", "")))
            local_cache_rel = packet_event.get("cache_record_path") if packet_event else None
            if local_cache_rel:
                local_cache = local(local_cache_rel)
                if local_cache is not None:
                    local_event["cache_path"] = str(local_cache.resolve())
            else:
                local_event.pop("cache_path", None)
            local_events.append(local_event)
        parser_result = dict(parser_result, http_evidence=local_events)
        outcome = verify_source_chain(
            replay.get("payload", {}), parser_result, text, text_hash, ROOT
        )
        parser_status_counts[outcome.get("status", "missing")] += 1
        if (
            outcome.get("status") != "source_chain_matched"
            or outcome.get("exact_text_hash_match") is not True
            or outcome.get("evidence_sha256") != item.get("source_body_sha256")
            or outcome.get("metadata_flags")
        ):
            item_errors.append({
                "song_id": song_id, "error": "independent_current_parser_replay_failed",
                "status": outcome.get("status"), "exact_hash": outcome.get("exact_text_hash_match"),
                "metadata_flags": outcome.get("metadata_flags", []),
            })

    record("100_packet_rows_replay_from_pinned_source_and_text", not item_errors and len(rows) == 100, {
        "rows": len(rows), "unique_ids": len(set(selected_ids)), "unique_text_hashes": len(set(selected_hashes)),
        "parser_status_counts": dict(parser_status_counts), "preserved_source_bodies": len(source_body_hashes),
        "preserved_cache_records": len(source_cache_hashes), "events_without_local_cache_sidecar": missing_optional_events,
        "errors": item_errors[:30],
    })

    operations = selection.get("operations", {})
    no_mutations = all(operations.get(key) in (0, False) for key in (
        "network_requests", "paid_calls", "imports", "promotions", "catalog_mutations", "vertex_dispatches"
    )) and packet.get("readiness") == "review_only_not_ready"
    record("review_only_no_network_or_catalog_or_vertex_action", no_mutations, operations)

    return {
        "schema_version": "independent-offline-cache-recovery-audit-v1",
        "created_at_utc": datetime.now(UTC).isoformat(),
        "packet_sha256": packet_hash,
        "selection_report_sha256": selection_hash,
        "manifest_sha256": manifest_hash,
        "checks": checks,
        "all_checks_passed": all(row["ok"] for row in checks),
        "summary": {
            "candidate_count": len(rows),
            "unique_song_ids": len(set(selected_ids)),
            "unique_text_hashes": len(set(selected_hashes)),
            "parser_status_counts": dict(parser_status_counts),
            "preserved_source_body_count": len(source_body_hashes),
            "preserved_cache_record_count": len(source_cache_hashes),
            "lyric_text_written_to_audit": False,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--packet-dir", type=Path, required=True)
    parser.add_argument("--prior-inventory", type=Path, required=True)
    parser.add_argument("--prior-batch-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    if output.exists():
        raise FileExistsError(f"refusing to overwrite audit output: {output}")
    report = audit(args.packet_dir, args.prior_inventory, args.prior_batch_dir)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    receipt = digest(output.read_bytes())
    output.with_suffix(output.suffix + ".sha256").write_text(
        f"{receipt}  {output.name}\n", encoding="ascii"
    )
    print(json.dumps({
        "all_checks_passed": report["all_checks_passed"],
        "packet_sha256": report["packet_sha256"],
        "summary": report["summary"],
        "checks": [{"check": row["check"], "ok": row["ok"]} for row in report["checks"]],
        "failed_details": {row["check"]: row["detail"] for row in report["checks"] if not row["ok"]},
        "audit_sha256": receipt,
        "audit_path": str(output),
    }, ensure_ascii=False))
    return 0 if report["all_checks_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
