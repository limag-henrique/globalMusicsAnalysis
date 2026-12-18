"""Allowlisted chart metadata shared by Vertex request producers and readers."""

from __future__ import annotations

from typing import Any

VERTEX_MEMBERSHIP_FIELDS = frozenset(
    {"country_code", "platform", "position", "selection_status", "year"}
)
_STRING_FIELDS = ("country_code", "platform", "selection_status")


def validate_vertex_memberships(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not value:
        raise ValueError("memberships must be a non-empty list")
    safe: list[dict[str, Any]] = []
    for membership in value:
        if not isinstance(membership, dict) or set(membership) != VERTEX_MEMBERSHIP_FIELDS:
            raise ValueError("membership fields differ from the Vertex allowlist")
        if any(
            not isinstance(membership.get(key), str) or not membership[key].strip()
            for key in _STRING_FIELDS
        ):
            raise ValueError("membership string fields must be non-empty strings")
        if type(membership.get("year")) is not int or membership["year"] < 1:
            raise ValueError("membership year must be a positive integer")
        if type(membership.get("position")) is not int or membership["position"] < 1:
            raise ValueError("membership position must be a positive integer")
        safe.append({key: membership[key] for key in sorted(VERTEX_MEMBERSHIP_FIELDS)})
    return safe
