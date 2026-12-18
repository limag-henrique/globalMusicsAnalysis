#!/usr/bin/env python3
"""Independently audit a hash-bound, two-reviewer lyric reconciliation."""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_json(path: Path) -> tuple[dict[str, Any], bytes]:
    raw = path.read_bytes()
    value = json.loads(raw.decode("utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return value, raw


def pick(row: dict[str, Any], aliases: tuple[str, ...], label: str, *, optional: bool = False) -> Any:
    found = [(key, row[key]) for key in aliases if key in row]
    if not found:
        if optional:
            return None
        raise ValueError(f"{label} is missing {aliases[0]}")
    first_key, first_value = found[0]
    if any(value != first_value for _, value in found[1:]):
        raise ValueError(f"{label} contains conflicting aliases for {first_key}")
    return first_value


def packet_hash(document: dict[str, Any]) -> str:
    value = document.get("packet_sha256") or document.get("input_packet_sha256")
    if value is None and isinstance(document.get("packet"), dict):
        packet = document["packet"]
        value = packet.get("sha256") or packet.get("packet_sha256")
    if not isinstance(value, str):
        raise ValueError("review is missing a packet SHA-256")
    return value


def review_manifest_hash(document: dict[str, Any]) -> str | None:
    value = document.get("manifest_sha256")
    if value is not None:
        return value
    manifest = document.get("manifest")
    if isinstance(manifest, dict):
        value = manifest.get("sha256") or manifest.get("manifest_sha256")
        if isinstance(value, str):
            return value
    return None


def canonical_state(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("review disposition must be a string")
    normalized = value.strip().casefold()
    if normalized in {"clear", "no_obvious_import_issue", "no_obvious_issue"}:
        return "clear"
    if normalized in {"manual", "manual_recheck"}:
        return "manual"
    if normalized in {"reject", "block"}:
        return "reject"
    raise ValueError(f"unsupported reviewer disposition: {value}")


def rows_by_binding(document: dict[str, Any], label: str) -> dict[tuple[str, str, str], str]:
    rows = pick(
        document,
        (
            "reviews",
            "decisions",
            "items",
            "rows",
            "per_row_ballot",
            "assessments",
            "cases",
        ),
        label,
    )
    if not isinstance(rows, list):
        raise ValueError(f"{label} rows must be an array")
    result: dict[tuple[str, str, str], str] = {}
    seen_ids: set[str] = set()
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValueError(f"{label} row {index} must be an object")
        song_id = pick(row, ("song_id", "candidate_id", "case_id"), f"{label} row {index}")
        text_hash = pick(row, ("stored_text_sha256", "text_sha256"), f"{label} row {index}")
        body_hash = pick(
            row,
            ("source_body_sha256", "essential_source_body_sha256"),
            f"{label} row {index}",
        )
        decision = canonical_state(
            pick(row, ("disposition", "state", "status", "decision"), f"{label} row {index}")
        )
        if not all(isinstance(value, str) and value for value in (song_id, text_hash, body_hash)):
            raise ValueError(f"{label} row {index} has an empty binding value")
        if song_id in seen_ids:
            raise ValueError(f"{label} contains duplicate song_id {song_id}")
        seen_ids.add(song_id)
        key = (song_id, text_hash, body_hash)
        if key in result:
            raise ValueError(f"{label} contains a duplicate row binding")
        result[key] = decision
    return result


def audit(args: argparse.Namespace) -> dict[str, Any]:
    packet_path = Path(args.packet)
    packet_manifest_path = Path(args.packet_manifest)
    review_a_path = Path(args.review_a)
    review_b_path = Path(args.review_b)
    reconciliation_dir = Path(args.reconciliation_dir)
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    packet, packet_raw = read_json(packet_path)
    packet_manifest, _ = read_json(packet_manifest_path)
    review_a, review_a_raw = read_json(review_a_path)
    review_b, review_b_raw = read_json(review_b_path)
    reconciled_path = reconciliation_dir / "reconciled-review.json"
    reconciled, reconciled_raw = read_json(reconciled_path)
    output_manifest_path = reconciliation_dir / "manifest.json"
    output_manifest, _ = read_json(output_manifest_path)

    packet_sha = hashlib.sha256(packet_raw).hexdigest()
    packet_manifest_sha = sha256_file(packet_manifest_path)
    review_a_sha = hashlib.sha256(review_a_raw).hexdigest()
    review_b_sha = hashlib.sha256(review_b_raw).hexdigest()
    reconciled_sha = hashlib.sha256(reconciled_raw).hexdigest()

    packet_items = packet.get("items")
    if not isinstance(packet_items, list):
        raise ValueError("packet items must be an array")
    packet_rows: dict[tuple[str, str, str], dict[str, Any]] = {}
    packet_ids: set[str] = set()
    for index, item in enumerate(packet_items):
        if not isinstance(item, dict):
            raise ValueError(f"packet item {index} must be an object")
        song_id = pick(item, ("song_id", "candidate_id", "case_id"), f"packet item {index}")
        text_hash = pick(item, ("stored_text_sha256", "text_sha256"), f"packet item {index}")
        body_hash = pick(item, ("source_body_sha256", "essential_source_body_sha256"), f"packet item {index}")
        key = (song_id, text_hash, body_hash)
        if song_id in packet_ids or key in packet_rows:
            raise ValueError(f"packet contains duplicate item binding for {song_id}")
        packet_ids.add(song_id)
        packet_rows[key] = item

    reviewer_a_rows = rows_by_binding(review_a, "review A")
    reviewer_b_rows = rows_by_binding(review_b, "review B")
    reconciled_items = reconciled.get("items")
    if not isinstance(reconciled_items, list):
        raise ValueError("reconciled items must be an array")
    reconciled_rows: dict[tuple[str, str, str], dict[str, Any]] = {}
    for index, row in enumerate(reconciled_items):
        if not isinstance(row, dict):
            raise ValueError(f"reconciled row {index} must be an object")
        key = (
            pick(row, ("song_id", "candidate_id", "case_id"), f"reconciled row {index}"),
            pick(row, ("stored_text_sha256", "text_sha256"), f"reconciled row {index}"),
            pick(row, ("source_body_sha256", "essential_source_body_sha256"), f"reconciled row {index}"),
        )
        if key in reconciled_rows:
            raise ValueError(f"reconciled output duplicates a row binding for {key[0]}")
        reconciled_rows[key] = row

    same_review_sets = set(reviewer_a_rows) == set(reviewer_b_rows) == set(packet_rows) == set(reconciled_rows)
    expected_counts: Counter[str] = Counter()
    decisions_match = same_review_sets
    output_gates_closed = True
    if same_review_sets:
        for key in packet_rows:
            a_state = reviewer_a_rows[key]
            b_state = reviewer_b_rows[key]
            expected = "no_obvious_import_issue" if a_state == b_state == "clear" else (
                "block" if a_state == b_state == "reject" else "manual_recheck"
            )
            expected_counts[expected] += 1
            result = reconciled_rows[key]
            actual = result.get("disposition")
            if actual != expected:
                decisions_match = False
            if result.get("scientific_approval") is not False or result.get("vertex_eligible") is not False:
                output_gates_closed = False

    direct_manifest_pins = all(
        review_manifest_hash(review) == packet_manifest_sha
        for review in (review_a, review_b)
    )
    mirrored_files = {
        "review-a.json": review_a_sha,
        "review-b.json": review_b_sha,
        "reconciled-review.json": reconciled_sha,
    }
    mirrors_match = all(output_manifest.get("files", {}).get(name) == digest for name, digest in mirrored_files.items())

    checks = [
        {"name": "packet_hash", "passed": packet_manifest.get("packet_sha256") == packet_sha and output_manifest.get("packet_sha256") == packet_sha and reconciled.get("packet_sha256") == packet_sha},
        {"name": "packet_manifest_hash", "passed": output_manifest.get("packet_manifest_sha256") == packet_manifest_sha and reconciled.get("packet_manifest_sha256") == packet_manifest_sha},
        {"name": "review_packet_bindings", "passed": packet_hash(review_a) == packet_sha and packet_hash(review_b) == packet_sha},
        {"name": "reviewer_row_bindings", "passed": set(reviewer_a_rows) == set(packet_rows) and set(reviewer_b_rows) == set(packet_rows)},
        {"name": "reconciled_row_bindings", "passed": set(reconciled_rows) == set(packet_rows)},
        {"name": "conservative_dispositions", "passed": decisions_match},
        {"name": "conservative_counts", "passed": reconciled.get("disposition_counts") == {"block": expected_counts["block"], "manual_recheck": expected_counts["manual_recheck"], "no_obvious_import_issue": expected_counts["no_obvious_import_issue"]}},
        {"name": "review_copy_hashes", "passed": mirrors_match},
        {"name": "manifest_pin_attestation", "passed": reconciled.get("review_manifest_hashes_verified") is direct_manifest_pins},
        {"name": "science_and_vertex_gates_closed", "passed": output_gates_closed and reconciled.get("scientific_approval_count") == 0 and reconciled.get("vertex_eligible_count") == 0},
    ]
    report = {
        "schema_version": "independent-lyric-reconciliation-audit-v1",
        "packet_path": str(packet_path.resolve()),
        "packet_sha256": packet_sha,
        "packet_manifest_sha256": packet_manifest_sha,
        "review_a_sha256": review_a_sha,
        "review_b_sha256": review_b_sha,
        "reconciliation_manifest_sha256": sha256_file(output_manifest_path),
        "reconciled_review_sha256": reconciled_sha,
        "candidate_count": len(packet_rows),
        "disposition_counts": {
            "no_obvious_import_issue": expected_counts["no_obvious_import_issue"],
            "manual_recheck": expected_counts["manual_recheck"],
            "block": expected_counts["block"],
        },
        "review_manifest_hashes_verified": direct_manifest_pins,
        "scientific_approval_count": reconciled.get("scientific_approval_count"),
        "vertex_eligible_count": reconciled.get("vertex_eligible_count"),
        "checks": checks,
        "all_checks_passed": all(row["passed"] for row in checks),
    }
    output_path = output_dir / args.output_name
    encoded = (json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    output_path.write_bytes(encoded)
    (output_path.with_suffix(output_path.suffix + ".sha256")).write_text(
        hashlib.sha256(encoded).hexdigest() + "  " + output_path.name + "\n", encoding="utf-8"
    )
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--packet", required=True)
    parser.add_argument("--packet-manifest", required=True)
    parser.add_argument("--review-a", required=True)
    parser.add_argument("--review-b", required=True)
    parser.add_argument("--reconciliation-dir", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--output-name", default="reconciliation-root-audit.json")
    args = parser.parse_args()
    try:
        report = audit(args)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        parser.exit(2, f"reconciliation audit failed: {exc}\n")
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if report["all_checks_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
