"""Independently audit the immutable, review-only offline recovery packet format."""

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


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def workspace_file(relative: str) -> Path | None:
    path = (ROOT / relative).resolve()
    return path if path.is_relative_to(ROOT.resolve()) and path.is_file() else None


def packet_local_file(base: Path, relative: str) -> Path | None:
    path = (base / relative).resolve()
    return path if path.is_relative_to(base.resolve()) and path.is_file() else None


def ids_and_hashes(packet: dict[str, Any]) -> tuple[set[str], set[str]]:
    ids: set[str] = set()
    hashes: set[str] = set()
    for item in packet.get("items", packet.get("candidates", [])):
        if not isinstance(item, dict):
            continue
        for key in ("song_id", "candidate_id"):
            if isinstance(item.get(key), str):
                ids.add(item[key])
        for key in ("stored_text_sha256", "text_sha256", "lyrics_sha256"):
            if isinstance(item.get(key), str) and len(item[key]) == 64:
                hashes.add(item[key])
        text = item.get("lyric_text")
        if isinstance(text, str):
            hashes.add(sha256(text.encode("utf-8")))
    return ids, hashes


def verify_receipt(path: Path, expected: str) -> bool:
    receipt = path.with_name(path.name + ".sha256")
    if not receipt.is_file():
        return False
    words = receipt.read_text(encoding="ascii", errors="replace").strip().split()
    return bool(words and words[0] == expected)


