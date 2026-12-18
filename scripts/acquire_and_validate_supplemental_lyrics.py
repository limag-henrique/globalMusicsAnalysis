"""Resumable acquisition, import, and strict validation of supplemental-series lyrics."""

import argparse
import hashlib
import json
import math
import sqlite3
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime
from pathlib import Path

import httpx

from chart_observatory.lyrics.automated_validation import assess_lyric_identity_completeness
from chart_observatory.lyrics.corpus_quality import assess_acquired_lyric
from chart_observatory.lyrics.language_identification import identify_language
from chart_observatory.lyrics.quota_acquisition import PacedHTTP, shared_provider_scheduler_path
from chart_observatory.lyrics.quota_discovery import audit_saved_result, recover_with_fallback
from chart_observatory.lyrics.recovery_web import RecoveryNetworkRequestDeferred
from chart_observatory.lyrics.source_chain import verify_source_chain
from chart_observatory.recovery_batches import (
    IncompleteFrozenBatchError,
    RetrySchedule,
    fingerprint,
    freeze_batch,
    verify_frozen_batch,
    worker_lock,
)

DEFAULT_STRICT_AUDIT = Path(
    "data/runtime/priority-full-verification-20261117-13-canonical-live-current-code/decisions.jsonl"
)
MAX_LIVE_CANARY_NETWORK_REQUESTS = 10


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS supplemental_lyrics (
            song_id TEXT PRIMARY KEY,
            state TEXT NOT NULL,
            matched_canonical_id TEXT,
            text_sha256 TEXT,
            text_path TEXT,
            source TEXT,
            validation_status TEXT NOT NULL,
            failure_category TEXT,
            inherited_audit_version TEXT,
            identity_status TEXT,
            completeness_status TEXT,
            source_integrity_status TEXT,
            language_code TEXT,
            flags_json TEXT NOT NULL,
            result_json TEXT NOT NULL,
            validation_json TEXT NOT NULL,
            updated_at_utc TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS supplemental_lyric_ledger (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            song_id TEXT NOT NULL,
            previous_sha256 TEXT,
            new_sha256 TEXT,
            reason TEXT NOT NULL,
            recorded_at_utc TEXT NOT NULL
        );
        """
    )


def fair_retry_order(conn: sqlite3.Connection, items: list[dict]) -> list[dict]:
    """Prefer never attempted and oldest attempted candidates across bounded runs."""
    last_attempt = dict(conn.execute(
        "SELECT song_id, MAX(id) FROM supplemental_lyric_ledger GROUP BY song_id"
    ))
    return sorted(items, key=lambda item: last_attempt.get(item["song_id"], 0))


def classify_failure(result: dict, assessment: dict, *, cache_only: bool = False) -> str:
    if cache_only:
        return "local_cache_miss"
    if result.get("instrumental") or (result.get("source_metadata") or {}).get("instrumental"):
        return "instrumental"
    errs = result.get("source_errors") or []
    err_str = " ".join(str(e) for e in errs)
    if "divergent_exact_lrclib_editions" in err_str:
        return "divergent_editions"
    if ":429" in err_str or ":403" in err_str or "Timeout" in err_str or "RequestError" in err_str:
        return "access_failed_rate_limited"
    if assessment.get("automated_overall") == "pending_review":
        return "incomplete_or_identity_pending"
    if ":404" in err_str or result.get("status") == "not_found_or_unverified":
        return "not_found_404"
    return "unavailable_other"


def http_evidence_counts(result: dict, *, cache_only: bool = False) -> Counter:
    """Count actual transport attempts separately from local cache and pause outcomes."""
    totals = Counter()
    evidence = result.get("http_evidence") if isinstance(result, dict) else None
    if not isinstance(evidence, list):
        return totals
    for event in evidence:
        if not isinstance(event, dict):
            continue
        cached = event.get("cached") is True
        paused = event.get("provider_paused") is True
        if event.get("global_circuit_skip") is True:
            totals["global_circuit_skips"] += 1
            continue
        if event.get("request_cap_skip") is True:
            totals["request_cap_skips"] += 1
            continue
        if cached:
            totals["cache_replays"] += 1
            continue
        if paused:
            totals["provider_paused_skips"] += 1
            if event.get("cache_integrity_error") is True:
                totals["cache_integrity_errors"] += 1
            continue
        if event.get("cache_integrity_error") is True:
            totals["cache_integrity_errors"] += 1
            continue
        if not cache_only:
            # PacedHTTP emits an event only after a real request or a request error.
            totals["network_requests"] += 1
    return totals


class AccessBlockCircuitBreakerHTTP(PacedHTTP):
    """Stop all new transport requests after an effective 403 or 429 response."""

    def __init__(
        self,
        *args,
        max_network_requests: int = MAX_LIVE_CANARY_NETWORK_REQUESTS,
        **kwargs,
    ):
        if (
            type(max_network_requests) is not int
            or not 1 <= max_network_requests <= MAX_LIVE_CANARY_NETWORK_REQUESTS
        ):
            raise ValueError(
                f"max_network_requests must be between 1 and {MAX_LIVE_CANARY_NETWORK_REQUESTS}"
            )
        self._access_block = None
        self._access_block_event = threading.Event()
        self._max_network_requests = max_network_requests
        self._network_request_count = 0
        self._network_request_count_guard = threading.Lock()
        self._request_cap_event = threading.Event()
        super().__init__(*args, **kwargs)

    @property
    def stop_reason(self):
        return dict(self._access_block) if self._access_block is not None else None

    @property
    def stopped_after_access_block(self):
        return self._access_block_event.is_set()

    @property
    def network_request_count(self):
        with self._network_request_count_guard:
            return self._network_request_count

    @property
    def request_cap_reached(self):
        return self._request_cap_event.is_set()

    def _before_network_send(self, request):
        """Reserve one global request slot immediately before a real transport send."""
        with self._network_request_count_guard:
            if self.stopped_after_access_block:
                self.trace.append(
                    {
                        "url": str(request.url),
                        "status": 429,
                        "global_stop": True,
                        "global_circuit_skip": True,
                        "trigger_domain": self._access_block["domain"],
                        "trigger_status": self._access_block["status"],
                    }
                )
                raise RecoveryNetworkRequestDeferred("global access-block circuit is open")
            if self._request_cap_event.is_set():
                self.trace.append(
                    {
                        "url": str(request.url),
                        "status": 429,
                        "request_cap_skip": True,
                        "request_cap": self._max_network_requests,
                    }
                )
                raise RecoveryNetworkRequestDeferred("global request cap is reached")
            self._network_request_count += 1
            if self._network_request_count >= self._max_network_requests:
                self._request_cap_event.set()

    def _stopped_response(self, url, **kwargs):
        cached = self.replay_verified_cache_only(url, **kwargs)
        if cached is not None:
            return cached
        request = self.client.build_request("GET", url, **kwargs)
        self.trace.append(
            {
                "url": str(request.url),
                "status": 429,
                "global_stop": True,
                "global_circuit_skip": True,
                "trigger_domain": self._access_block["domain"],
                "trigger_status": self._access_block["status"],
            }
        )
        return httpx.Response(429, request=request)

    def _request_cap_response(self, url, **kwargs):
        cached = self.replay_verified_cache_only(url, **kwargs)
        if cached is not None:
            return cached
        request = self.client.build_request("GET", url, **kwargs)
        self.trace.append(
            {
                "url": str(request.url),
                "status": 429,
                "request_cap_skip": True,
                "request_cap": self._max_network_requests,
            }
        )
        return httpx.Response(429, request=request)

    def get(self, url, **kwargs):
        if self.stopped_after_access_block:
            return self._stopped_response(url, **kwargs)
        if self.request_cap_reached:
            return self._request_cap_response(url, **kwargs)
        request = self.client.build_request("GET", url, **kwargs)
        request_url = str(request.url)
        try:
            response = super().get(url, **kwargs)
        except RecoveryNetworkRequestDeferred:
            response = httpx.Response(429, request=request)
        if response.status_code in (403, 429):
            event = next(
                (entry for entry in reversed(self.trace) if entry.get("url") == request_url),
                None,
            )
            if (
                event
                and event.get("status") == response.status_code
                and event.get("cached") is not True
                and event.get("provider_paused") is not True
                and event.get("global_circuit_skip") is not True
                and event.get("request_cap_skip") is not True
                and event.get("access_challenge") is not True
                and event.get("http_status") is None
            ):
                self._access_block = {
                    "domain": httpx.URL(request_url).host,
                    "status": response.status_code,
                }
                self._access_block_event.set()
        return response


def validate_record(payload: dict, source_result: dict, text: str | None, sha: str | None, project: Path) -> dict:
    if text is None:
        return {
            "automated_overall": "unavailable",
            "identity": {"status": "pending"},
            "completeness": {"status": "pending"},
            "source_text_integrity": {"status": "unavailable"},
            "text_quality_flags": ["no_local_text"],
        }
    audit = audit_saved_result(payload, source_result)
    assessed = assess_acquired_lyric(payload, source_result, text, sha)
    flags = sorted(set(audit.get("text_quality_flags") or []) | set(assessed.get("flags") or []))
    audit["text_quality_flags"] = flags
    chain = verify_source_chain(payload, source_result, text, sha, project)
    record = {
        "payload": payload,
        "source_result": source_result,
        "text_sha256": sha,
        "audit": audit,
    }
    assessment = assess_lyric_identity_completeness(record, text, chain)
    assessment["language_identification"] = identify_language(
        text, source_metadata=source_result.get("source_metadata")
    )
    assessment["text_quality_flags"] = flags
    return assessment


def validate_live_canary_inputs(args, parser) -> tuple[list[dict], dict[str, str]]:
    """Validate bounded live-canary inputs before the worker creates files or HTTP clients."""
    expected = {
        "queue": args.expected_queue_sha256,
        "strict audit": args.expected_strict_audit_sha256,
    }
    for label, value in expected.items():
        if not isinstance(value, str) or len(value) != 64 or any(
            char not in "0123456789abcdefABCDEF" for char in value
        ):
            parser.error(f"--expected-{label.replace(' ', '-')}-sha256 must be a 64-character SHA-256")
    if args.root.exists():
        parser.error("--stop-on-access-block requires a new, nonexistent --root")
    try:
        queue_bytes = args.queue.read_bytes()
    except OSError as exc:
        parser.error(f"cannot read canary queue: {exc}")
    queue_sha256 = hashlib.sha256(queue_bytes).hexdigest()
    if queue_sha256 != args.expected_queue_sha256.lower():
        parser.error("canary queue SHA-256 does not match --expected-queue-sha256")
    try:
        audit_bytes = args.strict_audit.read_bytes()
    except OSError as exc:
        parser.error(f"cannot read strict audit: {exc}")
    strict_audit_sha256 = hashlib.sha256(audit_bytes).hexdigest()
    if strict_audit_sha256 != args.expected_strict_audit_sha256.lower():
        parser.error("strict-audit SHA-256 does not match --expected-strict-audit-sha256")
    if not audit_bytes:
        parser.error("strict audit must not be empty for a live canary")
    try:
        lines = queue_bytes.decode("utf-8").splitlines()
    except UnicodeDecodeError as exc:
        parser.error(f"canary queue must be UTF-8 JSONL: {exc}")
    queue = []
    for line_number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            parser.error(f"invalid canary JSONL at line {line_number}: {exc}")
        if not isinstance(row, dict):
            parser.error(f"canary JSONL row {line_number} must be an object")
        queue.append(row)
    if not queue:
        parser.error("live canary queue must contain at least one row")
    if len(queue) > 20:
        parser.error("--stop-on-access-block requires queue<=20 rows")
    song_ids = [row.get("song_id") for row in queue]
    if any(not isinstance(song_id, str) or not song_id.strip() for song_id in song_ids):
        parser.error("every canary row must have a nonempty song_id")
    if len(set(song_ids)) != len(song_ids):
        parser.error("live canary queue must contain unique song_id values")
    for line_number, row in enumerate(queue, start=1):
        if row.get("state") != "new_requires_acquisition" or row.get("matched_canonical_id"):
            parser.error(f"canary row {line_number} must be a new, unlinked acquisition")
        if not isinstance(row.get("title"), str) or not row["title"].strip():
            parser.error(f"canary row {line_number} must have a nonempty title")
        if not isinstance(row.get("artist_credit"), str) or not row["artist_credit"].strip():
            parser.error(f"canary row {line_number} must have a nonempty artist_credit")
        duration = row.get("duration_ms")
        if (
            not isinstance(duration, (int, float))
            or isinstance(duration, bool)
            or (isinstance(duration, float) and not math.isfinite(duration))
            or duration <= 0
        ):
            parser.error(f"canary row {line_number} must have a finite positive duration_ms")
        if row.get("version_tags") not in ([], None):
            parser.error(f"canary row {line_number} must not have unresolved version_tags")
    return queue, {
        "queue_sha256": queue_sha256,
        "expected_queue_sha256": args.expected_queue_sha256.lower(),
        "strict_audit_sha256": strict_audit_sha256,
        "expected_strict_audit_sha256": args.expected_strict_audit_sha256.lower(),
        "strict_audit_version": args.strict_audit_version,
    }


def canonical_absolute_cooldown_path(path: Path) -> Path:
    """Return the canonical absolute scheduler path without creating it."""
    candidate = Path(path).expanduser()
    if not candidate.is_absolute():
        raise ValueError("--cooldown-path must be absolute")
    try:
        canonical = candidate.resolve()
    except (OSError, RuntimeError) as exc:
        raise ValueError(f"--cooldown-path cannot be canonicalized: {exc}") from exc
    if not canonical.is_absolute():
        raise ValueError("--cooldown-path must resolve to an absolute path")
    return canonical


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--queue",
        type=Path,
        default=Path("data/runtime/supplemental-lyrics-20261118-01/supplemental-lyric-queue.jsonl"),
    )
    parser.add_argument(
        "--strict-audit",
        type=Path,
        default=DEFAULT_STRICT_AUDIT,
    )
    parser.add_argument(
        "--strict-audit-version",
        help="required when --strict-audit selects a non-default audit file",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=Path("data/runtime/supplemental-lyrics-20261118-01"),
    )
    parser.add_argument(
        "--cooldown-path",
        type=Path,
        default=shared_provider_scheduler_path(),
        help="SQLite request scheduler shared across independent acquisition roots",
    )
    parser.add_argument("--batch-size", type=int, default=500)
    parser.add_argument("--max-batches", type=int, default=0, help="0 = run until actionable queue is exhausted")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--interval", type=float, default=1.0)
    parser.add_argument("--cache-only", action="store_true", default=False)
    parser.add_argument("--stop-on-access-block", action="store_true", default=False)
    parser.add_argument(
        "--canary-max-network-requests",
        type=int,
        default=MAX_LIVE_CANARY_NETWORK_REQUESTS,
        help=(
            "hard network-request cap in canary mode "
            f"(1-{MAX_LIVE_CANARY_NETWORK_REQUESTS})"
        ),
    )
    parser.add_argument("--expected-queue-sha256")
    parser.add_argument("--expected-strict-audit-sha256")
    parser.add_argument("--retry-rate-limited", action="store_true", default=False)
    parser.add_argument("--retry-min-seconds", type=float, default=3600)
    parser.add_argument("--max-seconds", type=float, default=0)
    args = parser.parse_args(argv)
    try:
        args.cooldown_path = canonical_absolute_cooldown_path(args.cooldown_path)
    except ValueError as exc:
        parser.error(str(exc))
    for option, value in (
        ("--interval", args.interval),
        ("--retry-min-seconds", args.retry_min_seconds),
        ("--max-seconds", args.max_seconds),
    ):
        if not math.isfinite(value):
            parser.error(f"{option} must be finite")
    if args.interval <= 0:
        parser.error("--interval must be positive")
    if args.retry_min_seconds <= 0:
        parser.error("--retry-min-seconds must be positive")
    if args.strict_audit_version is None:
        if args.strict_audit.resolve() != DEFAULT_STRICT_AUDIT.resolve():
            parser.error("--strict-audit-version is required when using a custom --strict-audit")
        args.strict_audit_version = "v13"
    if args.workers < 1 or args.batch_size < 1 or args.max_batches < 0 or args.max_seconds < 0:
        parser.error("positive workers/batch size and nonnegative limits required")
    if args.stop_on_access_block and args.workers != 1:
        parser.error("--stop-on-access-block requires --workers=1")
    if args.stop_on_access_block:
        if args.cache_only:
            parser.error("--stop-on-access-block cannot be combined with --cache-only")
        if not 1 <= args.canary_max_network_requests <= MAX_LIVE_CANARY_NETWORK_REQUESTS:
            parser.error(
                "--canary-max-network-requests must be between 1 and "
                f"{MAX_LIVE_CANARY_NETWORK_REQUESTS}"
            )
        if args.max_batches != 1:
            parser.error("--stop-on-access-block requires --max-batches=1")
        if args.batch_size > 20:
            parser.error("--stop-on-access-block requires --batch-size<=20")
        if args.interval < 2:
            parser.error("--stop-on-access-block requires --interval>=2 seconds")
        if args.retry_min_seconds < 86400:
            parser.error("--stop-on-access-block requires --retry-min-seconds>=86400")
        args.validated_queue, args.canary_input_hashes = validate_live_canary_inputs(
            args, parser
        )
    args.root.mkdir(parents=True, exist_ok=True)
    with worker_lock(args.root / "worker.lock"):
        return run(args)


def run(args):

    project = Path.cwd().resolve()
    args.root.mkdir(parents=True, exist_ok=True)
    texts_dir = args.root / "texts"
    texts_dir.mkdir(exist_ok=True)
    cache_dir = args.root / "http-cache"
    cache_dir.mkdir(exist_ok=True)

    fallback_caches = [
        p
        for p in (
            Path("data/runtime/final-pipeline/http-cache"),
            Path("data/runtime/final-pipeline-post-final-run-20261117-02/http-cache"),
            Path("data/runtime/supplemental-lyrics-20261117-02/http-cache"),
            Path("data/runtime/supplemental-lyrics-20261118-01/http-cache"),
        )
        if p.is_dir()
    ]

    db_path = args.root / "supplemental-lyrics.sqlite"
    conn = sqlite3.connect(db_path)
    init_db(conn)
    schedule = RetrySchedule(conn, minimum_seconds=args.retry_min_seconds)
    conn.execute("CREATE TABLE IF NOT EXISTS supplemental_freeze_state(last_id INTEGER NOT NULL)")
    if not conn.execute("SELECT count(*) FROM supplemental_freeze_state").fetchone()[0]:
        existing = conn.execute("SELECT COALESCE(MAX(id),0) FROM supplemental_lyric_ledger").fetchone()[0]
        conn.execute("INSERT INTO supplemental_freeze_state VALUES (?)", (existing,))
    conn.commit()

    def freeze_pending():
        last = conn.execute("SELECT last_id FROM supplemental_freeze_state").fetchone()[0]
        end = conn.execute("SELECT COALESCE(MAX(id),0) FROM supplemental_lyric_ledger").fetchone()[0]
        if end > last:
            manifest_path = freeze_batch(conn, args.root, last + 1, end, project=project)
            try:
                verify_frozen_batch(manifest_path, require_complete=True)
            except Exception as exc:
                blocked_dir = args.root / "blocked-freeze"
                blocked_dir.mkdir(parents=True, exist_ok=True)
                blocked_path = blocked_dir / f"ledger-{last + 1:09d}-{end:09d}.json"
                payload = {
                    "schema_version": "supplemental-freeze-block-v1",
                    "ledger_range": [last + 1, end],
                    "freeze_cursor_before": last,
                    "freeze_cursor_after": last,
                    "manifest_path": str(manifest_path.resolve()),
                    "manifest_sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                    "next_batch_blocked": True,
                }
                encoded = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
                if blocked_path.exists():
                    prior = json.loads(blocked_path.read_text(encoding="utf-8"))
                    if prior != payload:
                        raise RuntimeError(f"freeze-block record already exists with different content: {blocked_path}")
                else:
                    temporary = blocked_path.with_suffix(blocked_path.suffix + ".pending")
                    temporary.write_text(encoded, encoding="utf-8")
                    temporary.replace(blocked_path)
                if isinstance(exc, IncompleteFrozenBatchError):
                    raise
                raise RuntimeError(f"frozen batch failed integrity verification; next batch blocked: {exc}") from exc
            with conn:
                conn.execute("UPDATE supplemental_freeze_state SET last_id=?", (end,))

    freeze_pending()

    already_done = {
        row[0]: (row[1], row[2])
        for row in conn.execute("SELECT song_id, validation_status, failure_category FROM supplemental_lyrics")
    }

    queue = (
        args.validated_queue
        if args.stop_on_access_block
        else [json.loads(l) for l in args.queue.read_text(encoding="utf-8").splitlines() if l.strip()]
    )

    # 1. Link matched_canonical_validated and record unresolved_identity_missing_credit
    linked_now = 0
    unresolved_now = 0
    need_strict = any(
        item["state"] in ("matched_canonical_validated", "matched_canonical_needs_validation_or_correction")
        and item["song_id"] not in already_done
        for item in queue
    )
    strict_map = {}
    if need_strict:
        with args.strict_audit.open("r", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    d = json.loads(line)
                    strict_map[d["candidate_id"]] = d

    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    with conn:
        for item in queue:
            sid = item["song_id"]
            if sid in already_done:
                continue
            if item["state"] == "matched_canonical_validated":
                sa = strict_map.get(item["matched_canonical_id"])
                if not sa:
                    continue
                val = sa.get("validation") or {}
                flags = (sa.get("audit") or {}).get("text_quality_flags") or []
                conn.execute(
                    "INSERT OR REPLACE INTO supplemental_lyrics VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        sid,
                        item["state"],
                        item["matched_canonical_id"],
                        sa.get("text_sha256"),
                        None,
                        (sa.get("source_result") or {}).get("source"),
                        "inherited_canonical_strict_passed",
                        None,
                        args.strict_audit_version,
                        (val.get("identity") or {}).get("status"),
                        (val.get("completeness") or {}).get("status"),
                        (val.get("source_text_integrity") or {}).get("status"),
                        None,
                        json.dumps(flags),
                        json.dumps(sa.get("source_result") or {}, ensure_ascii=False),
                        json.dumps(val, ensure_ascii=False),
                        now,
                    ),
                )
                already_done[sid] = ("inherited_canonical_strict_passed", None)
                linked_now += 1
            elif item["state"] == "matched_canonical_needs_validation_or_correction":
                sa = strict_map.get(item["matched_canonical_id"])
                if not sa:
                    continue
                val = sa.get("validation") or {}
                flags = (sa.get("audit") or {}).get("text_quality_flags") or []
                overall = val.get("automated_overall") or "pending_review"
                conn.execute(
                    "INSERT OR REPLACE INTO supplemental_lyrics VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        sid,
                        item["state"],
                        item["matched_canonical_id"],
                        sa.get("text_sha256"),
                        None,
                        (sa.get("source_result") or {}).get("source"),
                        f"inherited_canonical_{overall}",
                        "canonical_needs_validation_or_correction",
                        args.strict_audit_version,
                        (val.get("identity") or {}).get("status"),
                        (val.get("completeness") or {}).get("status"),
                        (val.get("source_text_integrity") or {}).get("status"),
                        None,
                        json.dumps(flags),
                        json.dumps(sa.get("source_result") or {}, ensure_ascii=False),
                        json.dumps(val, ensure_ascii=False),
                        now,
                    ),
                )
                already_done[sid] = (f"inherited_canonical_{overall}", "canonical_needs_validation_or_correction")
                linked_now += 1
            elif item["state"] == "unresolved_identity_missing_credit":
                conn.execute(
                    "INSERT OR REPLACE INTO supplemental_lyrics VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        sid,
                        item["state"],
                        None,
                        None,
                        None,
                        None,
                        "unresolved_identity_missing_credit",
                        "missing_title_or_artist",
                        None,
                        "pending",
                        "pending",
                        "unavailable",
                        None,
                        "[]",
                        "{}",
                        "{}",
                        now,
                    ),
                )
                already_done[sid] = ("unresolved_identity_missing_credit", "missing_title_or_artist")
                unresolved_now += 1

    # 2. Build actionable acquisition list
    actionable_states = {
        "new_requires_acquisition",
        "matched_canonical_needs_validation_or_correction",
        "matched_canonical_missing_text",
        "identity_ambiguous_multiple_canonical",
    }
    todo = []
    deferred = 0
    for item in queue:
        if item["state"] not in actionable_states:
            continue
        sid = item["song_id"]
        if sid in already_done:
            st, fcat = already_done[sid]
            if not (args.retry_rate_limited and fcat == "access_failed_rate_limited"):
                continue
            if not schedule.due(sid, fingerprint(item)):
                deferred += 1
                continue
        todo.append(item)

    # One shared client owns domain pacing, concurrency, cooldowns and cache locks.
    # Its request trace is thread-local, so independent candidates retain evidence.
    todo = fair_retry_order(conn, todo)
    if args.cache_only:
        transport = httpx.MockTransport(lambda req: httpx.Response(503, request=req))
        client = httpx.Client(transport=transport)
    else:
        client = httpx.Client(
            timeout=20,
            follow_redirects=not args.stop_on_access_block,
        )
    http_class = AccessBlockCircuitBreakerHTTP if args.stop_on_access_block else PacedHTTP
    http = http_class(
        cache_dir,
        client,
        cache_sources=fallback_caches,
        cooldown_path=args.cooldown_path,
        interval=args.interval,
        follow_redirects=not args.stop_on_access_block,
        **(
            {"max_network_requests": args.canary_max_network_requests}
            if args.stop_on_access_block
            else {}
        ),
    )

    def process_one(item: dict) -> tuple[dict, dict, str | None, str | None, str | None, dict]:
        sid = item["song_id"]
        dur_ms = item.get("duration_ms")
        meta_res = {"duration_ms": dur_ms} if dur_ms else {}
        payload = {
            "title": item["title"],
            "artist": item["artist_credit"],
            "candidate_id": sid,
            "metadata_resolution": meta_res,
        }
        http.start_trace()
        if isinstance(http, AccessBlockCircuitBreakerHTTP) and http.stopped_after_access_block:
            return (
                item,
                {"status": "deferred_global_access_block", "http_evidence": []},
                None,
                None,
                None,
                {},
            )
        if isinstance(http, AccessBlockCircuitBreakerHTTP) and http.request_cap_reached:
            return (
                item,
                {"status": "deferred_global_request_cap", "http_evidence": []},
                None,
                None,
                None,
                {},
            )
        try:
            result = recover_with_fallback(
                item["title"],
                item["artist_credit"],
                http,
                first_time=True,
                metadata_resolution=meta_res,
            )
        except Exception as exc:
            result = {"status": "access_failed", "source_errors": [f"{type(exc).__name__}: {exc}"]}

        result.setdefault("http_evidence", list(http.trace))
        text = result.pop("text", None)
        sha = None
        text_path = None
        if text:
            sha = sha256_text(text)
            tp = texts_dir / f"{sha}.txt"
            if not tp.exists():
                tp.write_bytes(text.encode("utf-8"))
            text_path = str(tp.resolve())
            result["text_path"] = text_path
            result["text_sha256"] = sha

        assessment = validate_record(payload, result, text, sha, project)
        return item, result, sha, text_path, text, assessment

    total_acquired_session = 0
    new_texts = 0
    http_totals = Counter()
    candidates_examined_session = 0
    deferred_after_access_block = 0
    deferred_after_request_cap = 0
    last_batch_candidates_examined = 0
    last_batch_attempts = 0
    last_batch_deferred = 0
    last_batch_access_block_deferred = 0
    last_batch_request_cap_deferred = 0
    last_batch_elapsed_seconds = 0.0
    last_batch_rate_per_min = 0.0
    passed_before = conn.execute(
        "SELECT count(*) FROM supplemental_lyrics WHERE validation_status='passed'"
    ).fetchone()[0]
    deadline = time.monotonic() + args.max_seconds if args.max_seconds else float("inf")
    batch_num = 0
    t_start = time.monotonic()

    for offset in range(0, len(todo), args.batch_size):
        if time.monotonic() >= deadline:
            break
        if args.max_batches and batch_num >= args.max_batches:
            break
        batch = todo[offset : offset + args.batch_size]
        batch_num += 1
        b_start = time.monotonic()
        results = []
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            futs = [pool.submit(process_one, it) for it in batch]
            for fut in as_completed(futs):
                results.append(fut.result())
        last_batch_candidates_examined = len(batch)
        last_batch_access_block_deferred = sum(
            result.get("status") == "deferred_global_access_block"
            for _, result, _, _, _, _ in results
        )
        last_batch_request_cap_deferred = sum(
            result.get("status") == "deferred_global_request_cap"
            for _, result, _, _, _, _ in results
        )
        last_batch_deferred = (
            last_batch_access_block_deferred + last_batch_request_cap_deferred
        )
        last_batch_attempts = len(results) - last_batch_deferred
        candidates_examined_session += last_batch_candidates_examined
        deferred_after_access_block += last_batch_access_block_deferred
        deferred_after_request_cap += last_batch_request_cap_deferred

        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        with conn:
            for item, result, sha, text_path, _, assessment in results:
                if result.get("status") in {
                    "deferred_global_access_block",
                    "deferred_global_request_cap",
                }:
                    continue
                http_totals.update(http_evidence_counts(result, cache_only=args.cache_only))
                sid = item["song_id"]
                overall = assessment.get("automated_overall") or result.get("status") or "unavailable"
                if result.get("instrumental") or (result.get("source_metadata") or {}).get("instrumental"):
                    overall = "instrumental"
                fcat = None if overall == "passed" else classify_failure(
                    result, assessment, cache_only=args.cache_only and sha is None
                )
                lang = (assessment.get("language_identification") or {}).get("language_code")
                previous = conn.execute(
                    "SELECT text_sha256 FROM supplemental_lyrics WHERE song_id=?", (sid,)
                ).fetchone()
                new_texts += int(sha is not None and (not previous or previous[0] != sha))
                if not (args.cache_only and sha is None):
                    schedule.record(
                        sid, fingerprint(item), fcat,
                        provider_delay=max(http.provider_retry_delays().values(), default=0),
                    )
                # An access failure is an attempt outcome, not a replacement text.
                # Retain earlier text and its validation; the attempt remains in the ledger.
                if sha is not None or not (previous and previous[0]):
                    conn.execute(
                        "INSERT OR REPLACE INTO supplemental_lyrics VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            sid,
                            item["state"],
                            item.get("matched_canonical_id"),
                            sha,
                            text_path,
                            result.get("source"),
                            overall,
                            fcat,
                            None,
                            (assessment.get("identity") or {}).get("status"),
                            (assessment.get("completeness") or {}).get("status"),
                            (assessment.get("source_text_integrity") or {}).get("status"),
                            lang,
                            json.dumps(assessment.get("text_quality_flags") or []),
                            json.dumps(result, ensure_ascii=False),
                            json.dumps(assessment, ensure_ascii=False),
                            now,
                        ),
                    )
                conn.execute(
                    "INSERT INTO supplemental_lyric_ledger (song_id, previous_sha256, new_sha256, reason, recorded_at_utc) VALUES (?,?,?,?,?)",
                    (sid, previous[0] if previous else None, sha, f"batch_{batch_num}:{overall}:{fcat or 'ok'}", now),
                )
                total_acquired_session += 1

        freeze_pending()

        elapsed_b = max(0.01, time.monotonic() - b_start)
        last_batch_elapsed_seconds = elapsed_b
        last_batch_rate_per_min = round(last_batch_attempts / (elapsed_b / 60.0), 1)
        counts = Counter(row[0] for row in conn.execute("SELECT validation_status FROM supplemental_lyrics"))
        fcats = Counter(row[0] for row in conn.execute("SELECT failure_category FROM supplemental_lyrics WHERE failure_category IS NOT NULL"))
        report = {
            "schema_version": "supplemental-lyrics-status-v2",
            "generated_at_utc": now,
            "strict_audit_version": args.strict_audit_version,
            "transport_mode": "cache_only_no_network" if args.cache_only else "network_enabled",
            "network_requests": http_totals["network_requests"],
            "cache_replays": http_totals["cache_replays"],
            "provider_paused_skips": http_totals["provider_paused_skips"],
            "global_circuit_skips": http_totals["global_circuit_skips"],
            "request_cap_skips": http_totals["request_cap_skips"],
            "cache_integrity_errors": http_totals["cache_integrity_errors"],
            "stop_on_access_block": args.stop_on_access_block,
            "request_cap": args.canary_max_network_requests if args.stop_on_access_block else None,
            "request_cap_reached": getattr(http, "request_cap_reached", False),
            "global_access_block": getattr(http, "stop_reason", None),
            "deferred_after_access_block": deferred_after_access_block,
            "deferred_after_request_cap": deferred_after_request_cap,
            "shared_provider_scheduler_path": str(args.cooldown_path.resolve()),
            "linked_canonical_session": linked_now,
            "unresolved_recorded_session": unresolved_now,
            "acquired_session": total_acquired_session,
            "attempts_this_invocation": total_acquired_session,
            "candidates_examined_this_invocation": candidates_examined_session,
            "candidates_examined_this_batch": last_batch_candidates_examined,
            "attempts_this_batch": last_batch_attempts,
            "deferred_after_access_block_this_batch": last_batch_access_block_deferred,
            "deferred_after_request_cap_this_batch": last_batch_request_cap_deferred,
            "last_batch_elapsed_seconds": last_batch_elapsed_seconds,
            "last_batch_rate_per_min": last_batch_rate_per_min,
            "new_texts_this_invocation": new_texts,
            "new_passed_this_invocation": counts.get("passed", 0) - passed_before,
            "deferred_retries": deferred,
            "unresolved_total": sum(n for status, n in counts.items() if status not in (
                "passed", "inherited_canonical_strict_passed", "instrumental"
            )),
            "next_retry_epoch": conn.execute(
                "SELECT MIN(next_at) FROM supplemental_retry_schedule"
            ).fetchone()[0],
            "remaining_actionable": max(0, len(todo) - total_acquired_session),
            "total_processed_in_db": sum(counts.values()),
            "total_in_queue": len(queue),
            "last_batch_num": batch_num,
            "validation_status_counts": dict(counts),
            "failure_category_counts": dict(fcats),
        }
        if args.stop_on_access_block:
            report["canary_input_hashes"] = dict(args.canary_input_hashes)
        (args.root / "acquisition-report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(json.dumps({"batch": batch_num, "processed": sum(counts.values()), "remaining": report["remaining_actionable"], "rate_per_min": report["last_batch_rate_per_min"], "statuses": dict(counts)}), flush=True)
        if getattr(http, "stop_reason", None):
            break

    # Also write final report even if todo was empty
    counts = Counter(row[0] for row in conn.execute("SELECT validation_status FROM supplemental_lyrics"))
    fcats = Counter(row[0] for row in conn.execute("SELECT failure_category FROM supplemental_lyrics WHERE failure_category IS NOT NULL"))
    final_report = {
        "schema_version": "supplemental-lyrics-status-v2",
        "generated_at_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "strict_audit_version": args.strict_audit_version,
        "transport_mode": "cache_only_no_network" if args.cache_only else "network_enabled",
        "network_requests": http_totals["network_requests"],
        "cache_replays": http_totals["cache_replays"],
        "provider_paused_skips": http_totals["provider_paused_skips"],
        "global_circuit_skips": http_totals["global_circuit_skips"],
        "request_cap_skips": http_totals["request_cap_skips"],
        "cache_integrity_errors": http_totals["cache_integrity_errors"],
        "stop_on_access_block": args.stop_on_access_block,
        "request_cap": args.canary_max_network_requests if args.stop_on_access_block else None,
        "request_cap_reached": getattr(http, "request_cap_reached", False),
        "global_access_block": getattr(http, "stop_reason", None),
        "deferred_after_access_block": deferred_after_access_block,
        "deferred_after_request_cap": deferred_after_request_cap,
        "shared_provider_scheduler_path": str(args.cooldown_path.resolve()),
        "linked_canonical_session": linked_now,
        "unresolved_recorded_session": unresolved_now,
        "acquired_session": total_acquired_session,
        "attempts_this_invocation": total_acquired_session,
        "candidates_examined_this_invocation": candidates_examined_session,
        "candidates_examined_this_batch": last_batch_candidates_examined,
        "attempts_this_batch": last_batch_attempts,
        "deferred_after_access_block_this_batch": last_batch_access_block_deferred,
        "deferred_after_request_cap_this_batch": last_batch_request_cap_deferred,
        "last_batch_elapsed_seconds": last_batch_elapsed_seconds,
        "last_batch_rate_per_min": last_batch_rate_per_min,
        "new_texts_this_invocation": new_texts,
        "new_passed_this_invocation": counts.get("passed", 0) - passed_before,
        "deferred_retries": deferred,
        "unresolved_total": sum(n for status, n in counts.items() if status not in (
            "passed", "inherited_canonical_strict_passed", "instrumental"
        )),
        "next_retry_epoch": conn.execute(
            "SELECT MIN(next_at) FROM supplemental_retry_schedule"
        ).fetchone()[0],
        "remaining_actionable": max(0, len(todo) - total_acquired_session),
        "total_processed_in_db": sum(counts.values()),
        "total_in_queue": len(queue),
        "validation_status_counts": dict(counts),
        "failure_category_counts": dict(fcats),
    }
    if args.stop_on_access_block:
        final_report["canary_input_hashes"] = dict(args.canary_input_hashes)
    (args.root / "acquisition-report.json").write_text(
        json.dumps(final_report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    client.close()
    conn.close()
    print(json.dumps(final_report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
