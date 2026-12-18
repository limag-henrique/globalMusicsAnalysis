"""Persistent unique-recording cap, separate from country/year position quotas."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Collection, Hashable, Iterable
from dataclasses import dataclass, field
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from chart_observatory.db.models.lyrics_batch import (
    LyricVertexEvaluationReceipt,
    LyricVertexEvaluationReceiptBinding,
    LyricVertexEvaluationReservation,
)
from chart_observatory.lyrics.classification_queue import classification_queue_lock

MAX_UNIQUE_VERTEX_EVALUATIONS = 150_000
_RESERVATION_SOURCES = frozenset({"batch", "batch_submit", "synchronous"})
_RECEIPT_SOURCES = frozenset({"batch_submit", "synchronous"})
_RECEIPT_VERSION = "lyric-vertex-reservation-v4"
_RECEIPT_ISSUER = object()
_RESERVATION_SELECTION_ISSUER = object()
_RESERVATION_SESSION_TOKEN_KEY = "lyric_vertex_reservation_session_token"


class InvalidEvaluationReservationReceipt(ValueError):
    """Raised when a provider dispatch lacks an intact, ledger-backed receipt."""


@dataclass(frozen=True, slots=True)
class EvaluationReservationBinding:
    canonical_track_id: UUID
    text_sha256: str


@dataclass(frozen=True, slots=True)
class EvaluationReservationReceipt:
    """Proof loaded from a durable record bound to each UUID and lyric-text hash."""

    receipt_id: UUID
    source_kind: str
    subject_id: str
    ledger_dialect: str
    reserved_count_at_selection: int
    bindings: tuple[EvaluationReservationBinding, ...]
    artifact_uri: str | None
    artifact_sha256: str | None
    receipt_sha256: str
    _issuer: object = field(repr=False, compare=False)

    @property
    def canonical_track_ids(self) -> tuple[UUID, ...]:
        return tuple(binding.canonical_track_id for binding in self.bindings)

    def is_intact(self) -> bool:
        return (
            self._issuer is _RECEIPT_ISSUER
            and self.receipt_sha256
            == _reservation_receipt_sha256(
                self.source_kind,
                self.subject_id,
                self.ledger_dialect,
                self.reserved_count_at_selection,
                self.bindings,
                self.artifact_uri,
                self.artifact_sha256,
                self.receipt_id,
            )
        )


def _reservation_receipt_sha256(
    source_kind: str,
    subject_id: str,
    ledger_dialect: str,
    reserved_count_at_selection: int,
    bindings: tuple[EvaluationReservationBinding, ...],
    artifact_uri: str | None,
    artifact_sha256: str | None,
    receipt_id: UUID,
) -> str:
    payload = {
        "version": _RECEIPT_VERSION,
        "source_kind": source_kind,
        "subject_id": subject_id,
        "ledger_dialect": ledger_dialect,
        "reserved_count_at_selection": reserved_count_at_selection,
        "artifact_uri": artifact_uri,
        "artifact_sha256": artifact_sha256,
        "receipt_id": str(receipt_id),
        "bindings": [
            [str(binding.canonical_track_id), binding.text_sha256] for binding in bindings
        ],
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _reservation_session_token(session: Session) -> UUID:
    """Return a stable, unguessable token tied to this SQLAlchemy session object."""
    token = session.info.get(_RESERVATION_SESSION_TOKEN_KEY)
    if token is None:
        token = uuid4()
        session.info[_RESERVATION_SESSION_TOKEN_KEY] = token
    return token


def issue_evaluation_reservation_receipt(
    session: Session,
    *,
    recording_text_hashes: dict[UUID, str],
    source_kind: str,
    subject_id: str,
    reservation_selection: EvaluationCandidateSelection[object],
    artifact_uri: str | None = None,
    artifact_sha256: str | None = None,
) -> EvaluationReservationReceipt:
    """Commit and verify an exact UUID/text set before issuing a dispatch receipt."""
    if source_kind not in _RECEIPT_SOURCES:
        raise InvalidEvaluationReservationReceipt("invalid reservation receipt source")
    if not isinstance(subject_id, str) or not subject_id.strip():
        raise InvalidEvaluationReservationReceipt("reservation receipt subject is required")
    if (
        not isinstance(reservation_selection, EvaluationCandidateSelection)
        or reservation_selection._reservation_issuer is not _RESERVATION_SELECTION_ISSUER
        or reservation_selection._reservation_session_token != _reservation_session_token(session)
        or not 1 <= reservation_selection.reserved_count <= MAX_UNIQUE_VERTEX_EVALUATIONS
        or reservation_selection.reserved_count < len(recording_text_hashes)
    ):
        raise InvalidEvaluationReservationReceipt(
            "receipt requires a capped durable reservation selection from this session"
        )
    ledger_dialect = session.get_bind().dialect.name
    if not isinstance(ledger_dialect, str) or not ledger_dialect:
        raise InvalidEvaluationReservationReceipt("reservation ledger dialect is unavailable")
    if not isinstance(recording_text_hashes, dict) or not recording_text_hashes:
        raise InvalidEvaluationReservationReceipt("reservation receipt bindings are required")
    if artifact_uri is not None and (not isinstance(artifact_uri, str) or not artifact_uri):
        raise InvalidEvaluationReservationReceipt("reservation receipt artifact URI is invalid")
    if artifact_sha256 is not None and (
        not isinstance(artifact_sha256, str)
        or len(artifact_sha256) != 64
        or any(character not in "0123456789abcdef" for character in artifact_sha256)
    ):
        raise InvalidEvaluationReservationReceipt("reservation receipt artifact hash is invalid")
    if (artifact_uri is None) != (artifact_sha256 is None):
        raise InvalidEvaluationReservationReceipt(
            "reservation receipt artifact URI and hash must be supplied together"
        )
    if len(recording_text_hashes) > MAX_UNIQUE_VERTEX_EVALUATIONS:
        raise InvalidEvaluationReservationReceipt("reservation receipt exceeds the project cap")
    if any(
        not isinstance(recording_id, UUID)
        or not isinstance(text_hash, str)
        or len(text_hash) != 64
        or any(character not in "0123456789abcdef" for character in text_hash)
        for recording_id, text_hash in recording_text_hashes.items()
    ):
        raise InvalidEvaluationReservationReceipt("reservation receipt identity/hash is invalid")

    bindings = tuple(
        EvaluationReservationBinding(recording_id, text_hash)
        for recording_id, text_hash in sorted(
            recording_text_hashes.items(), key=lambda entry: str(entry[0])
        )
    )
    if not {
        binding.canonical_track_id for binding in bindings
    } <= set(reservation_selection.recording_ids):
        raise InvalidEvaluationReservationReceipt(
            "receipt UUIDs are outside the durable reservation selection"
        )
    # Bind the exact request to durable reservations before a caller can dispatch.
    session.flush()
    requested_ids = {binding.canonical_track_id for binding in bindings}
    durable_ids = _load_reserved_subset(session, requested_ids)
    if not {binding.canonical_track_id for binding in bindings} <= durable_ids:
        raise InvalidEvaluationReservationReceipt(
            "one or more canonical recordings are not durably reserved"
        )

    receipt_id = uuid4()
    receipt_sha256 = _reservation_receipt_sha256(
        source_kind,
        subject_id,
        ledger_dialect,
        reservation_selection.reserved_count,
        bindings,
        artifact_uri,
        artifact_sha256,
        receipt_id,
    )
    session.add(
        LyricVertexEvaluationReceipt(
            id=receipt_id,
            source_kind=source_kind,
            subject_id=subject_id,
            ledger_dialect=ledger_dialect,
            reserved_count_at_selection=reservation_selection.reserved_count,
            artifact_uri=artifact_uri,
            artifact_sha256=artifact_sha256,
            receipt_sha256=receipt_sha256,
        )
    )
    session.add_all(
        LyricVertexEvaluationReceiptBinding(
            receipt_id=receipt_id,
            canonical_track_id=binding.canonical_track_id,
            text_sha256=binding.text_sha256,
        )
        for binding in bindings
    )
    session.flush()
    session.commit()

    # Read the committed rows back so dispatch never relies on an in-memory-only proof.
    session.expire_all()
    durable_receipt = load_evaluation_reservation_receipt(session, receipt_id)
    if durable_receipt.bindings != bindings:
        raise InvalidEvaluationReservationReceipt(
            "durable receipt bindings differ from the requested UUID/text set"
        )
    return durable_receipt


def load_evaluation_reservation_receipt(
    session: Session, receipt_id: UUID
) -> EvaluationReservationReceipt:
    """Load and verify a persisted receipt, including its reservation and text hashes."""
    if not isinstance(receipt_id, UUID):
        raise InvalidEvaluationReservationReceipt("receipt id must be a UUID")
    row = session.get(LyricVertexEvaluationReceipt, receipt_id)
    if row is None:
        raise InvalidEvaluationReservationReceipt("durable reservation receipt was not found")
    binding_rows = session.scalars(
        select(LyricVertexEvaluationReceiptBinding)
        .where(LyricVertexEvaluationReceiptBinding.receipt_id == receipt_id)
        .order_by(LyricVertexEvaluationReceiptBinding.canonical_track_id)
    ).all()
    bindings = tuple(
        EvaluationReservationBinding(item.canonical_track_id, item.text_sha256)
        for item in binding_rows
    )
    if (
        not bindings
        or len(bindings) > MAX_UNIQUE_VERTEX_EVALUATIONS
        or not 1 <= row.reserved_count_at_selection <= MAX_UNIQUE_VERTEX_EVALUATIONS
        or row.reserved_count_at_selection < len(bindings)
        or any(
            len(binding.text_sha256) != 64
            or any(character not in "0123456789abcdef" for character in binding.text_sha256)
            for binding in bindings
        )
    ):
        raise InvalidEvaluationReservationReceipt("durable receipt bindings are invalid")
    if row.ledger_dialect != session.get_bind().dialect.name:
        raise InvalidEvaluationReservationReceipt("receipt ledger dialect changed")
    requested_ids = {binding.canonical_track_id for binding in bindings}
    durable_ids = _load_reserved_subset(session, requested_ids)
    if not {binding.canonical_track_id for binding in bindings} <= durable_ids:
        raise InvalidEvaluationReservationReceipt("receipt references an unreserved recording")
    expected_hash = _reservation_receipt_sha256(
        row.source_kind,
        row.subject_id,
        row.ledger_dialect,
        row.reserved_count_at_selection,
        bindings,
        row.artifact_uri,
        row.artifact_sha256,
        receipt_id,
    )
    if row.receipt_sha256 != expected_hash:
        raise InvalidEvaluationReservationReceipt("durable receipt hash does not match its rows")
    return EvaluationReservationReceipt(
        receipt_id=receipt_id,
        source_kind=row.source_kind,
        subject_id=row.subject_id,
        ledger_dialect=row.ledger_dialect,
        reserved_count_at_selection=row.reserved_count_at_selection,
        bindings=bindings,
        artifact_uri=row.artifact_uri,
        artifact_sha256=row.artifact_sha256,
        receipt_sha256=row.receipt_sha256,
        _issuer=_RECEIPT_ISSUER,
    )


def require_evaluation_reservation_receipt(
    receipt: EvaluationReservationReceipt | None,
    *,
    source_kind: str,
    subject_id: str,
    canonical_track_id: UUID | None = None,
    text_sha256: str | None = None,
    expected_recording_text_hashes: dict[UUID, str] | None = None,
    expected_artifact_uri: str | None = None,
    expected_artifact_sha256: str | None = None,
    require_postgresql: bool = False,
) -> EvaluationReservationReceipt:
    """Check receipt origin, integrity, and exact dispatch UUID/text bindings."""
    if (
        not isinstance(receipt, EvaluationReservationReceipt)
        or not receipt.is_intact()
        or receipt.source_kind != source_kind
        or receipt.subject_id != subject_id
    ):
        raise InvalidEvaluationReservationReceipt(
            "provider dispatch requires an intact shared-ledger reservation receipt"
        )
    if require_postgresql and receipt.ledger_dialect != "postgresql":
        raise InvalidEvaluationReservationReceipt(
            "provider dispatch requires a receipt from the shared PostgreSQL ledger"
        )
    ids = receipt.canonical_track_ids
    if not ids or len(ids) > MAX_UNIQUE_VERTEX_EVALUATIONS or len(set(ids)) != len(ids):
        raise InvalidEvaluationReservationReceipt("receipt UUID set is invalid")
    if canonical_track_id is not None:
        matching = [
            binding
            for binding in receipt.bindings
            if binding.canonical_track_id == canonical_track_id
        ]
        if len(matching) != 1 or (
            text_sha256 is not None and matching[0].text_sha256 != text_sha256
        ):
            raise InvalidEvaluationReservationReceipt(
                "receipt does not bind this canonical recording and exact lyric text"
            )
    if expected_recording_text_hashes is not None:
        expected = tuple(
            EvaluationReservationBinding(recording_id, text_hash)
            for recording_id, text_hash in sorted(
                expected_recording_text_hashes.items(), key=lambda entry: str(entry[0])
            )
        )
        if receipt.bindings != expected:
            raise InvalidEvaluationReservationReceipt(
                "receipt UUID/text bindings differ from the submitted run"
            )
    if (expected_artifact_uri, expected_artifact_sha256) != (
        receipt.artifact_uri,
        receipt.artifact_sha256,
    ):
        raise InvalidEvaluationReservationReceipt(
            "receipt artifact binding differs from the submitted run"
        )
    return receipt


class EvaluationCapExceeded(RuntimeError):
    """Raised when no additional unique recording can be reserved for Vertex."""

    def __init__(self, *, reserved_count: int, maximum: int = MAX_UNIQUE_VERTEX_EVALUATIONS):
        self.reserved_count = reserved_count
        self.maximum = maximum
        super().__init__(
            "unique Vertex evaluation cap reached "
            f"({reserved_count}/{maximum}); no additional recording can be reserved"
        )


@dataclass(frozen=True, slots=True)
class EvaluationCandidateSelection[T]:
    candidates: tuple[T, ...]
    cap_reached: bool
    skipped_due_to_cap: int
    skipped_duplicates: int
    reserved_count: int
    recording_ids: tuple[Hashable, ...] = ()
    _reservation_issuer: object | None = field(default=None, repr=False, compare=False)
    _reservation_session_token: UUID | None = field(default=None, repr=False, compare=False)


def select_unique_evaluation_candidates[T, RecordingId: Hashable](
    candidates: Iterable[T],
    *,
    recording_id: Callable[[T], RecordingId],
    already_reserved_recording_ids: Collection[RecordingId],
    requested_limit: int | None,
    max_evaluations: int = MAX_UNIQUE_VERTEX_EVALUATIONS,
) -> EvaluationCandidateSelection[T]:
    """Keep one request per recording and never reserve beyond the project cap.

    Existing recording IDs remain eligible for retries/replays, but they do not
    consume another unique-evaluation slot. ``max_evaluations`` may lower the
    project limit for a bounded run or a test, but can never raise it.
    """
    if (
        type(max_evaluations) is not int
        or not 1 <= max_evaluations <= MAX_UNIQUE_VERTEX_EVALUATIONS
    ):
        raise ValueError(f"max_evaluations must be between 1 and {MAX_UNIQUE_VERTEX_EVALUATIONS}")
    if requested_limit is not None and (
        type(requested_limit) is not int
        or not 1 <= requested_limit <= MAX_UNIQUE_VERTEX_EVALUATIONS
    ):
        raise ValueError(f"requested limit must be between 1 and {MAX_UNIQUE_VERTEX_EVALUATIONS}")

    limit = requested_limit if requested_limit is not None else max_evaluations
    seen_in_batch: set[RecordingId] = set()
    new_recordings: set[RecordingId] = set()
    selected: list[T] = []
    selected_recording_ids: list[RecordingId] = []
    cap_reached = False
    skipped_due_to_cap = 0
    skipped_duplicates = 0

    for candidate in candidates:
        if len(selected) >= limit:
            break
        identifier = recording_id(candidate)
        if identifier in seen_in_batch:
            skipped_duplicates += 1
            continue
        seen_in_batch.add(identifier)
        if identifier not in already_reserved_recording_ids and identifier not in new_recordings:
            if len(already_reserved_recording_ids) + len(new_recordings) >= max_evaluations:
                cap_reached = True
                skipped_due_to_cap += 1
                continue
            new_recordings.add(identifier)
        selected.append(candidate)
        selected_recording_ids.append(identifier)

    reserved_count = len(already_reserved_recording_ids) + len(new_recordings)
    return EvaluationCandidateSelection(
        tuple(selected),
        cap_reached,
        skipped_due_to_cap,
        skipped_duplicates,
        reserved_count,
        tuple(selected_recording_ids),
    )


def load_reserved_recording_ids(session: Session) -> set[UUID]:
    """Read the durable ledger; migration 0016 backfills older paid evaluations."""
    return set(
        session.scalars(select(LyricVertexEvaluationReservation.canonical_track_id)).yield_per(
            10_000
        )
    )


def _load_reserved_subset(session: Session, recording_ids: Collection[UUID]) -> set[UUID]:
    """Check receipt IDs in bounded queries instead of rescanning the full cap ledger."""
    requested = tuple(recording_ids)
    found: set[UUID] = set()
    for offset in range(0, len(requested), 10_000):
        chunk = requested[offset : offset + 10_000]
        found.update(
            session.scalars(
                select(LyricVertexEvaluationReservation.canonical_track_id).where(
                    LyricVertexEvaluationReservation.canonical_track_id.in_(chunk)
                )
            )
        )
    return found


def reserve_evaluation_candidates[T, RecordingId: Hashable](
    session: Session,
    candidates: Iterable[T],
    *,
    recording_id: Callable[[T], RecordingId],
    requested_limit: int | None,
    source_kind: str,
    max_evaluations: int = MAX_UNIQUE_VERTEX_EVALUATIONS,
    commit: bool = False,
) -> EvaluationCandidateSelection[T]:
    """Select and durably reserve unique recordings before any Vertex request.

    The shared PostgreSQL queue advisory lock spans counting and reservation. The
    primary key on the ledger independently rejects duplicate claims. A caller
    may commit the reservation before network work, or include it atomically in
    its own preparation transaction.
    """
    if source_kind not in _RESERVATION_SOURCES:
        raise ValueError("invalid Vertex evaluation reservation source")
    with classification_queue_lock(session):
        reserved = load_reserved_recording_ids(session)
        selection = select_unique_evaluation_candidates(
            candidates,
            recording_id=recording_id,
            already_reserved_recording_ids=reserved,
            requested_limit=requested_limit,
            max_evaluations=max_evaluations,
        )
        if len(reserved) > max_evaluations:
            raise EvaluationCapExceeded(reserved_count=len(reserved), maximum=max_evaluations)
        for candidate in selection.candidates:
            identifier = recording_id(candidate)
            if identifier not in reserved:
                session.add(
                    LyricVertexEvaluationReservation(
                        canonical_track_id=identifier,
                        source_kind=source_kind,
                    )
                )
                reserved.add(identifier)
        session.flush()
        if commit:
            session.commit()
        return EvaluationCandidateSelection(
            candidates=selection.candidates,
            cap_reached=selection.cap_reached,
            skipped_due_to_cap=selection.skipped_due_to_cap,
            skipped_duplicates=selection.skipped_duplicates,
            reserved_count=selection.reserved_count,
            recording_ids=selection.recording_ids,
            _reservation_issuer=_RESERVATION_SELECTION_ISSUER,
            _reservation_session_token=_reservation_session_token(session),
        )
