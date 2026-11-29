"""Security tests for browser workspace ownership."""

import hashlib
from dataclasses import FrozenInstanceError, asdict

import pytest

from web.workspace_ownership import (
    OWNER_FILENAME,
    OWNER_SCHEMA_VERSION,
    WorkspaceOwnership,
    build_workspace_ownership,
    guest_owner_digest,
    validate_workspace_id,
    verify_workspace_ownership,
)


GUEST_A = "a" * 64
GUEST_B = "b" * 64
WORKSPACE_A = "1" * 32
WORKSPACE_B = "2" * 32


@pytest.fixture
def ownership():
    return build_workspace_ownership(
        workspace_id=WORKSPACE_A,
        guest_session_id=GUEST_A,
    )


def test_ownership_constants():
    assert OWNER_FILENAME == ".owner.json"
    assert OWNER_SCHEMA_VERSION == 1


def test_owner_digest_matches_sha256():
    expected = hashlib.sha256(
        GUEST_A.encode("ascii")
    ).hexdigest()

    assert guest_owner_digest(GUEST_A) == expected


def test_owner_digest_is_deterministic():
    assert guest_owner_digest(GUEST_A) == guest_owner_digest(
        GUEST_A
    )


def test_distinct_guests_have_distinct_digests():
    assert guest_owner_digest(GUEST_A) != guest_owner_digest(
        GUEST_B
    )


def test_ownership_record_structure(ownership):
    assert asdict(ownership) == {
        "schema_version": 1,
        "workspace_id": WORKSPACE_A,
        "owner_digest": guest_owner_digest(GUEST_A),
    }


def test_raw_guest_identity_not_stored(ownership):
    assert GUEST_A not in repr(ownership)
    assert GUEST_A not in str(asdict(ownership))


def test_ownership_record_is_immutable(ownership):
    with pytest.raises(FrozenInstanceError):
        ownership.owner_digest = guest_owner_digest(GUEST_B)


def test_correct_guest_authorized(ownership):
    verify_workspace_ownership(
        ownership=ownership,
        workspace_id=WORKSPACE_A,
        guest_session_id=GUEST_A,
    )


@pytest.mark.parametrize(
    "workspace_id,guest_id",
    [
        (WORKSPACE_A, GUEST_B),
        (WORKSPACE_B, GUEST_A),
        (WORKSPACE_B, GUEST_B),
    ],
)
def test_unauthorized_access_denied(
    ownership, workspace_id, guest_id
):
    with pytest.raises(
        PermissionError, match="Workspace access denied"
    ):
        verify_workspace_ownership(
            ownership=ownership,
            workspace_id=workspace_id,
            guest_session_id=guest_id,
        )


def test_guest_can_own_multiple_workspaces():
    for workspace_id in (WORKSPACE_A, WORKSPACE_B):
        record = build_workspace_ownership(
            workspace_id=workspace_id,
            guest_session_id=GUEST_A,
        )

        verify_workspace_ownership(
            ownership=record,
            workspace_id=workspace_id,
            guest_session_id=GUEST_A,
        )


@pytest.mark.parametrize(
    "workspace_id",
    [
        "",
        "1" * 31,
        "1" * 33,
        "g" * 32,
        "A" * 32,
        "../" + "1" * 29,
        "1" * 32 + "\n",
    ],
)
def test_malformed_workspace_id_rejected(workspace_id):
    with pytest.raises(ValueError):
        validate_workspace_id(workspace_id)


@pytest.mark.parametrize(
    "workspace_id",
    [None, 123, True, [], {}],
)
def test_non_string_workspace_id_rejected(workspace_id):
    with pytest.raises(TypeError):
        validate_workspace_id(workspace_id)


@pytest.mark.parametrize(
    "guest_id",
    [
        "",
        "a" * 63,
        "a" * 65,
        "g" * 64,
        "A" * 64,
        "../" + "a" * 61,
        "a" * 64 + "\n",
    ],
)
def test_malformed_guest_identity_rejected(guest_id):
    with pytest.raises(ValueError):
        guest_owner_digest(guest_id)


@pytest.mark.parametrize(
    "guest_id",
    [None, 123, True, [], {}],
)
def test_non_string_guest_identity_rejected(guest_id):
    with pytest.raises(TypeError):
        guest_owner_digest(guest_id)


