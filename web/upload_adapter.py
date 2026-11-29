"""Browser-independent adapter for staging freight audit uploads."""

from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from services.upload_ingestion import (
    CsvCellBudget,
    XlsxExpansionBudget,
    ingest_uploaded_file,
)
from services.workspace import AuditWorkspace, create_audit_workspace
from web.guest_session import validate_guest_session_id
from web.workspace_ownership import (
    authorize_workspace_access,
    register_workspace_ownership,
)
from web.upload_policy import (
    ALLOWED_UPLOAD_ROLES,
    MAX_SUBMISSION_FILES,
    UPLOAD_ROLE_FORMATS,
)


MAX_SUBMISSION_BYTES = 75 * 1024 * 1024
MAX_SUBMISSION_EXPANDED_BYTES = 500 * 1024 * 1024
MAX_SUBMISSION_CSV_CELLS = 10_000_000


@dataclass(frozen=True)
class UploadPayload:
    filename: str
    content: bytes


@dataclass(frozen=True)
class StagedAudit:
    workspace: AuditWorkspace
    files: dict[str, Path]


def validate_submission_roles(
    uploads: Mapping[str, UploadPayload | None],
) -> None:
    """Reject unsupported roles and excessive submission entries."""

    if not isinstance(uploads, Mapping):
        raise TypeError("Uploads must be a mapping.")

    if len(uploads) > MAX_SUBMISSION_FILES:
        raise ValueError(
            "Submission exceeds the maximum of six upload roles."
        )

    for role in uploads:
        if not isinstance(role, str):
            raise TypeError("Upload role must be a string.")

        if role not in ALLOWED_UPLOAD_ROLES:
            raise ValueError("Unsupported upload role.")


def validate_submission_size(
    uploads: Mapping[str, UploadPayload | None],
) -> None:
    """Reject submissions exceeding the combined upload limit."""

    total_bytes = 0

    for uploaded in uploads.values():
        if uploaded is None:
            continue

        if not isinstance(uploaded, UploadPayload):
            raise TypeError("Invalid upload payload.")

        if not isinstance(uploaded.content, bytes):
            raise TypeError("Uploaded content must be bytes.")

        total_bytes += len(uploaded.content)

        if total_bytes > MAX_SUBMISSION_BYTES:
            raise ValueError(
                "Combined uploads exceed the 75 MiB submission limit."
            )


def validate_submission_formats(
    uploads: Mapping[str, UploadPayload | None],
) -> None:
    """Enforce the permitted file formats for each upload role."""

    for role, uploaded in uploads.items():
        if uploaded is None:
            continue

        if not isinstance(uploaded.filename, str):
            raise TypeError("Uploaded filename must be a string.")

        extension = Path(uploaded.filename).suffix.lower()

        if extension not in UPLOAD_ROLE_FORMATS[role]:
            allowed = ", ".join(
                sorted(UPLOAD_ROLE_FORMATS[role])
            )

            raise ValueError(
                f"Unsupported file format for {role}. "
                f"Allowed formats: {allowed}."
            )


def stage_browser_uploads(
    *,
    workspace_base: Path,
    uploads: Mapping[str, UploadPayload | None],
    guest_session_id: str,
) -> StagedAudit:
    """Create an owned workspace and stage submitted files."""

    validate_guest_session_id(guest_session_id)
    validate_submission_roles(uploads)

    invoice = uploads.get("invoice")

    if invoice is None:
        raise ValueError("A carrier invoice is required.")

    validate_submission_size(uploads)
    validate_submission_formats(uploads)

    expansion_budget = XlsxExpansionBudget(
        MAX_SUBMISSION_EXPANDED_BYTES
    )

    csv_budget = CsvCellBudget(
        MAX_SUBMISSION_CSV_CELLS
    )

    workspace = create_audit_workspace(workspace_base)

    register_workspace_ownership(
        workspace=workspace,
        guest_session_id=guest_session_id,
    )

    authorize_workspace_access(
        workspace=workspace,
        guest_session_id=guest_session_id,
    )

    staged_files: dict[str, Path] = {}

    # Retain incomplete workspaces on failure.
    # Automatic deletion is disabled until a separately
    # controlled cleanup policy is implemented.
    for label, uploaded in uploads.items():
        if uploaded is None:
            continue

        staged_files[label] = ingest_uploaded_file(
            workspace=workspace,
            filename=uploaded.filename,
            content=uploaded.content,
            expansion_budget=expansion_budget,
            csv_budget=csv_budget,
        )

    return StagedAudit(
        workspace=workspace,
        files=staged_files,
    )
