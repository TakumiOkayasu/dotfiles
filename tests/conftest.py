from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def isolate_runtime_directories(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.delenv("CODEX_HOME", raising=False)
    # テスト用 HOME に利用者の mise の設定やインストール済み Python はない。
    monkeypatch.setenv("DOTFILES_PYTHON", sys.executable)


@pytest.fixture(scope="session")
def generate_install_time_ai_assets() -> None:
    result = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "generate-ai-assets.py"),
            "--repo",
            str(REPO_ROOT),
        ],
        cwd=REPO_ROOT,
        env={
            key: value for key, value in os.environ.items()
            if key not in {"CLAUDE_CONFIG_DIR", "CODEX_HOME"}
        },
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