@pytest.mark.parametrize(
    "version",
    [0, 2, -1, True, False, "1", 1.0, None],
)
def test_unsupported_schema_version_rejected(version):
    with pytest.raises(
        ValueError, match="Unsupported ownership schema"
    ):
        WorkspaceOwnership(
            schema_version=version,
            workspace_id=WORKSPACE_A,
            owner_digest=guest_owner_digest(GUEST_A),
        )


@pytest.mark.parametrize(
    "digest",
    [
        "",
        "a" * 63,
        "a" * 65,
        "g" * 64,
        "A" * 64,
        "a" * 64 + "\n",
        None,
        123,
        True,
        [],
        {},
    ],
)
def test_invalid_owner_digest_rejected(digest):
    with pytest.raises(
        ValueError, match="Invalid workspace owner digest"
    ):
        WorkspaceOwnership(
            schema_version=1,
            workspace_id=WORKSPACE_A,
            owner_digest=digest,
        )


def test_record_rejects_invalid_workspace_id():
    with pytest.raises(ValueError):
        WorkspaceOwnership(
            schema_version=1,
            workspace_id="../invalid",
            owner_digest=guest_owner_digest(GUEST_A),
        )


def test_builder_rejects_invalid_guest_identity():
    with pytest.raises(ValueError):
        build_workspace_ownership(
            workspace_id=WORKSPACE_A,
            guest_session_id="invalid",
        )


def test_verification_rejects_invalid_workspace_id(ownership):
    with pytest.raises(ValueError):
        verify_workspace_ownership(
            ownership=ownership,
            workspace_id="invalid",
            guest_session_id=GUEST_A,
        )


def test_verification_rejects_invalid_guest_identity(ownership):
    with pytest.raises(ValueError):
        verify_workspace_ownership(
            ownership=ownership,
            workspace_id=WORKSPACE_A,
            guest_session_id="invalid",
        )


@pytest.mark.parametrize(
    "record",
    [None, {}, "invalid", 123],
)
def test_verification_rejects_invalid_record(record):
    with pytest.raises(
        TypeError, match="Expected a WorkspaceOwnership"
    ):
        verify_workspace_ownership(
            ownership=record,
            workspace_id=WORKSPACE_A,
            guest_session_id=GUEST_A,
        )


# Persistent ownership registration tests.

import json
import os
import stat
from concurrent.futures import ThreadPoolExecutor

from services.workspace import create_audit_workspace
from web.workspace_ownership import register_workspace_ownership


@pytest.fixture
def workspace(tmp_path):
    return create_audit_workspace(tmp_path)


def test_registration_creates_valid_json(workspace):
    record = register_workspace_ownership(
        workspace=workspace,
        guest_session_id=GUEST_A,
    )

    path = workspace.root / OWNER_FILENAME

    assert json.loads(path.read_bytes()) == asdict(record)
    assert path.read_bytes().endswith(b"\n")


def test_registration_creates_private_regular_file(workspace):
    register_workspace_ownership(
        workspace=workspace,
        guest_session_id=GUEST_A,
    )

    path = workspace.root / OWNER_FILENAME
    info = path.lstat()

    assert stat.S_ISREG(info.st_mode)
    assert stat.S_IMODE(info.st_mode) == 0o600
    assert info.st_uid == os.getuid()
    assert not path.is_symlink()


def test_registration_excludes_raw_guest_identity(workspace):
    register_workspace_ownership(
        workspace=workspace,
        guest_session_id=GUEST_A,
    )

    content = (workspace.root / OWNER_FILENAME).read_bytes()

    assert GUEST_A.encode() not in content
    assert guest_owner_digest(GUEST_A).encode() in content


@pytest.mark.parametrize("guest_id", [GUEST_A, GUEST_B])
def test_duplicate_registration_preserves_original(
    workspace, guest_id
):
    register_workspace_ownership(
        workspace=workspace,
        guest_session_id=GUEST_A,
    )

    path = workspace.root / OWNER_FILENAME
    original = path.read_bytes()

    with pytest.raises(
        PermissionError, match="already registered"
    ):
        register_workspace_ownership(
            workspace=workspace,
            guest_session_id=guest_id,
        )

    assert path.read_bytes() == original


@pytest.mark.parametrize(
    "guest_id",
    ["invalid", "", None, True, "a" * 63],
)
def test_invalid_guest_cannot_register(workspace, guest_id):
    with pytest.raises((ValueError, TypeError)):
        register_workspace_ownership(
            workspace=workspace,
            guest_session_id=guest_id,
        )

    assert not (workspace.root / OWNER_FILENAME).exists()


