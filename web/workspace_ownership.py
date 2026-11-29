"""Guest ownership model for browser audit workspaces."""

import hashlib
import json
import os
import stat
import hmac
import re
from dataclasses import asdict, dataclass

from services.workspace import (
    AuditWorkspace,
    validate_workspace_identity,
    verify_open_directory_identity,
    verify_private_workspace_directory,
)

from web.guest_session import validate_guest_session_id


OWNER_FILENAME = ".owner.json"
OWNER_PENDING_FILENAME = ".owner.pending"
OWNER_CLAIM_FILENAME = ".owner.claim"
OWNER_SCHEMA_VERSION = 1
MAX_OWNER_RECORD_BYTES = 1024

WORKSPACE_ID_PATTERN = re.compile(r"[0-9a-f]{32}")
OWNER_DIGEST_PATTERN = re.compile(r"[0-9a-f]{64}")


def validate_workspace_id(workspace_id: str) -> None:
    """Reject malformed workspace identifiers."""

    if not isinstance(workspace_id, str):
        raise TypeError("Workspace identifier must be a string.")

    if WORKSPACE_ID_PATTERN.fullmatch(workspace_id) is None:
        raise ValueError("Invalid workspace identifier.")


def guest_owner_digest(guest_session_id: str) -> str:
    """Derive an ownership digest without storing the raw identity."""

    validate_guest_session_id(guest_session_id)

    return hashlib.sha256(
        guest_session_id.encode("ascii")
    ).hexdigest()


@dataclass(frozen=True)
class WorkspaceOwnership:
    """Validated ownership record for one browser workspace."""

    schema_version: int
    workspace_id: str
    owner_digest: str

    def __post_init__(self) -> None:
        if (
            type(self.schema_version) is not int
            or self.schema_version != OWNER_SCHEMA_VERSION
        ):
            raise ValueError("Unsupported ownership schema version.")

        validate_workspace_id(self.workspace_id)

        if (
            not isinstance(self.owner_digest, str)
            or OWNER_DIGEST_PATTERN.fullmatch(
                self.owner_digest
            ) is None
        ):
            raise ValueError("Invalid workspace owner digest.")


def build_workspace_ownership(
    *,
    workspace_id: str,
    guest_session_id: str,
) -> WorkspaceOwnership:
    """Build an ownership record for a validated guest."""

    return WorkspaceOwnership(
        schema_version=OWNER_SCHEMA_VERSION,
        workspace_id=workspace_id,
        owner_digest=guest_owner_digest(guest_session_id),
    )


def verify_workspace_ownership(
    *,
    ownership: WorkspaceOwnership,
    workspace_id: str,
    guest_session_id: str,
) -> None:
    """Reject access unless both workspace and guest match."""

    if not isinstance(ownership, WorkspaceOwnership):
        raise TypeError("Expected a WorkspaceOwnership record.")

    validate_workspace_id(workspace_id)

    expected_digest = guest_owner_digest(guest_session_id)

    workspace_matches = hmac.compare_digest(
        ownership.workspace_id,
        workspace_id,
    )

    owner_matches = hmac.compare_digest(
        ownership.owner_digest,
        expected_digest,
    )

    if not workspace_matches or not owner_matches:
        raise PermissionError("Workspace access denied.")



