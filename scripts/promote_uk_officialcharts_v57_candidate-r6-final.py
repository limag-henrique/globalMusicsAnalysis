"""Preflight, promote, or roll back the isolated Official Charts UK v57 candidate.

The three active files are replaced atomically one at a time, not as one set.
Readers must treat the promotion lock as an in-progress state and may observe
mixed versions until the final marker is written.
"""

from __future__ import annotations

import argparse
import errno
import hashlib
import json
import os
import runpy
import shutil
import socket
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, BinaryIO

PARENT_HASHES = {
    "provider-series-index.json": (
        "90c07b3f67a94cff2acf4737cdf55ffcea5caa0b1f22db230ca7655224b74546"
    ),
    "supplemental-catalog.sqlite": (
        "a2cbfaad821b63b865206ada2f1d97f89f8c0f15d04c424c44b394a6209893bf"
    ),
    "supplemental-denominators.json": (
        "6f875c723e01e1e459420eb60b7ec3d384110eac4c70a6064e4cec6df8bf6ff6"
    ),
}
CANDIDATE_REL = Path(
    "data/derived/annual_revision/provider_series/revisions/"
    "provider-series-v57-candidate-officialcharts-uk-2025-20261124-r3"
)
AUDIT_RECEIPT_REL = Path(
    "data/runtime/officialcharts-uk-v57-independent-audit-receipt-20261124.json"
)
SNAPSHOT_NAME = "active-provider-series-snapshot-pre-v57-20261124"
ROLLBACK_SNAPSHOT_NAME = "active-provider-series-snapshot-pre-v57-rollback-20261124"
DRY_RUN_REPORT_REL = Path(
    "data/runtime/officialcharts-uk-v57-promotion-dry-run-20261124-r6-final.json"
)
INTERRUPTED_RECOVERY_REPORT_PREFIX = "officialcharts-uk-v57-interrupted-recovery-"
PREVIOUS_R2_SCRIPT_SHA256 = "6f39267430c09988fafd865da171f36c4ff42c0035dc330d482c7e7aa0ac6e29"
PREVIOUS_R2_DRY_RUN_SHA256 = "51509c9960e13ff2de66eadab18d281787f94f8ba195ec30e88489e428fe76a1"
R2_SOURCE_ARCHIVE_STATUS = "not_found_in_known_evidence_locations"
PREVIOUS_R5_SCRIPT_SHA256 = "d38e194ff109446cf4de4ecf9ba9ee022e36c336011733e80a922d15e6d2e90b"
PREVIOUS_R5_DRY_RUN_SHA256 = "e109f8612bf32940ac6c8d27be7d22ee1129e9018a56059ec4e603759e65e4b5"
PREVIOUS_R5_SOURCE_ARCHIVE_STATUS = "not_found_in_known_evidence_locations; not reconstructed"
PRELIMINARY_R6_SCRIPT_SHA256 = "1e535a5f5768c10851de2b5c16e5f15ed41ec0c404fbfb331d974aa389d55d58"
PRELIMINARY_R6_DRY_RUN_SHA256 = "eff99662e3a568b85a11544453084023557bfe3412c610ea6926d495d0a5a4c7"
UNCOMMITTED_SNAPSHOT_ARCHIVE_PREFIX = "officialcharts-uk-v57-uncommitted-snapshot-"
PROMOTION_MARKER = "active-provider-series-revision-v57.json"
LOCK_NAME = ".active-provider-series-v57-promotion.lock"
ACTIVE_FILES = (
    "provider-series-index.json",
    "supplemental-catalog.sqlite",
    "supplemental-denominators.json",
)
CANDIDATE_FILES = {
    "provider-series-index.json": "provider-series-index-v57.json",
    "supplemental-catalog.sqlite": "supplemental-catalog-v57.sqlite",
    "supplemental-denominators.json": "supplemental-denominators-v57.json",
}
REPLACE_ORDER = (
    "supplemental-catalog.sqlite",
    "supplemental-denominators.json",
    "provider-series-index.json",
)


def sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def sha256_file(path: Path) -> str:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Required file is missing or a symbolic link: {path}")
    return sha256_bytes(path.read_bytes())


