"""Shared M2 bounded retry, fast-fail, repaired-metadata, and skip-log helpers."""

from __future__ import annotations

import csv
import errno
import os
import time
from collections.abc import Callable, Iterable
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

SKIPPED_TRACK_FIELDS = (
    "spotify_id",
    "title",
    "artist",
    "stage",
    "attempts",
    "reason",
    "timestamp_utc",
)
MAX_RETRIES = 2
DEFAULT_COOLDOWN_ABORT_THRESHOLD_S = 5.0


@contextmanager
def _skip_log_lock(runtime_dir: Path):
    runtime_dir.mkdir(parents=True, exist_ok=True)
    lock_path = runtime_dir / "skipped-tracks.csv.lock"
    stream = lock_path.open("a+b")
    try:
        if os.name == "nt":
            import msvcrt

            busy_errors = {
                errno.EACCES,
                errno.EAGAIN,
                getattr(errno, "EDEADLK", -1),
                getattr(errno, "EDEADLOCK", -1),
            }
            while True:
                stream.seek(0)
                try:
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError as exc:
                    if exc.errno not in busy_errors:
                        raise
                    time.sleep(0.01)
        else:
            import fcntl

            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == "nt":
                import msvcrt

                stream.seek(0)
                try:
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
            else:
                import fcntl

                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
    finally:
        stream.close()


def _read_skipped_tracks_unlocked(csv_path: Path) -> list[dict[str, str]]:
    if not csv_path.is_file():
        return []
    with csv_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise ValueError(f"skipped-tracks.csv missing header: {csv_path}")
        missing = set(SKIPPED_TRACK_FIELDS) - set(reader.fieldnames)
        if missing:
            raise ValueError(f"skipped-tracks.csv missing columns: {sorted(missing)}")
        rows: list[dict[str, str]] = []
        for idx, row in enumerate(reader, start=2):
            if None in row or any(row.get(col) is None for col in SKIPPED_TRACK_FIELDS):
                raise ValueError(f"Malformed skipped-tracks.csv row {idx}")
            rows.append({col: str(row[col]) for col in SKIPPED_TRACK_FIELDS})
        return rows


def load_skipped_tracks(runtime_dir: Path) -> list[dict[str, str]]:
    """Read skipped-tracks.csv safely, preserving empty title/artist on M1 rows."""
    csv_path = runtime_dir / "skipped-tracks.csv"
    with _skip_log_lock(runtime_dir):
        return _read_skipped_tracks_unlocked(csv_path)


def load_skipped_ids(
    runtime_dir: Path,
    *,
    stages: set[str] | None = None,
) -> set[str]:
    """Return spotify_ids recorded in skipped-tracks.csv (optionally filtered by stage)."""
    rows = load_skipped_tracks(runtime_dir)
    out: set[str] = set()
    for row in rows:
        sid = row["spotify_id"].strip()
        if not sid:
            continue
        if stages is not None and row["stage"].strip() not in stages:
            continue
        out.add(sid)
    return out


def _validate_entry(
    *,
    spotify_id: str,
    title: str | None,
    artist: str | None,
    stage: str,
    attempts: int,
    reason: str,
    timestamp_utc: str | None = None,
) -> dict[str, str]:
    sid = str(spotify_id or "").strip()
    if not sid:
        raise ValueError("spotify_id must be non-empty")
    stage_clean = str(stage or "").strip()
    if not stage_clean:
        raise ValueError("stage must be non-empty")
    reason_clean = str(reason or "").strip()
    if not reason_clean:
        raise ValueError("reason must be non-empty")
    if isinstance(attempts, bool):
        raise ValueError("attempts must be an integer between 1 and 2")
    attempts_int = int(attempts)
    if not (1 <= attempts_int <= MAX_RETRIES):
        raise ValueError(f"attempts={attempts_int} must be in 1..{MAX_RETRIES}")
    ts = (timestamp_utc or datetime.now(UTC).isoformat()).strip()
    parsed_ts = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    if parsed_ts.tzinfo is None:
        raise ValueError("timestamp_utc must be timezone-aware")
    return {
        "spotify_id": sid,
        "title": "" if title is None else str(title),
        "artist": "" if artist is None else str(artist),
        "stage": stage_clean,
        "attempts": str(attempts_int),
        "reason": reason_clean,
        "timestamp_utc": ts,
    }


