"""Plan one offline Vertex request per proven canonical recording and analysis version.

This module never contacts Vertex. Callers provide records already checked for
source authorization, exact canonical identity, version evidence, and formal
readiness. The plan keeps chart memberships separate from recording identity.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

from .vertex_request_mapping import validate_vertex_memberships

MAX_UNIQUE_REQUESTS = 150_000
_PLAN_SCHEMA = "canonical-vertex-request-plan-v1"
_REQUIRED_PROOFS = (
    ("canonical_identity_verified", "canonical_identity_unverified"),
    ("version_evidence_verified", "version_evidence_unverified"),
    ("source_authorized", "source_not_authorized"),
    ("formal_vertex_eligible", "formal_vertex_not_eligible"),
)


@dataclass(frozen=True, slots=True)
class CanonicalRequestPlan:
    ready_requests: tuple[dict[str, Any], ...]
    review_items: tuple[dict[str, Any], ...]
    report: dict[str, Any]


def _json_line(value: Mapping[str, Any]) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    ).encode("utf-8")


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def normalize_lyric_formatting(text: str) -> str:
    """Normalize Unicode composition and whitespace only; preserve words and punctuation."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", text)).strip()


def normalized_text_sha256(text: str) -> str:
    return _sha256_text(normalize_lyric_formatting(text))