def register_workspace_ownership(
    *,
    workspace: AuditWorkspace,
    guest_session_id: str,
) -> WorkspaceOwnership:
    """Reserve and publish ownership of a new browser workspace."""

    validate_workspace_identity(workspace)

    ownership = build_workspace_ownership(
        workspace_id=workspace.workspace_id,
        guest_session_id=guest_session_id,
    )

    payload = (
        json.dumps(
            asdict(ownership),
            sort_keys=True,
            separators=(",", ":"),
        ) + "\n"
    ).encode("utf-8")

    required_flags = (
        "O_NOFOLLOW",
        "O_DIRECTORY",
        "O_EXCL",
    )

    if not all(hasattr(os, flag) for flag in required_flags):
        raise RuntimeError(
            "Secure ownership registration is unsupported."
        )

    directory_flags = (
        os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    )

    base_fd = os.open(
        workspace.root.parent,
        directory_flags,
    )

    try:
        root_fd = os.open(
            workspace.workspace_id,
            directory_flags,
            dir_fd=base_fd,
        )

        try:
            verify_open_directory_identity(
                root_fd,
                workspace.root,
            )
            verify_private_workspace_directory(root_fd)

            try:
                os.stat(
                    OWNER_FILENAME,
                    dir_fd=root_fd,
                    follow_symlinks=False,
                )
            except FileNotFoundError:
                pass
            else:
                raise PermissionError(
                    "Workspace ownership already registered."
                )

            # Permanently reserve registration before creating
            # the temporary ownership publication marker.
            try:
                claim_fd = os.open(
                    OWNER_CLAIM_FILENAME,
                    os.O_WRONLY
                    | os.O_CREAT
                    | os.O_EXCL
                    | os.O_NOFOLLOW,
                    0o600,
                    dir_fd=root_fd,
                )
            except FileExistsError as exc:
                raise PermissionError(
                    "Workspace ownership already registered "
                    "or reserved."
                ) from exc

            try:
                os.fchmod(claim_fd, 0o600)
            finally:
                os.close(claim_fd)

            try:
                owner_fd = os.open(
                    OWNER_PENDING_FILENAME,
                    os.O_WRONLY
                    | os.O_CREAT
                    | os.O_EXCL
                    | os.O_NOFOLLOW,
                    0o600,
                    dir_fd=root_fd,
                )
            except FileExistsError as exc:
                raise PermissionError(
                    "Workspace ownership already registered "
                    "or reserved."
                ) from exc

            try:
                os.fchmod(owner_fd, 0o600)

                with os.fdopen(
                    owner_fd, "wb", closefd=False
                ) as owner_file:
                    owner_file.write(payload)
                    owner_file.flush()
                    os.fsync(owner_fd)

                info = os.fstat(owner_fd)

                pending = os.stat(
                    OWNER_PENDING_FILENAME,
                    dir_fd=root_fd,
                    follow_symlinks=False,
                )

                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_uid != os.getuid()
                    or stat.S_IMODE(info.st_mode) != 0o600
                    or info.st_nlink != 1
                    or info.st_size != len(payload)
                    or pending.st_dev != info.st_dev
                    or pending.st_ino != info.st_ino
                ):
                    raise PermissionError(
                        "Invalid pending ownership record."
                    )

                verify_open_directory_identity(
                    root_fd,
                    workspace.root,
                )
                verify_private_workspace_directory(root_fd)

                try:
                    os.link(
                        OWNER_PENDING_FILENAME,
                        OWNER_FILENAME,
                        src_dir_fd=root_fd,
                        dst_dir_fd=root_fd,
                        follow_symlinks=False,
                    )
                except FileExistsError as exc:
                    raise PermissionError(
                        "Workspace ownership already registered."
                    ) from exc

                os.fsync(root_fd)

                os.unlink(
                    OWNER_PENDING_FILENAME,
                    dir_fd=root_fd,
                )

            finally:
                os.close(owner_fd)

        finally:
            os.close(root_fd)

    finally:
        os.close(base_fd)

    return ownership


def _unique_json_object(pairs):
    """Reject duplicate JSON keys."""

    result = {}

    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate ownership record field.")

        result[key] = value

    return result