def test_registration_rejects_existing_corrupt_record(workspace):
    path = workspace.root / OWNER_FILENAME
    original = b"incomplete ownership record"

    path.write_bytes(original)
    path.chmod(0o600)

    with pytest.raises(PermissionError):
        register_workspace_ownership(
            workspace=workspace,
            guest_session_id=GUEST_A,
        )

    assert path.read_bytes() == original


def test_registration_rejects_owner_symlink(
    workspace, tmp_path
):
    target = tmp_path / "external.json"
    target.write_bytes(b"external content")

    path = workspace.root / OWNER_FILENAME
    path.symlink_to(target)

    with pytest.raises(PermissionError):
        register_workspace_ownership(
            workspace=workspace,
            guest_session_id=GUEST_A,
        )

    assert path.is_symlink()
    assert target.read_bytes() == b"external content"


def test_registration_rejects_dangling_owner_symlink(
    workspace, tmp_path
):
    target = tmp_path / "missing.json"
    path = workspace.root / OWNER_FILENAME
    path.symlink_to(target)

    with pytest.raises(PermissionError):
        register_workspace_ownership(
            workspace=workspace,
            guest_session_id=GUEST_A,
        )

    assert path.is_symlink()
    assert not target.exists()


def test_registration_rejects_owner_directory(workspace):
    path = workspace.root / OWNER_FILENAME
    path.mkdir(mode=0o700)

    with pytest.raises(PermissionError):
        register_workspace_ownership(
            workspace=workspace,
            guest_session_id=GUEST_A,
        )

    assert path.is_dir()


@pytest.mark.parametrize("mode", [0o755, 0o770, 0o777])
def test_registration_rejects_insecure_workspace(
    workspace, mode
):
    workspace.root.chmod(mode)

    try:
        with pytest.raises(PermissionError):
            register_workspace_ownership(
                workspace=workspace,
                guest_session_id=GUEST_A,
            )

        assert not (
            workspace.root / OWNER_FILENAME
        ).exists()

    finally:
        workspace.root.chmod(0o700)


def test_registration_rejects_missing_workspace_directory(
    workspace
):
    workspace.logs_dir.rmdir()

    with pytest.raises(ValueError):
        register_workspace_ownership(
            workspace=workspace,
            guest_session_id=GUEST_A,
        )

    assert not (workspace.root / OWNER_FILENAME).exists()


def test_registration_rejects_mismatched_workspace_id(
    workspace
):
    from dataclasses import replace

    invalid = replace(
        workspace,
        workspace_id="0" * 32,
    )

    with pytest.raises(ValueError):
        register_workspace_ownership(
            workspace=invalid,
            guest_session_id=GUEST_A,
        )

    assert not (workspace.root / OWNER_FILENAME).exists()


def test_registration_preserves_workspace_contents(workspace):
    register_workspace_ownership(
        workspace=workspace,
        guest_session_id=GUEST_A,
    )

    for directory in (
        workspace.inputs_dir,
        workspace.reports_dir,
        workspace.logs_dir,
    ):
        assert list(directory.iterdir()) == []


def test_independent_workspace_ownership(tmp_path):
    first = create_audit_workspace(tmp_path)
    second = create_audit_workspace(tmp_path)

    first_record = register_workspace_ownership(
        workspace=first,
        guest_session_id=GUEST_A,
    )

    second_record = register_workspace_ownership(
        workspace=second,
        guest_session_id=GUEST_B,
    )

    assert first_record.workspace_id != second_record.workspace_id
    assert first_record.owner_digest != second_record.owner_digest


def test_concurrent_registration_has_exactly_one_winner(
    workspace
):
    from threading import Barrier

    barrier = Barrier(2)

    def attempt(guest_id):
        barrier.wait(timeout=5)

        try:
            register_workspace_ownership(
                workspace=workspace,
                guest_session_id=guest_id,
            )
        except PermissionError:
            return ("denied", guest_id)

        return ("registered", guest_id)

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(
            executor.map(attempt, (GUEST_A, GUEST_B))
        )

    winners = [
        guest_id
        for status, guest_id in results
        if status == "registered"
    ]

    denied = [
        guest_id
        for status, guest_id in results
        if status == "denied"
    ]

    assert len(winners) == 1
    assert len(denied) == 1

    record = json.loads(
        (workspace.root / OWNER_FILENAME).read_bytes()
    )

    assert record["owner_digest"] == guest_owner_digest(
        winners[0]
    )


