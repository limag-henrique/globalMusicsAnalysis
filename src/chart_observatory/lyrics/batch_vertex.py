"""Finite Vertex AI Gemini batch adapter using ADC only."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from google.genai import types

from chart_observatory.db.models.lyrics_batch import LyricClassificationBatchRun
from chart_observatory.lyrics.batch_contract import BatchRunState
from chart_observatory.lyrics.evaluation_cap import (
    EvaluationReservationReceipt,
    require_evaluation_reservation_receipt,
)


class StaticApiKeyConfigured(RuntimeError):
    """Raised when a static Gemini key could override the required ADC path."""


class AmbiguousBatchSubmission(RuntimeError):
    """Raised when a lost create response cannot be reconciled uniquely."""


class BatchSubmissionUnknown(RuntimeError):
    """Raised when submission outcome is unknown and must not be retried blindly."""


_BATCH_DISPATCH_ISSUER = object()


@dataclass(frozen=True, slots=True)
class VerifiedBatchDispatch:
    """Service-issued proof binding a verified frozen source to exact lyric hashes."""

    run_id: UUID
    artifact_uri: str
    artifact_sha256: str
    source_generation: int
    request_count: int
    recording_text_hashes: tuple[tuple[UUID, str], ...]
    _issuer: object

    def is_intact(self) -> bool:
        return self._issuer is _BATCH_DISPATCH_ISSUER


def _issue_verified_batch_dispatch(
    run: LyricClassificationBatchRun,
    *,
    verified_source: Any,
    recording_text_hashes: dict[UUID, str],
) -> VerifiedBatchDispatch:
    """Issue a short-lived dispatch capability after service-side source verification."""
    if (
        not run.source_uri
        or not run.source_sha256
        or run.source_generation is None
        or run.request_count < 1
        or verified_source.uri != run.source_uri
        or verified_source.sha256 != run.source_sha256
        or verified_source.generation != run.source_generation
        or len(recording_text_hashes) != run.request_count
        or len(recording_text_hashes) > 150_000
        or any(
            not isinstance(recording_id, UUID)
            or not isinstance(text_hash, str)
            or len(text_hash) != 64
            or any(character not in "0123456789abcdef" for character in text_hash)
            for recording_id, text_hash in recording_text_hashes.items()
        )
    ):
        raise ValueError("verified batch source does not match its exact run bindings")
    return VerifiedBatchDispatch(
        run_id=run.id,
        artifact_uri=run.source_uri,
        artifact_sha256=run.source_sha256,
        source_generation=run.source_generation,
        request_count=run.request_count,
        recording_text_hashes=tuple(
            sorted(recording_text_hashes.items(), key=lambda binding: str(binding[0]))
        ),
        _issuer=_BATCH_DISPATCH_ISSUER,
    )


@dataclass(frozen=True, slots=True)
class VertexBatchJob:
    name: str
    display_name: str
    model: str
    state: BatchRunState
    source_uri: str
    output_prefix: str
    successful_count: int | None
    failed_count: int | None
    provider_error: str | None


def assert_adc_only_environment() -> None:
    configured = [name for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY") if os.getenv(name)]
    if configured:
        raise StaticApiKeyConfigured(
            "static Gemini API keys are forbidden; remove " + ", ".join(configured)
        )


class VertexBatchAdapter:
    """Submit once, recover by opaque display name, and inspect without side effects."""

    def __init__(self, project_id: str, location: str, client: Any | None = None) -> None:
        assert_adc_only_environment()
        if not project_id.strip():
            raise ValueError("Google Cloud project is required")
        if location != "global":
            raise ValueError("Gemini lyric batches require the global endpoint")
        if client is None:
            raise RuntimeError(
                "Vertex AI is retired. Run scripts/classify_imported_lyrics_local.py "
                "to classify the imported catalog with local Qwen."
            )
        self._client = client

    def submit(
        self,
        run: LyricClassificationBatchRun,
        *,
        reservation_receipt: EvaluationReservationReceipt | None = None,
        dispatch_authorization: VerifiedBatchDispatch | None = None,
    ) -> VertexBatchJob:
        if run.model_id != "gemini-3.8-flash" or run.location != "global":
            raise ValueError("batch run model/location contract is invalid")
        if (
            not isinstance(dispatch_authorization, VerifiedBatchDispatch)
            or not dispatch_authorization.is_intact()
            or dispatch_authorization.run_id != run.id
            or dispatch_authorization.artifact_uri != run.source_uri
            or dispatch_authorization.artifact_sha256 != run.source_sha256
            or dispatch_authorization.source_generation != run.source_generation
            or dispatch_authorization.request_count != run.request_count
        ):
            raise ValueError("batch dispatch requires service-verified source bindings")
        expected_recording_text_hashes = dict(dispatch_authorization.recording_text_hashes)
        if len(expected_recording_text_hashes) != run.request_count:
            raise ValueError("verified source contains a duplicate or incomplete UUID set")
        require_evaluation_reservation_receipt(
            reservation_receipt,
            source_kind="batch_submit",
            subject_id=str(run.id),
            expected_recording_text_hashes=expected_recording_text_hashes,
            expected_artifact_uri=run.source_uri,
            expected_artifact_sha256=run.source_sha256,
            require_postgresql=True,
        )
        if run.provider_job_name:
            return self.get_for_run(run)
        if not run.source_uri or not run.output_uri_prefix:
            raise ValueError("uploaded source and output prefix are required")
        if not run.source_uri.startswith("gs://") or not run.output_uri_prefix.startswith("gs://"):
            raise ValueError("batch source and destination must be private GCS URIs")
        display_name = f"lyrics-batch-{run.id}"
        try:
            existing = self.find_unique(display_name)
        except AmbiguousBatchSubmission:
            raise
        except Exception as exc:
            raise BatchSubmissionUnknown(
                f"pre-submit reconciliation failed ({type(exc).__name__}); not submitted"
            ) from exc
        if existing is not None:
            return _assert_job_matches_run(existing, run)
        try:
            raw = self._client.batches.create(
                model="gemini-3.8-flash",
                src=run.source_uri,
                config=types.CreateBatchJobConfig(
                    display_name=display_name,
                    dest=run.output_uri_prefix,
                ),
            )
        except Exception as exc:
            try:
                recovered = self.find_unique(display_name)
            except Exception as reconciliation_error:
                raise BatchSubmissionUnknown(
                    "batch create outcome unknown and provider reconciliation failed; "
                    "not resubmitted"
                ) from reconciliation_error
            if recovered is None:
                raise BatchSubmissionUnknown(
                    f"batch create outcome unknown ({type(exc).__name__}); not resubmitted"
                ) from exc
            return _assert_job_matches_run(recovered, run)
        return _assert_job_matches_run(_normalize_job(raw), run)

    def reconcile(self, run: LyricClassificationBatchRun) -> VertexBatchJob | None:
        """Inspect only; this method never creates a job and is safe after ambiguity."""
        display_name = f"lyrics-batch-{run.id}"
        try:
            job = self.find_unique(display_name)
        except AmbiguousBatchSubmission:
            raise
        except Exception as exc:
            raise BatchSubmissionUnknown(
                f"submission reconciliation failed ({type(exc).__name__}); inspect manually"
            ) from exc
        return _assert_job_matches_run(job, run) if job is not None else None

    def get_for_run(self, run: LyricClassificationBatchRun) -> VertexBatchJob:
        if not run.provider_job_name:
            raise ValueError("provider job name is required")
        return _assert_job_matches_run(self.get(run.provider_job_name), run)

    def get(self, job_name: str) -> VertexBatchJob:
        if not job_name.strip():
            raise ValueError("provider job name is required")
        return _normalize_job(self._client.batches.get(name=job_name))

    def find_unique(self, display_name: str) -> VertexBatchJob | None:
        jobs = list(
            self._client.batches.list(
                config=types.ListBatchJobsConfig(filter=f'display_name="{display_name}"')
            )
        )
        matches = [job for job in jobs if getattr(job, "display_name", None) == display_name]
        if len(matches) > 1:
            raise AmbiguousBatchSubmission(
                "multiple Vertex batch jobs share the opaque display name"
            )
        return _normalize_job(matches[0]) if matches else None


def _normalize_job(job: Any) -> VertexBatchJob:
    stats = getattr(job, "completion_stats", None)
    provider_error = getattr(job, "error", None)
    error_text = None
    if provider_error is not None:
        code = getattr(provider_error, "code", None)
        error_text = f"provider_error:{code}" if code is not None else "provider_error"
    return VertexBatchJob(
        name=str(getattr(job, "name", "")),
        display_name=str(getattr(job, "display_name", "")),
        model=str(getattr(job, "model", "") or ""),
        state=_normalize_state(getattr(job, "state", None)),
        source_uri=_gcs_uri(getattr(job, "src", None)),
        output_prefix=_gcs_uri(getattr(job, "dest", None)),
        successful_count=_optional_nonnegative(stats, "successful_count"),
        failed_count=_optional_nonnegative(stats, "failed_count"),
        provider_error=error_text,
    )


def _assert_job_matches_run(
    job: VertexBatchJob | None, run: LyricClassificationBatchRun
) -> VertexBatchJob:
    if job is None:
        raise ValueError("provider job is required")
    expected_display_name = f"lyrics-batch-{run.id}"
    expected_models = {run.model_id, f"publishers/google/models/{run.model_id}"}
    project_id = getattr(run, "project_id", None)
    if project_id:
        expected_models.add(
            f"projects/{project_id}/locations/{run.location}/publishers/google/models/"
            f"{run.model_id}"
        )
    if (
        job.display_name != expected_display_name
        or job.model not in expected_models
        or job.source_uri != run.source_uri
        or job.output_prefix != run.output_uri_prefix
    ):
        raise AmbiguousBatchSubmission(
            "provider job model, identity, source, or destination does not match the frozen run"
        )
    return job


def _gcs_uri(value: Any) -> str:
    if isinstance(value, str):
        return value
    uri = getattr(value, "gcs_uri", None)
    return str(uri or "")


def _optional_nonnegative(value: Any, field: str) -> int | None:
    number = getattr(value, field, None)
    return number if isinstance(number, int) and number >= 0 else None


def _normalize_state(state: Any) -> BatchRunState:
    raw = str(getattr(state, "value", state) or "").upper()
    mapping = {
        "JOB_STATE_QUEUED": BatchRunState.SUBMITTED,
        "JOB_STATE_PENDING": BatchRunState.SUBMITTED,
        "JOB_STATE_RUNNING": BatchRunState.RUNNING,
        "JOB_STATE_SUCCEEDED": BatchRunState.SUCCEEDED,
        "JOB_STATE_PARTIALLY_SUCCEEDED": BatchRunState.FAILED,
        "JOB_STATE_FAILED": BatchRunState.FAILED,
        "JOB_STATE_CANCELLED": BatchRunState.CANCELLED,
        "JOB_STATE_EXPIRED": BatchRunState.EXPIRED,
    }
    return mapping.get(raw, BatchRunState.SUBMITTED)
