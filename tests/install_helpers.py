"""Exercise installer functions without running unrelated installation categories."""

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LINK_BACKEND = ROOT / "scripts/install/links.py"


def copy_installer(destination: Path) -> None:
    """Copy the entry point and its definition modules into a fixture repo."""
    destination.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / "install.sh", destination / "install.sh")
    shutil.copy2(ROOT / ".python-version", destination / ".python-version")
    shutil.copytree(
        ROOT / "scripts/install", destination / "scripts/install", dirs_exist_ok=True,
    )
    shutil.copy2(ROOT / "scripts/external-skills.py", destination / "scripts/external-skills.py")
    shutil.copytree(
        ROOT / "common/vendor", destination / "common/vendor", dirs_exist_ok=True,
    )



def run_link_backend(
    repo: Path, target: Path, package: str, *specs: str,
    uninstall: bool = False, dry_run: bool = False,
) -> subprocess.CompletedProcess[str]:
    command = [str(LINK_BACKEND), "--repo", str(repo), "--target", str(target), "--package", package]
    with tempfile.TemporaryDirectory(dir=repo.parent) as temporary:
        if uninstall:
            command.append("--uninstall")
        else:
            declarations = Path(temporary) / "links"
            declarations.write_text("\n".join(specs) + "\n")
            command.extend(("--specs", str(declarations)))
        if dry_run:
            command.append("--dry-run")
        return subprocess.run(command, capture_output=True, text=True, check=False, timeout=30)


def run_installer_functions(
    tmp_path: Path,
    commands: str,
    *,
    input_text: str = "",
    shell: str = "/bin/bash",
    interpreter: str = "sh",
) -> subprocess.CompletedProcess[str]:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    runner = tmp_path / "install.sh"
    runner.write_text(
        'set -eu\n'
        'INSTALLER_LIB_DIR="$1/scripts/install"\n'
        '. "$INSTALLER_LIB_DIR/library.sh"\n'
        'initialize_installer "$1"\n'
        'resolve_installer_python\n'
        'shift\n'
        + commands + "\n"
    )
    return subprocess.run(
        [interpreter, str(runner), str(ROOT)],
        input=input_text,
        capture_output=True,
        text=True,
        env={
            **{key: value for key, value in os.environ.items()
               if key not in {"CLAUDE_CONFIG_DIR", "CODEX_HOME"}},
            "HOME": str(home), "SHELL": shell,
        },
        check=False,
        timeout=30,
    )
