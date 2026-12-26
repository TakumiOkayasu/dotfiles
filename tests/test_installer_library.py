"""Loading definitions is separate from initializing and running the installer."""

import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from tests.install_helpers import ROOT, copy_installer


@pytest.mark.parametrize("shell", ["sh", "bash"])
def test_library_load_preserves_caller_state(tmp_path: Path, shell: str) -> None:
    home = tmp_path / "home"
    home.mkdir()
    result = subprocess.run(
        [shell, "-c", '''
set -eu
INSTALLER_LIB_DIR=$1
DOTFILES_DIR=caller-root
MODE_DRY_RUN=caller-mode
before_options=$-
trap 'printf "caller-exit\\n"' EXIT
before_traps=$(trap)
. "$INSTALLER_LIB_DIR/library.sh"
[ "$DOTFILES_DIR" = caller-root ]
[ "$MODE_DRY_RUN" = caller-mode ]
[ "$-" = "$before_options" ]
[ "$(trap)" = "$before_traps" ]
command -v main >/dev/null
command -v initialize_installer >/dev/null
command -v install_shell_config >/dev/null
printf 'loaded\\n'
''', "sh", str(ROOT / "scripts/install")],
        cwd=tmp_path, env={**os.environ, "HOME": str(home)},
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == "loaded\ncaller-exit\n"
    assert result.stderr == ""
    assert list(home.iterdir()) == []


@pytest.mark.parametrize("shell", ["sh", "bash"])
def test_runtime_root_validation_still_precedes_help(tmp_path: Path, shell: str) -> None:
    result = subprocess.run(
        [shell, str(ROOT / "install.sh"), "--help"], cwd=tmp_path,
        env={**os.environ, "HOME": str(tmp_path), "CODEX_HOME": "relative-root"},
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 2
    assert result.stdout == ""
    assert "runtime config directory must be absolute" in result.stderr


@pytest.mark.parametrize("shell", ["sh", "bash"])
def test_shell_install_uses_repository_root_from_other_cwd(
    tmp_path: Path, shell: str,
) -> None:
    repo = tmp_path / "repository with spaces"
    copy_installer(repo)
    shutil.copytree(ROOT / "config/shell", repo / "config/shell")
    home = tmp_path / "home"
    home.mkdir()
    other = tmp_path / "other"
    other.mkdir()
    result = subprocess.run(
        [shell, str(repo / "install.sh")], cwd=other,
        env={**os.environ, "HOME": str(home)}, input="1\n1\n1\nn\ny\n",
        capture_output=True, text=True, check=False, timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert (home / ".bashrc").is_symlink()
    assert (home / ".bashrc").readlink() == repo / "config/shell/bash/bashrc"
    assert list(other.iterdir()) == []


def _prepare_python_lookup(tmp_path: Path) -> None:
    wrong = tmp_path / "python3"
    wrong.write_text("#!/bin/sh\nexit 82\n")
    wrong.chmod(0o755)
    mise = tmp_path / "mise"
    mise.write_text(
        '#!/bin/sh\n'
        'printf "%s\\n" "$@" > "$HOME/lookup"\n'
        '[ "$MISE_OFFLINE" = 1 ] && [ "$MISE_AUTO_INSTALL" = 0 ] || exit 83\n'
        'echo "$TEST_PYTHON"\n'
    )
    mise.chmod(0o755)


@pytest.mark.parametrize("source", ["mise", "explicit"])
def test_installer_uses_selected_python_from_another_project(tmp_path: Path, source: str) -> None:
    home = tmp_path / "home"
    config = home / ".codex/config.toml"
    config.parent.mkdir(parents=True)
    config.write_text('model = "custom"\n')
    (tmp_path / ".python-version").write_text("3.13.5\n")
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    (foreign / "hashlib.py").write_text('raise RuntimeError("wrong module")\n')
    (tmp_path / "json.py").write_text('raise RuntimeError("wrong working directory")\n')
    _prepare_python_lookup(tmp_path)
    python = tmp_path / "python with spaces"
    python.symlink_to(sys.executable)
    env = {
        **os.environ, "HOME": str(home), "TEST_PYTHON": str(python),
        "PYTHONHOME": str(foreign), "PYTHONPATH": str(foreign),
        "PATH": f"{tmp_path}:{os.environ['PATH']}", "DOTFILES_EXTERNAL_SKILLS_OFFLINE": "1",
        "CLAUDE_CONFIG_DIR": str(tmp_path / "claude"),
    }
    env.pop("DOTFILES_PYTHON", None)
    if source == "explicit":
        env["DOTFILES_PYTHON"] = str(python)
    for flags in (["-f", "-n"], ["-f", "-n", "-u"]):
        result = subprocess.run(
            ["sh", str(ROOT / "install.sh"), *flags], env=env, cwd=tmp_path,
            capture_output=True, text=True, timeout=45,
        )
        assert result.returncode == 0, result.stdout + result.stderr
    if source == "mise":
        pin = (ROOT / ".python-version").read_text().strip()
        assert (home / "lookup").read_text().splitlines() == [
            "-C", str(ROOT), "which", "python", f"--tool=python@{pin}",
        ]
    else:
        assert not (home / "lookup").exists()


def test_without_mise_resolves_path_python_to_the_real_executable(tmp_path: Path) -> None:
    (tmp_path / "cat").symlink_to(shutil.which("cat"))
    (tmp_path / "python3").symlink_to(sys.executable)
    result = subprocess.run(
        ["/bin/sh", "-eu", "-c", '. "$DOTFILES_DIR/scripts/install/main.sh"; '
         'resolve_installer_python; echo "$DOTFILES_PYTHON"'],
        env={"PATH": str(tmp_path), "DOTFILES_DIR": str(ROOT)},
        capture_output=True, text=True, check=True,
    )
    assert result.stdout.strip() == str(Path(sys.executable).resolve())


def test_failed_mise_lookup_does_not_switch_to_path_python(tmp_path: Path) -> None:
    mise = tmp_path / "mise"
    mise.write_text("#!/bin/sh\nexit 1\n")
    mise.chmod(0o755)
    (tmp_path / "python3").symlink_to(sys.executable)
    result = subprocess.run(
        ["sh", str(ROOT / "install.sh"), "-f", "-n", "-u"],
        env={**os.environ, "HOME": str(tmp_path), "DOTFILES_PYTHON": "",
             "PATH": f"{tmp_path}:{os.environ['PATH']}"},
        capture_output=True, text=True,
    )
    assert result.returncode != 0
    assert "mise install" in result.stderr


@pytest.mark.parametrize("patch,release,accepted", [
    (10, "final", False),
    (11, "candidate", False),
    (11, "final", True),
])
def test_installer_requires_supported_final_python_even_for_matching_pin(
    tmp_path: Path, patch: int, release: str, accepted: bool,
) -> None:
    repo = tmp_path / "repo"
    copy_installer(repo)
    (repo / ".python-version").write_text(f"3.14.{patch}\n")
    # 指定版と実行版の不一致で先に止まらないよう、実行版の情報だけを差し替える。
    home = tmp_path / "home"
    home.mkdir()
    (tmp_path / "python3").symlink_to(sys.executable)
    python = tmp_path / "python"
    python.write_text(
        "#!/usr/bin/env python3\n"
        "from collections import namedtuple\n"
        "import sys\n"
        "Version = namedtuple('Version', 'major minor micro releaselevel serial')\n"
        f"sys.version_info = Version(3, 14, {patch}, {release!r}, 0)\n"
        "sys.argv = sys.argv[sys.argv.index('-c') + 1:]\n"
        "exec(sys.argv[0])\n"
    )
    python.chmod(0o755)
    result = subprocess.run(
        ["sh", str(repo / "install.sh")], cwd=tmp_path, input="q\n",
        env={**os.environ, "HOME": str(home), "DOTFILES_PYTHON": str(python),
             "PATH": f"{tmp_path}:{os.environ['PATH']}"},
        capture_output=True, text=True, timeout=10,
    )
    if accepted:
        assert result.returncode == 0, result.stderr
    else:
        assert result.returncode != 0
        assert "DOTFILES_PYTHON" in result.stderr
        assert "Traceback" not in result.stderr
    assert not list(home.iterdir())


@pytest.mark.parametrize("pin,python", [
    ("3.15.999", sys.executable),
    ("3.15", sys.executable),
    (None, "python3"),
    (None, "/missing/python"),
])
def test_invalid_python_stops_before_home_changes(tmp_path: Path, pin: str | None, python: str) -> None:
    repo = tmp_path / "repo"
    copy_installer(repo)
    if pin:
        (repo / ".python-version").write_text(pin + "\n")
    home = tmp_path / "home"
    home.mkdir()
    result = subprocess.run(
        ["sh", str(repo / "install.sh"), "-f"], cwd=tmp_path,
        env={**os.environ, "HOME": str(home), "DOTFILES_PYTHON": python},
        capture_output=True, text=True,
    )
    assert result.returncode != 0
    assert "DOTFILES_PYTHON" in result.stderr
    assert list(home.iterdir()) == []