@pytest.mark.parametrize("failure_call", [1, 2])
def test_failed_registration_cannot_be_reassigned(
    workspace, monkeypatch, failure_call
):
    real_fsync = os.fsync
    calls = 0

    def failing_fsync(fd):
        nonlocal calls
        calls += 1

        if calls == failure_call:
            raise OSError("Simulated ownership write failure")

        return real_fsync(fd)

    with monkeypatch.context() as patch:
        patch.setattr(os, "fsync", failing_fsync)

        with pytest.raises(
            OSError, match="Simulated ownership write failure"
        ):
            register_workspace_ownership(
                workspace=workspace,
                guest_session_id=GUEST_A,
            )

    pending = workspace.root / OWNER_PENDING_FILENAME
    published = workspace.root / OWNER_FILENAME

    assert pending.is_file()
    assert published.exists() == (failure_call == 2)

    original = pending.read_bytes()

    for guest_id in (GUEST_A, GUEST_B):
        assert_access_denied(workspace, guest_id)

        with pytest.raises(PermissionError):
            register_workspace_ownership(
                workspace=workspace,
                guest_session_id=guest_id,
            )

    assert pending.read_bytes() == original
    assert not list(workspace.inputs_dir.iterdir())


# Persistent ownership authorization tests.

from web.workspace_ownership import (
    MAX_OWNER_RECORD_BYTES,
    OWNER_PENDING_FILENAME,
    OWNER_CLAIM_FILENAME,
    authorize_workspace_access,
    read_workspace_ownership,
)


@pytest.fixture
def owned_workspace(workspace):
    register_workspace_ownership(
        workspace=workspace,
        guest_session_id=GUEST_A,
    )

    return workspace


def assert_access_denied(workspace, guest_id=GUEST_A):
    with pytest.raises(
        PermissionError,
        match="Workspace access denied",
    ):
        authorize_workspace_access(
            workspace=workspace,
            guest_session_id=guest_id,
        )


def test_persistent_ownership_retrieval(owned_workspace):
    record = read_workspace_ownership(
        workspace=owned_workspace,
    )

    assert record == build_workspace_ownership(
        workspace_id=owned_workspace.workspace_id,
        guest_session_id=GUEST_A,
    )


def test_persistent_owner_authorized(owned_workspace):
    authorize_workspace_access(
        workspace=owned_workspace,
        guest_session_id=GUEST_A,
    )


def test_persistent_non_owner_denied(owned_workspace):
    assert_access_denied(owned_workspace, GUEST_B)


def test_missing_ownership_denied(workspace):
    assert_access_denied(workspace)


@pytest.mark.parametrize(
    "guest_id",
    ["invalid", "", None, True, "a" * 63],
)
def test_invalid_guest_authorization_denied(
    owned_workspace, guest_id
):
    assert_access_denied(owned_workspace, guest_id)


@pytest.mark.parametrize(
    "mode",
    [0o644, 0o666, 0o640, 0o400, 0o700],
)
def test_insecure_owner_file_permissions_denied(
    owned_workspace, mode
):
    path = owned_workspace.root / OWNER_FILENAME
    path.chmod(mode)

    try:
        assert_access_denied(owned_workspace)
    finally:
        path.chmod(0o600)


@pytest.mark.parametrize(
    "mode",
    [0o755, 0o770, 0o777],
)
def test_insecure_workspace_root_denied(
    owned_workspace, mode
):
    owned_workspace.root.chmod(mode)

    try:
        assert_access_denied(owned_workspace)
    finally:
        owned_workspace.root.chmod(0o700)


@pytest.mark.parametrize(
    "payload",
    [
        b"",
        b"invalid JSON",
        b"\xff\xfe",
        b"null",
        b"[]",
        b"{}",
        b'{"schema_version":1}',
        b'{"schema_version":1,"schema_version":1}',
        b'{"schema_version":',
        b"x" * (MAX_OWNER_RECORD_BYTES + 1),
    ],
)
def test_invalid_ownership_payload_denied(
    owned_workspace, payload
):
    path = owned_workspace.root / OWNER_FILENAME
    path.write_bytes(payload)

    assert_access_denied(owned_workspace)


