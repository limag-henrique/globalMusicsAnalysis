"""Reconcile two packet-pinned blind lyric reviews without copying lyric text."""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def normalize_items(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    raw = report.get("items", report.get("assessments", report.get("reviews", [])))
    values = list(raw.values()) if isinstance(raw, dict) else raw
    if not isinstance(values, list):
        raise ValueError("review items must be a list or object")
    normalized = {}
    for item in values:
        if not isinstance(item, dict):
            raise ValueError("review item must be an object")
        song_id = item.get("song_id") or item.get("candidate_id")
        text_hash = item.get("stored_text_sha256") or item.get("text_sha256") or item.get("lyrics_sha256")
        decision = item.get("decision") or item.get("disposition") or item.get("verdict")
        if not all(isinstance(value, str) and value for value in (song_id, text_hash, decision)):
            raise ValueError("review item is missing ID, text hash, or decision")
        key = f"{song_id}|{text_hash}"
        if key in normalized:
            raise ValueError(f"duplicate review row: {song_id}")
        normalized[key] = {"song_id": song_id, "text_sha256": text_hash, "decision": decision.upper()}
    return normalized


def verify_review(path: Path, packet_sha256: str, expected: set[str]) -> tuple[dict[str, Any], str]:
    report = load_json(path)
    actual_report_hash = sha256_file(path)
    sidecar = path.with_suffix(path.suffix + ".sha256")
    if not sidecar.is_file():
        raise ValueError(f"review sidecar missing: {sidecar}")
    sidecar_hash = sidecar.read_text(encoding="utf-8").strip().split()[0]
    if sidecar_hash != actual_report_hash:
        raise ValueError(f"review sidecar mismatch: {path}")
    if report.get("packet_sha256") != packet_sha256:
        raise ValueError(f"review packet pin mismatch: {path}")
    rows = normalize_items(report)
    if set(rows) != expected:
        raise ValueError(f"review IDs/text hashes do not exactly match the packet: {path}")
    invalid = [key for key, row in rows.items() if row["decision"] not in {"CLEAR", "MANUAL", "REJECT"}]
    if invalid:
        raise ValueError(f"unsupported decision(s) in {path}: {invalid[:5]}")
    reported_counts = report.get("counts")
    if isinstance(reported_counts, dict):
        declared = {str(key).upper(): value for key, value in reported_counts.items()}
        actual = Counter(row["decision"] for row in rows.values())
        for decision in ("CLEAR", "MANUAL", "REJECT"):
            if decision not in declared or declared[decision] != actual[decision]:
                raise ValueError(f"review decision counts mismatch for {decision}: {path}")
        if "TOTAL" in declared and declared["TOTAL"] != len(rows):
            raise ValueError(f"review total count mismatch: {path}")
    return rows, actual_report_hash


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--packet", type=Path, required=True)
    parser.add_argument("--review-a", type=Path, required=True)
    parser.add_argument("--review-b", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    packet_sha = sha256_file(args.packet)
    packet = load_json(args.packet)
    packet_rows = packet.get("items", [])
    expected_rows = {
        f"{item['song_id']}|{item['stored_text_sha256']}": item
        for item in packet_rows
    }
    if len(expected_rows) != len(packet_rows):
        raise ValueError("packet has duplicate song ID/text hash bindings")

    review_a, review_a_sha = verify_review(args.review_a, packet_sha, set(expected_rows))
    review_b, review_b_sha = verify_review(args.review_b, packet_sha, set(expected_rows))
    items = []
    counts: Counter[str] = Counter()
    agreements = 0
    for key, packet_item in expected_rows.items():
        a = review_a[key]["decision"]
        b = review_b[key]["decision"]
        if a == b:
            agreements += 1
        disposition = a if a == b and a in {"CLEAR", "REJECT"} else "MANUAL"
        counts[disposition] += 1
        items.append({
            "song_id": packet_item["song_id"],
            "text_sha256": packet_item["stored_text_sha256"],
            "review_a": a,
            "review_b": b,
            "agreement": a == b,
            "disposition": disposition,
            "vertex_eligible": False,
        })

    result = {
        "schema_version": "blind-lyric-review-reconciliation-v1",
        "created_at_utc": datetime.now(UTC).isoformat(),
        "packet_path": str(args.packet.resolve()),
        "packet_sha256": packet_sha,
        "review_a": {"path": str(args.review_a.resolve()), "sha256": review_a_sha},
        "review_b": {"path": str(args.review_b.resolve()), "sha256": review_b_sha},
        "policy": "clear only on clear/clear; reject only on reject/reject; all other pairs route to manual",
        "agreement_count": agreements,
        "disagreement_count": len(items) - agreements,
        "counts": dict(counts),
        "items": items,
        "imported": False,
        "promoted": False,
        "vertex_dispatch": False,
        "lyric_text_included": False,
    }
    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    checksum = sha256_file(output)
    output.with_suffix(output.suffix + ".sha256").write_text(
        f"{checksum}  {output.name}\n", encoding="ascii"
    )
    print(json.dumps({
        "packet_sha256": packet_sha,
        "review_a_sha256": review_a_sha,
        "review_b_sha256": review_b_sha,
        "agreement_count": agreements,
        "disagreement_count": len(items) - agreements,
        "counts": dict(counts),
        "reconciliation_sha256": checksum,
        "reconciliation_path": str(output),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