def json_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def write_exclusive(path: Path, raw: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    created = False
    try:
        with path.open("xb") as stream:
            created = True
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
    except Exception:
        if created and (path.exists() or path.is_symlink()):
            path.unlink()
        raise


def lock_advisory(handle: BinaryIO) -> None:
    handle.seek(0)
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def unlock_advisory(handle: BinaryIO) -> None:
    handle.seek(0)
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def lock_document_bytes(document: dict[str, Any]) -> bytes:
    return b"\n" + json_bytes(document)


def read_lock_document(raw: bytes) -> dict[str, Any]:
    if not raw.startswith(b"\n"):
        raise ValueError("Promotion lock has no versioned document prefix")
    value = json.loads(raw[1:].decode("utf-8"))
    if not isinstance(value, dict):
        raise ValueError("Promotion lock document is not a JSON object")
    return value


def write_locked_document(handle: BinaryIO, document: dict[str, Any]) -> bytes:
    raw = json_bytes(document)
    handle.seek(1)
    handle.truncate(1)
    handle.write(raw)
    handle.flush()
    os.fsync(handle.fileno())
    return b"\n" + raw


def pid_is_alive(pid: int) -> bool:
    if type(pid) is not int or pid < 1:
        raise ValueError(f"Invalid PID in promotion lock: {pid!r}")
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError as error:
        if error.errno == errno.ESRCH or getattr(error, "winerror", None) == 87:
            return False
        if error.errno == errno.EPERM or getattr(error, "winerror", None) == 5:
            return True
        raise
    return True


def validate_stale_local_lock(document: dict[str, Any]) -> None:
    if document.get("schema_version") != "provider-series-v57-promotion-lock-v1":
        raise ValueError("Promotion lock has an unexpected schema")
    if document.get("hostname") != socket.gethostname():
        raise ValueError("Cannot determine whether a lock from another host is stale")
    if document.get("status") not in {"active", "completed"}:
        raise ValueError("Promotion lock has an unexpected lifecycle state")
    pid = document.get("pid")
    if type(pid) is not int:
        raise ValueError("Promotion lock does not contain an integer PID")
    if pid_is_alive(pid):
        raise RuntimeError(f"Promotion lock PID {pid} is still active; refusing recovery")


def atomic_replace(path: Path, raw: bytes, *, suffix: str) -> None:
    temporary = path.with_name(f".{path.name}.{suffix}.tmp")
    if temporary.exists() or temporary.is_symlink():
        raise FileExistsError(f"Staging file already exists: {temporary}")
    created = False
    try:
        write_exclusive(temporary, raw)
        created = True
        os.replace(temporary, path)
    finally:
        if created and (temporary.exists() or temporary.is_symlink()):
            temporary.unlink()


def safe_path(path: Path, *, must_exist: bool) -> Path:
    absolute = Path(os.path.abspath(path))
    if any(part.is_symlink() for part in (absolute, *absolute.parents)):
        raise ValueError(f"Path or one of its parents is a symbolic link: {absolute}")
    return absolute.resolve(strict=must_exist)


def parse_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object: {path}")
    return value


def sidecar_matches(path: Path, digest: str, filename: str) -> bool:
    if path.is_symlink() or not path.is_file():
        return False
    raw = path.read_bytes()
    return raw in {
        f"{digest}  {filename}\n".encode("ascii"),
        f"{digest}  {filename}\r\n".encode("ascii"),
    }


def validate_audit_receipt(project_root: Path, candidate_root: Path) -> dict[str, Any]:
    audit_path = project_root / AUDIT_RECEIPT_REL
    audit_raw = audit_path.read_bytes()
    audit_sha = sha256_bytes(audit_raw)
    if not sidecar_matches(
        audit_path.with_name(audit_path.name + ".sha256"), audit_sha, audit_path.name
    ):
        raise ValueError("Independent-audit receipt sidecar does not match")
    audit = json.loads(audit_raw.decode("utf-8"))
    if audit.get("schema_version") != "independent-provider-series-candidate-audit-v1":
        raise ValueError("Independent-audit receipt has an unexpected schema")
    if audit.get("reviewer_agent") != "/root/annual_alternative_scan/uk_v57_candidate_audit":
        raise ValueError("Independent-audit receipt reviewer does not match the designated auditor")
    if audit.get("audit_id") != "officialcharts-uk-v57-independent-audit-20261124":
        raise ValueError("Independent-audit receipt has an unexpected audit id")
    candidate_receipt_sha = sha256_file(candidate_root / "candidate-receipt.json")
    if (
        audit.get("verdict") != "pass"
        or type(audit.get("issue_count")) is not int
        or audit.get("issue_count") != 0
        or audit.get("candidate") != candidate_root.name
        or audit.get("candidate_receipt_sha256") != candidate_receipt_sha
        or audit.get("series_id") != "UK_OFFICIAL_CHARTS_END_OF_YEAR_SINGLES_2025"
    ):
        raise ValueError("Independent-audit receipt is not a clean pass for this candidate")
    scope = audit.get("scope")
    checks = audit.get("checks")
    if not isinstance(scope, dict) or not isinstance(checks, dict):
        raise ValueError("Independent-audit receipt is missing scope or checks")
    for key in (
        "network_used",
        "tests_run",
        "candidate_modified",
        "active_provider_series_changed",
        "core_selection_changed",
        "promotion_performed",
        "vertex_ready",
    ):
        if scope.get(key) is not False:
            raise ValueError(f"Independent-audit scope does not confirm {key}=false")
    if scope.get("formal_vertex_ready") != 0:
        raise ValueError("Independent-audit receipt must keep formal Vertex readiness at zero")
    required_true_checks = (
        "receipt_sidecar_valid",
        "candidate_hash_pins_valid",
        "packet_and_source_artifact_sidecars_valid",
        "frozen_parser_replay",
        "v56_prefix_preserved",
        "active_v56_hashes_match_pinned_parent",
    )
    for key in required_true_checks:
        expected = "byte-identical" if key == "frozen_parser_replay" else True
        if checks.get(key) != expected:
            raise ValueError(f"Independent-audit check did not pass: {key}")
    candidate_receipt = parse_object(candidate_root / "candidate-receipt.json")
    if (
        candidate_receipt.get("schema_version") != "provider-series-v57-candidate-receipt-v1"
        or candidate_receipt.get("candidate") != candidate_root.name
        or candidate_receipt.get("parent_revision") != "v56"
        or candidate_receipt.get("promotion_performed") is not False
        or candidate_receipt.get("core_selection_changed") is not False
        or candidate_receipt.get("formal_vertex_ready") != 0
    ):
        raise ValueError(
            "Candidate receipt identity or safety state is not the expected v57 candidate"
        )
    if audit.get("candidate_files") != candidate_receipt.get("candidate_files"):
        raise ValueError("Independent-audit receipt candidate hashes differ from the receipt")
    return {"path": audit_path, "sha256": audit_sha, "receipt": audit}


def validate_candidate(project_root: Path, candidate_root: Path) -> dict[str, Any]:
    candidate_root = safe_path(candidate_root, must_exist=True)
    verifier_path = candidate_root / "verify-candidate.py"
    verifier_before = sha256_file(verifier_path)
    namespace = runpy.run_path(
        str(verifier_path), run_name="promotion_preflight_candidate_verifier"
    )
    result = namespace["verify_candidate"](candidate_root, project_root)
    if sha256_file(verifier_path) != verifier_before:
        raise ValueError("Portable candidate verifier changed during validation")
    return result


def validate_candidate_against_parent_snapshot(
    project_root: Path, candidate_root: Path
) -> dict[str, Any]:
    runtime_root = safe_path(project_root / "data/runtime", must_exist=True)
    parent_root = candidate_root / "parent-v56"
    with tempfile.TemporaryDirectory(
        prefix="officialcharts-v57-recovery-", dir=runtime_root
    ) as temporary_root:
        isolated_project = Path(temporary_root)
        isolated_active = isolated_project / "data/derived/annual_revision/provider_series"
        isolated_active.mkdir(parents=True)
        for name in ACTIVE_FILES:
            source = parent_root / name
            if sha256_file(source) != PARENT_HASHES[name]:
                raise ValueError(f"Candidate's pinned parent snapshot is invalid: {name}")
            os.link(source, isolated_active / name)
        return validate_candidate(isolated_project, candidate_root)


def active_hashes(provider_root: Path) -> dict[str, str]:
    return {name: sha256_file(provider_root / name) for name in ACTIVE_FILES}


def validate_active_v56(provider_root: Path) -> dict[str, str]:
    hashes = active_hashes(provider_root)
    if hashes != PARENT_HASHES:
        raise ValueError(f"Active v56 files do not match pinned hashes: {hashes}")
    validate_active_sidecars(provider_root)
    validate_active_staging(provider_root)
    return hashes


def validate_active_sidecars(provider_root: Path) -> None:
    for name in ACTIVE_FILES:
        active = provider_root / name
        for suffix in (".sha256", ".lock", "-wal", "-shm", "-journal", "-lock"):
            sidecar = active.with_name(active.name + suffix)
            if sidecar.exists() or sidecar.is_symlink():
                raise ValueError(f"Active file has a checksum sidecar, journal, or lock: {sidecar}")


def validate_active_staging(provider_root: Path) -> None:
    for name in ACTIVE_FILES:
        active = provider_root / name
        for suffix in (
            ".v57.tmp",
            ".v57-rollback.tmp",
            ".v57-auto-rollback.tmp",
            ".v57-rollback-recovery.tmp",
            ".v57-interrupted-recovery.tmp",
        ):
            temporary = active.with_name(f".{active.name}{suffix}")
            if temporary.exists() or temporary.is_symlink():
                raise ValueError(f"Promotion staging file already exists: {temporary}")
    marker = provider_root / PROMOTION_MARKER
    for suffix in (
        ".v57-marker.tmp",
        ".v57-rollback-marker.tmp",
        ".v57-interrupted-recovery-marker.tmp",
    ):
        temporary = marker.with_name(f".{marker.name}{suffix}")
        if temporary.exists() or temporary.is_symlink():
            raise ValueError(f"Promotion marker staging file already exists: {temporary}")


def clean_interrupted_staging(provider_root: Path) -> list[str]:
    removed: list[str] = []
    for name in ACTIVE_FILES:
        active = provider_root / name
        for suffix in (
            ".v57.tmp",
            ".v57-rollback.tmp",
            ".v57-auto-rollback.tmp",
            ".v57-rollback-recovery.tmp",
            ".v57-interrupted-recovery.tmp",
        ):
            temporary = active.with_name(f".{active.name}{suffix}")
            if temporary.is_symlink():
                raise ValueError(f"Refusing to remove symbolic-link staging file: {temporary}")
            if temporary.exists():
                if not temporary.is_file():
                    raise ValueError(f"Staging path is not a regular file: {temporary}")
                temporary.unlink()
                removed.append(temporary.name)
    marker = provider_root / PROMOTION_MARKER
    for suffix in (
        ".v57-marker.tmp",
        ".v57-rollback-marker.tmp",
        ".v57-interrupted-recovery-marker.tmp",
    ):
        temporary = marker.with_name(f".{marker.name}{suffix}")
        if temporary.is_symlink():
            raise ValueError(f"Refusing to remove symbolic-link staging file: {temporary}")
        if temporary.exists():
            if not temporary.is_file():
                raise ValueError(f"Staging path is not a regular file: {temporary}")
            temporary.unlink()
            removed.append(temporary.name)
    return removed


def snapshot_inventory(snapshot_dir: Path) -> dict[str, str]:
    inventory: dict[str, str] = {}
    for path in sorted(snapshot_dir.rglob("*")):
        if path.is_symlink():
            raise ValueError(f"Uncommitted snapshot contains a symbolic link: {path}")
        if path.is_file():
            inventory[path.relative_to(snapshot_dir).as_posix()] = sha256_file(path)
        elif path.is_dir():
            inventory[path.relative_to(snapshot_dir).as_posix()] = "directory"
        else:
            raise ValueError(f"Uncommitted snapshot contains a special file: {path}")
    return inventory


def archive_uncommitted_snapshot(
    project_root: Path,
    snapshot_dir: Path,
    lock: dict[str, Any],
    lock_handle: BinaryIO,
    observed_receipt_sha256: str | None,
) -> tuple[Path, dict[str, str], dict[str, Any]]:
    project_root = safe_path(project_root, must_exist=True)
    provider_root = safe_path(
        project_root / "data/derived/annual_revision/provider_series", must_exist=True
    )
    runtime_root = safe_path(project_root / "data/runtime", must_exist=True)
    source_path = safe_path(snapshot_dir, must_exist=False)
    if not source_path.is_relative_to(provider_root):
        raise ValueError("Uncommitted snapshot source is outside provider_series")

    plan = lock.get("uncommitted_snapshot_quarantine")
    if plan is None:
        source_path = safe_path(source_path, must_exist=True)
        if not source_path.is_dir():
            raise ValueError(f"Uncommitted snapshot path is not a directory: {source_path}")
        inventory = snapshot_inventory(source_path)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        archive_path = runtime_root / (
            f"{UNCOMMITTED_SNAPSHOT_ARCHIVE_PREFIX}{stamp}-{os.getpid()}"
        )
        if archive_path.exists() or archive_path.is_symlink():
            raise FileExistsError(f"Uncommitted snapshot archive already exists: {archive_path}")
        receipt_path = (
            runtime_root / f"{INTERRUPTED_RECOVERY_REPORT_PREFIX}{archive_path.name}.json"
        )
        receipt_sidecar_path = receipt_path.with_name(receipt_path.name + ".sha256")
        if (
            receipt_path.exists()
            or receipt_path.is_symlink()
            or receipt_sidecar_path.exists()
            or receipt_sidecar_path.is_symlink()
        ):
            raise FileExistsError(f"Recovery receipt path already exists: {receipt_path}")
        plan = {
            "schema_version": "provider-series-v57-uncommitted-snapshot-quarantine-v1",
            "status": "destination_pinned",
            "lock_owner_pid": lock.get("pid"),
            "lock_owner_hostname": lock.get("hostname"),
            "lock_operation": lock.get("operation"),
            "source_dir": source_path.relative_to(project_root).as_posix(),
            "archive_dir": archive_path.relative_to(project_root).as_posix(),
            "inventory": inventory,
            "inventory_sha256": sha256_bytes(json_bytes(inventory)),
            "observed_snapshot_receipt_sha256": observed_receipt_sha256,
            "recovery_receipt_path": receipt_path.relative_to(project_root).as_posix(),
        }
        lock["uncommitted_snapshot_quarantine"] = plan
        # Persist the destination and full content inventory before the rename.
        write_locked_document(lock_handle, lock)
    elif not isinstance(plan, dict):
        raise ValueError("Quarantine plan in recovery lock is not an object")
    elif source_path.exists():
        if plan.get("observed_snapshot_receipt_sha256") != observed_receipt_sha256:
            raise ValueError(
                "Quarantine plan receipt observation differs from the current snapshot"
            )
    else:
        observed_receipt_sha256 = plan.get("observed_snapshot_receipt_sha256")

    if plan.get("schema_version") != "provider-series-v57-uncommitted-snapshot-quarantine-v1":
        raise ValueError("Quarantine plan has an unsupported schema")
    if plan.get("source_dir") != source_path.relative_to(project_root).as_posix():
        raise ValueError("Quarantine plan source differs from the pinned snapshot directory")
    inventory = plan.get("inventory")
    inventory_sha256 = plan.get("inventory_sha256")
    if not isinstance(inventory, dict) or not isinstance(inventory_sha256, str):
        raise ValueError("Quarantine plan does not contain an inventory and its SHA-256")
    if sha256_bytes(json_bytes(inventory)) != inventory_sha256:
        raise ValueError("Quarantine plan inventory hash does not match")

    archive_dir_raw = plan.get("archive_dir")
    if not isinstance(archive_dir_raw, str):
        raise ValueError("Quarantine plan archive path is invalid")
    archive_path = safe_path(project_root / archive_dir_raw, must_exist=False)
    if not archive_path.is_relative_to(runtime_root) or archive_path.parent != runtime_root:
        raise ValueError("Quarantine plan destination is outside data/runtime")
    if not archive_path.name.startswith(UNCOMMITTED_SNAPSHOT_ARCHIVE_PREFIX):
        raise ValueError("Quarantine plan destination has an unexpected name")
    expected_receipt_path = (
        runtime_root / f"{INTERRUPTED_RECOVERY_REPORT_PREFIX}{archive_path.name}.json"
    )
    expected_receipt_rel = expected_receipt_path.relative_to(project_root).as_posix()
    if plan.get("recovery_receipt_path") != expected_receipt_rel:
        raise ValueError("Quarantine plan recovery receipt path is not deterministic")
    if plan.get("status") != "destination_pinned":
        raise ValueError("Quarantine plan has an unsupported state")

    source_exists = source_path.exists()
    archive_exists = archive_path.exists()
    if source_path.is_symlink() or archive_path.is_symlink():
        raise ValueError("Quarantine source or destination is a symbolic link")
    if source_exists and archive_exists:
        raise FileExistsError("Both source and quarantine destination exist; preserving both")
    if not source_exists and not archive_exists:
        raise FileNotFoundError("Neither pinned quarantine source nor destination exists")
    if source_exists:
        source_path = safe_path(source_path, must_exist=True)
        if not source_path.is_dir() or snapshot_inventory(source_path) != inventory:
            raise ValueError("Quarantine source differs from the inventory pinned in the lock")
        os.replace(source_path, archive_path)

    archive_path = safe_path(archive_path, must_exist=True)
    if not archive_path.is_dir() or snapshot_inventory(archive_path) != inventory:
        raise ValueError("Quarantine destination differs from the inventory pinned in the lock")
    return archive_path, inventory, plan


def preflight(
    project_root: Path,
    candidate_root: Path,
    snapshot_dir: Path,
    rollback_snapshot_dir: Path,
    *,
    lock_held: bool = False,
) -> dict[str, Any]:
    project_root = safe_path(project_root, must_exist=True)
    provider_root = safe_path(
        project_root / "data/derived/annual_revision/provider_series", must_exist=True
    )
    candidate_root = safe_path(candidate_root, must_exist=True)
    if not candidate_root.is_relative_to(provider_root):
        raise ValueError("Candidate must be inside provider_series/revisions")
    lock_path = provider_root / LOCK_NAME
    if not lock_held and (lock_path.exists() or lock_path.is_symlink()):
        raise ValueError(f"Promotion lock already exists: {lock_path}")
    snapshot_dir = safe_path(snapshot_dir, must_exist=False)
    if not snapshot_dir.is_relative_to(provider_root):
        raise ValueError("Snapshot directory must be inside provider_series")
    if snapshot_dir.exists():
        raise FileExistsError(f"Snapshot directory already exists: {snapshot_dir}")
    rollback_snapshot_dir = safe_path(rollback_snapshot_dir, must_exist=False)
    if not rollback_snapshot_dir.is_relative_to(provider_root):
        raise ValueError("Rollback recovery snapshot must be inside provider_series")
    if rollback_snapshot_dir.exists():
        raise FileExistsError(f"Rollback recovery snapshot already exists: {rollback_snapshot_dir}")
    marker_path = provider_root / PROMOTION_MARKER
    if marker_path.is_symlink():
        raise ValueError(f"Promotion marker is a symbolic link: {marker_path}")
    existing_marker = parse_object(marker_path) if marker_path.exists() else None

    candidate_result = validate_candidate(project_root, candidate_root)
    audit = validate_audit_receipt(project_root, candidate_root)
    receipt = parse_object(candidate_root / "candidate-receipt.json")
    if receipt.get("parent_files") != PARENT_HASHES:
        raise ValueError("Candidate receipt parent pins do not match active v56 pins")
    if (
        receipt.get("source_series_id") != "UK_OFFICIAL_CHARTS_END_OF_YEAR_SINGLES_2025"
        or receipt.get("period_start") != "2025-01-01"
        or receipt.get("period_end") != "2025-12-31"
        or receipt.get("series_count") != 424
        or receipt.get("ranked_position_memberships") != 49268
    ):
        raise ValueError("Candidate receipt does not describe the audited UK 2025 candidate")
    candidate_receipt_sha = sha256_file(candidate_root / "candidate-receipt.json")
    if existing_marker is not None and (
        existing_marker.get("revision") != "v57"
        or existing_marker.get("status") != "interrupted_recovered"
        or existing_marker.get("active_files") != PARENT_HASHES
        or existing_marker.get("candidate_receipt_sha256") != candidate_receipt_sha
    ):
        raise FileExistsError(
            f"Promotion marker is not a completed recovery receipt: {marker_path}"
        )
    parent_hashes = validate_active_v56(provider_root)
    sources = {
        active: candidate_root / candidate_file
        for active, candidate_file in CANDIDATE_FILES.items()
    }
    outputs = {active: sha256_file(source) for active, source in sources.items()}
    if outputs != {
        name: receipt["candidate_files"][candidate_file]
        for name, candidate_file in CANDIDATE_FILES.items()
    }:
        raise ValueError("Candidate active-file pins do not match the receipt")
    candidate_sqlite_files = tuple(candidate_root.rglob("*.sqlite"))
    for source in candidate_sqlite_files:
        if source.is_symlink():
            raise ValueError(f"Candidate SQLite database is a symbolic link: {source}")
        for suffix in ("-wal", "-shm", "-journal", "-lock"):
            sidecar = source.with_name(source.name + suffix)
            if sidecar.exists() or sidecar.is_symlink():
                raise ValueError(f"Candidate SQLite sidecar or journal is present: {sidecar}")
        for suffix in (".lock", "-lock"):
            lock_file = source.with_name(source.name + suffix)
            if lock_file.exists() or lock_file.is_symlink():
                raise ValueError(f"Candidate SQLite lock file is present: {lock_file}")
    for source in sources.values():
        checksum_sidecar = source.with_name(source.name + ".sha256")
        if checksum_sidecar.exists() or checksum_sidecar.is_symlink():
            raise ValueError(f"Unexpected candidate checksum sidecar: {checksum_sidecar}")
    return {
        "ready": True,
        "project_root": str(project_root),
        "candidate_dir": str(candidate_root),
        "candidate_receipt_sha256": sha256_file(candidate_root / "candidate-receipt.json"),
        "independent_audit_receipt": {
            "path": str(audit["path"]),
            "sha256": audit["sha256"],
            "verdict": audit["receipt"]["verdict"],
            "issue_count": audit["receipt"]["issue_count"],
        },
        "active_v56_pins": parent_hashes,
        "candidate_v57_pins": outputs,
        "snapshot_dir": str(snapshot_dir),
        "snapshot_files": list(ACTIVE_FILES),
        "snapshot_receipt_files": ["snapshot-receipt.json", "snapshot-receipt.sha256"],
        "snapshot_file_hashes": parent_hashes,
        "rollback_recovery_snapshot_dir": str(rollback_snapshot_dir),
        "rollback_recovery_snapshot_files": [
            *ACTIVE_FILES,
            "promotion-receipt-v57.json",
            "snapshot-receipt.json",
            "snapshot-receipt.sha256",
        ],
        "rollback_recovery_snapshot_hashes": outputs,
        "rollback_recovery_promotion_receipt": (
            "copied from the v57 activation marker at rollback time"
        ),
        "rollback_restores_hashes": parent_hashes,
        "replacement_atomicity": (
            "per-file only; the file set can be mixed until the promotion marker is written"
        ),
        "sqlite_sidecars": {
            "active": "absent",
            "candidate": "absent",
        },
        "promotion_lock": "absent" if not lock_held else "held exclusively by this process",
        "candidate_verification": candidate_result,
        "no_active_files_written": True,
    }


def create_snapshot(
    provider_root: Path, snapshot_dir: Path, candidate_root: Path
) -> dict[str, Any]:
    snapshot_dir.mkdir(parents=True, exist_ok=False)
    files: dict[str, str] = {}
    for name in ACTIVE_FILES:
        source = provider_root / name
        destination = snapshot_dir / name
        shutil.copy2(source, destination)
        files[name] = sha256_file(destination)
        source_sidecar = source.with_name(source.name + ".sha256")
        if source_sidecar.is_file():
            copy_sidecar = snapshot_dir / source_sidecar.name
            shutil.copy2(source_sidecar, copy_sidecar)
            files[source_sidecar.name] = sha256_file(copy_sidecar)
    if {name: files[name] for name in ACTIVE_FILES} != PARENT_HASHES:
        raise ValueError("Pre-promotion snapshot differs from the pinned v56 active files")
    receipt = {
        "schema_version": "provider-series-pre-v57-snapshot-v1",
        "captured_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "parent_revision": "v56",
        "files": files,
        "candidate_receipt_sha256": sha256_file(candidate_root / "candidate-receipt.json"),
        "rollback_command": (
            "uv run --frozen python scripts/promote_uk_officialcharts_v57_candidate.py "
            "--project-root . --rollback"
        ),
    }
    raw = json_bytes(receipt)
    write_exclusive(snapshot_dir / "snapshot-receipt.json", raw)
    write_exclusive(
        snapshot_dir / "snapshot-receipt.sha256",
        f"{sha256_bytes(raw)}  snapshot-receipt.json\n".encode("ascii"),
    )
    return {"receipt": receipt, "receipt_sha256": sha256_bytes(raw)}


def stage_and_replace(
    provider_root: Path,
    sources: dict[str, Path],
    *,
    suffix: str,
) -> list[str]:
    staged: dict[str, Path] = {}
    replaced: list[str] = []
    try:
        for active_name, source in sources.items():
            active_path = provider_root / active_name
            temporary = active_path.with_name(f".{active_path.name}.{suffix}.tmp")
            if temporary.exists() or temporary.is_symlink():
                raise FileExistsError(f"Staging file already exists: {temporary}")
            raw = source.read_bytes()
            write_exclusive(temporary, raw)
            staged[active_name] = temporary
            if sha256_file(temporary) != sha256_bytes(raw):
                raise ValueError(f"Staging hash mismatch: {active_name}")
        for name in REPLACE_ORDER:
            os.replace(staged[name], provider_root / name)
            replaced.append(name)
    except Exception as error:
        error.replaced_active_files = tuple(replaced)
        raise
    finally:
        for temporary in staged.values():
            if temporary.exists() or temporary.is_symlink():
                temporary.unlink()
    return replaced


def restore_snapshot(
    provider_root: Path,
    snapshot_dir: Path,
    *,
    suffix: str,
    expected_hashes: dict[str, str] = PARENT_HASHES,
) -> None:
    for name in ACTIVE_FILES:
        snapshot_file = snapshot_dir / name
        if sha256_file(snapshot_file) != expected_hashes[name]:
            raise ValueError(f"Snapshot file does not match expected rollback pin: {name}")
    stage_and_replace(
        provider_root,
        {name: snapshot_dir / name for name in ACTIVE_FILES},
        suffix=suffix,
    )


def acquire_lock(lock_path: Path, *, operation: str) -> tuple[BinaryIO, dict[str, Any]]:
    lock = {
        "schema_version": "provider-series-v57-promotion-lock-v1",
        "status": "active",
        "operation": operation,
        "pid": os.getpid(),
        "hostname": socket.gethostname(),
        "created_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    if lock_path.exists() or lock_path.is_symlink():
        raise FileExistsError(f"Promotion lock already exists: {lock_path}")
    handle = lock_path.open("x+b")
    try:
        raw = lock_document_bytes(lock)
        handle.write(raw)
        handle.flush()
        os.fsync(handle.fileno())
        lock_advisory(handle)
    except Exception:
        handle.close()
        raise
    return handle, lock


def release_lock(
    lock_path: Path,
    handle: BinaryIO,
    lock: dict[str, Any],
    *,
    remove: bool,
) -> None:
    final_raw: bytes | None = None
    try:
        if remove:
            completed_lock = {
                **lock,
                "status": "completed",
                "pid": os.getpid(),
                "hostname": socket.gethostname(),
                "finished_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
            }
            final_raw = write_locked_document(handle, completed_lock)
        unlock_advisory(handle)
    finally:
        handle.close()
    if (
        remove
        and final_raw is not None
        and lock_path.is_file()
        and lock_path.read_bytes() == final_raw
    ):
        lock_path.unlink()


def activate(
    project_root: Path,
    candidate_root: Path,
    snapshot_dir: Path,
    rollback_snapshot_dir: Path,
) -> dict[str, Any]:
    provider_root = project_root / "data/derived/annual_revision/provider_series"
    lock_path = provider_root / LOCK_NAME
    lock_handle, lock = acquire_lock(lock_path, operation="promotion")
    remove_lock = True
    snapshot_started = False
    snapshot_created = False
    try:
        plan = preflight(
            project_root,
            candidate_root,
            snapshot_dir,
            rollback_snapshot_dir,
            lock_held=True,
        )
        lock.update(
            {
                "candidate": candidate_root.relative_to(project_root).as_posix(),
                "candidate_receipt_sha256": plan["candidate_receipt_sha256"],
                "candidate_files": plan["candidate_v57_pins"],
                "parent_files": PARENT_HASHES,
                "snapshot_dir": snapshot_dir.relative_to(project_root).as_posix(),
                "snapshot_files": list(ACTIVE_FILES),
            }
        )
        write_locked_document(lock_handle, lock)
        snapshot_started = True
        snapshot = create_snapshot(provider_root, snapshot_dir, candidate_root)
        snapshot_created = True
        lock["snapshot_receipt_sha256"] = snapshot["receipt_sha256"]
        lock["snapshot_file_hashes"] = PARENT_HASHES
        write_locked_document(lock_handle, lock)
        if {name: sha256_file(snapshot_dir / name) for name in ACTIVE_FILES} != PARENT_HASHES:
            raise ValueError("Snapshot failed pre-replacement verification")
        sources = {
            active: candidate_root / candidate_name
            for active, candidate_name in CANDIDATE_FILES.items()
        }
        replaced: list[str] = []
        try:
            try:
                replaced = stage_and_replace(provider_root, sources, suffix="v57")
            except Exception as error:
                replaced = list(getattr(error, "replaced_active_files", ()))
                raise
            promoted_hashes = active_hashes(provider_root)
            expected = {name: sha256_file(source) for name, source in sources.items()}
            if promoted_hashes != expected:
                raise ValueError("Post-replacement active hashes differ from candidate v57")
            promotion = {
                "schema_version": "provider-series-active-promotion-v1",
                "revision": "v57",
                "status": "active",
                "promoted_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
                "candidate": candidate_root.relative_to(project_root).as_posix(),
                "candidate_receipt_sha256": plan["candidate_receipt_sha256"],
                "independent_audit_receipt_sha256": plan["independent_audit_receipt"]["sha256"],
                "promoter_script_sha256": sha256_file(Path(__file__)),
                "pre_promotion_snapshot": snapshot_dir.relative_to(project_root).as_posix(),
                "pre_promotion_snapshot_receipt_sha256": snapshot["receipt_sha256"],
                "parent_files": PARENT_HASHES,
                "active_files": promoted_hashes,
                "series_count": 424,
                "ranked_position_memberships": 49268,
                "formal_vertex_ready": 0,
                "core_selection_changed": False,
                "replacement_atomicity": (
                    "per-file only; readers may observe mixed versions until marker commit"
                ),
            }
            marker_path = provider_root / PROMOTION_MARKER
            atomic_replace(marker_path, json_bytes(promotion), suffix="v57-marker")
        except Exception as promotion_error:
            if replaced:
                try:
                    restore_snapshot(provider_root, snapshot_dir, suffix="v57-auto-rollback")
                except Exception:
                    remove_lock = False
                    raise
                if active_hashes(provider_root) != PARENT_HASHES:
                    remove_lock = False
                    raise RuntimeError(
                        "Automatic rollback did not restore every pinned v56 file"
                    ) from promotion_error
            elif snapshot_started:
                remove_lock = False
            raise
        return promotion
    finally:
        if not snapshot_created and not snapshot_started:
            remove_lock = True
        release_lock(lock_path, lock_handle, lock, remove=remove_lock)


def verify_snapshot(
    snapshot_dir: Path, *, expected_hashes: dict[str, str] = PARENT_HASHES
) -> dict[str, Any]:
    receipt_path = snapshot_dir / "snapshot-receipt.json"
    receipt = parse_object(receipt_path)
    if expected_hashes == PARENT_HASHES:
        if (
            receipt.get("schema_version") != "provider-series-pre-v57-snapshot-v1"
            or receipt.get("parent_revision") != "v56"
        ):
            raise ValueError("Snapshot receipt has an unexpected schema or parent revision")
    elif (
        receipt.get("schema_version") != "provider-series-v57-rollback-recovery-snapshot-v1"
        or receipt.get("promotion_status") != "active"
    ):
        raise ValueError("Rollback recovery snapshot receipt has an unexpected schema or state")
    receipt_sha = sha256_file(receipt_path)
    if not sidecar_matches(
        snapshot_dir / "snapshot-receipt.sha256", receipt_sha, receipt_path.name
    ):
        raise ValueError("Snapshot receipt sidecar does not match")
    for name in ACTIVE_FILES:
        expected = receipt.get("files", {}).get(name)
        if expected != expected_hashes[name] or sha256_file(snapshot_dir / name) != expected:
            raise ValueError(f"Snapshot does not contain the exact expected rollback file: {name}")
    if expected_hashes != PARENT_HASHES:
        marker_name = "promotion-receipt-v57.json"
        marker_hash = receipt.get("files", {}).get(marker_name)
        if marker_hash is None or sha256_file(snapshot_dir / marker_name) != marker_hash:
            raise ValueError("Rollback recovery snapshot marker does not match its receipt")
    return {"receipt": receipt, "receipt_sha256": receipt_sha}


def rollback(project_root: Path, rollback_snapshot_dir: Path) -> dict[str, Any]:
    provider_root = project_root / "data/derived/annual_revision/provider_series"
    lock_path = provider_root / LOCK_NAME
    lock_handle, lock = acquire_lock(lock_path, operation="rollback")
    remove_lock = True
    try:
        validate_active_sidecars(provider_root)
        validate_active_staging(provider_root)
        marker_path = provider_root / PROMOTION_MARKER
        marker = parse_object(marker_path)
        if marker.get("revision") != "v57" or marker.get("status") != "active":
            raise ValueError("Active promotion marker is not an active v57 receipt")
        if active_hashes(provider_root) != marker.get("active_files"):
            raise ValueError("Active v57 hashes changed since promotion; refusing rollback")
        snapshot_dir = safe_path(project_root / marker["pre_promotion_snapshot"], must_exist=True)
        lock.update(
            {
                "candidate": marker.get("candidate"),
                "candidate_receipt_sha256": marker.get("candidate_receipt_sha256"),
                "candidate_files": marker.get("active_files"),
                "parent_files": PARENT_HASHES,
                "snapshot_dir": snapshot_dir.relative_to(project_root).as_posix(),
                "snapshot_receipt_sha256": marker.get("pre_promotion_snapshot_receipt_sha256"),
                "snapshot_file_hashes": PARENT_HASHES,
            }
        )
        write_locked_document(lock_handle, lock)
        snapshot = verify_snapshot(snapshot_dir)
        if snapshot["receipt_sha256"] != lock["snapshot_receipt_sha256"]:
            raise ValueError("Pre-promotion snapshot receipt differs from the active marker")
        if snapshot["receipt"].get("candidate_receipt_sha256") != marker.get(
            "candidate_receipt_sha256"
        ):
            raise ValueError("Pre-promotion snapshot is not pinned to the active candidate")
        rollback_snapshot_dir = safe_path(rollback_snapshot_dir, must_exist=False)
        if rollback_snapshot_dir.exists():
            raise FileExistsError(
                f"Rollback recovery snapshot already exists: {rollback_snapshot_dir}"
            )
        recovery_snapshot = create_recovery_snapshot(provider_root, rollback_snapshot_dir, marker)
        verify_snapshot(rollback_snapshot_dir, expected_hashes=marker["active_files"])
        try:
            restore_snapshot(provider_root, snapshot_dir, suffix="v57-rollback")
            rollback_receipt = {
                "schema_version": "provider-series-active-rollback-v1",
                "revision": "v57",
                "status": "rolled_back",
                "rolled_back_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
                "promotion_receipt_sha256": sha256_file(marker_path),
                "promoter_script_sha256": sha256_file(Path(__file__)),
                "recovery_snapshot": rollback_snapshot_dir.relative_to(project_root).as_posix(),
                "recovery_snapshot_receipt_sha256": recovery_snapshot["receipt_sha256"],
                "restored_snapshot": snapshot_dir.relative_to(project_root).as_posix(),
                "restored_snapshot_receipt_sha256": snapshot["receipt_sha256"],
                "active_files": active_hashes(provider_root),
                "core_selection_changed": False,
            }
            if rollback_receipt["active_files"] != PARENT_HASHES:
                raise ValueError("Rollback did not restore pinned v56 hashes")
            atomic_replace(marker_path, json_bytes(rollback_receipt), suffix="v57-rollback-marker")
        except Exception as rollback_error:
            try:
                restore_snapshot(
                    provider_root,
                    rollback_snapshot_dir,
                    suffix="v57-rollback-recovery",
                    expected_hashes=marker["active_files"],
                )
            except Exception:
                remove_lock = False
                raise
            if active_hashes(provider_root) != marker["active_files"]:
                remove_lock = False
                raise RuntimeError(
                    "Rollback recovery did not restore the exact v57 files"
                ) from rollback_error
            raise
        return rollback_receipt
    finally:
        release_lock(lock_path, lock_handle, lock, remove=remove_lock)


def create_recovery_snapshot(
    provider_root: Path, snapshot_dir: Path, promotion_marker: dict[str, Any]
) -> dict[str, Any]:
    snapshot_dir.mkdir(parents=True, exist_ok=False)
    files: dict[str, str] = {}
    for name in ACTIVE_FILES:
        source = provider_root / name
        destination = snapshot_dir / name
        shutil.copy2(source, destination)
        files[name] = sha256_file(destination)
    marker = provider_root / PROMOTION_MARKER
    shutil.copy2(marker, snapshot_dir / "promotion-receipt-v57.json")
    files["promotion-receipt-v57.json"] = sha256_file(snapshot_dir / "promotion-receipt-v57.json")
    receipt = {
        "schema_version": "provider-series-v57-rollback-recovery-snapshot-v1",
        "captured_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "promotion_status": promotion_marker.get("status"),
        "files": files,
    }
    raw = json_bytes(receipt)
    write_exclusive(snapshot_dir / "snapshot-receipt.json", raw)
    write_exclusive(
        snapshot_dir / "snapshot-receipt.sha256",
        f"{sha256_bytes(raw)}  snapshot-receipt.json\n".encode("ascii"),
    )
    return {"receipt": receipt, "receipt_sha256": sha256_bytes(raw)}


def recover_interrupted(
    project_root: Path,
    candidate_root: Path,
    default_snapshot_dir: Path,
) -> dict[str, Any]:
    provider_root = project_root / "data/derived/annual_revision/provider_series"
    lock_path = provider_root / LOCK_NAME
    if lock_path.is_symlink() or not lock_path.is_file():
        raise FileNotFoundError(f"Persistent promotion lock is missing or unsafe: {lock_path}")
    initial_raw = lock_path.read_bytes()
    lock_document_corrupt = False
    try:
        initial_lock = read_lock_document(initial_raw)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        initial_lock = None
        lock_document_corrupt = True
    if initial_lock is not None:
        validate_stale_local_lock(initial_lock)

    handle = lock_path.open("r+b")
    lock_acquired = False
    finalized = False
    try:
        try:
            lock_advisory(handle)
            lock_acquired = True
        except OSError as error:
            raise RuntimeError(
                "Promotion lock is held by a live process; refusing recovery"
            ) from error
        handle.seek(0)
        locked_raw = handle.read()
        if locked_raw != initial_raw:
            raise RuntimeError("Promotion lock changed while recovery was acquiring it")
        if lock_document_corrupt:
            try:
                read_lock_document(locked_raw)
            except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
                lock = {
                    "schema_version": "provider-series-v57-promotion-lock-v1",
                    "status": "active",
                    "operation": "recovery",
                    "pid": os.getpid(),
                    "hostname": socket.gethostname(),
                    "repaired_from_corrupt_document_sha256": sha256_bytes(locked_raw),
                }
                write_locked_document(handle, lock)
            else:
                raise RuntimeError("Promotion lock changed during recovery")
        else:
            lock = read_lock_document(locked_raw)
            validate_stale_local_lock(lock)
            if lock.get("operation") not in {"promotion", "rollback", "recovery"}:
                raise ValueError("Persistent lock does not describe a v57 promotion or rollback")
        if lock.get("operation") not in {"promotion", "rollback", "recovery"}:
            raise ValueError("Persistent lock does not describe a v57 promotion or rollback")

        candidate_root = safe_path(candidate_root, must_exist=True)
        candidate_result = validate_candidate_against_parent_snapshot(project_root, candidate_root)
        audit = validate_audit_receipt(project_root, candidate_root)
        candidate_receipt = parse_object(candidate_root / "candidate-receipt.json")
        candidate_hashes = {
            active: sha256_file(candidate_root / filename)
            for active, filename in CANDIDATE_FILES.items()
        }
        if candidate_receipt.get("parent_files") != PARENT_HASHES:
            raise ValueError("Candidate parent pins no longer match the recovery lock")
        if lock.get("parent_files", PARENT_HASHES) != PARENT_HASHES:
            raise ValueError("Recovery lock parent pins do not match v56")
        locked_candidate_hashes = lock.get("candidate_files", candidate_hashes)
        if locked_candidate_hashes != candidate_hashes:
            raise ValueError("Recovery lock candidate pins do not match the verified v57 candidate")
        candidate_receipt_sha = sha256_file(candidate_root / "candidate-receipt.json")
        if lock.get("candidate_receipt_sha256", candidate_receipt_sha) != candidate_receipt_sha:
            raise ValueError("Recovery lock candidate receipt pin does not match v57")

        validate_active_sidecars(provider_root)
        before_hashes = active_hashes(provider_root)
        for name in ACTIVE_FILES:
            if before_hashes[name] not in {PARENT_HASHES[name], candidate_hashes[name]}:
                raise ValueError(
                    "Active file is neither the pinned v56 nor v57 version; "
                    f"refusing recovery: {name}"
                )

        marker_path = provider_root / PROMOTION_MARKER
        marker: dict[str, Any] | None = None
        if marker_path.exists() or marker_path.is_symlink():
            if marker_path.is_symlink():
                raise ValueError("Promotion marker is a symbolic link; refusing recovery")
            marker = parse_object(marker_path)
            if marker.get("revision") != "v57":
                raise ValueError("Promotion marker is not the audited v57 candidate")
            if marker.get("status") == "active" and marker.get("active_files") != candidate_hashes:
                raise ValueError("Active marker v57 pins differ from the verified candidate")
            if (
                marker.get("status") == "rolled_back"
                and marker.get("active_files") != PARENT_HASHES
            ):
                raise ValueError("Rolled-back marker pins differ from v56")
            if (
                marker.get("status") == "interrupted_recovered"
                and marker.get("active_files") != PARENT_HASHES
            ):
                raise ValueError("Recovered marker pins differ from v56")
            if marker.get("status") not in {"active", "rolled_back", "interrupted_recovered"}:
                raise ValueError("Promotion marker has an unsupported state")
            if marker.get("candidate_receipt_sha256") != candidate_receipt_sha:
                raise ValueError(
                    "Promotion marker candidate receipt pin differs from the candidate"
                )

        marker_snapshot_path = None
        marker_snapshot_sha = None
        if marker is not None:
            marker_snapshot_path = marker.get("pre_promotion_snapshot") or marker.get(
                "restored_snapshot"
            )
            marker_snapshot_sha = marker.get("pre_promotion_snapshot_receipt_sha256") or marker.get(
                "restored_snapshot_receipt_sha256"
            )
        locked_snapshot_path = lock.get("snapshot_dir")
        if (
            locked_snapshot_path is not None
            and marker_snapshot_path is not None
            and locked_snapshot_path != marker_snapshot_path
        ):
            raise ValueError("Recovery lock and promotion marker point to different snapshots")
        snapshot_dir_raw = locked_snapshot_path or marker_snapshot_path
        if snapshot_dir_raw is None:
            snapshot_dir = safe_path(default_snapshot_dir, must_exist=False)
        elif not isinstance(snapshot_dir_raw, str):
            raise ValueError("Recovery lock snapshot path is invalid")
        else:
            snapshot_dir = safe_path(project_root / snapshot_dir_raw, must_exist=False)
        if not snapshot_dir.is_relative_to(provider_root):
            raise ValueError("Pinned recovery snapshot is outside provider_series")

        locked_snapshot_sha = lock.get("snapshot_receipt_sha256")
        if (
            locked_snapshot_sha is not None
            and marker_snapshot_sha is not None
            and locked_snapshot_sha != marker_snapshot_sha
        ):
            raise ValueError("Recovery lock and promotion marker pin different snapshot receipts")
        snapshot_receipt_sha = locked_snapshot_sha or marker_snapshot_sha
        snapshot: dict[str, Any] | None = None
        if snapshot_receipt_sha is not None:
            snapshot_dir = safe_path(snapshot_dir, must_exist=True)
            snapshot = verify_snapshot(snapshot_dir)
            if snapshot["receipt_sha256"] != snapshot_receipt_sha:
                raise ValueError(
                    "Pinned v56 snapshot receipt hash does not match the lock or marker"
                )
            if snapshot["receipt"].get("candidate_receipt_sha256") != candidate_receipt_sha:
                raise ValueError("Pinned snapshot was created for a different candidate")
        elif before_hashes != PARENT_HASHES:
            raise ValueError(
                "Active files changed but no complete, pinned v56 snapshot is available"
            )
        elif snapshot_dir.exists():
            try:
                snapshot = verify_snapshot(snapshot_dir)
                if snapshot["receipt"].get("candidate_receipt_sha256") != candidate_receipt_sha:
                    snapshot = None
            except (OSError, ValueError, json.JSONDecodeError):
                snapshot = None

        uncommitted_snapshot_archive: Path | None = None
        uncommitted_snapshot_inventory: dict[str, str] = {}
        uncommitted_snapshot_receipt_sha: str | None = None
        quarantine_plan = lock.get("uncommitted_snapshot_quarantine")
        quarantine_eligible = (
            marker is None and snapshot_receipt_sha is None and before_hashes == PARENT_HASHES
        )
        if quarantine_plan is not None and not quarantine_eligible:
            raise ValueError(
                "Pinned uncommitted-snapshot quarantine is inconsistent with live state"
            )
        if quarantine_eligible and (snapshot_dir.exists() or quarantine_plan is not None):
            if snapshot is not None:
                uncommitted_snapshot_receipt_sha = snapshot["receipt_sha256"]
            (
                uncommitted_snapshot_archive,
                uncommitted_snapshot_inventory,
                quarantine_plan,
            ) = archive_uncommitted_snapshot(
                project_root,
                snapshot_dir,
                lock,
                handle,
                uncommitted_snapshot_receipt_sha,
            )
            uncommitted_snapshot_receipt_sha = quarantine_plan.get(
                "observed_snapshot_receipt_sha256"
            )
            # An unpinned snapshot is preserved for inspection, but is never used
            # as the recovery source. Active files are already the exact v56 pins.
            snapshot = None

        removed_staging = clean_interrupted_staging(provider_root)
        restored_files: list[str] = []
        if before_hashes != PARENT_HASHES:
            if snapshot is None:
                raise ValueError(
                    "A pinned v56 snapshot is required to restore changed active files"
                )
            stage_and_replace(
                provider_root,
                {name: snapshot_dir / name for name in ACTIVE_FILES},
                suffix="v57-interrupted-recovery",
            )
            restored_files = list(ACTIVE_FILES)
        after_hashes = active_hashes(provider_root)
        if after_hashes != PARENT_HASHES:
            raise RuntimeError("Interrupted-promotion recovery did not restore every v56 pin")

        recovered_at = datetime.now(UTC).isoformat(timespec="seconds")
        if quarantine_plan is not None:
            report_path = safe_path(
                project_root / quarantine_plan["recovery_receipt_path"], must_exist=False
            )
        else:
            recovery_stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
            report_path = (
                project_root
                / "data/runtime"
                / (f"{INTERRUPTED_RECOVERY_REPORT_PREFIX}{recovery_stamp}-{os.getpid()}.json")
            )
        locked_recovery_report_path = lock.get("recovery_receipt_path")
        if (
            locked_recovery_report_path is not None
            and locked_recovery_report_path != report_path.relative_to(project_root).as_posix()
        ):
            raise ValueError("Recovery lock and quarantine plan point to different receipts")
        recovery_receipt: dict[str, Any] = {
            "schema_version": "provider-series-v57-interrupted-recovery-v1",
            "status": "recovered_to_v56",
            "recovered_at_utc": recovered_at,
            "lock_owner_pid": (
                quarantine_plan.get("lock_owner_pid")
                if quarantine_plan
                else (initial_lock or {}).get("pid")
            ),
            "lock_owner_hostname": (
                quarantine_plan.get("lock_owner_hostname")
                if quarantine_plan
                else (initial_lock or {}).get("hostname")
            ),
            "lock_operation": (
                quarantine_plan.get("lock_operation") if quarantine_plan else lock.get("operation")
            ),
            "candidate": candidate_root.name,
            "candidate_receipt_sha256": candidate_receipt_sha,
            "independent_audit_receipt_sha256": audit["sha256"],
            "snapshot_dir": snapshot_dir.relative_to(project_root).as_posix(),
            "snapshot_receipt_sha256": snapshot["receipt_sha256"] if snapshot else None,
            "uncommitted_snapshot_quarantined_to": (
                uncommitted_snapshot_archive.relative_to(project_root).as_posix()
                if uncommitted_snapshot_archive
                else None
            ),
            "uncommitted_snapshot_observed_receipt_sha256": uncommitted_snapshot_receipt_sha,
            "uncommitted_snapshot_inventory": uncommitted_snapshot_inventory,
            "uncommitted_snapshot_inventory_sha256": (
                quarantine_plan.get("inventory_sha256") if quarantine_plan else None
            ),
            "uncommitted_snapshot_disposition": (
                "preserved by atomic directory move into data/runtime; not trusted or used "
                "for recovery"
                if uncommitted_snapshot_archive
                else None
            ),
            "candidate_verification": candidate_result,
            "candidate_verification_context": (
                "verified against the candidate's pinned v56 snapshot; live active files "
                "are validated separately against v56/v57 hashes"
            ),
            "active_hashes_before": before_hashes,
            "restored_files": restored_files,
            "removed_interrupted_staging_files": removed_staging,
            "active_hashes_after": after_hashes,
            "promotion_marker_present_before": marker is not None,
            "lock_document_repaired": lock_document_corrupt,
            "promoter_script_sha256": sha256_file(Path(__file__)),
            "replacement_atomicity": (
                "per-file only; readers may observe mixed versions until recovery completes"
            ),
            "recovery_receipt_path": report_path.relative_to(project_root).as_posix(),
        }
        recovery_sha, recovery_receipt = persist_or_reuse_recovery_receipt(
            project_root,
            report_path,
            recovery_receipt,
            lock.get("recovery_receipt_sha256"),
        )
        recovery_receipt["recovery_receipt_path"] = str(report_path)
        recovery_receipt["recovery_receipt_sha256"] = recovery_sha

        if marker is not None and marker.get("status") == "active":
            recovered_marker = {
                **marker,
                "status": "interrupted_recovered",
                "recovered_at_utc": recovered_at,
                "recovery_receipt_path": report_path.relative_to(project_root).as_posix(),
                "recovery_receipt_sha256": recovery_sha,
                "active_files": PARENT_HASHES,
            }
            atomic_replace(
                marker_path,
                json_bytes(recovered_marker),
                suffix="v57-interrupted-recovery-marker",
            )

        lock["recovery_receipt_path"] = report_path.relative_to(project_root).as_posix()
        lock["recovery_receipt_sha256"] = recovery_sha
        lock["recovered_files"] = restored_files
        release_lock(lock_path, handle, lock, remove=True)
        finalized = True
        return recovery_receipt
    finally:
        if not finalized:
            if lock_acquired and not handle.closed:
                try:
                    unlock_advisory(handle)
                finally:
                    handle.close()
            elif not handle.closed:
                handle.close()


def persist_dry_run_report(project_root: Path, report_path: Path, result: dict[str, Any]) -> str:
    report_path = safe_path(report_path, must_exist=False)
    runtime_root = safe_path(project_root / "data/runtime", must_exist=True)
    if not report_path.is_relative_to(runtime_root):
        raise ValueError("Dry-run report must be written inside data/runtime")
    sidecar_path = report_path.with_name(report_path.name + ".sha256")
    if report_path.exists() or report_path.is_symlink():
        raise FileExistsError(f"Dry-run report already exists: {report_path}")
    if sidecar_path.exists() or sidecar_path.is_symlink():
        raise FileExistsError(f"Dry-run report sidecar already exists: {sidecar_path}")
    raw = json_bytes(result)
    digest = sha256_bytes(raw)
    report_written = False
    try:
        write_exclusive(report_path, raw)
        report_written = True
        write_recovery_receipt_sidecar(sidecar_path, digest)
    except Exception:
        if report_written and report_path.is_file() and not report_path.is_symlink():
            report_path.unlink()
        raise
    return digest


def write_recovery_receipt_sidecar(sidecar_path: Path, digest: str) -> None:
    expected = f"{digest}  {sidecar_path.name[:-7]}\n".encode("ascii")
    temporary = sidecar_path.with_name(f".{sidecar_path.name}.recovery.tmp")
    if sidecar_path.exists() or sidecar_path.is_symlink():
        if not sidecar_matches(sidecar_path, digest, sidecar_path.name[:-7]):
            raise ValueError("Existing interrupted-recovery receipt sidecar is invalid")
        return
    if temporary.is_symlink():
        raise ValueError("Interrupted-recovery sidecar staging path is a symbolic link")
    if temporary.exists():
        if not temporary.is_file() or temporary.read_bytes() != expected:
            raise ValueError("Interrupted-recovery sidecar staging file is invalid")
    else:
        write_exclusive(temporary, expected)
    os.replace(temporary, sidecar_path)


def persist_or_reuse_recovery_receipt(
    project_root: Path,
    report_path: Path,
    receipt: dict[str, Any],
    locked_sha256: str | None,
) -> tuple[str, dict[str, Any]]:
    report_path = safe_path(report_path, must_exist=False)
    runtime_root = safe_path(project_root / "data/runtime", must_exist=True)
    if not report_path.is_relative_to(runtime_root):
        raise ValueError("Interrupted-recovery receipt must be inside data/runtime")
    sidecar_path = report_path.with_name(report_path.name + ".sha256")
    report_exists = report_path.exists() or report_path.is_symlink()
    sidecar_exists = sidecar_path.exists() or sidecar_path.is_symlink()
    if not report_exists and not sidecar_exists:
        if locked_sha256 is not None:
            raise FileNotFoundError("Recovery lock pins a receipt that is missing")
        digest = persist_dry_run_report(project_root, report_path, receipt)
        return digest, receipt
    if not report_path.is_file() or report_path.is_symlink() or sidecar_path.is_symlink():
        raise ValueError("Interrupted-recovery receipt or sidecar is incomplete or unsafe")

    digest = sha256_file(report_path)
    if locked_sha256 is not None and locked_sha256 != digest:
        raise ValueError("Recovery lock receipt pin differs from the existing receipt")
    existing = parse_object(report_path)
    immutable_fields = (
        "schema_version",
        "status",
        "lock_owner_pid",
        "lock_owner_hostname",
        "lock_operation",
        "candidate",
        "candidate_receipt_sha256",
        "independent_audit_receipt_sha256",
        "snapshot_dir",
        "snapshot_receipt_sha256",
        "uncommitted_snapshot_quarantined_to",
        "uncommitted_snapshot_observed_receipt_sha256",
        "uncommitted_snapshot_inventory",
        "uncommitted_snapshot_inventory_sha256",
        "uncommitted_snapshot_disposition",
        "active_hashes_before",
        "restored_files",
        "active_hashes_after",
        "promotion_marker_present_before",
        "promoter_script_sha256",
        "replacement_atomicity",
        "recovery_receipt_path",
    )
    if any(existing.get(field) != receipt.get(field) for field in immutable_fields):
        raise ValueError("Existing recovery receipt differs from the lock-pinned recovery state")
    if sidecar_exists:
        if not sidecar_matches(sidecar_path, digest, report_path.name):
            raise ValueError("Interrupted-recovery receipt sidecar does not match")
    else:
        write_recovery_receipt_sidecar(sidecar_path, digest)
    return digest, existing


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, default=Path("."))
    parser.add_argument("--candidate-dir", type=Path, default=CANDIDATE_REL)
    parser.add_argument("--snapshot-dir", type=Path)
    parser.add_argument("--rollback-snapshot-dir", type=Path)
    parser.add_argument("--report", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--activate", action="store_true", help="Promote after a verified snapshot.")
    mode.add_argument("--rollback", action="store_true", help="Restore the exact pre-v57 snapshot.")
    mode.add_argument(
        "--recover-interrupted",
        action="store_true",
        help="Restore pinned v56 files after a crashed promotion or rollback.",
    )
    args = parser.parse_args()
    project_root = safe_path(args.project_root, must_exist=True)
    provider_root = project_root / "data/derived/annual_revision/provider_series"
    candidate_root = safe_path(project_root / args.candidate_dir, must_exist=True)
    snapshot_dir_arg = args.snapshot_dir or (
        Path("data/derived/annual_revision/provider_series") / SNAPSHOT_NAME
    )
    rollback_snapshot_dir_arg = args.rollback_snapshot_dir or (
        Path("data/derived/annual_revision/provider_series") / ROLLBACK_SNAPSHOT_NAME
    )
    snapshot_dir = safe_path(
        snapshot_dir_arg if snapshot_dir_arg.is_absolute() else project_root / snapshot_dir_arg,
        must_exist=False,
    )
    rollback_snapshot_dir = safe_path(
        rollback_snapshot_dir_arg
        if rollback_snapshot_dir_arg.is_absolute()
        else project_root / rollback_snapshot_dir_arg,
        must_exist=False,
    )
    if args.recover_interrupted:
        if args.report is not None:
            raise ValueError("--report is supported only during a dry-run")
        result = recover_interrupted(project_root, candidate_root, snapshot_dir)
    elif args.rollback:
        if not rollback_snapshot_dir.is_relative_to(provider_root):
            raise ValueError("Rollback recovery snapshot must stay inside provider_series")
        if not snapshot_dir.is_relative_to(provider_root):
            raise ValueError("Snapshot directory must stay inside provider_series")
        if args.report is not None:
            raise ValueError("--report is supported only during a dry-run")
        result = rollback(project_root, rollback_snapshot_dir)
    elif args.activate:
        if not snapshot_dir.is_relative_to(provider_root):
            raise ValueError("Snapshot directory must stay inside provider_series")
        if not rollback_snapshot_dir.is_relative_to(provider_root):
            raise ValueError("Rollback recovery snapshot must stay inside provider_series")
        if args.report is not None:
            raise ValueError("--report is supported only during a dry-run")
        result = activate(
            project_root,
            candidate_root,
            snapshot_dir,
            rollback_snapshot_dir,
        )
    else:
        report_path_arg = args.report or DRY_RUN_REPORT_REL
        report_path = (
            report_path_arg if report_path_arg.is_absolute() else project_root / report_path_arg
        )
        before_hashes = active_hashes(provider_root)
        before_stats = {name: (provider_root / name).stat().st_mtime_ns for name in ACTIVE_FILES}
        result = preflight(
            project_root,
            candidate_root,
            snapshot_dir,
            rollback_snapshot_dir,
        )
        after_hashes = active_hashes(provider_root)
        after_stats = {name: (provider_root / name).stat().st_mtime_ns for name in ACTIVE_FILES}
        if after_hashes != before_hashes or after_stats != before_stats:
            raise RuntimeError("Dry-run changed an active provider-series file")
        result["operation"] = "dry-run"
        result["promoter_script_sha256"] = sha256_file(Path(__file__))
        result["previous_r2_script_sha256"] = PREVIOUS_R2_SCRIPT_SHA256
        result["previous_r2_dry_run_receipt_sha256"] = PREVIOUS_R2_DRY_RUN_SHA256
        result["previous_r2_source_archive_status"] = R2_SOURCE_ARCHIVE_STATUS
        result["previous_r5_script_sha256"] = PREVIOUS_R5_SCRIPT_SHA256
        result["previous_r5_dry_run_receipt_sha256"] = PREVIOUS_R5_DRY_RUN_SHA256
        result["previous_r5_source_archive_status"] = PREVIOUS_R5_SOURCE_ARCHIVE_STATUS
        result["preliminary_r6_script_sha256"] = PRELIMINARY_R6_SCRIPT_SHA256
        result["preliminary_r6_dry_run_receipt_sha256"] = PRELIMINARY_R6_DRY_RUN_SHA256
        result["replacement_atomicity"] = (
            "per-file only; readers must not treat the three-file update as one atomic transaction"
        )
        result["interrupted_recovery_policy"] = {
            "active_file_validation": (
                "each active file must match its pinned v56 or v57 hash; changed files require "
                "a complete snapshot receipt pinned by the stale lock or promotion marker"
            ),
            "incomplete_snapshot_with_v56_active": (
                "persist the exact data/runtime destination and complete file/directory "
                "inventory plus its hash in the stale lock before the atomic directory move; "
                "a retry validates and reuses that destination and deterministic receipt, then "
                "permits a fresh preflight; never trust the snapshot as a recovery source"
            ),
            "quarantine_resume": (
                "if source exists, it must match the lock-pinned inventory before moving; if "
                "source is absent, the exact pinned archive must exist and match; both or neither "
                "path, an inventory mismatch, or a receipt mismatch fails closed"
            ),
            "incomplete_snapshot_with_changed_active": "fail closed; do not modify active files",
        }
        result["active_hashes_before"] = before_hashes
        result["active_hashes_after"] = after_hashes
        result["active_files_written"] = False
        result["writes"] = {
            "active_provider_files": False,
            "pre_promotion_snapshot": False,
            "rollback_recovery_snapshot": False,
            "promotion_marker": False,
            "promotion_lock": False,
            "dry_run_report_and_sidecar": True,
        }
        result["dry_run_report_path"] = str(report_path)
        result["activation_command"] = (
            "uv run --frozen python scripts/promote_uk_officialcharts_v57_candidate.py "
            "--project-root . --activate"
        )
        result["rollback_command"] = (
            "uv run --frozen python scripts/promote_uk_officialcharts_v57_candidate.py "
            "--project-root . --rollback"
        )
        result["recovery_command"] = (
            "uv run --frozen python scripts/promote_uk_officialcharts_v57_candidate.py "
            "--project-root . --recover-interrupted"
        )
    if not args.activate and not args.rollback and not args.recover_interrupted:
        result["dry_run_report_sha256"] = persist_dry_run_report(project_root, report_path, result)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