@pytest.mark.parametrize(
    "field,value",
    [
        ("schema_version", 2),
        ("schema_version", True),
        ("schema_version", 1.0),
        ("workspace_id", "invalid"),
        ("workspace_id", "0" * 32),
        ("owner_digest", "invalid"),
        ("owner_digest", None),
        ("owner_digest", guest_owner_digest(GUEST_B)),
        ("unexpected_field", "unexpected"),
    ],
)
def test_modified_ownership_fields_denied(
    owned_workspace, field, value
):
    path = owned_workspace.root / OWNER_FILENAME
    record = json.loads(path.read_bytes())

    record[field] = value
    path.write_text(json.dumps(record))

    assert_access_denied(owned_workspace)


@pytest.mark.parametrize(
    "field",
    ["schema_version", "workspace_id", "owner_digest"],
)
def test_missing_ownership_fields_denied(
    owned_workspace, field
):
    path = owned_workspace.root / OWNER_FILENAME
    record = json.loads(path.read_bytes())

    del record[field]
    path.write_text(json.dumps(record))

    assert_access_denied(owned_workspace)


def test_duplicate_valid_json_field_denied(owned_workspace):
    path = owned_workspace.root / OWNER_FILENAME

    original = path.read_text().strip()

    modified = (
        original[:-1] + ',"schema_version":1}'
    )

    path.write_text(modified)

    assert_access_denied(owned_workspace)


def test_owner_symlink_denied(owned_workspace, tmp_path):
    path = owned_workspace.root / OWNER_FILENAME
    original = path.read_bytes()

    target = tmp_path / "external-owner.json"
    target.write_bytes(original)
    target.chmod(0o600)

    path.unlink()
    path.symlink_to(target)

    assert_access_denied(owned_workspace)
    assert target.read_bytes() == original


def test_dangling_owner_symlink_denied(
    owned_workspace, tmp_path
):
    path = owned_workspace.root / OWNER_FILENAME
    path.unlink()

    target = tmp_path / "missing-owner.json"
    path.symlink_to(target)

    assert_access_denied(owned_workspace)
    assert not target.exists()


def test_owner_hardlink_denied(owned_workspace, tmp_path):
    path = owned_workspace.root / OWNER_FILENAME
    alias = tmp_path / "owner-alias.json"

    os.link(path, alias)

    assert path.stat().st_nlink == 2

    assert_access_denied(owned_workspace)


def test_owner_directory_denied(owned_workspace):
    path = owned_workspace.root / OWNER_FILENAME
    path.unlink()
    path.mkdir(mode=0o700)

    assert_access_denied(owned_workspace)


def test_owner_fifo_denied_without_blocking(owned_workspace):
    path = owned_workspace.root / OWNER_FILENAME
    path.unlink()

    os.mkfifo(path, mode=0o600)

    assert_access_denied(owned_workspace)


def test_copied_ownership_record_denied(
    owned_workspace, tmp_path
):
    second = create_audit_workspace(tmp_path)

    source = owned_workspace.root / OWNER_FILENAME
    destination = second.root / OWNER_FILENAME

    destination.write_bytes(source.read_bytes())
    destination.chmod(0o600)

    assert_access_denied(second)


def test_bidirectional_cross_guest_isolation(
    owned_workspace, tmp_path
):
    second = create_audit_workspace(tmp_path)

    register_workspace_ownership(
        workspace=second,
        guest_session_id=GUEST_B,
    )

    authorize_workspace_access(
        workspace=owned_workspace,
        guest_session_id=GUEST_A,
    )

    authorize_workspace_access(
        workspace=second,
        guest_session_id=GUEST_B,
    )

    assert_access_denied(owned_workspace, GUEST_B)
    assert_access_denied(second, GUEST_A)


def test_valid_ownership_recovery_after_corruption(
    owned_workspace
):
    path = owned_workspace.root / OWNER_FILENAME
    original = path.read_bytes()

    path.write_bytes(b"corrupted")
    assert_access_denied(owned_workspace)

    path.write_bytes(original)

    authorize_workspace_access(
        workspace=owned_workspace,
        guest_session_id=GUEST_A,
    )


