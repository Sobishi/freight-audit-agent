"""Validate browser upload sizes before payload extraction."""

from typing import Mapping, Protocol

from services.upload_ingestion import MAX_UPLOAD_BYTES
from web.upload_adapter import (
    MAX_SUBMISSION_BYTES,
    validate_submission_roles,
)


class SizedUpload(Protocol):
    """Minimum metadata required for upload size validation."""

    @property
    def size(self) -> int:
        ...


def validate_browser_upload_sizes(
    uploads: Mapping[str, SizedUpload | None],
) -> int:
    """Validate upload sizes and return the combined byte count."""

    validate_submission_roles(uploads)

    total_bytes = 0

    for role, uploaded in uploads.items():
        if uploaded is None:
            continue

        size = getattr(uploaded, "size", None)

        if type(size) is not int:
            raise TypeError(
                f"Invalid upload size metadata for {role}."
            )

        if size < 0:
            raise ValueError(
                f"Invalid negative upload size for {role}."
            )

        if size == 0:
            raise ValueError(
                f"Uploaded file for {role} cannot be empty."
            )

        if size > MAX_UPLOAD_BYTES:
            raise ValueError(
                f"Uploaded file for {role} exceeds the 25 MiB limit."
            )

        total_bytes += size

        if total_bytes > MAX_SUBMISSION_BYTES:
            raise ValueError(
                "Combined uploads exceed the 75 MiB submission limit."
            )

    return total_bytes
