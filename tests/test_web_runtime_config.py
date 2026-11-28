"""Tests for browser runtime configuration."""

import pytest

from web.runtime_config import (
    MODE_ENV,
    WORKSPACE_ROOT_ENV,
    load_runtime_config,
)


@pytest.fixture(autouse=True)
def clear_runtime_environment(monkeypatch):
    monkeypatch.delenv(MODE_ENV, raising=False)
    monkeypatch.delenv(WORKSPACE_ROOT_ENV, raising=False)


def test_default_local_configuration(tmp_path, monkeypatch):
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)

    root = tmp_path / ".freight_audit_agent" / "workspaces"
    root.mkdir(parents=True)

    config = load_runtime_config()

    assert config.mode == "local"
    assert config.workspace_root == root.resolve()
    assert config.is_hosted is False


def test_explicit_local_workspace(tmp_path, monkeypatch):
    monkeypatch.setenv(WORKSPACE_ROOT_ENV, str(tmp_path))

    config = load_runtime_config()

    assert config.workspace_root == tmp_path.resolve()
    assert config.is_hosted is False


def test_valid_hosted_configuration(tmp_path, monkeypatch):
    root = tmp_path.resolve() / "workspaces"
    root.mkdir(mode=0o700)

    monkeypatch.setenv(MODE_ENV, "hosted")
    monkeypatch.setenv(WORKSPACE_ROOT_ENV, str(root))

    config = load_runtime_config()

    assert config.mode == "hosted"
    assert config.workspace_root == root
    assert config.is_hosted is True


@pytest.mark.parametrize("mode", ["production", "invalid", ""])
def test_invalid_mode_rejected(mode, monkeypatch):
    monkeypatch.setenv(MODE_ENV, mode)

    with pytest.raises(ValueError, match="runtime mode"):
        load_runtime_config()


def test_hosted_requires_explicit_workspace(monkeypatch):
    monkeypatch.setenv(MODE_ENV, "hosted")

    with pytest.raises(ValueError, match="configured workspace root"):
        load_runtime_config()


@pytest.mark.parametrize("value", ["", "   "])
def test_empty_workspace_rejected(value, monkeypatch):
    monkeypatch.setenv(WORKSPACE_ROOT_ENV, value)

    with pytest.raises(ValueError, match="cannot be empty"):
        load_runtime_config()


def test_relative_workspace_rejected(monkeypatch):
    monkeypatch.setenv(WORKSPACE_ROOT_ENV, "workspaces")

    with pytest.raises(ValueError, match="absolute path"):
        load_runtime_config()


def test_missing_workspace_rejected(tmp_path, monkeypatch):
    root = tmp_path / "missing"

    monkeypatch.setenv(WORKSPACE_ROOT_ENV, str(root))

    with pytest.raises(ValueError, match="existing directory"):
        load_runtime_config()

    assert not root.exists()


def test_regular_file_rejected(tmp_path, monkeypatch):
    root = tmp_path / "file.txt"
    root.write_text("not a directory")

    monkeypatch.setenv(WORKSPACE_ROOT_ENV, str(root))

    with pytest.raises(ValueError, match="existing directory"):
        load_runtime_config()


def test_symlink_workspace_rejected(tmp_path, monkeypatch):
    target = tmp_path / "target"
    target.mkdir()

    root = tmp_path / "linked"
    root.symlink_to(target, target_is_directory=True)

    monkeypatch.setenv(WORKSPACE_ROOT_ENV, str(root))

    with pytest.raises(ValueError, match="symlink"):
        load_runtime_config()


def test_hosted_symlinked_parent_rejected(tmp_path, monkeypatch):
    target = tmp_path.resolve() / "target"
    target.mkdir()

    root = target / "workspaces"
    root.mkdir(mode=0o700)

    linked = tmp_path.resolve() / "linked"
    linked.symlink_to(target, target_is_directory=True)

    monkeypatch.setenv(MODE_ENV, "hosted")
    monkeypatch.setenv(WORKSPACE_ROOT_ENV, str(linked / "workspaces"))

    with pytest.raises(ValueError, match="canonical path"):
        load_runtime_config()


@pytest.mark.parametrize("permissions", [0o755, 0o750, 0o770, 0o777])
def test_hosted_insecure_permissions_rejected(
    permissions, tmp_path, monkeypatch
):
    root = tmp_path.resolve() / "workspaces"
    root.mkdir()
    root.chmod(permissions)

    monkeypatch.setenv(MODE_ENV, "hosted")
    monkeypatch.setenv(WORKSPACE_ROOT_ENV, str(root))

    with pytest.raises(PermissionError, match="0700"):
        load_runtime_config()


def test_hosted_invalid_owner_rejected(tmp_path, monkeypatch):
    root = tmp_path.resolve() / "workspaces"
    root.mkdir(mode=0o700)

    monkeypatch.setenv(MODE_ENV, "hosted")
    monkeypatch.setenv(WORKSPACE_ROOT_ENV, str(root))
    monkeypatch.setattr("os.getuid", lambda: root.stat().st_uid + 1)

    with pytest.raises(PermissionError, match="invalid owner"):
        load_runtime_config()