def test_authorization_does_not_modify_workspace(
    owned_workspace
):
    path = owned_workspace.root / OWNER_FILENAME

    original = path.read_bytes()
    before = path.stat()

    authorize_workspace_access(
        workspace=owned_workspace,
        guest_session_id=GUEST_A,
    )

    assert_access_denied(owned_workspace, GUEST_B)

    after = path.stat()

    assert path.read_bytes() == original
    assert before.st_ino == after.st_ino
    assert before.st_mtime_ns == after.st_mtime_ns

    for directory in (
        owned_workspace.inputs_dir,
        owned_workspace.reports_dir,
        owned_workspace.logs_dir,
    ):
        assert list(directory.iterdir()) == []


# Secure ownership publication tests.


def test_successful_publication_removes_pending_record(
    owned_workspace
):
    pending = owned_workspace.root / OWNER_PENDING_FILENAME
    published = owned_workspace.root / OWNER_FILENAME

    assert not pending.exists()
    assert published.is_file()
    assert published.stat().st_nlink == 1

    authorize_workspace_access(
        workspace=owned_workspace,
        guest_session_id=GUEST_A,
    )


def test_pending_record_alone_denies_access(workspace):
    pending = workspace.root / OWNER_PENDING_FILENAME

    record = build_workspace_ownership(
        workspace_id=workspace.workspace_id,
        guest_session_id=GUEST_A,
    )

    pending.write_text(json.dumps(asdict(record)))
    pending.chmod(0o600)

    assert_access_denied(workspace, GUEST_A)
    assert_access_denied(workspace, GUEST_B)


def test_pending_marker_blocks_published_ownership(
    owned_workspace
):
    pending = owned_workspace.root / OWNER_PENDING_FILENAME
    pending.touch(mode=0o600)

    assert_access_denied(owned_workspace, GUEST_A)
    assert_access_denied(owned_workspace, GUEST_B)


def test_pending_symlink_blocks_authorization(
    owned_workspace, tmp_path
):
    pending = owned_workspace.root / OWNER_PENDING_FILENAME
    target = tmp_path / "missing-pending-record"

    pending.symlink_to(target)

    assert_access_denied(owned_workspace)
    assert not target.exists()


def test_pending_reservation_cannot_be_overwritten(
    workspace
):
    pending = workspace.root / OWNER_PENDING_FILENAME
    pending.write_bytes(b"reserved")
    pending.chmod(0o600)

    for guest_id in (GUEST_A, GUEST_B):
        with pytest.raises(PermissionError):
            register_workspace_ownership(
                workspace=workspace,
                guest_session_id=guest_id,
            )

    assert pending.read_bytes() == b"reserved"
    assert not (workspace.root / OWNER_FILENAME).exists()


def test_pending_symlink_cannot_be_overwritten(
    workspace, tmp_path
):
    target = tmp_path / "external-pending"
    target.write_bytes(b"external content")

    pending = workspace.root / OWNER_PENDING_FILENAME
    pending.symlink_to(target)

    with pytest.raises(PermissionError):
        register_workspace_ownership(
            workspace=workspace,
            guest_session_id=GUEST_A,
        )

    assert pending.is_symlink()
    assert target.read_bytes() == b"external content"
    assert not (workspace.root / OWNER_FILENAME).exists()


def test_publication_link_failure_denies_access(
    workspace, monkeypatch
):
    def failing_link(*args, **kwargs):
        raise OSError("Simulated publication failure")

    with monkeypatch.context() as patch:
        patch.setattr(os, "link", failing_link)

        with pytest.raises(
            OSError, match="Simulated publication failure"
        ):
            register_workspace_ownership(
                workspace=workspace,
                guest_session_id=GUEST_A,
            )

    assert (
        workspace.root / OWNER_PENDING_FILENAME
    ).is_file()

    assert not (workspace.root / OWNER_FILENAME).exists()

    assert_access_denied(workspace, GUEST_A)
    assert_access_denied(workspace, GUEST_B)

    with pytest.raises(PermissionError):
        register_workspace_ownership(
            workspace=workspace,
            guest_session_id=GUEST_B,
        )