def canonical_request_id(canonical_track_id: UUID | str, analysis_version: str) -> str:
    """Stable idempotency key independent of provider, position, or raw text hash."""
    try:
        canonical_id = str(UUID(str(canonical_track_id)))
    except (TypeError, ValueError, AttributeError) as exc:
        raise ValueError("canonical_track_id must be a UUID") from exc
    if not isinstance(analysis_version, str) or not analysis_version.strip():
        raise ValueError("analysis_version must be a non-empty string")
    body = json.dumps(
        {"analysis_version": analysis_version.strip(), "canonical_track_id": canonical_id},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(b"canonical-vertex-request-v1\0" + body).hexdigest()


def select_unique_recording_ids(
    recording_ids: Iterable[UUID | str], *, maximum: int = MAX_UNIQUE_REQUESTS
) -> tuple[tuple[str, ...], tuple[str, ...], int]:
    """Deduplicate in input priority order, then apply the unique-song cap."""
    if type(maximum) is not int or not 1 <= maximum <= MAX_UNIQUE_REQUESTS:
        raise ValueError(f"maximum must be between 1 and {MAX_UNIQUE_REQUESTS}")
    unique: dict[str, None] = {}
    for value in recording_ids:
        try:
            unique.setdefault(str(UUID(str(value))), None)
        except (TypeError, ValueError, AttributeError) as exc:
            raise ValueError("all recording IDs must be canonical UUIDs") from exc
    ordered = tuple(unique)
    return ordered[:maximum], ordered[maximum:], len(ordered)


def plan_canonical_vertex_requests(
    records: Iterable[Mapping[str, Any]],
    *,
    analysis_version: str,
    maximum: int = MAX_UNIQUE_REQUESTS,
) -> CanonicalRequestPlan:
    """Build a deterministic local plan from pre-ordered, verified candidate records.

    Records with the same canonical UUID and formatting-normalized text collapse to
    one future request, while all country/year/rank memberships remain attached.
    Distinct normalized texts for one UUID fail closed into review. Input order
    defines priority for the post-dedup 150,000 unique-recording cap.
    """
    if not isinstance(analysis_version, str) or not analysis_version.strip():
        raise ValueError("analysis_version must be a non-empty string")
    if type(maximum) is not int or not 1 <= maximum <= MAX_UNIQUE_REQUESTS:
        raise ValueError(f"maximum must be between 1 and {MAX_UNIQUE_REQUESTS}")

    groups: dict[str, dict[str, Any]] = {}
    unbound_reviews: list[dict[str, Any]] = []
    input_rows = 0
    raw_memberships = 0
    all_memberships: set[str] = set()
    source_ids: set[str] = set()

    for row_number, record in enumerate(records, start=1):
        input_rows += 1
        if not isinstance(record, Mapping):
            raise ValueError("each request-plan input must be a mapping")
        candidate_id = record.get("candidate_id")
        if isinstance(candidate_id, str) and candidate_id.strip():
            source_ids.add(candidate_id)

        memberships = validate_vertex_memberships(record.get("memberships"))
        raw_memberships += len(memberships)
        for membership in memberships:
            all_memberships.add(_json_line(membership).decode("utf-8").rstrip("\n"))

        try:
            canonical_id = str(UUID(str(record.get("canonical_track_id"))))
        except (TypeError, ValueError, AttributeError):
            unbound_reviews.append(
                {
                    "input_row": row_number,
                    "status": "needs_review",
                    "reasons": ["canonical_identity_unresolved"],
                    "memberships": memberships,
                }
            )
            continue

        text = record.get("text")
        provided_hash = record.get("text_sha256")
        reasons: set[str] = set()
        if not isinstance(text, str) or not text.strip():
            reasons.add("verified_text_missing")
            raw_hash = None
            normalized_hash = None
        else:
            raw_hash = _sha256_text(text)
            normalized_hash = normalized_text_sha256(text)
            if provided_hash != raw_hash:
                reasons.add("exact_text_hash_mismatch")
        for proof_field, reason in _REQUIRED_PROOFS:
            if record.get(proof_field) is not True:
                reasons.add(reason)

        group = groups.setdefault(
            canonical_id,
            {"variants": {}, "reasons": set(), "memberships": {}},
        )
        group["reasons"].update(reasons)
        for membership in memberships:
            key = _json_line(membership).decode("utf-8").rstrip("\n")
            group["memberships"][key] = membership
        if normalized_hash is None:
            continue
        variant = group["variants"].setdefault(
            normalized_hash,
            {"raw_hashes": set(), "memberships": {}, "input_rows": []},
        )
        if raw_hash is not None:
            variant["raw_hashes"].add(raw_hash)
        variant["input_rows"].append(row_number)
        for membership in memberships:
            key = _json_line(membership).decode("utf-8").rstrip("\n")
            variant["memberships"][key] = membership

    selected_ids, capped_ids, unique_count = select_unique_recording_ids(
        groups.keys(), maximum=maximum
    )
    selected = set(selected_ids)
    capped = set(capped_ids)
    ready: list[dict[str, Any]] = []
    review = list(unbound_reviews)
    conflict_count = 0
    formatting_variant_count = 0

    for canonical_id, group in groups.items():
        variants = group["variants"]
        variant_count = len(variants)
        if variant_count > 1:
            conflict_count += 1
            review.append(
                {
                    "canonical_track_id": canonical_id,
                    "status": "needs_review",
                    "reasons": ["materially_distinct_text_versions"],
                    "variant_count": variant_count,
                    "variants": [
                        {
                            "normalized_text_sha256": normalized_hash,
                            "source_text_sha256s": sorted(variant["raw_hashes"]),
                            "memberships": [
                                variant["memberships"][key]
                                for key in sorted(variant["memberships"])
                            ],
                        }
                        for normalized_hash, variant in sorted(variants.items())
                    ],
                }
            )
            continue
        if not variants:
            group["reasons"].add("verified_text_missing")
        variant = next(iter(variants.values()), {"raw_hashes": set(), "memberships": {}})
        if len(variant["raw_hashes"]) > 1:
            formatting_variant_count += 1
        reasons = sorted(group["reasons"])
        if canonical_id in capped:
            reasons.append("unique_song_cap_exceeded_after_dedup")
        if reasons or canonical_id not in selected:
            review.append(
                {
                    "canonical_track_id": canonical_id,
                    "status": "needs_review" if canonical_id in selected else "cap_excluded",
                    "reasons": reasons or ["unique_song_cap_exceeded_after_dedup"],
                    "variant_count": variant_count,
                    "memberships": [
                        group["memberships"][key] for key in sorted(group["memberships"])
                    ],
                }
            )
            continue
        memberships_out = [
            variant["memberships"][key] for key in sorted(variant["memberships"])
        ]
        ready.append(
            {
                "analysis_version": analysis_version.strip(),
                "canonical_track_id": canonical_id,
                "idempotency_key": canonical_request_id(canonical_id, analysis_version),
                "normalized_text_sha256": next(iter(variants)),
                "source_text_sha256s": sorted(variant["raw_hashes"]),
                "memberships": memberships_out,
            }
        )

    report = {
        "schema_version": _PLAN_SCHEMA,
        "analysis_version": analysis_version.strip(),
        "unique_song_cap": maximum,
        "input_records": input_rows,
        "source_candidate_ids_observed": len(source_ids),
        "input_membership_links": raw_memberships,
        "target_positions": len(all_memberships),
        "canonical_identities_reconciled": unique_count,
        "canonical_ids_with_text_version_conflict": conflict_count,
        "formatting_only_text_hash_variants": formatting_variant_count,
        "future_vertex_requests_ready": len(ready),
        "review_items": len(review),
        "unbound_records": len(unbound_reviews),
        "canonical_ids_excluded_by_unique_song_cap": len(capped),
        "vertex_calls": 0,
        "uploads": 0,
    }
    return CanonicalRequestPlan(tuple(ready), tuple(review), report)


def _write_once(path: Path, payload: bytes) -> bool:
    """Create an artifact once; identical re-export is a no-op, changes fail closed."""
    if path.exists():
        if path.read_bytes() == payload:
            return False
        raise FileExistsError(f"refusing to overwrite different plan artifact: {path.name}")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as destination:
        destination.write(payload)
        destination.flush()
    return True


def write_canonical_request_plan(
    plan: CanonicalRequestPlan, output_directory: str | Path
) -> dict[str, bool]:
    """Write local manifest/review/report files without lyrics or Vertex requests."""
    output = Path(output_directory)
    ready_payload = b"".join(_json_line(row) for row in plan.ready_requests)
    review_payload = b"".join(_json_line(row) for row in plan.review_items)
    report_payload = (
        json.dumps(plan.report, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    ).encode("utf-8")
    return {
        "request_plan_created": _write_once(output / "request-plan.jsonl", ready_payload),
        "review_plan_created": _write_once(output / "review-plan.jsonl", review_payload),
        "report_created": _write_once(output / "report.json", report_payload),
    }