def append_skipped_tracks(runtime_dir: Path, entries: Iterable[dict[str, Any]]) -> Path:
    """Atomically append deduplicated (spotify_id, stage) rows to skipped-tracks.csv."""
    prepared = [
        _validate_entry(
            spotify_id=entry["spotify_id"],
            title=entry.get("title", ""),
            artist=entry.get("artist", ""),
            stage=entry["stage"],
            attempts=entry["attempts"],
            reason=entry["reason"],
            timestamp_utc=entry.get("timestamp_utc"),
        )
        for entry in entries
    ]
    csv_path = runtime_dir / "skipped-tracks.csv"
    with _skip_log_lock(runtime_dir):
        existing_rows = _read_skipped_tracks_unlocked(csv_path)
        seen = {(row["spotify_id"], row["stage"]) for row in existing_rows}
        changed = not csv_path.is_file()
        for row in prepared:
            key = (row["spotify_id"], row["stage"])
            if key not in seen:
                seen.add(key)
                existing_rows.append(row)
                changed = True
        if changed:
            tmp_path = runtime_dir / "skipped-tracks.csv.part"
            with tmp_path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=list(SKIPPED_TRACK_FIELDS))
                writer.writeheader()
                writer.writerows(existing_rows)
            tmp_path.replace(csv_path)
    return csv_path


def append_skipped_track(
    runtime_dir: Path,
    *,
    spotify_id: str,
    title: str,
    artist: str,
    stage: str,
    attempts: int,
    reason: str,
) -> Path:
    """Atomically append one skipped track to skipped-tracks.csv, deduplicating (spotify_id, stage)."""
    return append_skipped_tracks(
        runtime_dir,
        [
            {
                "spotify_id": spotify_id,
                "title": title,
                "artist": artist,
                "stage": stage,
                "attempts": attempts,
                "reason": reason,
            }
        ],
    )


def load_repaired_metadata(runtime_dir: Path) -> dict[str, tuple[str, str]]:
    """Load authoritative repaired (title, artist) overrides from kaggle-repaired-lyric-queue.csv."""
    repaired_path = runtime_dir / "kaggle-repaired-lyric-queue.csv"
    if not repaired_path.is_file():
        return {}
    out: dict[str, tuple[str, str]] = {}
    with repaired_path.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            sid = (row.get("spotify_id") or "").strip()
            title = (row.get("title") or "").strip()
            artist = (row.get("artist") or "").strip()
            if sid and title and artist:
                out[sid] = (title, artist)
    return out


def run_with_bounded_retries(
    fn: Callable[[int], dict[str, Any]],
    *,
    max_retries: int = MAX_RETRIES,
    retry_delay_s: float = 1.0,
    cooldown_abort_threshold_s: float = DEFAULT_COOLDOWN_ABORT_THRESHOLD_S,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> tuple[bool, int, str, dict[str, Any]]:
    """Run an acquisition/verification step up to max_retries (1..2) with cooldown fast-fail.

    ``fn(attempt)`` should return a dict with:
      - ``ok``: bool
      - ``reason``: str (on failure)
      - ``retry_after_seconds``: float (optional cooldown delay)
      - ``retryable``: bool (optional; defaults to True unless set False for definitive misses)
    """
    if isinstance(max_retries, bool) or not (1 <= int(max_retries) <= MAX_RETRIES):
        raise ValueError(f"max_retries must be 1 or {MAX_RETRIES}")
    max_retries = int(max_retries)
    last_reason = "unresolved"
    last_outcome: dict[str, Any] = {}
    for attempt in range(1, max_retries + 1):
        try:
            outcome = fn(attempt)
        except (httpx.HTTPError, ValueError, RuntimeError) as exc:
            last_reason = type(exc).__name__
            last_outcome = {"ok": False, "reason": last_reason, "retryable": True}
            if attempt < max_retries:
                if retry_delay_s > 0:
                    sleep_fn(retry_delay_s)
                continue
            return False, attempt, last_reason, last_outcome

        last_outcome = outcome if isinstance(outcome, dict) else {"ok": bool(outcome)}
        if last_outcome.get("ok"):
            return True, attempt, "ok", last_outcome

        retry_after = float(last_outcome.get("retry_after_seconds", 0.0) or 0.0)
        last_reason = str(last_outcome.get("reason") or "unresolved")
        if retry_after > cooldown_abort_threshold_s:
            reason = (
                last_reason
                if last_reason.startswith("cooldown")
                else f"cooldown_exceeded:{int(retry_after)}s"
            )
            return False, attempt, reason, last_outcome

        if not last_outcome.get("retryable", True):
            return False, attempt, last_reason, last_outcome

        if attempt < max_retries:
            wait = min(max(0.0, retry_after), cooldown_abort_threshold_s) if retry_after > 0 else retry_delay_s
            if wait > 0:
                sleep_fn(wait)

    return False, max_retries, last_reason, last_outcome