def test_pending_removal_failure_denies_access(
    workspace, monkeypatch
):
    def failing_unlink(*args, **kwargs):
        raise OSError("Simulated pending removal failure")

    with monkeypatch.context() as patch:
        patch.setattr(os, "unlink", failing_unlink)

        with pytest.raises(
            OSError, match="Simulated pending removal failure"
        ):
            register_workspace_ownership(
                workspace=workspace,
                guest_session_id=GUEST_A,
            )

    pending = workspace.root / OWNER_PENDING_FILENAME
    published = workspace.root / OWNER_FILENAME

    assert pending.is_file()
    assert published.is_file()
    assert published.stat().st_nlink == 2

    assert_access_denied(workspace, GUEST_A)
    assert_access_denied(workspace, GUEST_B)

    with pytest.raises(PermissionError):
        register_workspace_ownership(
            workspace=workspace,
            guest_session_id=GUEST_B,
        )


def test_failed_registration_does_not_block_new_workspace(
    workspace, tmp_path, monkeypatch
):
    def failing_fsync(fd):
        raise OSError("Simulated persistence failure")

    with monkeypatch.context() as patch:
        patch.setattr(os, "fsync", failing_fsync)

        with pytest.raises(OSError):
            register_workspace_ownership(
                workspace=workspace,
                guest_session_id=GUEST_A,
            )

    fresh = create_audit_workspace(tmp_path)

    register_workspace_ownership(
        workspace=fresh,
        guest_session_id=GUEST_A,
    )

    authorize_workspace_access(
        workspace=fresh,
        guest_session_id=GUEST_A,
    )

    assert_access_denied(workspace, GUEST_A)
    assert_access_denied(fresh, GUEST_B)


def test_delayed_competing_registration_preserves_owner_access(
    workspace, monkeypatch
):
    """A delayed contender must not block the registered owner."""

    real_stat = os.stat
    interleaved = False

    def interleaved_stat(path, *args, **kwargs):
        nonlocal interleaved

        try:
            return real_stat(path, *args, **kwargs)

        except FileNotFoundError:
            if (
                path == OWNER_FILENAME
                and kwargs.get("dir_fd") is not None
                and not interleaved
            ):
                interleaved = True

                register_workspace_ownership(
                    workspace=workspace,
                    guest_session_id=GUEST_A,
                )

                authorize_workspace_access(
                    workspace=workspace,
                    guest_session_id=GUEST_A,
                )

            raise

    with monkeypatch.context() as patch:
        patch.setattr(os, "stat", interleaved_stat)

        with pytest.raises(PermissionError):
            register_workspace_ownership(
                workspace=workspace,
                guest_session_id=GUEST_B,
            )

    assert interleaved

    claim = workspace.root / OWNER_CLAIM_FILENAME
    pending = workspace.root / OWNER_PENDING_FILENAME
    published = workspace.root / OWNER_FILENAME

    assert claim.is_file()
    assert not claim.is_symlink()
    assert published.is_file()
    assert not pending.exists()

    authorize_workspace_access(
        workspace=workspace,
        guest_session_id=GUEST_A,
    )

    assert_access_denied(workspace, GUEST_B)

    original = published.read_bytes()

    for guest in (GUEST_A, GUEST_B):
        with pytest.raises(PermissionError):
            register_workspace_ownership(
                workspace=workspace,
                guest_session_id=guest,
            )

    assert published.read_bytes() == original
    assert not pending.exists()


def test_successful_registration_retains_private_claim(workspace):
    """Successful publication must retain its exclusive claim."""

    import stat

    register_workspace_ownership(
        workspace=workspace,
        guest_session_id=GUEST_A,
    )

    claim = workspace.root / OWNER_CLAIM_FILENAME

    assert claim.is_file()
    assert not claim.is_symlink()
    assert stat.S_IMODE(claim.stat().st_mode) == 0o600
    assert claim.stat().st_nlink == 1

    assert not (
        workspace.root / OWNER_PENDING_FILENAME
    ).exists()

    authorize_workspace_access(
        workspace=workspace,
        guest_session_id=GUEST_A,
    )


def test_claim_without_published_owner_cannot_be_reassigned(
    workspace
):
    """An incomplete permanent reservation must fail closed."""

    claim = workspace.root / OWNER_CLAIM_FILENAME

    claim.touch(mode=0o600)

    for guest in (GUEST_A, GUEST_B):
        assert_access_denied(workspace, guest)

        with pytest.raises(PermissionError):
            register_workspace_ownership(
                workspace=workspace,
                guest_session_id=guest,
            )

    assert claim.is_file()

    assert not (
        workspace.root / OWNER_FILENAME
    ).exists()

    assert not (
        workspace.root / OWNER_PENDING_FILENAME
    ).exists()

    assert not list(workspace.inputs_dir.iterdir())
