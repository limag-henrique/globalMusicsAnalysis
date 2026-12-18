#!/usr/bin/env python3
"""Import exact Spotify-URL → MusicBrainz recording links into an isolated delta.

This script reads v10 position metadata and the local native Spotify metadata
cache, excludes the lyric-front candidates and previously reviewed identity
IDs, then optionally performs a small, sequential MusicBrainz URL lookup round.
It never reads lyric bodies or writes to a canonical database.

Default mode is a local plan. Pass --execute to allow MusicBrainz API requests.
The API cache is reused before any network call. Each uncached request is
spaced by at least 1.1 seconds. HTTP 5xx responses retry once with Retry-After
or exponential backoff; a continuing outage or rate-limit/block stops the run.
"""

from __future__ import annotations

import argparse
import datetime as dt
import email.utils
import functools
import hashlib
import json
import pathlib
import re
import sqlite3
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from typing import Any


ROOT = pathlib.Path(__file__).resolve().parents[1]
V10_DIR = ROOT / "data/derived/annual_revision/population-total-150k-2018-2026-20261116-v10-archives"
POSITIONS_PATH = V10_DIR / "combined.jsonl"
NATIVE_INDEX_PATH = V10_DIR / "native-display-metadata.json"
LYRIC_RESULTS_PATH = ROOT / "data/runtime/supplemental-lyrics-offline-audit-20261124-01/results.jsonl"
LYRIC_SELECTION_PATH = ROOT / "data/runtime/offline-cache-recovery-20261124-36-supplemental-acquired-100/selection.json"
PREVIOUS_NEGATIVE_DB = ROOT / "data/runtime/dot-identity-resolution-batch-20261125T210932Z/identity_delta.sqlite"
PREVIOUS_REVIEW_ONLY_PATH = ROOT / "data/runtime/dot-identity-crosswalk-review-20261125T213523Z/alternative_exact_identity_batch.jsonl"
PREVIOUS_MGD_DELTA_PATH = ROOT / "data/runtime/dot-identity-recording-crosswalk-review-20261125T214531Z/review_delta.jsonl"
PREVIOUS_API_ATTEMPT_IDS = {
    "0Yde1VrWbGF2Tus2AQhMuT",
    "36TO60sxDduIsO3xH8IcUh",
    "0e7ipj03S05BNilyu5bRzt",
    "0u2P5u6lvoDfwTYjAADbn4",
    "6MF4tRr5lU8qok8IKaFOBE",
    "44pxxRrhiDGuHYP5HjadGF",
}
USER_AGENT = "PromiscuidadeMusical-RecordingMetadata/1.0 (public metadata curation)"
API_ROOT = "https://musicbrainz.org/ws/2"
MAX_REQUESTS_PER_RUN = 8
MIN_REQUEST_INTERVAL = 1.1
MAX_RETRY_AFTER_WAIT = 30.0
MAX_TRANSIENT_RETRIES = 1
MBID_RE = re.compile(r"^[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$")


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def normalize(value: Any) -> str:
    if value is None:
        return ""
    text = unicodedata.normalize("NFKC", str(value)).casefold()
    return " ".join(text.split())


def local_credit_names(value: Any) -> set[str]:
    if not isinstance(value, str):
        return set()
    return {normalize(part) for part in value.split("|") if normalize(part)}


def musicbrainz_credit_names(value: Any) -> set[str]:
    if not isinstance(value, list):
        return set()
    names: set[str] = set()
    for credit in value:
        if not isinstance(credit, dict):
            continue
        name = credit.get("name")
        if not name and isinstance(credit.get("artist"), dict):
            name = credit["artist"].get("name")
        if normalize(name):
            names.add(normalize(name))
    return names


def read_jsonl(path: pathlib.Path):
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                yield json.loads(line)


def candidate_id(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    if value.startswith("SPOTIFY:"):
        value = value.split(":", 1)[1]
    if re.fullmatch(r"[A-Za-z0-9]{22}", value):
        return value
    return None


def read_lyric_exclusions() -> tuple[set[str], int, int]:
    """Read only identity/audit fields; this file contains no lyric bodies."""
    ids: set[str] = set()
    eligible_rows = 0
    if not LYRIC_RESULTS_PATH.exists():
        return ids, 0, 0
    for row in read_jsonl(LYRIC_RESULTS_PATH):
        if (
            row.get("provider") == "LRCLIB"
            and row.get("quality_state") == "acquired_unverified"
            and row.get("source_replay_status") == "source_chain_matched"
            and row.get("source_replay_exact") is True
            and row.get("matched_canonical_id")
            and not row.get("quality_flags")
        ):
            eligible_rows += 1
            matched = str(row["matched_canonical_id"])
            if matched.startswith("SPOTIFY:"):
                ids.add(matched.split(":", 1)[1])
    return ids, eligible_rows, len(ids)


def read_prior_exclusions(extra: list[str]) -> tuple[set[str], dict[str, int]]:
    excluded = set(PREVIOUS_API_ATTEMPT_IDS)
    counts: dict[str, int] = {"prior_public_metadata_ids": len(PREVIOUS_API_ATTEMPT_IDS)}
    review_only_count = 0
    if PREVIOUS_REVIEW_ONLY_PATH.exists():
        for row in read_jsonl(PREVIOUS_REVIEW_ONLY_PATH):
            value = row.get("spotify_id") or row.get("native_id") or row.get("candidate_id")
            found = candidate_id(value)
            if found:
                excluded.add(found)
                review_only_count += 1
    counts["prior_review_only_rows"] = review_only_count
    mgd_count = 0
    if PREVIOUS_MGD_DELTA_PATH.exists():
        for row in read_jsonl(PREVIOUS_MGD_DELTA_PATH):
            value = row.get("candidate_id") or row.get("spotify_id") or row.get("native_id")
            found = candidate_id(value)
            if found:
                excluded.add(found)
                mgd_count += 1
    counts["prior_mgd_delta_rows"] = mgd_count
    negative_count = 0
    if PREVIOUS_NEGATIVE_DB.exists():
        uri = f"file:{PREVIOUS_NEGATIVE_DB.as_posix()}?mode=ro"
        with sqlite3.connect(uri, uri=True) as conn:
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='candidate_uuid_delta'"
            ).fetchone()
            if exists:
                for (value,) in conn.execute("SELECT candidate_id FROM candidate_uuid_delta"):
                    found = candidate_id(value)
                    if found:
                        excluded.add(found)
                        negative_count += 1
    counts["prior_negative_rows"] = negative_count
    for value in extra:
        found = candidate_id(value)
        if found:
            excluded.add(found)
    counts["all_prior_identity_ids"] = len(excluded)
    return excluded, counts