def audit(packet_dir: Path) -> dict[str, Any]:
    base = packet_dir.resolve()
    checks: list[dict[str, Any]] = []

    def record(name: str, ok: bool, detail: Any = None) -> None:
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    manifest_path = base / "manifest.json"
    manifest = read_json(manifest_path)
    packet_path = packet_local_file(base, manifest.get("packet_path", ""))
    selection_path = packet_local_file(base, manifest.get("selection_report_path", ""))
    exclusion_path = packet_local_file(base, manifest.get("exclusion_union_path", ""))
    integrity_path = base / "integrity-summary.json"
    if not packet_path or not selection_path or not exclusion_path or not integrity_path.is_file():
        raise ValueError("required packet artifact is missing or escapes the packet directory")
    packet = read_json(packet_path)
    selection = read_json(selection_path)
    exclusion = read_json(exclusion_path)
    integrity = read_json(integrity_path)
    items = packet.get("items", [])
    if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
        raise ValueError("packet items are malformed")

    terminal_partial = selection.get("terminal_partial_shard")
    terminal_partial_shape_ok = bool(
        manifest.get("final_partial_shard") is True
        and manifest.get("requested_count") == 100
        and manifest.get("selected_count") == 84
        and packet.get("selection", {}).get("selected_count") == 84
        and isinstance(terminal_partial, dict)
        and terminal_partial.get("is_final") is True
        and terminal_partial.get("requested_count") == 100
        and terminal_partial.get("selected_count") == len(items) == 84
        and terminal_partial.get("unfilled_slots") == 16
        and terminal_partial.get("frozen_parser_candidate_rows") == 987
        and terminal_partial.get("parser_exhausted") is True
    )
    expected_item_count = 84 if terminal_partial_shape_ok else 100

    manifest_bytes = manifest_path.read_bytes()
    packet_bytes = packet_path.read_bytes()
    selection_bytes = selection_path.read_bytes()
    exclusion_bytes = exclusion_path.read_bytes()
    integrity_bytes = integrity_path.read_bytes()
    manifest_hash, packet_hash = sha256(manifest_bytes), sha256(packet_bytes)
    selection_hash, exclusion_hash = sha256(selection_bytes), sha256(exclusion_bytes)
    integrity_hash = sha256(integrity_bytes)
    manifest_receipts = (
        verify_receipt(manifest_path, manifest_hash)
        and verify_receipt(integrity_path, integrity_hash)
    )
    record("core_artifact_hashes_and_receipts", bool(
        manifest_hash == manifest.get("manifest_sha256", manifest_hash)
        and packet_hash == manifest.get("packet_sha256")
        and selection_hash == manifest.get("selection_report_sha256")
        and exclusion_hash == manifest.get("exclusion_union_sha256")
        and integrity.get("packet_sha256") == packet_hash
        and integrity.get("manifest_sha256") == manifest_hash
        and integrity.get("selection_report_sha256") == selection_hash
        and integrity.get("exclusion_union_sha256") == exclusion_hash
        and manifest_receipts
    ), {
        "packet_sha256": packet_hash,
        "selection_sha256": selection_hash,
        "exclusion_union_sha256": exclusion_hash,
        "manifest_sha256": manifest_hash,
    })

    # Every declared artifact has a digest sidecar; reject extra or missing files.
    listed_files = {"manifest.json", "manifest.json.sha256", "integrity-summary.json", "integrity-summary.json.sha256"}
    artifact_errors: list[dict[str, str]] = []
    artifacts = manifest.get("artifact_files", [])
    for artifact in artifacts:
        relative = artifact.get("path")
        path = packet_local_file(base, relative) if isinstance(relative, str) else None
        sidecar = packet_local_file(base, relative + ".sha256") if isinstance(relative, str) else None
        if path is None or sidecar is None:
            artifact_errors.append({"path": str(relative), "error": "missing_or_outside_packet"})
            continue
        listed_files.update((relative, relative + ".sha256"))
        actual_hash = sha256(path.read_bytes())
        sidecar_words = sidecar.read_text(encoding="ascii", errors="replace").strip().split()
        if (
            actual_hash != artifact.get("sha256")
            or path.stat().st_size != artifact.get("bytes")
            or not sidecar_words
            or sidecar_words[0] != actual_hash
        ):
            artifact_errors.append({"path": relative, "error": "payload_or_sidecar_hash_mismatch"})
    actual_files = {path.relative_to(base).as_posix() for path in base.rglob("*") if path.is_file()}
    record("all_declared_artifacts_and_sidecars_verified", bool(
        not artifact_errors and actual_files == listed_files
    ), {
        "artifacts": len(artifacts),
        "actual_files": len(actual_files),
        "unlisted_files": sorted(actual_files - listed_files)[:20],
        "missing_files": sorted(listed_files - actual_files)[:20],
        "errors": artifact_errors[:20],
    })

    # The 34-packet baseline inventory and both newer frozen packets are rehashed
    # and merged independently; the builder's exclusion lists are not trusted.
    inventory_path = workspace_file(manifest.get("prior_packet_inventory_path", ""))
    inventory_errors: list[dict[str, str]] = []
    prior_ids: set[str] = set()
    prior_hashes: set[str] = set()
    inventory_ok = inventory_path is not None
    inventory: dict[str, Any] = {}
    inventory_hash = ""
    if inventory_path:
        inventory_bytes = inventory_path.read_bytes()
        inventory_hash = sha256(inventory_bytes)
        inventory = json.loads(inventory_bytes.decode("utf-8"))
        inventory_ok = inventory_hash == manifest.get("prior_packet_inventory_sha256")
        batch_manifest_path = inventory_path.parent / "batch-manifest.json"
        if not batch_manifest_path.is_file():
            inventory_ok = False
        else:
            batch_manifest = read_json(batch_manifest_path)
            pinned_inventory = batch_manifest.get("artifact_sha256", {}).get("prior-packet-inventory.json", {}).get("sha256")
            inventory_ok = inventory_ok and pinned_inventory == inventory_hash
        for prior in inventory.get("packets", []):
            path = workspace_file(prior.get("path", ""))
            if path is None:
                inventory_errors.append({"path": str(prior.get("path")), "error": "missing_or_outside_workspace"})
                continue
            raw = path.read_bytes()
            if sha256(raw) != prior.get("packet_sha256"):
                inventory_errors.append({"path": str(prior.get("path")), "error": "packet_hash_mismatch"})
                continue
            prior_packet = json.loads(raw.decode("utf-8"))
            prior_rows = prior_packet.get("items", prior_packet.get("candidates", []))
            if not isinstance(prior_rows, list) or len(prior_rows) != prior.get("item_count"):
                inventory_errors.append({"path": str(prior.get("path")), "error": "row_count_mismatch"})
            ids, hashes = ids_and_hashes(prior_packet)
            prior_ids.update(ids)
            prior_hashes.update(hashes)
        declared_inventory_ids = set(inventory.get("excluded_ids", []))
        declared_inventory_hashes = set(inventory.get("excluded_text_sha256", []))
        inventory_ok = inventory_ok and (
            inventory.get("packet_count") == len(inventory.get("packets", []))
            and inventory.get("unique_ids") == len(declared_inventory_ids)
            and inventory.get("unique_text_sha256") == len(declared_inventory_hashes)
            and len(inventory.get("packets", [])) == manifest.get("prior_packet_count")
            and not inventory_errors
        )
    else:
        declared_inventory_ids = set()
        declared_inventory_hashes = set()

    prior_pin_errors: list[str] = []
    prior_batch_keys = sorted(
        (
            key
            for key in manifest
            if key.startswith("batch") and key[5:].isdigit()
        ),
        key=lambda key: int(key[5:]),
    )
    for batch_key in prior_batch_keys:
        ref = manifest.get(batch_key, {})
        prior_path = workspace_file(ref.get("packet_path", ""))
        if prior_path is None or sha256(prior_path.read_bytes()) != ref.get("packet_sha256"):
            prior_pin_errors.append(f"{batch_key}_packet")
            continue
        prior_packet = read_json(prior_path)
        ids, hashes = ids_and_hashes(prior_packet)
        prior_ids.update(ids)
        prior_hashes.update(hashes)
        packet_base = prior_path.parent
        if batch_key == "batch25":
            selection_manifest_path = workspace_file(ref.get("selection_manifest_path", ""))
            if selection_manifest_path is None or sha256(selection_manifest_path.read_bytes()) != ref.get("selection_manifest_sha256"):
                prior_pin_errors.append("batch25_selection_manifest")
            input_dir = ROOT / "data/runtime/offline-lyrics-replay-20261124-25/input-snapshots/audit-v01"
            for name, expected in (("manifest.json", ref.get("audit_manifest_sha256")), ("results.jsonl", ref.get("audit_results_sha256"))):
                path = input_dir / name
                if not path.is_file() or sha256(path.read_bytes()) != expected:
                    prior_pin_errors.append(f"batch25_{name}")
        else:
            prior_manifest_path = workspace_file(ref.get("manifest_path", ""))
            if prior_manifest_path is None or sha256(prior_manifest_path.read_bytes()) != ref.get("manifest_sha256"):
                prior_pin_errors.append(f"{batch_key}_manifest")
            audit_root = ROOT / "data/runtime/independent-lyrics-audit-root-20261124-01"
            audit_sha256 = ref.get("audit_sha256")
            matching_audits = [
                path
                for path in audit_root.glob(f"{batch_key}-final-audit*.json")
                if path.is_file() and sha256(path.read_bytes()) == audit_sha256
            ]
            if len(matching_audits) != 1:
                prior_pin_errors.append(f"{batch_key}_root_audit")
            else:
                prior_audit = read_json(matching_audits[0])
                prior_audit_manifest_sha256 = prior_audit.get(
                    "manifest_sha256", prior_audit.get("packet_manifest_sha256")
                )
                if (
                    prior_audit.get("all_checks_passed") is not True
                    or prior_audit.get("packet_sha256") != ref.get("packet_sha256")
                    or prior_audit_manifest_sha256 != ref.get("manifest_sha256")
                ):
                    prior_pin_errors.append(f"{batch_key}_root_audit_content")

    observed_prior_ids = set(prior_ids)
    observed_prior_hashes = set(prior_hashes)
    exclusion_ids = set(exclusion.get("exclusion_ids", []))
    exclusion_hashes = set(exclusion.get("exclusion_text_sha256", []))
    # The inherited inventory keeps legacy song_id-only exclusions while the
    # packet audit also discovers candidate_id aliases; extra exclusions are
    # intentionally retained. The new union must cover every independently
    # observed identity and text hash, including those legacy inventory values.
    prior_ids = exclusion_ids
    prior_hashes = exclusion_hashes
    selected_ids = [item.get("song_id") for item in items]
    selected_hashes = [item.get("stored_text_sha256") for item in items]
    id_overlap, text_overlap = set(selected_ids) & prior_ids, set(selected_hashes) & prior_hashes
    prior_sources = selection.get("prior_sources", {})
    exclusion_summary = selection.get("prior_exclusion_union", {})
    exclusion_ok = bool(
        inventory_ok and not prior_pin_errors
        and exclusion_ids.issuperset(observed_prior_ids)
        and exclusion_hashes.issuperset(observed_prior_hashes)
        and exclusion_ids.issuperset(declared_inventory_ids)
        and exclusion_hashes.issuperset(declared_inventory_hashes)
        and all(row_id in exclusion_ids for row_id in observed_prior_ids)
        and all(row_hash in exclusion_hashes for row_hash in observed_prior_hashes)
        and sha256(exclusion_bytes) == manifest.get("exclusion_union_sha256")
        and exclusion.get("source", {}).get("prior_packet_inventory_sha256") == inventory_hash
        and exclusion.get("source", {}).get("prior_packet_count") == manifest.get("prior_packet_count")
        and exclusion.get("source", {}).get("batch25_packet_sha256") == manifest.get("batch25", {}).get("packet_sha256")
        and all(
            exclusion.get("source", {}).get(f"{batch_key}_packet_sha256")
            == manifest.get(batch_key, {}).get("packet_sha256")
            and prior_sources.get(f"{batch_key}_packet_sha256")
            == manifest.get(batch_key, {}).get("packet_sha256")
            for batch_key in prior_batch_keys
        )
        and all(
            exclusion.get("source", {}).get(f"{batch_key}_manifest_sha256")
            == manifest.get(batch_key, {}).get("manifest_sha256")
            and prior_sources.get(f"{batch_key}_manifest_sha256")
            == manifest.get(batch_key, {}).get("manifest_sha256")
            for batch_key in prior_batch_keys
            if manifest.get(batch_key, {}).get("manifest_sha256") is not None
        )
        and all(
            exclusion.get("source", {}).get(f"{batch_key}_audit_sha256")
            == manifest.get(batch_key, {}).get("audit_sha256")
            and prior_sources.get(f"{batch_key}_audit_sha256")
            == manifest.get(batch_key, {}).get("audit_sha256")
            for batch_key in prior_batch_keys
            if manifest.get(batch_key, {}).get("audit_sha256") is not None
        )
        and exclusion_summary.get("sha256", manifest.get("exclusion_union_sha256"))
        == sha256(exclusion_bytes)
        and exclusion_summary.get("id_count") == len(prior_ids)
        and exclusion_summary.get("text_sha256_count") == len(prior_hashes)
        and prior_sources.get("prior_packet_inventory_sha256") == inventory_hash
        and prior_sources.get("batch25_packet_sha256") == manifest.get("batch25", {}).get("packet_sha256")
        and prior_sources.get("batch26_packet_sha256") == manifest.get("batch26", {}).get("packet_sha256")
        and not id_overlap and not text_overlap
        and len(set(selected_ids)) == len(items) == expected_item_count
        and len(set(selected_hashes)) == len(items)
        and type(selection.get("selected_report_order_start")) is int
        and type(selection.get("selected_report_order_end")) is int
        and selection["selected_report_order_end"] - selection["selected_report_order_start"] + 1 == len(items)
        and [item.get("report_order_index") for item in items]
        == list(range(selection["selected_report_order_start"], selection["selected_report_order_end"] + 1))
    )
    record("all_prior_packets_pinned_excluded_without_id_or_text_overlap", exclusion_ok, {
        "prior_packet_count": len(inventory.get("packets", [])) + len(prior_batch_keys),
        "prior_unique_ids": len(prior_ids),
        "prior_unique_text_hashes": len(prior_hashes),
        "conservative_extra_ids_not_in_packet_rows": len(exclusion_ids - observed_prior_ids),
        "inventory_only_text_hashes_preserved": len(declared_inventory_hashes - observed_prior_hashes),
        "inventory_errors": inventory_errors[:20],
        "prior_pin_errors": prior_pin_errors,
        "overlap_ids": len(id_overlap),
        "overlap_text_hashes": len(text_overlap),
    })

    parser_report_path = workspace_file(manifest.get("parser_audit_report_path", ""))
    parser_results_path = workspace_file(manifest.get("root_pinned_audit_results_path", ""))
    parser_rows: list[dict[str, Any]] = []
    parser_ok = False
    parser_report: dict[str, Any] = {}
    if parser_report_path and parser_results_path:
        parser_report = read_json(parser_report_path)
        parser_rows = [
            row
            for row in parser_report.get("candidate_rows", [])
            if isinstance(row, dict)
        ]
        parser_ok = bool(
            sha256(parser_report_path.read_bytes()) == manifest.get("parser_audit_report_sha256")
            and sha256(parser_results_path.read_bytes()) == manifest.get("root_pinned_audit_results_sha256")
            and parser_report.get("pinned_audit_results_sha256") == manifest.get("root_pinned_audit_results_sha256")
            and parser_report.get("network_requests") == 0
            and parser_report.get("paid_calls") == 0
            and parser_report.get("imports") == 0
            and parser_report.get("promotions") == 0
            and parser_report.get("catalog_mutations") == 0
        )
    record("pinned_current_parser_audit_and_read_only_run", parser_ok, {
        "parser_rows": len(parser_rows),
        "parser_audit_sha256": sha256(parser_report_path.read_bytes()) if parser_report_path else None,
    })

    if terminal_partial_shape_ok:
        selected_raw_rows = [
            row.get("parser_candidate_row_index")
            for row in selection.get("selected_items", [])
            if isinstance(row, dict)
        ]
        tail_eligible_rows = [
            row_index
            for row_index, row in enumerate(parser_rows, start=1)
            if row_index >= 904
            and row.get("song_id") not in prior_ids
            and row.get("text_sha256") not in prior_hashes
        ]
        terminal_partial_ok = bool(
            parser_ok
            and len(parser_rows) == 987
            and selection.get("selected_report_order_start") == 900
            and selection.get("selected_report_order_end") == 983
            and manifest.get("report_order_start") == 900
            and manifest.get("report_order_end") == 983
            and manifest.get("requested_report_order_end") == 999
            and terminal_partial.get("first_raw_row") == 904
            and terminal_partial.get("last_raw_row") == 987
            and terminal_partial.get("available_eligible_rows") == 84
            and terminal_partial.get("unfilled_slots") == 16
            and selected_raw_rows == list(range(904, 988))
            and tail_eligible_rows == selected_raw_rows
        )
        record("terminal_partial_shard_exhausts_frozen_parser_audit", terminal_partial_ok, {
            "parser_rows": len(parser_rows),
            "selected_raw_rows": len(selected_raw_rows),
            "first_raw_row": selected_raw_rows[0] if selected_raw_rows else None,
            "last_raw_row": selected_raw_rows[-1] if selected_raw_rows else None,
            "eligible_tail_rows": len(tail_eligible_rows),
            "unfilled_slots": terminal_partial.get("unfilled_slots"),
        })

    selection_items = {row.get("song_id"): row for row in selection.get("selected_items", []) if isinstance(row, dict)}
    item_errors: list[dict[str, str]] = []
    parser_statuses: Counter[str] = Counter()
    body_hashes: set[str] = set()
    cache_hashes: set[str] = set()
    missing_optional_events = 0
    for item in items:
        song_id = item.get("song_id")
        text = item.get("lyric_text")
        text_hash = item.get("stored_text_sha256")
        text_bytes = text.encode("utf-8") if isinstance(text, str) else b""
        if not isinstance(text, str) or sha256(text_bytes) != text_hash:
            item_errors.append({"song_id": str(song_id), "error": "packet_text_hash_mismatch"})
            continue
        if len(text_bytes) != item.get("stored_text_utf8_bytes") or len(text) != item.get("stored_text_unicode_characters"):
            item_errors.append({"song_id": str(song_id), "error": "packet_text_length_mismatch"})
        chosen = selection_items.get(song_id, {})
        replay_info = item.get("replay", {})
        replay_rel = replay_info.get("replay_file_path")
        replay_path = workspace_file(replay_rel) if isinstance(replay_rel, str) else None
        if (
            not replay_path
            or replay_path.relative_to(ROOT).as_posix() != chosen.get("replay_file_path")
            or replay_info.get("replay_file_sha256") != chosen.get("replay_file_sha256")
            or chosen.get("text_sha256") != text_hash
            or chosen.get("source_body_sha256") != item.get("source_body_sha256")
        ):
            item_errors.append({"song_id": str(song_id), "error": "replay_selection_pin_mismatch"})
            continue
        replay_raw = replay_path.read_bytes()
        replay_hash = sha256(replay_raw)
        replay = json.loads(replay_raw.decode("utf-8"))
        if (
            replay_hash != replay_info.get("replay_file_sha256")
            or replay.get("result", {}).get("text") != text
            or sha256(replay.get("result", {}).get("text", "").encode("utf-8")) != text_hash
            or replay.get("payload", {}).get("title") != item.get("title")
            or replay.get("payload", {}).get("artist") != item.get("artist")
            or replay.get("payload", {}).get("recording_id") != item.get("recording_id")
            or replay_info.get("current_parser_exact_text_hash_match") is not True
        ):
            item_errors.append({"song_id": str(song_id), "error": "replay_text_metadata_or_parser_pin_mismatch"})

        exact_parser_rows = [
            row
            for row in parser_rows
            if row.get("song_id") == song_id
            and row.get("text_sha256") == text_hash
            and row.get("source_body_sha256") == item.get("source_body_sha256")
            and row.get("replay_file_sha256") == replay_hash
        ]
        if (
            len(exact_parser_rows) != 1
            or exact_parser_rows[0].get("current_parser_status") != "source_chain_matched"
            or exact_parser_rows[0].get("current_parser_exact_text_hash_match") is not True
        ):
            item_errors.append({"song_id": str(song_id), "error": "root_parser_audit_row_mismatch"})

        event_map: dict[tuple[str, str], dict[str, Any]] = {}
        for event in item.get("source_events", []):
            body_hash = event.get("body_sha256")
            if isinstance(body_hash, str):
                event_map[(event.get("url", ""), body_hash)] = event
            body_rel, cache_rel = event.get("body_path"), event.get("cache_path")
            if not body_rel or not cache_rel:
                missing_optional_events += 1
                continue
            body_file = packet_local_file(base, body_rel)
            cache_file = packet_local_file(base, cache_rel)
            if body_file is None or cache_file is None:
                item_errors.append({"song_id": str(song_id), "error": "source_sidecar_missing_or_outside_packet"})
                continue
            body_bytes, cache_bytes = body_file.read_bytes(), cache_file.read_bytes()
            if sha256(body_bytes) != body_hash or sha256(cache_bytes) != event.get("cache_sha256"):
                item_errors.append({"song_id": str(song_id), "error": "source_sidecar_hash_mismatch"})
                continue
            try:
                cache = json.loads(cache_bytes.decode("utf-8"))
                cache_body = (
                    base64.b64decode(cache["body_base64"], validate=True)
                    if "body_base64" in cache
                    else cache["body"].encode(cache.get("encoding") or "utf-8")
                )
            except (ValueError, KeyError, TypeError, UnicodeError):
                item_errors.append({"song_id": str(song_id), "error": "source_cache_record_invalid"})
                continue
            if cache_body != body_bytes or cache.get("body_sha256") != body_hash or (cache.get("url") is not None and cache.get("url") != event.get("url")):
                item_errors.append({"song_id": str(song_id), "error": "source_cache_body_binding_mismatch"})
            body_hashes.add(body_hash)
            cache_hashes.add(event.get("cache_sha256", ""))

        selected_events = [event for event in item.get("source_events", []) if event.get("body_sha256") == item.get("source_body_sha256")]
        if not selected_events or any(not event.get("body_path") or not event.get("cache_path") for event in selected_events):
            item_errors.append({"song_id": str(song_id), "error": "selected_source_body_cache_missing"})

        parser_result = replay.get("result", {})
        local_events = []
        for event in parser_result.get("http_evidence", []):
            local_event = dict(event)
            packet_event = event_map.get((event.get("url", ""), event.get("body_sha256", "")))
            cache_file = packet_local_file(base, packet_event.get("cache_path", "")) if packet_event else None
            if cache_file:
                local_event["cache_path"] = str(cache_file.resolve())
            else:
                local_event.pop("cache_path", None)
            local_events.append(local_event)
        parser_result = dict(parser_result, http_evidence=local_events)
        outcome = verify_source_chain(replay.get("payload", {}), parser_result, text, text_hash, ROOT)
        parser_statuses[outcome.get("status", "missing")] += 1
        if (
            outcome.get("status") != "source_chain_matched"
            or outcome.get("exact_text_hash_match") is not True
            or outcome.get("evidence_sha256") != item.get("source_body_sha256")
            or outcome.get("metadata_flags")
        ):
            item_errors.append({"song_id": str(song_id), "error": "independent_current_parser_replay_failed"})

    replay_check_name = (
        "84_final_partial_selected_texts_replay_from_exact_local_source_chains"
        if terminal_partial_shape_ok
        else "100_selected_texts_replay_from_exact_local_source_chains"
    )
    record(replay_check_name, bool(
        not item_errors and len(items) == expected_item_count
    ), {
        "rows": len(items),
        "unique_ids": len(set(selected_ids)),
        "unique_text_hashes": len(set(selected_hashes)),
        "parser_status_counts": dict(parser_statuses),
        "preserved_source_body_count": len(body_hashes),
        "preserved_source_cache_count": len(cache_hashes),
        "events_without_optional_cache": missing_optional_events,
        "errors": item_errors[:30],
    })

    read_only = all(selection.get(key) == 0 for key in (
        "network_requests", "paid_calls", "imports", "promotions", "catalog_mutations", "vertex_dispatches", "database_writes"
    )) and packet.get("review_required") is True and packet.get("review_policy", {}).get("readiness") == "not_evaluated"
    record("review_only_without_network_catalog_or_vertex_mutations", read_only)

    return {
        "schema_version": "independent-offline-cache-recovery-audit-v1",
        "created_at_utc": datetime.now(UTC).isoformat(),
        "packet_sha256": packet_hash,
        "selection_report_sha256": selection_hash,
        "manifest_sha256": manifest_hash,
        "checks": checks,
        "all_checks_passed": all(row["ok"] for row in checks),
        "summary": {
            "candidate_count": len(items),
            "unique_song_ids": len(set(selected_ids)),
            "unique_text_sha256": len(set(selected_hashes)),
            "parser_status_counts": dict(parser_statuses),
            "preserved_source_body_count": len(body_hashes),
            "preserved_source_cache_count": len(cache_hashes),
            "lyric_text_written_to_audit": False,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--packet-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    if output.exists():
        raise FileExistsError(f"refusing to overwrite existing audit: {output}")
    report = audit(args.packet_dir)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    receipt = sha256(output.read_bytes())
    output.with_suffix(output.suffix + ".sha256").write_text(f"{receipt}  {output.name}\n", encoding="ascii")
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
