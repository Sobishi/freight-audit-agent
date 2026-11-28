"""Runtime configuration for local and hosted browser audits."""

import os
import stat
from dataclasses import dataclass
from pathlib import Path


MODE_ENV = "FREIGHT_AUDIT_MODE"
WORKSPACE_ROOT_ENV = "FREIGHT_AUDIT_WORKSPACE_ROOT"


@dataclass(frozen=True)
class RuntimeConfig:
    """Validated browser application runtime settings."""

    mode: str
    workspace_root: Path

    @property
    def is_hosted(self) -> bool:
        return self.mode == "hosted"


def load_runtime_config() -> RuntimeConfig:
    """Load and validate runtime settings without creating directories."""

    mode = os.environ.get(MODE_ENV, "local").strip().lower()

    if mode not in {"local", "hosted"}:
        raise ValueError("Invalid freight audit runtime mode.")

    configured_root = os.environ.get(WORKSPACE_ROOT_ENV)

    if configured_root is not None and not configured_root.strip():
        raise ValueError("Workspace root cannot be empty.")

    if mode == "hosted" and configured_root is None:
        raise ValueError("Hosted mode requires a configured workspace root.")

    if configured_root is None:
        root = Path.home() / ".freight_audit_agent" / "workspaces"
    else:
        root = Path(configured_root)

    if not root.is_absolute():
        raise ValueError("Workspace root must be an absolute path.")

    if root.is_symlink():
        raise ValueError("Workspace root cannot be a symlink.")

    if not root.is_dir():
        raise ValueError("Workspace root must be an existing directory.")

    if mode == "hosted":
        if root.resolve() != root:
            raise ValueError("Hosted workspace root must use a canonical path.")

        info = root.stat(follow_symlinks=False)

        if not stat.S_ISDIR(info.st_mode):
            raise ValueError("Hosted workspace root must be a directory.")

        if info.st_uid != os.getuid():
            raise PermissionError("Hosted workspace root has an invalid owner.")

        if stat.S_IMODE(info.st_mode) != 0o700:
            raise PermissionError("Hosted workspace root must have 0700 permissions.")

    return RuntimeConfig(
        mode=mode,
        workspace_root=root.resolve(),
    )