@functools.lru_cache(maxsize=2048)
def cached_json(path_text: str) -> dict[str, Any]:
    try:
        with pathlib.Path(path_text).open("r", encoding="utf-8") as handle:
            value = json.load(handle)
        return value if isinstance(value, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


@functools.lru_cache(maxsize=2048)
def cached_file_sha(path_text: str) -> str:
    try:
        return sha256_file(pathlib.Path(path_text))
    except OSError:
        return ""


def resolve_evidence_path(value: str, evidence_sha: str) -> pathlib.Path:
    path = pathlib.Path(value)
    if path.exists():
        return path
    fallback = ROOT / "data/raw/metadata_resolution/20261031/native-proof-batches" / f"{evidence_sha}.json"
    return fallback


def load_native_metadata(spotify_id: str, native_index: dict[str, Any]) -> dict[str, Any] | None:
    key = f"SPOTIFY:{spotify_id}"
    pointer = native_index.get(key)
    if not isinstance(pointer, dict):
        return None
    expected_sha = str(pointer.get("evidence_sha256") or "")
    evidence_path = resolve_evidence_path(str(pointer.get("evidence_file") or ""), expected_sha)
    if not evidence_path.is_file() or not expected_sha:
        return None
    actual_sha = cached_file_sha(str(evidence_path))
    if actual_sha != expected_sha:
        return None
    item = cached_json(str(evidence_path)).get(pointer.get("evidence_key") or key)
    if not isinstance(item, dict) or item.get("status") != 200:
        return None
    metadata = item.get("metadata")
    if not isinstance(metadata, dict):
        return None
    if metadata.get("uri") != f"spotify:track:{spotify_id}":
        return None
    source_url = str(item.get("source_url") or "")
    parsed = urllib.parse.urlparse(source_url)
    if parsed.netloc.lower() != "open.spotify.com" or parsed.path.rstrip("/").split("/")[-1] != spotify_id:
        return None
    title = metadata.get("title")
    artist = metadata.get("artist")
    if not normalize(title) or not local_credit_names(artist):
        return None
    return {
        "title": str(title),
        "artist": str(artist),
        "source_url": source_url,
        "uri": metadata["uri"],
        "evidence_file": str(evidence_path),
        "evidence_sha256": expected_sha,
    }


def load_position_candidates(requested_ids: set[str] | None = None) -> tuple[dict[str, dict[str, Any]], int]:
    grouped: dict[str, dict[str, Any]] = defaultdict(lambda: {"positions": {}, "title_values": set(), "artist_values": set()})
    eligible_rows = 0
    for row in read_jsonl(POSITIONS_PATH):
        if row.get("platform") != "SPOTIFY" or row.get("selection_status") != "CALENDAR_ELIGIBLE":
            continue
        raw_id = row.get("candidate_id")
        spotify_id = candidate_id(raw_id)
        if not spotify_id:
            continue
        if requested_ids is not None and spotify_id not in requested_ids:
            continue
        eligible_rows += 1
        group = grouped[spotify_id]
        group["title_values"].add(str(row.get("title") or ""))
        group["artist_values"].add(str(row.get("artist") or ""))
        membership = (
            str(row.get("country_code") or ""),
            int(row.get("year") or 0),
            int(row.get("position") or 0),
            str(row.get("provider") or ""),
        )
        group["positions"][membership] = {
            "country_code": membership[0],
            "year": membership[1],
            "position": membership[2],
            "provider": membership[3],
        }
    for group in grouped.values():
        positions = list(group["positions"].values())
        group["positions"] = sorted(positions, key=lambda p: (p["country_code"], p["year"], p["position"], p["provider"]))
        group["best_position"] = min((p["position"] for p in positions), default=0)
    return grouped, eligible_rows


def select_candidates(
    max_requests: int,
    excluded: set[str],
    lyric_ids: set[str],
    native_index: dict[str, Any],
    forced_ids: list[str],
    extra_excluded: set[str],
) -> tuple[list[dict[str, Any]], int, int]:
    if forced_ids:
        ordered_ids = [candidate_id(value) for value in forced_ids]
        ordered_ids = [value for value in ordered_ids if value]
        positions, eligible_position_rows = load_position_candidates(set(ordered_ids))
    else:
        positions, eligible_position_rows = load_position_candidates()
        ordered_ids = sorted(
            positions,
            key=lambda sid: (-len(positions[sid]["positions"]), positions[sid]["best_position"], sid),
        )
    selected: list[dict[str, Any]] = []
    for spotify_id in ordered_ids:
        if spotify_id not in positions or spotify_id in excluded or spotify_id in lyric_ids or spotify_id in extra_excluded:
            continue
        group = positions[spotify_id]
        if len(group["title_values"]) != 1 or len(group["artist_values"]) != 1:
            continue
        v10_title = next(iter(group["title_values"]))
        v10_artist = next(iter(group["artist_values"]))
        native = load_native_metadata(spotify_id, native_index)
        if not native:
            continue
        if normalize(v10_title) != normalize(native["title"]):
            continue
        if local_credit_names(v10_artist) != local_credit_names(native["artist"]):
            continue
        selected.append({
            "spotify_id": spotify_id,
            "v10_title": v10_title,
            "v10_artist": v10_artist,
            "native_title": native["title"],
            "native_artist": native["artist"],
            "native_source_url": native["source_url"],
            "native_uri": native["uri"],
            "native_evidence_file": native["evidence_file"],
            "native_evidence_sha256": native["evidence_sha256"],
            "positions": group["positions"],
            "best_position": group["best_position"],
        })
        if len(selected) >= max_requests:
            break
    return selected, eligible_position_rows, len(positions)


def lyric_selection_manifest_rows() -> int | None:
    if not LYRIC_SELECTION_PATH.exists():
        return None
    try:
        value = json.loads(LYRIC_SELECTION_PATH.read_text(encoding="utf-8"))
        return int(value.get("counts", {}).get("eligible_lrclib_canonical_rows"))
    except (OSError, ValueError, TypeError):
        return None


def request_url(spotify_id: str) -> tuple[str, str]:
    resource = f"https://open.spotify.com/track/{spotify_id}"
    query = urllib.parse.urlencode(
        {"resource": resource, "inc": "recording-rels", "fmt": "json"}
    )
    return resource, f"{API_ROOT}/url?{query}"


def cache_paths(cache_dir: pathlib.Path, url: str) -> tuple[pathlib.Path, pathlib.Path]:
    key = sha256_bytes(url.encode("utf-8"))
    return cache_dir / f"{key}.json", cache_dir / f"{key}.meta.json"


def load_api_cache(cache_dir: pathlib.Path, url: str) -> dict[str, Any] | None:
    base_body_path, base_meta_path = cache_paths(cache_dir, url)
    key = sha256_bytes(url.encode("utf-8"))
    archived_meta = sorted(cache_dir.glob(f"{key}.attempt*.meta.json")) if cache_dir.exists() else []
    meta_path = archived_meta[-1] if archived_meta else base_meta_path
    if not meta_path.is_file():
        return None
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        body_path = cache_dir / str(meta.get("body_file") or base_body_path.name)
        body = body_path.read_bytes()
        if meta.get("request_url") != url or meta.get("body_sha256") != sha256_bytes(body):
            return None
        status = int(meta.get("http_status") or 0)
        # Failed responses are audit evidence, not reusable metadata responses.
        if status == 429 or status == 403 or status >= 500:
            return None
        parsed = json.loads(body.decode("utf-8")) if body else {}
        return {
            "status": status,
            "body": parsed if isinstance(parsed, dict) else {},
            "body_sha256": meta["body_sha256"],
            "body_path": body_path,
            "meta": meta,
            "cached": True,
        }
    except (OSError, ValueError, json.JSONDecodeError):
        return None


def parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    value = value.strip()
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        parsed = email.utils.parsedate_to_datetime(value)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return max(0.0, (parsed - dt.datetime.now(dt.timezone.utc)).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return None


def store_api_cache(
    cache_dir: pathlib.Path,
    url: str,
    status: int,
    raw_body: bytes,
    fetched_at: str,
    attempt_number: int,
    retry_after_header: str | None,
) -> dict[str, Any]:
    cache_dir.mkdir(parents=True, exist_ok=True)
    key = sha256_bytes(url.encode("utf-8"))
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    body_path = cache_dir / f"{key}.attempt{attempt_number}.{stamp}.json"
    meta_path = cache_dir / f"{key}.attempt{attempt_number}.{stamp}.meta.json"
    body_sha = sha256_bytes(raw_body)
    body_path.write_bytes(raw_body)
    meta = {
        "request_url": url,
        "http_status": status,
        "fetched_at_utc": fetched_at,
        "user_agent": USER_AGENT,
        "body_sha256": body_sha,
        "body_file": body_path.name,
        "attempt_number": attempt_number,
        "retry_after_header": retry_after_header,
    }
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    parsed: dict[str, Any] = {}
    try:
        value = json.loads(raw_body.decode("utf-8"))
        if isinstance(value, dict):
            parsed = value
    except (UnicodeDecodeError, json.JSONDecodeError):
        pass
    return {"status": status, "body": parsed, "body_sha256": body_sha, "body_path": body_path, "meta": meta, "cached": False}


def fetch_api(
    cache_dir: pathlib.Path,
    url: str,
    last_request_started: float | None,
) -> tuple[dict[str, Any] | None, float | None, str | None, int, list[dict[str, Any]]]:
    cached = load_api_cache(cache_dir, url)
    if cached:
        return cached, last_request_started, None, 0, [{
            "cached": True,
            "http_status": cached["status"],
            "response_sha256": cached["body_sha256"],
            "cache_path": str(cached["body_path"]),
            "fetched_at_utc": cached["meta"].get("fetched_at_utc"),
        }]

    network_attempts = 0
    transient_retries = 0
    attempts: list[dict[str, Any]] = []
    last_result: dict[str, Any] | None = None
    while True:
        wait_before_request = 0.0
        if last_request_started is not None:
            wait_before_request = max(0.0, MIN_REQUEST_INTERVAL - (time.monotonic() - last_request_started))
            if wait_before_request:
                time.sleep(wait_before_request)
        last_request_started = time.monotonic()
        network_attempts += 1
        request_started_at = dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")
        request = urllib.request.Request(
            url,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            method="GET",
        )
        fetched_at = dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")
        response_headers: dict[str, str] = {}
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                status = int(response.status)
                raw_body = response.read()
                response_headers = {str(k): str(v) for k, v in response.headers.items()}
        except urllib.error.HTTPError as error:
            status = int(error.code)
            raw_body = error.read()
            response_headers = {str(k): str(v) for k, v in (error.headers.items() if error.headers else [])}
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            attempts.append({
                "attempt_number": network_attempts,
                "cached": False,
                "request_started_at_utc": request_started_at,
                "wait_before_request_seconds": wait_before_request,
                "network_error": type(error).__name__,
            })
            if transient_retries >= MAX_TRANSIENT_RETRIES:
                return None, last_request_started, f"network_error_after_retry:{type(error).__name__}", network_attempts, attempts
            retry_delay = max(MIN_REQUEST_INTERVAL, 2.0 ** (transient_retries + 1))
            attempts[-1]["next_retry_delay_seconds"] = retry_delay
            time.sleep(retry_delay)
            transient_retries += 1
            continue

        retry_after_header = next((v for k, v in response_headers.items() if k.casefold() == "retry-after"), None)
        last_result = store_api_cache(
            cache_dir, url, status, raw_body, fetched_at, network_attempts, retry_after_header
        )
        attempts.append({
            "attempt_number": network_attempts,
            "cached": False,
            "http_status": status,
            "request_started_at_utc": request_started_at,
            "fetched_at_utc": fetched_at,
            "wait_before_request_seconds": wait_before_request,
            "retry_after_header": retry_after_header,
            "response_sha256": last_result["body_sha256"],
            "cache_path": str(last_result["body_path"]),
        })
        if status in (403, 429):
            return last_result, last_request_started, None, network_attempts, attempts
        if status >= 500:
            if transient_retries >= MAX_TRANSIENT_RETRIES:
                last_result["retry_exhausted"] = True
                return last_result, last_request_started, None, network_attempts, attempts
            retry_after_seconds = parse_retry_after(retry_after_header)
            retry_delay = max(
                MIN_REQUEST_INTERVAL,
                retry_after_seconds if retry_after_seconds is not None else 2.0 ** (transient_retries + 1),
            )
            if retry_delay > MAX_RETRY_AFTER_WAIT:
                last_result["retry_deferred"] = True
                attempts[-1]["retry_deferred"] = True
                attempts[-1]["next_retry_delay_seconds"] = retry_delay
                return last_result, last_request_started, None, network_attempts, attempts
            attempts[-1]["next_retry_delay_seconds"] = retry_delay
            time.sleep(retry_delay)
            transient_retries += 1
            continue
        return last_result, last_request_started, None, network_attempts, attempts


def recording_targets(payload: dict[str, Any], expected_resource: str) -> tuple[set[str], dict[str, dict[str, Any]], str]:
    resources: list[str] = []
    if isinstance(payload.get("resource"), str):
        resources.append(payload["resource"])
    for item in payload.get("urls", []) if isinstance(payload.get("urls"), list) else []:
        if isinstance(item, dict) and isinstance(item.get("resource"), str):
            resources.append(item["resource"])
    if expected_resource not in resources:
        return set(), {}, "musicbrainz_url_resource_not_exact"
    relations = payload.get("relations")
    if not isinstance(relations, list):
        return set(), {}, "no_recording_relation"
    targets: dict[str, dict[str, Any]] = {}
    for relation in relations:
        if not isinstance(relation, dict) or relation.get("target-type") != "recording":
            continue
        recording = relation.get("recording")
        mbid = None
        if isinstance(recording, dict):
            mbid = recording.get("id")
        if not mbid and isinstance(relation.get("target"), str):
            mbid = relation.get("target")
        if not isinstance(mbid, str) or not MBID_RE.fullmatch(mbid):
            continue
        targets[mbid.lower()] = recording if isinstance(recording, dict) else {}
    if not targets:
        return set(), {}, "no_exact_recording_relation"
    if len(targets) != 1:
        return set(targets), targets, "multiple_recording_targets"
    return set(targets), targets, "one_exact_recording_relation"


def verify_recording(candidate: dict[str, Any], payload: dict[str, Any], resource: str) -> tuple[dict[str, Any] | None, str, int]:
    targets, recordings, relation_status = recording_targets(payload, resource)
    if relation_status != "one_exact_recording_relation":
        return None, relation_status, len(targets)
    mbid = next(iter(targets))
    recording = recordings.get(mbid, {})
    if not recording.get("title"):
        return None, "recording_title_missing", len(targets)
    if normalize(recording.get("title")) != normalize(candidate["native_title"]):
        return None, "recording_title_not_exact", len(targets)
    if normalize(recording.get("title")) != normalize(candidate["v10_title"]):
        return None, "recording_title_not_exact_v10", len(targets)
    mb_artist_names = musicbrainz_credit_names(recording.get("artist-credit"))
    local_artist_names = local_credit_names(candidate["native_artist"])
    v10_artist_names = local_credit_names(candidate["v10_artist"])
    if not mb_artist_names:
        return None, "recording_artist_credit_missing", len(targets)
    if mb_artist_names != local_artist_names or mb_artist_names != v10_artist_names:
        return None, "recording_artist_credit_not_exact", len(targets)
    isrcs = recording.get("isrcs") if isinstance(recording.get("isrcs"), list) else []
    verified = {
        "spotify_id": candidate["spotify_id"],
        "recording_mbid": mbid,
        "title": recording["title"],
        "artist_credit": recording.get("artist-credit"),
        "isrcs": sorted({str(value) for value in isrcs if isinstance(value, str) and value}),
        "resource_url": resource,
        "relation_types": sorted({
            str(rel.get("type")) for rel in payload.get("relations", [])
            if isinstance(rel, dict)
            and rel.get("target-type") == "recording"
            and (
                (isinstance(rel.get("recording"), dict) and str(rel["recording"].get("id", "")).lower() == mbid)
                or str(rel.get("target", "")).lower() == mbid
            )
        }),
    }
    return verified, "exact_url_relation_title_and_artist_credit", len(targets)


def init_database(path: pathlib.Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        PRAGMA foreign_keys = ON;
        CREATE TABLE IF NOT EXISTS approved_external_recordings (
            spotify_id TEXT PRIMARY KEY,
            recording_mbid TEXT NOT NULL UNIQUE,
            title TEXT NOT NULL,
            artist_credit_json TEXT NOT NULL,
            isrcs_json TEXT NOT NULL,
            exact_spotify_resource_url TEXT NOT NULL,
            recording_relation_types_json TEXT NOT NULL,
            musicbrainz_request_url TEXT NOT NULL,
            musicbrainz_response_sha256 TEXT NOT NULL,
            musicbrainz_response_cache_path TEXT NOT NULL,
            fetched_at_utc TEXT,
            user_agent TEXT NOT NULL,
            license_scope TEXT NOT NULL,
            local_spotify_cache_sha256 TEXT NOT NULL,
            local_spotify_source_url TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS approved_existing_positions (
            spotify_id TEXT NOT NULL,
            country_code TEXT NOT NULL,
            year INTEGER NOT NULL,
            position INTEGER NOT NULL,
            provider TEXT NOT NULL,
            PRIMARY KEY (spotify_id, country_code, year, position, provider),
            FOREIGN KEY (spotify_id) REFERENCES approved_external_recordings(spotify_id)
        );
        CREATE TABLE IF NOT EXISTS candidate_review_status (
            spotify_id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            artist TEXT NOT NULL,
            outcome TEXT NOT NULL,
            reason TEXT NOT NULL,
            positions_touched INTEGER NOT NULL,
            api_http_status INTEGER,
            response_sha256 TEXT,
            response_cache_path TEXT,
            request_url TEXT NOT NULL,
            local_spotify_cache_sha256 TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS run_provenance (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        """
    )
    return conn


def previous_approved_links() -> set[tuple[str, str]]:
    result: set[tuple[str, str]] = set()
    for path in (ROOT / "data/runtime").glob("musicbrainz-recording-metadata-import-*/delta.sqlite"):
        try:
            with sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True) as conn:
                exists = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='approved_external_recordings'"
                ).fetchone()
                if exists:
                    result.update((str(a), str(b)) for a, b in conn.execute(
                        "SELECT spotify_id, recording_mbid FROM approved_external_recordings"
                    ))
        except sqlite3.Error:
            continue
    return result


def write_json(path: pathlib.Path, value: Any) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def run(args: argparse.Namespace) -> int:
    if not POSITIONS_PATH.is_file() or not NATIVE_INDEX_PATH.is_file():
        raise FileNotFoundError("Expected v10 position or native metadata index is missing")
    output_dir = args.output_dir.resolve() if args.output_dir else ROOT / "data/runtime" / (
        "musicbrainz-recording-metadata-import-" + dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    )
    cache_dir = args.cache_dir.resolve() if args.cache_dir else ROOT / "data/runtime/musicbrainz-recording-metadata-cache"
    output_dir.mkdir(parents=True, exist_ok=True)
    native_index = json.loads(NATIVE_INDEX_PATH.read_text(encoding="utf-8"))
    lyric_ids, broad_lyric_rows, lyric_spotify_ids = read_lyric_exclusions()
    previous_ids, exclusion_counts = read_prior_exclusions(args.exclude_id)
    extra_excluded = {candidate_id(value) for value in args.exclude_id if candidate_id(value)}
    candidates, eligible_spotify_position_rows, eligible_spotify_candidate_ids = select_candidates(
        args.max_requests,
        previous_ids,
        lyric_ids,
        native_index,
        args.candidate_id,
        extra_excluded,
    )
    if args.candidate_id and len(candidates) != len(args.candidate_id):
        missing = len(args.candidate_id) - len(candidates)
        raise ValueError(f"{missing} supplied candidate IDs failed v10/cache/exclusion validation")

    db_path = output_dir / "delta.sqlite"
    conn = init_database(db_path)
    conn.execute("PRAGMA journal_mode=DELETE")
    imported_before = {x[0] for x in conn.execute("SELECT spotify_id FROM approved_external_recordings")}
    existing_links = previous_approved_links()
    api_calls = 0
    cache_hits = 0
    stopped_reason: str | None = None
    last_request_started: float | None = None
    outcomes: list[dict[str, Any]] = []
    api_attempt_log: list[dict[str, Any]] = []

    for candidate in candidates:
        spotify_id = candidate["spotify_id"]
        resource, url = request_url(spotify_id)
        cached = load_api_cache(cache_dir, url)
        if not cached and not args.execute:
            outcomes.append({"candidate": candidate, "outcome": "planned", "reason": "no_local_musicbrainz_response_cache", "resource": resource, "request_url": url})
            continue
        result, last_request_started, error, request_attempt_count, request_attempts = fetch_api(
            cache_dir, url, last_request_started
        )
        api_calls += request_attempt_count
        for attempt in request_attempts:
            api_attempt_log.append({
                "spotify_id": spotify_id,
                "request_url": url,
                **attempt,
            })
        if error:
            stopped_reason = error
            outcomes.append({"candidate": candidate, "outcome": "stopped", "reason": error, "resource": resource, "request_url": url, "api_attempts": request_attempts})
            break
        assert result is not None
        if result.get("cached"):
            cache_hits += 1
        status = int(result["status"])
        body_sha = str(result["body_sha256"])
        body_path = pathlib.Path(result["body_path"])
        meta = result["meta"]
        payload = result["body"]
        if status in (403, 429, 503) or status >= 500:
            reason = f"http_block_or_server_error_{status}"
            outcomes.append({"candidate": candidate, "outcome": "stopped", "reason": reason, "resource": resource, "request_url": url, "status": status, "body_sha256": body_sha, "cache_path": body_path, "api_attempts": request_attempts})
            stopped_reason = reason
            break
        verified = None
        reason = f"http_status_{status}"
        target_count = 0
        if status == 200:
            verified, reason, target_count = verify_recording(candidate, payload, resource)
        outcome = "approved" if verified else "review_only"
        outcomes.append({
            "candidate": candidate,
            "outcome": outcome,
            "reason": reason,
            "resource": resource,
            "request_url": url,
            "status": status,
            "body_sha256": body_sha,
            "cache_path": body_path,
            "fetched_at": meta.get("fetched_at_utc"),
            "verified": verified,
            "target_count": target_count,
            "api_attempts": request_attempts,
        })
        if verified:
            pair = (spotify_id, verified["recording_mbid"])
            already_known = pair in existing_links
            if not already_known:
                conn.execute(
                    """INSERT OR IGNORE INTO approved_external_recordings (
                        spotify_id, recording_mbid, title, artist_credit_json, isrcs_json,
                        exact_spotify_resource_url, recording_relation_types_json,
                        musicbrainz_request_url, musicbrainz_response_sha256,
                        musicbrainz_response_cache_path, fetched_at_utc, user_agent,
                        license_scope, local_spotify_cache_sha256, local_spotify_source_url
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        spotify_id,
                        verified["recording_mbid"],
                        verified["title"],
                        json.dumps(verified["artist_credit"], ensure_ascii=False, sort_keys=True),
                        json.dumps(verified["isrcs"], ensure_ascii=False),
                        resource,
                        json.dumps(verified["relation_types"], ensure_ascii=False),
                        url,
                        body_sha,
                        str(body_path.relative_to(ROOT)),
                        meta.get("fetched_at_utc"),
                        USER_AGENT,
                        "MusicBrainz core recording data (CC0); exact URL relation recorded as source provenance",
                        candidate["native_evidence_sha256"],
                        candidate["native_source_url"],
                    ),
                )
                for position in candidate["positions"]:
                    conn.execute(
                        "INSERT OR IGNORE INTO approved_existing_positions VALUES (?, ?, ?, ?, ?)",
                        (spotify_id, position["country_code"], position["year"], position["position"], position["provider"]),
                    )
            else:
                outcome = "already_imported"
                outcomes[-1]["outcome"] = outcome
        conn.execute(
            """INSERT INTO candidate_review_status (
                spotify_id, title, artist, outcome, reason, positions_touched,
                api_http_status, response_sha256, response_cache_path, request_url,
                local_spotify_cache_sha256
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(spotify_id) DO UPDATE SET
                outcome=excluded.outcome, reason=excluded.reason,
                positions_touched=excluded.positions_touched,
                api_http_status=excluded.api_http_status,
                response_sha256=excluded.response_sha256,
                response_cache_path=excluded.response_cache_path,
                request_url=excluded.request_url,
                local_spotify_cache_sha256=excluded.local_spotify_cache_sha256""",
            (
                spotify_id,
                candidate["v10_title"],
                candidate["v10_artist"],
                outcome,
                reason,
                len(candidate["positions"]),
                status,
                body_sha,
                str(body_path.relative_to(ROOT)),
                url,
                candidate["native_evidence_sha256"],
            ),
        )
        conn.commit()

    conn.execute("INSERT OR REPLACE INTO run_provenance VALUES (?, ?)", ("user_agent", USER_AGENT))
    conn.execute("INSERT OR REPLACE INTO run_provenance VALUES (?, ?)", ("v10_position_source", str(POSITIONS_PATH.relative_to(ROOT))))
    conn.execute("INSERT OR REPLACE INTO run_provenance VALUES (?, ?)", ("local_cache_first", "true"))
    conn.execute("INSERT OR REPLACE INTO run_provenance VALUES (?, ?)", ("canonical_database_writes", "0"))
    conn.commit()

    approved_rows = list(conn.execute(
        "SELECT spotify_id, recording_mbid, title, artist_credit_json, isrcs_json, exact_spotify_resource_url, musicbrainz_request_url, musicbrainz_response_sha256, musicbrainz_response_cache_path, fetched_at_utc, local_spotify_cache_sha256, local_spotify_source_url FROM approved_external_recordings ORDER BY spotify_id"
    ))
    with (output_dir / "approved-references.jsonl").open("w", encoding="utf-8", newline="\n") as handle:
        for row in approved_rows:
            handle.write(json.dumps({
                "spotify_id": row[0],
                "musicbrainz_recording_mbid": row[1],
                "title": row[2],
                "artist_credit": json.loads(row[3]),
                "isrcs": json.loads(row[4]),
                "exact_spotify_resource_url": row[5],
                "musicbrainz_request_url": row[6],
                "musicbrainz_response_sha256": row[7],
                "musicbrainz_response_cache_path": row[8],
                "fetched_at_utc": row[9],
                "local_spotify_cache_sha256": row[10],
                "local_spotify_source_url": row[11],
            }, ensure_ascii=False) + "\n")

    safe_outcomes = []
    for entry in outcomes:
        candidate = entry["candidate"]
        safe_outcomes.append({
            "spotify_id": candidate["spotify_id"],
            "title": candidate["v10_title"],
            "artist": candidate["v10_artist"],
            "v10_positions": len(candidate["positions"]),
            "best_position": candidate["best_position"],
            "outcome": entry["outcome"],
            "reason": entry["reason"],
            "http_status": entry.get("status"),
            "response_sha256": entry.get("body_sha256"),
            "response_cache_path": str(entry["cache_path"].relative_to(ROOT)) if entry.get("cache_path") else None,
            "request_url": entry.get("request_url"),
            "local_spotify_cache_sha256": candidate["native_evidence_sha256"],
            "api_attempts": entry.get("api_attempts", []),
        })
    with (output_dir / "candidate-results.jsonl").open("w", encoding="utf-8", newline="\n") as handle:
        for row in safe_outcomes:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    with (output_dir / "api-attempts.jsonl").open("w", encoding="utf-8", newline="\n") as handle:
        for row in api_attempt_log:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")

    imported_after = {x[0] for x in conn.execute("SELECT spotify_id FROM approved_external_recordings")}
    new_spotify_ids = imported_after - imported_before
    new_records = [r for r in approved_rows if r[0] in new_spotify_ids]
    new_mbid_count = len(new_records)
    new_title_count = sum(bool(r[2]) for r in new_records)
    new_artist_credit_count = sum(bool(json.loads(r[3])) for r in new_records)
    new_isrc_count = sum(len(json.loads(r[4])) for r in new_records)
    touched_positions = conn.execute(
        "SELECT COUNT(*) FROM approved_existing_positions WHERE spotify_id IN ({})".format(
            ",".join("?" for _ in new_spotify_ids) if new_spotify_ids else "NULL"
        ), tuple(sorted(new_spotify_ids)),
    ).fetchone()[0] if new_spotify_ids else 0
    blocked = stopped_reason is not None
    report = {
        "schema_version": "musicbrainz-recording-metadata-import-v1",
        "created_at_utc": dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
        "mode": "execute" if args.execute else "plan",
        "v10_calendar_eligible_spotify_position_rows": eligible_spotify_position_rows,
        "v10_calendar_eligible_spotify_candidate_ids": eligible_spotify_candidate_ids,
        "lyric_selection_manifest_rows": lyric_selection_manifest_rows(),
        "lyric_selection_manifest_path": str(LYRIC_SELECTION_PATH.relative_to(ROOT)) if LYRIC_SELECTION_PATH.exists() else None,
        "broad_exact_replay_rows_used_for_conservative_exclusion": broad_lyric_rows,
        "distinct_spotify_ids_excluded_for_lyric_overlap": len(lyric_ids),
        "prior_identity_exclusion_counts": exclusion_counts,
        "extra_excluded_candidate_ids": sorted(extra_excluded),
        "selected_candidate_count": len(candidates),
        "api_requests_sent": api_calls,
        "api_transient_retry_count": sum(1 for a in api_attempt_log if int(a.get("attempt_number") or 0) > 1),
        "api_cache_hits": cache_hits,
        "stopped_on_block_or_error": blocked,
        "stopped_reason": stopped_reason,
        "new_verified_recordings": new_mbid_count,
        "new_verified_mbid_values": new_mbid_count,
        "new_verified_title_values": new_title_count,
        "new_verified_artist_credit_values": new_artist_credit_count,
        "new_verified_isrc_values": new_isrc_count,
        "existing_v10_positions_touched": touched_positions,
        "approved_references_in_delta": len(approved_rows),
        "canonical_database_writes": 0,
        "schema_changes": 0,
        "internal_uuids_generated": 0,
        "lyrics_bodies_read_or_copied": 0,
        "vertex_dispatches": 0,
        "user_agent": USER_AGENT,
        "rate_limit_seconds_minimum": MIN_REQUEST_INTERVAL,
        "max_transient_retries": MAX_TRANSIENT_RETRIES,
        "max_retry_after_wait_seconds": MAX_RETRY_AFTER_WAIT,
        "license_scope": "MusicBrainz core recording data CC0; supplementary data excluded",
        "outputs": {
            "sqlite": "delta.sqlite",
            "approved_references_jsonl": "approved-references.jsonl",
            "candidate_results_jsonl": "candidate-results.jsonl",
            "api_attempts_jsonl": "api-attempts.jsonl",
        },
    }
    write_json(output_dir / "report.json", report)
    lines = [
        "# MusicBrainz recording metadata import delta",
        "",
        f"Mode: `{report['mode']}`; candidates selected: {len(candidates)}; API requests sent: {api_calls}; cache hits: {cache_hits}.",
        f"New verified recording MBIDs: {new_mbid_count}; exact recordings: {new_mbid_count}; existing v10 positions touched: {touched_positions}.",
        f"New verified title values: {new_title_count}; artist-credit values: {new_artist_credit_count}; ISRC values: {new_isrc_count}.",
        f"Stopped: `{blocked}`" + (f" (`{stopped_reason}`)" if stopped_reason else "."),
        "",
        f"Lyric-overlap guard: {len(lyric_ids)} distinct Spotify IDs excluded from {broad_lyric_rows} broad exact-replay audit rows; the official batch36 selection manifest records 479 eligible LRCLIB rows. The exclusion is intentionally a superset.",
        f"Previous identity work excluded: {exclusion_counts.get('prior_negative_rows', 0)} negative rows, {exclusion_counts.get('prior_review_only_rows', 0)} review-only rows, and {exclusion_counts.get('prior_mgd_delta_rows', 0)} MGD delta rows.",
        "",
        "Only the separate `delta.sqlite` is written. MBIDs are retained as external MusicBrainz identifiers; no internal UUIDs or canonical records are created.",
        "The import requires an exact Spotify URL resource relation plus exact normalized title and artist-credit agreement across MusicBrainz, the local native cache, and v10. No fuzzy title search is used.",
        "",
    ]
    for row in safe_outcomes:
        lines.append(f"- `{row['spotify_id']}` — {row['outcome']}: {row['reason']}; {row['v10_positions']} existing positions.")
    (output_dir / "report.md").write_text("\n".join(lines), encoding="utf-8")
    input_hashes = {}
    for path in (POSITIONS_PATH, NATIVE_INDEX_PATH, LYRIC_RESULTS_PATH, LYRIC_SELECTION_PATH):
        if path.is_file():
            input_hashes[str(path.relative_to(ROOT))] = sha256_file(path)
    manifest = {
        **report,
        "input_sha256": input_hashes,
        "candidate_local_evidence": [
            {"spotify_id": c["spotify_id"], "path": str(pathlib.Path(c["native_evidence_file"]).relative_to(ROOT)), "sha256": c["native_evidence_sha256"]}
            for c in candidates
        ],
        "effects": {
            "separate_sqlite_delta_only": True,
            "canonical_database_writes": 0,
            "schema_changes": 0,
            "internal_uuids_generated": 0,
            "lyrics_bodies_read_or_copied": 0,
            "vertex_dispatches": 0,
        },
    }
    write_json(output_dir / "manifest.json", manifest)
    conn.close()
    print(json.dumps({"output_dir": str(output_dir), "report": report}, ensure_ascii=True))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true", help="allow uncached MusicBrainz URL API requests")
    parser.add_argument("--max-requests", type=int, default=MAX_REQUESTS_PER_RUN, help=f"maximum candidates/requests in this small run (1-{MAX_REQUESTS_PER_RUN})")
    parser.add_argument("--candidate-id", action="append", default=[], help="explicit SPOTIFY ID; can be repeated")
    parser.add_argument("--exclude-id", action="append", default=[], help="extra Spotify ID to skip; can be repeated")
    parser.add_argument("--output-dir", type=pathlib.Path, help="isolated run output directory")
    parser.add_argument("--cache-dir", type=pathlib.Path, help="persistent MusicBrainz response cache directory")
    args = parser.parse_args()
    if args.max_requests < 1 or args.max_requests > MAX_REQUESTS_PER_RUN:
        parser.error(f"--max-requests must be between 1 and {MAX_REQUESTS_PER_RUN}")
    if len(args.candidate_id) > args.max_requests:
        parser.error("candidate count cannot exceed --max-requests")
    return run(args)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise
