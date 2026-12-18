#!/usr/bin/env python3
"""Conservatively reconcile independent lyric-quality reviews for one frozen shard."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import shutil
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

NON_BLOCKING_EVIDENCE_FLAGS = {"MISSING_SYNC_DATA", "missing_sync_data"}
NO_OBVIOUS_ISSUE_STATES = {
    "clear",
    "no_obvious_text_issue",
    "no_obvious_import_issue",
}
_MISSING = object()


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_json(path: Path) -> tuple[dict[str, Any], bytes]:
    raw = path.read_bytes()
    return json.loads(raw.decode("utf-8")), raw


def unique_by_id(rows: list[dict[str, Any]], source_name: str) -> dict[str, dict[str, Any]]:
    result = {}
    for row in rows:
        present_ids = [row[key] for key in ("song_id", "candidate_id", "case_id") if key in row]
        if present_ids and any(value != present_ids[0] for value in present_ids[1:]):
            raise ValueError(f"{source_name} contains conflicting ID aliases")
        song_id = present_ids[0] if present_ids else None
        if not song_id or song_id in result:
            raise ValueError(f"{source_name} contains a missing or duplicate song_id")
        result[song_id] = row
    return result


def aliased_value(
    document: dict[str, Any],
    aliases: tuple[str, ...],
    source_name: str,
    *,
    default: Any = _MISSING,
    normalizer: Callable[[Any], Any] | None = None,
) -> Any:
    present = [(name, document[name]) for name in aliases if name in document]
    if not present:
        if default is _MISSING:
            raise ValueError(f"{source_name} is missing {aliases[0]}")
        return default
    first_name, first_value = present[0]
    for name, value in present[1:]:
        normalized_value = normalizer(value) if normalizer else value
        normalized_first = normalizer(first_value) if normalizer else first_value
        if normalized_value != normalized_first:
            raise ValueError(f"{source_name} contains conflicting {first_name}/{name} aliases")
    return first_value


def canonical_review_disposition(value: Any) -> Any:
    if isinstance(value, str):
        normalized = value.strip().casefold()
        if normalized in NO_OBVIOUS_ISSUE_STATES:
            return "no_obvious_import_issue"
        if normalized in {"manual", "manual_recheck"}:
            return "manual_recheck"
        if normalized in {"reject", "block"}:
            return "block"
    return value


def packet_manifest_items(
    packet_manifest: dict[str, Any], packet_items: dict[str, dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    """Normalize current replay-file manifests and the earlier item-hash schema."""
    item_hashes = packet_manifest.get("item_hashes")
    if isinstance(item_hashes, dict):
        return item_hashes

    case_bindings = packet_manifest.get("case_bindings")
    if isinstance(case_bindings, list):
        result: dict[str, dict[str, Any]] = {}
        for row in case_bindings:
            if not isinstance(row, dict):
                raise ValueError("packet case_bindings rows must be objects")
            case_id = aliased_value(
                row,
                ("case_id", "candidate_id", "song_id"),
                "packet case_bindings row",
            )
            if not isinstance(case_id, str) or not case_id or case_id in result:
                raise ValueError("packet case_bindings contains a missing or duplicate case_id")
            result[case_id] = {
                "text_sha256": aliased_value(
                    row,
                    ("text_sha256", "stored_text_sha256"),
                    f"packet case binding {case_id}",
                ),
                "source_body_sha256": row.get("source_body_sha256"),
                "source_replay_exact": row.get("source_replay_exact") is True,
            }
        return result

    replay_rows = packet_manifest.get("replay_file_hashes")
    if not isinstance(replay_rows, list):
        return {}
    result: dict[str, dict[str, Any]] = {}
    for row in replay_rows:
        if not isinstance(row, dict):
            raise ValueError("packet replay_file_hashes rows must be objects")
        song_id = row.get("song_id")
        if not isinstance(song_id, str) or not song_id or song_id in result:
            raise ValueError("packet replay_file_hashes contains a missing or duplicate song_id")
        item = packet_items.get(song_id)
        replay = item.get("replay") if item is not None else None
        replay = replay if isinstance(replay, dict) else {}
        source_body_sha256 = row.get("source_body_sha256")
        item_source_body_sha256 = (
            item.get("source_body_sha256") if item is not None else None
        )
        result[song_id] = {
            "text_sha256": row.get("text_sha256"),
            "source_body_sha256": source_body_sha256,
            "source_replay_exact": (
                replay.get("current_parser_exact_text_hash_match") is True
                and replay.get("replay_file_path") == row.get("replay_file_path")
                and replay.get("replay_file_sha256") == row.get("replay_file_sha256")
                and item_source_body_sha256 == source_body_sha256
            ),
        }
    return result


def item_source_body_sha256(item: dict[str, Any]) -> str | None:
    value = item.get("source_body_sha256")
    if isinstance(value, str):
        return value
    provider_event = item.get("provider_event")
    if isinstance(provider_event, dict):
        value = provider_event.get("body_sha256")
        if isinstance(value, str):
            return value
    return None


def normalized_review_rows(document: dict[str, Any], source_name: str) -> list[dict[str, Any]]:
    rows = aliased_value(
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
        source_name,
    )
    if not isinstance(rows, list):
        raise ValueError(f"{source_name} reviewer rows must be an array")
    normalized = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError(f"{source_name} review rows must be objects")
        disposition = aliased_value(
            row,
            ("disposition", "state", "status", "decision"),
            f"{source_name} review row",
            normalizer=canonical_review_disposition,
        )
        disposition = canonical_review_disposition(disposition)
        song_id = aliased_value(
            row,
            ("song_id", "candidate_id", "case_id"),
            f"{source_name} review row",
        )
        text_hash = aliased_value(
            row,
            ("stored_text_sha256", "text_sha256"),
            f"{source_name} review row",
        )
        source_body_hash = aliased_value(
            row,
            ("source_body_sha256", "essential_source_body_sha256"),
            f"{source_name} review row",
            default=None,
        )
        issue_codes = aliased_value(
            row,
            ("issue_codes", "alert_codes", "reason_codes"),
            f"{source_name} review row",
            default=[],
        )
        findings = aliased_value(
            row,
            ("findings", "reason", "reason_without_lyrics", "concise_reason_without_lyrics"),
            f"{source_name} review row",
            default=None,
        )
        reason_code = row.get("reason_code")
        if not isinstance(disposition, str) or not disposition:
            raise ValueError(f"{source_name} disposition must be a nonempty string")
        if not isinstance(song_id, str) or not song_id:
            raise ValueError(f"{source_name} song_id/candidate_id must be a nonempty string")
        if not isinstance(text_hash, str) or not text_hash:
            raise ValueError(f"{source_name} text hash must be a nonempty string")
        if source_body_hash is not None and (
            not isinstance(source_body_hash, str) or not source_body_hash
        ):
            raise ValueError(f"{source_name} source body hash must be a nonempty string")
        if not isinstance(issue_codes, list) or any(
            not isinstance(code, str) for code in issue_codes
        ):
            raise ValueError(f"{source_name} issue codes must be strings in an array")
        if findings is not None and not isinstance(findings, str):
            raise ValueError(f"{source_name} findings must be a string")
        if reason_code is not None and not isinstance(reason_code, str):
            raise ValueError(f"{source_name} reason_code must be a string")
        normalized.append(
            {
                **row,
                "song_id": song_id,
                "stored_text_sha256": text_hash,
                "source_body_sha256": source_body_hash,
                "state": disposition,
                "disposition": disposition,
                "alert_codes": issue_codes,
                "issue_codes": issue_codes,
                "reason": findings if findings is not None else reason_code,
                "findings": findings,
                "reason_code": reason_code,
            }
        )
    return normalized


def review_packet_hash(document: dict[str, Any], source_name: str) -> str:
    value = aliased_value(
        document,
        ("packet_sha256", "input_packet_sha256"),
        source_name,
        default=None,
    )
    if value is None:
        packet = document.get("packet")
        if isinstance(packet, dict):
            value = aliased_value(
                packet, ("sha256", "packet_sha256"), source_name, default=None
            )
    if not isinstance(value, str):
        raise ValueError(f"{source_name} packet hash must be a string")
    return value


def verify_review_manifest_hash(
    document: dict[str, Any],
    manifest_hash: str,
    source_name: str,
    *,
    required: bool,
) -> bool:
    supplied = document.get("manifest_sha256")
    if supplied is None:
        manifest = document.get("manifest")
        if isinstance(manifest, dict):
            supplied = aliased_value(
                manifest,
                ("sha256", "manifest_sha256"),
                source_name,
                default=None,
            )
    if supplied is None:
        if required:
            raise ValueError(f"{source_name} is missing the frozen manifest hash")
        return False
    if supplied != manifest_hash:
        raise ValueError(f"{source_name} manifest hash does not match the frozen manifest")
    return True


def independent_review_rows(document: dict[str, Any]) -> list[dict[str, Any]]:
    """Normalize equivalent independent-review schemas without hiding conflicts."""
    return normalized_review_rows(document, "independent review")


def reconcile(
    packet_path: Path,
    packet_manifest_path: Path,
    review_a_path: Path,
    review_b_path: Path,
    output_dir: Path,
    *,
    review_a_label: str = "review A",
    review_b_label: str = "review B",
    require_manifest_hash: bool = False,
) -> dict[str, Any]:
    packet, packet_raw = load_json(packet_path)
    packet_manifest, _ = load_json(packet_manifest_path)
    review_a, review_a_raw = load_json(review_a_path)
    review_b, review_b_raw = load_json(review_b_path)
    if not review_a_label.strip() or not review_b_label.strip() or review_a_label == review_b_label:
        raise ValueError("Review labels must be nonempty and distinct")

    packet_hash = sha256_bytes(packet_raw)
    packet_manifest_hash = sha256_file(packet_manifest_path)
    if packet_manifest.get("packet_sha256") != packet_hash:
        raise ValueError("review packet does not match its frozen manifest")
    if review_packet_hash(review_a, review_a_label) != packet_hash:
        raise ValueError(f"{review_a_label} is not tied to this packet hash")
    if review_packet_hash(review_b, "independent review") != packet_hash:
        raise ValueError("independent review is not tied to this packet hash")
    review_a_manifest_hash_verified = verify_review_manifest_hash(
        review_a, packet_manifest_hash, review_a_label, required=require_manifest_hash
    )
    review_b_manifest_hash_verified = verify_review_manifest_hash(
        review_b,
        packet_manifest_hash,
        "independent review",
        required=require_manifest_hash,
    )

    packet_items = unique_by_id(packet.get("items", []), "review packet")
    review_a_list = normalized_review_rows(review_a, review_a_label)
    review_b_list = normalized_review_rows(review_b, "independent review")
    review_a_rows = unique_by_id(review_a_list, review_a_label)
    review_b_rows = unique_by_id(review_b_list, "independent review")
    expected_ids = set(packet_items)
    expected_order = list(packet_items)
    for document, rows, source_name in (
        (review_a, review_a_list, review_a_label),
        (review_b, review_b_list, "independent review"),
    ):
        supplied_ids = document.get("candidate_ids")
        if supplied_ids is not None and supplied_ids != expected_order:
            raise ValueError(f"{source_name} candidate ID order differs from the frozen packet")
        if [row["song_id"] for row in rows] != expected_order:
            raise ValueError(f"{source_name} decision order differs from the frozen packet")
    if set(review_a_rows) != expected_ids or set(review_b_rows) != expected_ids:
        raise ValueError(
            "reviewers must each return exactly one decision for every frozen candidate"
        )

    manifest_items = packet_manifest_items(packet_manifest, packet_items)
    reconciled_items = []
    allowed_dispositions = {"no_obvious_import_issue", "manual_recheck", "block"}
    for song_id in sorted(expected_ids):
        item = packet_items[song_id]
        first = review_a_rows[song_id]
        second = review_b_rows[song_id]
        text_hash = aliased_value(
            item,
            ("stored_text_sha256", "text_sha256"),
            f"review packet item {song_id}",
        )
        manifest_item = manifest_items.get(song_id, {})
        if manifest_item.get("text_sha256") != text_hash:
            raise ValueError(f"packet text hash differs from manifest for {song_id}")
        source_body_sha256 = item_source_body_sha256(item)
        if (
            manifest_item.get("source_body_sha256") is not None
            and manifest_item.get("source_body_sha256") != source_body_sha256
        ):
            raise ValueError(f"packet source body hash differs from manifest for {song_id}")
        if first.get("stored_text_sha256") != text_hash:
            raise ValueError(f"{review_a_label} text hash mismatch for {song_id}")
        if second.get("stored_text_sha256") != text_hash:
            raise ValueError(f"independent reviewer hash mismatch for {song_id}")
        source_body_hash = item_source_body_sha256(item)
        if source_body_hash is None:
            raise ValueError(f"review packet has no source body hash for {song_id}")
        if first.get("source_body_sha256") != source_body_hash:
            raise ValueError(f"{review_a_label} source body hash mismatch for {song_id}")
        if second.get("source_body_sha256") != source_body_hash:
            raise ValueError(f"independent reviewer source body hash mismatch for {song_id}")
        if manifest_item.get("source_replay_exact") is not True:
            raise ValueError(f"source text replay is not verified for {song_id}")

        first_state = first.get("state") or first.get("status")
        second_state = second.get("disposition")
        if first_state not in allowed_dispositions or second_state not in allowed_dispositions:
            raise ValueError(f"unknown review disposition for {song_id}")
        if first_state == second_state == "block":
            disposition = "block"
        elif first_state in NO_OBVIOUS_ISSUE_STATES and second_state in NO_OBVIOUS_ISSUE_STATES:
            disposition = "no_obvious_import_issue"
        else:
            disposition = "manual_recheck"

        first_flags = set(first.get("alert_codes", []))
        second_flags = set(second.get("issue_codes", []))
        flags = sorted((first_flags | second_flags) - NON_BLOCKING_EVIDENCE_FLAGS)
        non_blocking = sorted((first_flags | second_flags) & NON_BLOCKING_EVIDENCE_FLAGS)
        confidence_values = [first.get("confidence"), second.get("confidence")]
        confidence_complete = all(
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value)
            and 0 <= value <= 1
            for value in confidence_values
        )
        reconciled_items.append(
            {
                "song_id": song_id,
                "stored_text_sha256": text_hash,
                "source_body_sha256": source_body_hash,
                "source_replay_exact": True,
                "review_a_label": review_a_label,
                "review_a_disposition": first_state,
                "review_b_label": review_b_label,
                "review_b_disposition": second_state,
                # Compatibility for existing callers that treat reviewer B as the independent pass.
                "independent_disposition": second_state,
                "disposition": disposition,
                "confidence_lower_bound": (
                    min(float(value) for value in confidence_values)
                    if confidence_complete
                    else None
                ),
                "issue_codes": flags,
                "non_blocking_evidence_gaps": non_blocking,
                "independent_source_corroboration": False,
                "recording_transcription_proven": False,
                "scientific_approval": False,
                "vertex_eligible": False,
                "reviewer_findings": {
                    review_a_label: first.get("findings"),
                    review_b_label: second.get("reason") or second.get("findings"),
                },
                "reviewer_reason_codes": {
                    review_a_label: first.get("reason_code"),
                    review_b_label: second.get("reason_code"),
                },
                "limitations": [
                    "Review is a textual import-quality assessment, not proof of official lyric "
                    "accuracy.",
                    "Provider replay does not prove transcription equivalence to the recording "
                    "or edition.",
                    "No independent second-source corroboration was performed.",
                    "This decision grants neither scientific approval nor Vertex eligibility.",
                ],
            }
        )

    raw_review_a_hash = sha256_bytes(review_a_raw)
    raw_review_b_hash = sha256_bytes(review_b_raw)
    result = {
        "schema_version": "reconciled-lyric-review-v2",
        "created_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "packet_sha256": packet_hash,
        "packet_manifest_sha256": packet_manifest_hash,
        "reviewer_labels": [review_a_label, review_b_label],
        "review_manifest_hashes_verified": (
            review_a_manifest_hash_verified and review_b_manifest_hash_verified
        ),
        "reviewer_count": 2,
        "candidate_count": len(reconciled_items),
        "disposition_counts": {
            state: sum(item["disposition"] == state for item in reconciled_items)
            for state in ("no_obvious_import_issue", "manual_recheck", "block")
        },
        "source_replay_is_not_correctness_proof": True,
        "independent_source_corroboration_count": 0,
        "scientific_approval_count": 0,
        "vertex_eligible_count": 0,
        "items": reconciled_items,
    }
    result_raw = (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    if output_dir.exists():
        raise FileExistsError(f"Refusing to overwrite existing result package: {output_dir}")
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=f".{output_dir.name}.", dir=output_dir.parent))
    try:
        (temporary / "review-a.json").write_bytes(review_a_raw)
        (temporary / "review-b.json").write_bytes(review_b_raw)
        (temporary / "reconciled-review.json").write_bytes(result_raw)
        manifest = {
            "schema_version": "reconciled-lyric-review-manifest-v2",
            "created_at_utc": result["created_at_utc"],
            "packet_path": str(packet_path.resolve()),
            "packet_sha256": packet_hash,
            "packet_manifest_path": str(packet_manifest_path.resolve()),
            "packet_manifest_sha256": packet_manifest_hash,
            "review_a_label": review_a_label,
            "review_a_sha256": raw_review_a_hash,
            "review_b_label": review_b_label,
            "review_b_sha256": raw_review_b_hash,
            "reconciled_review_sha256": sha256_bytes(result_raw),
            "files": {
                name: sha256_file(temporary / name)
                for name in (
                    "review-a.json",
                    "review-b.json",
                    "reconciled-review.json",
                )
            },
            "candidate_count": len(reconciled_items),
        }
        manifest_raw = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        (temporary / "manifest.json").write_bytes(manifest_raw)
        (temporary / "manifest.sha256").write_text(
            sha256_bytes(manifest_raw) + "  manifest.json\n", encoding="ascii"
        )
        os.replace(temporary, output_dir)
    except Exception:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    return result


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--packet", type=Path, required=True)
    parser.add_argument("--packet-manifest", type=Path, required=True)
    parser.add_argument("--review-a", type=Path, required=True)
    parser.add_argument(
        "--review-b", "--independent-review", dest="review_b", type=Path, required=True
    )
    parser.add_argument("--review-a-label", default="review A")
    parser.add_argument("--review-b-label", default="review B")
    parser.add_argument(
        "--require-manifest-hash",
        action="store_true",
        help="require each reviewer receipt to pin the packet manifest directly",
    )
    parser.add_argument("--output-dir", type=Path, required=True)
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    result = reconcile(
        args.packet,
        args.packet_manifest,
        args.review_a,
        args.review_b,
        args.output_dir,
        review_a_label=args.review_a_label,
        review_b_label=args.review_b_label,
        require_manifest_hash=args.require_manifest_hash,
    )
    print(
        json.dumps(
            {
                "output_dir": str(args.output_dir.resolve()),
                "packet_sha256": result["packet_sha256"],
                "candidate_count": result["candidate_count"],
                "disposition_counts": result["disposition_counts"],
                "vertex_eligible_count": result["vertex_eligible_count"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
