"""Shared key-storage checks for AI knowledge tools."""

import os
import subprocess
import sys
from pathlib import Path


def require_wsl_key_filesystem(path: Path) -> None:
    if sys.platform != "linux" or not (
        "microsoft" in os.uname().release.lower() or os.environ.get("WSL_DISTRO_NAME")
    ):
        return

    # Resolve links and find an existing ancestor before creating a key or directory.
    try:
        target = path.resolve()
        while True:
            try:
                target.stat()
                break
            except FileNotFoundError:
                target = target.parent
        result = subprocess.run(
            ["findmnt", "--noheadings", "--output", "FSTYPE", "--target", str(target)],
            text=True, capture_output=True, check=True,
        )
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        raise PermissionError("cannot verify WSL key filesystem") from error
    if result.stdout.strip() != "ext4":
        raise PermissionError("store the redaction key on the WSL2 Linux ext4 filesystem")


def read_redaction_key(path: Path) -> bytes:
    if os.name != "posix":
        raise PermissionError("private redaction keys require POSIX; use WSL2 on Windows")
    path = path.expanduser()
    require_wsl_key_filesystem(path)
    if not path.exists():
        raise FileNotFoundError(
            f"redaction key not found: {path}; create it with ai-knowledge-keygen"
        )
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"redaction key must be a regular non-symlink file: {path}")
    if path.stat().st_mode & 0o077:
        raise PermissionError(f"redaction key permissions must be 0600 or stricter: {path}")
    try:
        key = path.read_bytes().strip()
    except OSError as error:
        raise OSError(f"cannot read redaction key {path}: {error}") from error
    if len(key) < 32:
        raise ValueError("redaction key must contain at least 32 bytes")
    return key