def read_workspace_ownership(
    *,
    workspace: AuditWorkspace,
) -> WorkspaceOwnership:
    """Read a private, validated workspace ownership record."""

    validate_workspace_identity(workspace)

    required_flags = (
        "O_NOFOLLOW",
        "O_DIRECTORY",
        "O_NONBLOCK",
    )

    if not all(hasattr(os, flag) for flag in required_flags):
        raise RuntimeError(
            "Secure ownership reading is unsupported."
        )

    directory_flags = (
        os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    )

    try:
        base_fd = os.open(
            workspace.root.parent,
            directory_flags,
        )

        try:
            root_fd = os.open(
                workspace.workspace_id,
                directory_flags,
                dir_fd=base_fd,
            )

            try:
                verify_open_directory_identity(
                    root_fd,
                    workspace.root,
                )
                verify_private_workspace_directory(root_fd)

                try:
                    os.stat(
                        OWNER_PENDING_FILENAME,
                        dir_fd=root_fd,
                        follow_symlinks=False,
                    )
                except FileNotFoundError:
                    pass
                else:
                    raise PermissionError(
                        "Workspace ownership is incomplete."
                    )

                owner_fd = os.open(
                    OWNER_FILENAME,
                    os.O_RDONLY
                    | os.O_NOFOLLOW
                    | os.O_NONBLOCK,
                    dir_fd=root_fd,
                )

                try:
                    info = os.fstat(owner_fd)

                    if not stat.S_ISREG(info.st_mode):
                        raise ValueError(
                            "Ownership record is not a regular file."
                        )

                    if info.st_uid != os.getuid():
                        raise PermissionError(
                            "Invalid ownership record file owner."
                        )

                    if stat.S_IMODE(info.st_mode) != 0o600:
                        raise PermissionError(
                            "Insecure ownership record permissions."
                        )

                    if info.st_nlink != 1:
                        raise ValueError(
                            "Invalid ownership record link count."
                        )

                    if not (
                        0 < info.st_size <= MAX_OWNER_RECORD_BYTES
                    ):
                        raise ValueError(
                            "Invalid ownership record size."
                        )

                    with os.fdopen(
                        owner_fd, "rb", closefd=False
                    ) as owner_file:
                        payload = owner_file.read(
                            MAX_OWNER_RECORD_BYTES + 1
                        )

                    if (
                        len(payload) != info.st_size
                        or len(payload) > MAX_OWNER_RECORD_BYTES
                    ):
                        raise ValueError(
                            "Ownership record size changed."
                        )

                    current = os.stat(
                        OWNER_FILENAME,
                        dir_fd=root_fd,
                        follow_symlinks=False,
                    )

                    final = os.fstat(owner_fd)

                    if (
                        current.st_dev != info.st_dev
                        or current.st_ino != info.st_ino
                        or final.st_size != info.st_size
                        or final.st_mtime_ns != info.st_mtime_ns
                        or final.st_ctime_ns != info.st_ctime_ns
                        or final.st_nlink != 1
                    ):
                        raise ValueError(
                            "Ownership record identity changed."
                        )

                    verify_open_directory_identity(
                        root_fd,
                        workspace.root,
                    )
                    verify_private_workspace_directory(root_fd)

                finally:
                    os.close(owner_fd)

            finally:
                os.close(root_fd)

        finally:
            os.close(base_fd)

        record = json.loads(
            payload.decode("utf-8"),
            object_pairs_hook=_unique_json_object,
        )

        expected_fields = {
            "schema_version",
            "workspace_id",
            "owner_digest",
        }

        if (
            not isinstance(record, dict)
            or set(record) != expected_fields
        ):
            raise ValueError(
                "Invalid ownership record structure."
            )

        ownership = WorkspaceOwnership(**record)

        if not hmac.compare_digest(
            ownership.workspace_id,
            workspace.workspace_id,
        ):
            raise PermissionError(
                "Ownership workspace mismatch."
            )

        return ownership

    except (
        OSError,
        ValueError,
        TypeError,
        RecursionError,
    ) as exc:
        raise PermissionError(
            "Workspace access denied."
        ) from exc


def authorize_workspace_access(
    *,
    workspace: AuditWorkspace,
    guest_session_id: str,
) -> None:
    """Authorize a guest against persistent workspace ownership."""

    try:
        validate_guest_session_id(guest_session_id)

        ownership = read_workspace_ownership(
            workspace=workspace,
        )

        verify_workspace_ownership(
            ownership=ownership,
            workspace_id=workspace.workspace_id,
            guest_session_id=guest_session_id,
        )

    except (OSError, ValueError, TypeError) as exc:
        raise PermissionError(
            "Workspace access denied."
        ) from exc
