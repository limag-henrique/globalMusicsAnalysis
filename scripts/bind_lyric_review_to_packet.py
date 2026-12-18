#!/usr/bin/env python3
"""Create an attested, hash-bound copy of a reviewer receipt.

Some reviewers return a decision keyed by candidate ID and text hash but omit
the source-body hash. This command preserves the original receipt and its
decisions, then adds the source-body hash only after a unique exact match to
the frozen review packet. It never edits the original review or packet.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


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


def alias_value(
    row: dict[str, Any], aliases: tuple[str, ...], label: str, *, required: bool = True
) -> Any:
    present = [(name, row[name]) for name in aliases if name in row]
    if not present:
        if required:
            raise ValueError(f"{label} is missing {aliases[0]}")
        return None
    name, value = present[0]
    if any(other_value != value for _, other_value in present[1:]):
        raise ValueError(f"{label} contains conflicting aliases for {name}")
    return value


def canonical_disposition(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label} disposition must be a string")
    normalized = value.strip().casefold()
    if normalized in {"clear", "no_obvious_text_issue", "no_obvious_import_issue"}:
        return "no_obvious_import_issue"
    if normalized in {"manual", "manual_recheck"}:
        return "manual_recheck"
    if normalized in {"reject", "block"}:
        return "block"
    raise ValueError(f"{label} has unsupported disposition {value!r}")


def review_rows(document: dict[str, Any]) -> list[dict[str, Any]]:
    aliases = ("reviews", "decisions", "items", "rows", "per_row_ballot", "assessments")
    found = [(name, document[name]) for name in aliases if name in document]
    if not found:
        raise ValueError("review is missing a row array")
    first_name, first = found[0]
    if not isinstance(first, list):
        raise ValueError(f"review {first_name} must be an array")
    for name, value in found[1:]:
        if value != first:
            raise ValueError(f"review contains conflicting row arrays {first_name}/{name}")
    if any(not isinstance(row, dict) for row in first):
        raise ValueError("review rows must be objects")
    return first


def run(args: argparse.Namespace) -> dict[str, Any]:
    packet_path = Path(args.packet)
    manifest_path = Path(args.packet_manifest)
    review_path = Path(args.review)
    output_path = Path(args.output)
    packet, packet_raw = read_json(packet_path)
    manifest, _ = read_json(manifest_path)
    review, review_raw = read_json(review_path)

    packet_sha = sha256_bytes(packet_raw)
    manifest_sha = sha256_file(manifest_path)
    original_review_sha = sha256_bytes(review_raw)
    if manifest.get("packet_sha256") != packet_sha:
        raise ValueError("packet hash does not match its frozen manifest")
    review_packet_sha = alias_value(
        review,
        ("packet_sha256", "input_packet_sha256"),
        "review packet pin",
        required=False,
    )
    if review_packet_sha is None and isinstance(review.get("packet"), dict):
        review_packet_sha = alias_value(
            review["packet"], ("sha256", "packet_sha256"), "review packet object pin", required=False
        )
    if review_packet_sha != packet_sha:
        raise ValueError("review is not pinned to this exact packet")
    direct_manifest_sha = review.get("manifest_sha256")
    if direct_manifest_sha is not None and direct_manifest_sha != manifest_sha:
        raise ValueError("review's direct manifest pin does not match the frozen manifest")

    raw_items = packet.get("items")
    if not isinstance(raw_items, list):
        raise ValueError("packet items must be an array")
    packet_by_id: dict[str, dict[str, Any]] = {}
    for index, item in enumerate(raw_items):
        if not isinstance(item, dict):
            raise ValueError(f"packet item {index} must be an object")
        song_id = alias_value(item, ("song_id", "candidate_id"), f"packet item {index}")
        text_sha = alias_value(
            item, ("stored_text_sha256", "text_sha256"), f"packet item {index}"
        )
        body_sha = alias_value(
            item,
            ("source_body_sha256", "essential_source_body_sha256"),
            f"packet item {index}",
            required=False,
        )
        if not all(isinstance(value, str) and value for value in (song_id, text_sha, body_sha)):
            raise ValueError(f"packet item {index} has an empty ID or evidence hash")
        if song_id in packet_by_id:
            raise ValueError(f"packet has duplicate song ID {song_id}")
        packet_by_id[song_id] = {"text_sha": text_sha, "body_sha": body_sha}

    normalized: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    missing_body_hash_ids: list[str] = []
    for index, row in enumerate(review_rows(review)):
        label = f"review row {index}"
        song_id = alias_value(row, ("song_id", "candidate_id"), label)
        text_sha = alias_value(row, ("stored_text_sha256", "text_sha256"), label)
        supplied_body_sha = alias_value(
            row,
            ("source_body_sha256", "essential_source_body_sha256"),
            label,
            required=False,
        )
        original_disposition = alias_value(
            row, ("disposition", "state", "status", "decision"), label
        )
        if song_id in seen_ids:
            raise ValueError(f"review has duplicate song ID {song_id}")
        seen_ids.add(song_id)
        packet_item = packet_by_id.get(song_id)
        if packet_item is None:
            raise ValueError(f"review row {song_id} is not present in the frozen packet")
        if text_sha != packet_item["text_sha"]:
            raise ValueError(f"review text hash does not match packet item {song_id}")
        body_sha = packet_item["body_sha"]
        if supplied_body_sha is not None and supplied_body_sha != body_sha:
            raise ValueError(f"review source-body hash does not match packet item {song_id}")
        if supplied_body_sha is None:
            missing_body_hash_ids.append(song_id)

        row_out: dict[str, Any] = {
            "song_id": song_id,
            "stored_text_sha256": text_sha,
            "source_body_sha256": body_sha,
            "disposition": canonical_disposition(original_disposition, label),
            "source_disposition": original_disposition,
        }
        for key in ("confidence", "reason", "reason_code", "reason_without_lyrics", "findings"):
            if key in row:
                row_out[key] = row[key]
        normalized.append(row_out)

    if seen_ids != set(packet_by_id):
        missing = sorted(set(packet_by_id) - seen_ids)
        extra = sorted(seen_ids - set(packet_by_id))
        raise ValueError(f"review row set differs from packet: missing={missing}, extra={extra}")
    packet_order = list(packet_by_id)
    if [row["song_id"] for row in normalized] != packet_order:
        raise ValueError("review decision order differs from the frozen packet")

    declared_candidate_ids = review.get("candidate_ids")
    if declared_candidate_ids is not None and declared_candidate_ids != packet_order:
        raise ValueError("review candidate_ids do not match the frozen packet order")

    direct_manifest_pin_verified = direct_manifest_sha == manifest_sha
    counts = Counter(row["disposition"] for row in normalized)
    sidecar = output_path.with_suffix(output_path.suffix + ".sha256.json")
    if output_path.exists() or sidecar.exists():
        raise FileExistsError(f"Refusing to overwrite existing normalized review: {output_path}")
    output: dict[str, Any] = {
        "schema_version": "hash-bound-lyric-review-v1",
        "reviewer": review.get("reviewer"),
        "source_review_path": str(review_path.resolve()),
        "source_review_sha256": original_review_sha,
        "packet_sha256": packet_sha,
        "packet_manifest_sha256": manifest_sha,
        "direct_manifest_pin_verified": direct_manifest_pin_verified,
        "candidate_ids": packet_order,
        "per_row_ballot": normalized,
        "counts": dict(sorted(counts.items())),
        "binding_attestation": {
            "method": "unique exact match on song_id and stored_text_sha256 within the frozen packet",
            "source_body_sha256_source": (
                "checked against the uniquely matching packet item when supplied; otherwise "
                "copied from that exact packet item"
            ),
            "review_decisions_changed": False,
            "reviewer_rows_missing_source_body_hash": missing_body_hash_ids,
            "direct_manifest_pin_in_original_review": direct_manifest_pin_verified,
        },
    }
    if direct_manifest_sha is not None:
        output["manifest_sha256"] = direct_manifest_sha
    encoded = (json.dumps(output, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(encoded)
    receipt = {
        "schema_version": "hash-bound-lyric-review-sidecar-v1",
        "normalized_review_path": str(output_path.resolve()),
        "normalized_review_sha256": sha256_bytes(encoded),
        "source_review_path": str(review_path.resolve()),
        "source_review_sha256": original_review_sha,
        "packet_sha256": packet_sha,
        "packet_manifest_sha256": manifest_sha,
        "direct_manifest_pin_verified": direct_manifest_pin_verified,
    }
    sidecar.write_text(json.dumps(receipt, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {**receipt, "counts": dict(sorted(counts.items())), "missing_source_body_hash_rows": len(missing_body_hash_ids)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--packet", required=True)
    parser.add_argument("--packet-manifest", required=True)
    parser.add_argument("--review", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    print(json.dumps(run(args), ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
