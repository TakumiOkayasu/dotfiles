Warning: truncated output (original token count: 40611)
Total output lines: 3755

#!/usr/bin/env python3
"""Installer readback and round-trip tests with isolated HOME directories."""

import json
import os
import re
import runpy
import shlex
import shutil
import subprocess
import sys
import threading
import tomllib
from collections.abc import Callable
from functools import cache
from pathlib import Path
from typing import ClassVar

import pytest

from tests.install_helpers import copy_installer, run_installer_functions, run_link_backend
from tests.test_generate_ai_assets import copy_repository

INSTALL_SH = Path(__file__).resolve().parent.parent / "install.sh"
BASHRC = INSTALL_SH.parent / "config" / "shell" / "bash" / "bashrc"
BASH_PROFILE = INSTALL_SH.parent / "config" / "shell" / "bash" / "bash_profile"
COMMON_SH = INSTALL_SH.parent / "config" / "shell" / "common.sh"
SSH_AGENT_SH = INSTALL_SH.parent / "config" / "shell" / "ssh-agent.sh"
ZSHRC = INSTALL_SH.parent / "config" / "shell" / "zsh" / "zshrc"
ZPROFILE = INSTALL_SH.parent / "config" / "shell" / "zsh" / "zprofile"
MACOS_ZPROFILE = INSTALL_SH.parent / "config" / "shell" / "zsh" / "macos.zprofile"
GITCONFIG_COMMON = INSTALL_SH.parent / "config" / "git" / ".gitconfig.common"
HOST_GIT_VARIANT = "private" if sys.platform == "darwin" else "work"
REPO_ROOT = INSTALL_SH.parent
GENERATED_CODEX = REPO_ROOT / ".generated" / "ai-assets" / "codex"
RULES_ENFORCE_PY = REPO_ROOT / "common" / "hooks" / "rules-enforce.py"
PERFORMANCE_PROFILE_SCRIPT = (
    REPO_ROOT / "scripts" / "apply-codex-performance-profile.py"
)
INSTALL_TEST_DOCKERFILE = REPO_ROOT / "tests" / "Dockerfile.install"
QA_NIGHTMARE_MANIFEST = REPO_ROOT / "common" / "qa-nightmare" / "manifest.json"
MODEL_PROFILE_PATHS = (
    "codex/balanced.config.toml",
    "codex/fast.config.toml",
    "codex/deep-review.config.toml",
)


def _write_executable(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    path.chmod(0o755)


def _create_fake_mise_shell_runtime(tmp_path: Path) -> tuple[Path, Path, Path]:
    home = tmp_path / "home"
    fake_bin = home / ".local" / "bin"
    eza_bin = tmp_path / "mise-eza-bin"

    _write_executable(
        fake_bin / "mise",
        "#!/bin/sh\n"
        'if [ "$1" = activate ] && [ "$2" = bash ]; then\n'
        "    printf 'export PATH=\"%s:$PATH\"\\n' "
        '"$FAKE_MISE_EZA_BIN"\n'
        "fi\n",
    )
    _write_executable(
        fake_bin / "ssh-agent",
        "#!/bin/sh\n"
        "printf '%s\\n' "
        "'SSH_AUTH_SOCK=/tmp/fake-agent.sock; export SSH_AUTH_SOCK;' "
        "'SSH_AGENT_PID=1; export SSH_AGENT_PID;'\n",
    )
    _write_executable(fake_bin / "ssh-add", "#!/bin/sh\nexit 0\n")
    _write_executable(eza_bin / "eza", '#!/bin/sh\nprintf "<%s>\\n" "$@"\n')
    return home, fake_bin, eza_bin


def _run_bashrc(
    home: Path,
    fake_bin: Path,
    eza_bin: Path,
    *,
    command: str = "lla",
    env_overrides: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = {
        "DOTFILES_DIR": str(REPO_ROOT),
        "FAKE_MISE_EZA_BIN": str(eza_bin),
        "HOME": str(home),
        "PATH": f"{fake_bin}:/usr/bin:/bin",
        "TERM": "xterm-256color",
        "USER": "test",
    }
    env.update(env_overrides or {})
    return subprocess.run(
        [
            "/bin/bash",
            "--noprofile",
            "--norc",
            "-ic",
            f'source "{BASHRC}"\n{command}',
        ],
        check=False,
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
    )


def _run_performance_profile(repo: Path) -> subprocess.CompletedProcess[str]:
    policy = Path("common/hooks/command-policy.json")
    (repo / policy).parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(REPO_ROOT / policy, repo / policy)
    return subprocess.run(
        [sys.executable, str(PERFORMANCE_PROFILE_SCRIPT), "--repo", str(repo)],
        check=False,
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )


class TestClaudeHookWiring:
    def test_destructive_guard_is_registered_and_blocks_dangerous_payload(
        self, tmp_path: Path
    ) -> None:
        """ClaudeのBash PreToolUseは生成済み共通guardへ到達する。"""
        settings = json.loads(
            (REPO_ROOT / "claude" / "settings.json").read_text(encoding="utf-8")
        )
        pre_tool_commands = [
            hook["command"]
            for entry in settings["hooks"]["PreToolUse"]
            if entry.get("matcher") == "Bash"
            for hook in entry["hooks"]
        ]
        assert '"${CLAUDE_CONFIG_DIR:-$HOME/.claude}/hooks/command-guard.sh" || exit 2' in pre_tool_commands

        fake_jq = tmp_path / "jq"
        _write_executable(
            fake_jq,
            "#!/usr/bin/env python3\n"
            "import json\n"
            "import sys\n"
            "print(json.load(sys.stdin).get('tool_input', {}).get('command', ''))\n",
        )
        env = os.environ.copy()
        env["PATH"] = f"{tmp_path}:{env['PATH']}"
        hook = REPO_ROOT / "common" / "hooks" / "destructive-command-block.sh"

        dangerous = subprocess.run(
            ["sh", str(hook)],
            input=json.dumps({"tool_input": {"command": "git reset --hard HEAD"}}),
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
        safe = subprocess.run(
            ["sh", str(hook)],
            input=json.dumps({"tool_input": {"command": "git status --short"}}),
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )

        assert dangerous.returncode == 2, dangerous.stderr
        assert safe.returncode == 0, safe.stderr

    def test_session_start_avoids_unchecked_vendor_pull_hook(self) -> None:
        """SessionStartのvendor更新は検証済みのskills-update経路だけを使う。"""
        settings = json.loads(
            (REPO_ROOT / "claude" / "settings.json").read_text(encoding="utf-8")
        )
        session_start_commands = [
            hook["command"]
            for entry in settings["hooks"]["SessionStart"]
            for hook in entry["hooks"]
        ]

        assert '"${CLAUDE_CONFIG_DIR:-$HOME/.claude}/hooks/session-start-reminder.sh" claude' in session_start_commands
        assert (
            "$HOME/.claude/hooks/vendor-skills-update.sh" not in session_start_commands
        )
        assert not (REPO_ROOT / "claude" / "hooks" / "vendor-skills-update.sh").exists()

    def test_post_tool_use_does_not_archive_notes_without_tool_result(self) -> None:
        """ブランチcleanupはCLIが対象noteだけをarchiveし、PostToolUseは広域変更しない。"""
        settings = json.loads(
            (REPO_ROOT / "claude" / "settings.json").read_text(encoding="utf-8")
        )
        post_tool_commands = [
            hook["command"]
            for entry in settings["hooks"].get("PostToolUse", [])
            for hook in entry["hooks"]
        ]

        assert (
            "$HOME/.claude/hooks/post-cleanup-notes-archive.sh"
            not in post_tool_commands
        )
        assert not (
            REPO_ROOT / "claude" / "hooks" / "post-cleanup-notes-archive.sh"
        ).exists()


class TestShellInitialization:
    def test_bash_selects_mise_eza_on_first_start(self, tmp_path: Path) -> None:
        home, fake_bin, eza_bin = _create_fake_mise_shell_runtime(tmp_path)
        result = _run_bashrc(home, fake_bin, eza_bin)

        assert result.returncode == 0, result.stderr
        assert {"<-la>", "<--git>", "<--sort=name>"} <= set(
            result.stdout.splitlines()
        )

    # common.sh はカーネル情報で WSL を判定するため、WSL2 上の Docker では非WSLを再現できない
    @pytest.mark.skipif(
        Path("/proc/sys/fs/binfmt_misc/WSLInterop").exists()
        or (
            Path("/proc/version").is_file()
            and "microsoft" in Path("/proc/version").read_text(encoding="utf-8").lower()
        ),
        reason="host kernel is WSL; non-WSL platform cannot be reproduced",
    )
    def test_bash_does_not_export_windows_profile_outside_wsl(
        self, tmp_path: Path
    ) -> None:
        home, fake_bin, eza_bin = _create_fake_mise_shell_runtime(tmp_path)
        result = _run_bashrc(
            home,
            fake_bin,
            eza_bin,
            command=(
                "printf 'platform=%s\\nuserprofile=%s\\nskip=%s\\n' "
                '"$DOTFILES_PLATFORM" "${USERPROFILE-}" '
                '"${CLAUDE_CODE_SKIP_WINDOWS_PROFILE-}"'
            ),
        )

        assert result.returncode == 0, result.stderr
        assert "platform=linux" in result.stdout
        assert "userprofile=\n" in result.stdout
        assert "skip=\n" in result.stdout

    def test_bash_uses_windows_profile_detected_by_wsl(self, tmp_path: Path) -> None:
        home, fake_bin, eza_bin = _create_fake_mise_shell_runtime(tmp_path)
        _write_executable(
            fake_bin / "cmd.exe",
            "#!/bin/sh\nprintf 'C:\\\\Users\\\\work\\r\\n'\n",
        )
        _write_executable(
            fake_bin / "wslpath",
            "#!/bin/sh\nprintf '/mnt/c/Users/work\\n'\n",
        )
        result = _run_bashrc(
            home,
            fake_bin,
            eza_bin,
            command=(
                "printf 'platform=%s\\nuserprofile=%s\\nskip=%s\\n' "
                '"$DOTFILES_PLATFORM" "$USERPROFILE" '
                '"$CLAUDE_CODE_SKIP_WINDOWS_PROFILE"'
            ),
            env_overrides={"WSL_DISTRO_NAME": "Ubuntu"},
        )

        assert result.returncode == 0, result.stderr
        assert "platform=wsl" in result.stdout
        assert "userprofile=/mnt/c/Users/work" in result.stdout
        assert "skip=1" in result.stdout

    def test_claude_lsp_flag_is_configured_for_claude_not_bash(self) -> None:
        settings = json.loads(
            (REPO_ROOT / "claude" / "settings.json").read_text(encoding="utf-8")
        )

        assert settings["env"]["ENABLE_LSP_TOOL"] == "1"
        assert "ENABLE_LSP_TOOL" not in BASHRC.read_text(encoding="utf-8")


class TestPortableShellConfiguration:
    @pytest.mark.parametrize("shell", ("/bin/bash", "/usr/bin/zsh"))
    def test_common_shell_initializes_with_nounset(
        self, tmp_path: Path, shell: str
    ) -> None:
        home = tmp_path / "home"
        home.mkdir()
        env = os.environ.copy()
        for variable in ("DOTFILES_LOADED", "DOTFILES_DIR", "EDITOR", "VISUAL"):
            env.pop(variable, None)
        env.update({"HOME": str(home), "PATH": "/usr/bin:/bin"})

        result = subprocess.run(
            [
                shell,
                "-c",
                f'set -u; . "{COMMON_SH}"; printf "%s:%s\\n" "$DOTFILES_DIR" "$DOTFILES_PLATFORM"',
            ],
            check=False,
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
        )

        assert result.returncode == 0, result.stderr
        assert result.stdout.startswith(f"{REPO_ROOT}:")

    @pytest.mark.parametrize("shell", ("/bin/bash", "/usr/bin/zsh"))
    def test_wsl_platform_initializes_with_nounset_without_display(
        self, tmp_path: Path, shell: str
    ) -> None:
        """WSL判定時、DISPLAY/WAYLAND_DISPLAY未設定でも set -u で初期化が止まらない"""
        home = tmp_path / "home"
        home.mkdir()
        env = os.environ.copy()
        for variable in (
            "DOTFILES_LOADED",
            "DOTFILES_DIR",
            "EDITOR",
            "VISUAL",
            "DISPLAY",
            "WAYLAND_DISPLAY",
            "USE_VCXSRV",
        ):
            env.pop(variable, None)
        env.update(
            {"HOME": str(home), "PATH": "/usr/bin:/bin", "WSL_DISTRO_NAME": "Ubuntu"}
        )

        result = subprocess.run(
            [
                shell,
                "-c",
                f'set -u; . "{COMMON_SH}"; printf "%s\\n" "$DOTFILES_PLATFORM"',
            ],
            check=False,
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
        )

        assert result.returncode == 0, result.stderr
        assert result.stdout.splitlines()[-1] == "wsl"

    def test_ssh_agent_replaces_incomplete_saved_environment_with_nounset(
        self, tmp_path: Path
    ) -> None:
        home = tmp_path / "home"
        ssh_dir = home / ".ssh"
        ssh_dir.mkdir(parents=True)
        (ssh_dir / "agent.env").write_text(
            "SSH_AUTH_SOCK=/tmp/stale-agent.sock; export SSH_AUTH_SOCK;\n",
            encoding="utf-8",
        )
        fake_bin = tmp_path / "bin"
        agent_log = tmp_path / "ssh-agent.log"
        _write_executable(
            fake_bin / "ssh-agent",
            "#!/bin/sh\n"
            'printf "%s\\n" "$*" > "$SSH_AGENT_LOG"\n'
            'printf "%s\\n" '
            "'SSH_AUTH_SOCK=/tmp/replacement-agent.sock; export SSH_AUTH_SOCK;' "
            "'SSH_AGENT_PID=123; export SSH_AGENT_PID;'\n",
        )
        _write_executable(fake_bin / "ssh-add", "#!/bin/sh\nexit 0\n")
        env = os.environ.copy()
        for variable in ("SSH_AUTH_SOCK", "SSH_AGENT_PID"):
            env.pop(variable, None)
        env.update(
            {
                "HOME": str(home),
                "PATH": f"{fake_bin}:/usr/bin:/bin",
                "SSH_AGENT_LOG": str(agent_log),
            }
        )

        result = subprocess.run(
            [
                "/bin/bash",
                "-c",
                f'set -u; . "{SSH_AGENT_SH}"; printf "%s:%s\\n" "$SSH_AUTH_SOCK" "$SSH_AGENT_PID"',
            ],
            check=False,
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
        )

        assert result.returncode == 0, result.stderr
        assert result.stdout == "/tmp/replacement-agent.sock:123\n"
        assert agent_log.read_text(encoding="utf-8") == "-s\n"

    def test_zsh_uses_existing_lm_studio_binary_from_home_once(
        self, tmp_path: Path
    ) -> None:
        home = tmp_path / "home"
        lm_studio_bin = home / ".lmstudio" / "bin"
        _write_executable(lm_studio_bin / "lms", "#!/bin/sh\nexit 0\n")
        fake_bin = tmp_path / "bin"
        _write_executable(
            fake_bin / "ssh-agent",
            "#!/bin/sh\n"
            "printf '%s\\n' "
            "'SSH_AUTH_SOCK=/tmp/fake-agent.sock; export SSH_AUTH_SOCK;' "
            "'SSH_AGENT_PID=123; export SSH_AGENT_PID;'\n",
        )
        _write_executable(fake_bin / "ssh-add", "#!/bin/sh\nexit 0\n")
        env = os.environ.copy()
        env.update(
            {
                "DOTFILES_DIR": str(REPO_ROOT),
                "HOME": str(home),
                "PATH": f"{fake_bin}:/usr/bin:/bin",
                "ZDOTDIR": str(home),
            }
        )
        for variable in ("SSH_AUTH_SOCK", "SSH_AGENT_PID"):
            env.pop(variable, None)

        result = subprocess.run(
            [
                "/usr/bin/zsh",
                "-f",
                "-ic",
                (
                    f'source "{ZSHRC}"; source "{ZSHRC}"; '
                    "command -v lms; "
                    "print -r -- ${(M)#${(@s/:/)PATH}:#${HOME}/.lmstudio/bin}"
                ),
            ],
            check=False,
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
        )

        assert result.returncode == 0, result.stderr
        assert result.stdout.splitlines()[-2:] == [str(lm_studio_bin / "lms"), "1"]

    def test_global_gitignore_allows_submodule_metadata(self, tmp_path: Path) -> None:
        repository = tmp_path / "repository"
        repository.mkdir()
        excludes_file = tmp_path / "ignore"
        shutil.copyfile(
            REPO_ROOT / "config" / "git" / ".gitignore.common", excludes_file
        )
        subprocess.run(["git", "init", "-q"], cwd=repository, check=True)
        subprocess.run(
            ["git", "config", "core.excludesFile", str(excludes_file)],
            cwd=repository,
            check=True,
        )

        for path in (".gitmodules", ".DS_Store", "secrets/service.pem"):
            file_path = repository / path
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_text("fixture\n", encoding="utf-8")

        def is_ignored(path: str) -> bool:
            result = subprocess.run(["git", "check-ignore", "-q", "--", path], cwd=repository)
            assert result.returncode in (0, 1), path
            return result.returncode == 0

        assert not is_ignored(".gitmodules")
        subprocess.run(["git", "add", "--", ".gitmodules"], cwd=repository, check=True)
        assert is_ignored(".DS_Store")
        assert is_ignored("secrets/service.pem")


class TestScopedConfiguration:
    def test_safe_directory_requires_an_explicit_project_in_local_config(
        self, tmp_path: Path
    ) -> None:
        home = tmp_path / "home"
        project = home / "prog" / "project"
        sibling = home / "prog" / "sibling"
        for repository in (project, sibling):
            repository.mkdir(parents=True)
            subprocess.run(["git", "init", "-q"], cwd=repository, check=True)

        broad_config = tmp_path / "broad.gitconfig"
        broad_config.write_text("[safe]\n    directory = ~/prog\n", encoding="utf-8")
        local_config = tmp_path / "gitconfig.local"
        local_config.write_text(
            "[safe]\n    directory = ~/prog/project\n", encoding="utf-8"
        )
        global_config = tmp_path / "gitconfig"
        global_config.write_text(
            f"[include]\n    path = {local_config}\n", encoding="utf-8"
        )
        env = os.environ.copy()
        env.update(
            {
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_TEST_ASSUME_DIFFERENT_OWNER": "1",
                "HOME": str(home),
            }
        )

        env["GIT_CONFIG_GLOBAL"] = str(broad_config)
        parent_only = subprocess.run(
            ["git", "status", "--short"],
            check=False,
            cwd=project,
            env=env,
            capture_output=True,
            text=True,
        )
        env["GIT_CONFIG_GLOBAL"] = str(global_config)
        explicit_project = subprocess.run(
            ["git", "status", "--short"],
            check=False,
            cwd=project,
            env=env,
            capture_output=True,
            text=True,
        )
        unrelated_sibling = subprocess.run(
            ["git", "status", "--short"],
            check=False,
            cwd=sibling,
            env=env,
            capture_output=True,
            text=True,
        )

        assert parent_only.returncode == 128
        assert explicit_project.returncode == 0, explicit_project.stderr
        assert unrelated_sibling.returncode == 128
        assert "[safe]" not in GITCONFIG_COMMON.read_text(encoding="utf-8")

    def _run_zprofile(
        self, home: Path, fake_bin: Path
    ) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env.update({"HOME": str(home), "PATH": f"{fake_bin}:/usr/bin:/bin"})
        return subprocess.run(
            [
                "/usr/bin/zsh",
                "-f",
                "-l",
                "-c",
                f'source "{ZPROFILE}"; print -r -- "${{ORBSTACK_MARKER:-absent}}"',
            ],
            check=False,
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
        )

    def _write_fake_uname(self, fake_bin: Path, platform: str) -> None:
        _write_executable(
            fake_bin / "uname",
            "#!/bin/sh\n"
            'if [ "$1" = "-s" ]; then\n'
            f"    printf '%s\\n' '{platform}'\n"
            "fi\n",
        )

    def test_macos_login_sources_orbstack_before_zprofile_local(
        self, tmp_path: Path
    ) -> None:
        home = tmp_path / "home"
        fake_bin = tmp_path / "bin"
        self._write_fake_uname(fake_bin, "Darwin")
        macos_profile = home / ".zsh" / "macos.zprofile"
        macos_profile.parent.mkdir(parents=True)
        macos_profile.symlink_to(MACOS_ZPROFILE)
        (home / ".orbstack" / "shell").mkdir(parents=True)
        (home / ".orbstack" / "shell" / "init.zsh").write_text(
            "print -r -- vendor\nexport ORBSTACK_MARKER=vendor\n", encoding="utf-8"
        )
        (home / ".zprofile.local").write_text(
            "print -r -- local\nexport ORBSTACK_MARKER=local\n", encoding="utf-8"
        )

        result = self._run_zprofile(home, fake_bin)

        assert result.returncode == 0, result.stderr
        assert result.stdout.splitlines() == ["vendor", "local", "local"]
        assert MACOS_ZPROFILE.is_file()
        assert ".orbstack" not in ZPROFILE.read_text(encoding="utf-8")
        specs = run_installer_functions(tmp_path, '''
            shell_link_specs zsh
        ''')
        assert specs.returncode == 0, specs.stdout + specs.stderr
        assert (
            "config/shell/zsh/macos.zprofile:.zsh/macos.zprofile"
            in specs.stdout.splitlines()
        )

    def test_linux_login_does_not_source_orbstack(self, tmp_path: Path) -> None:
        home = tmp_path / "home"
        fake_bin = tmp_path / "bin"
        self._write_fake_uname(fake_bin, "Linux")
        macos_profile = home / ".zsh" / "macos.zprofile"
        macos_profile.parent.mkdir(parents=True)
        macos_profile.symlink_to(MACOS_ZPROFILE)
        (home / ".orbstack" / "shell").mkdir(parents=True)
        (home / ".orbstack" / "shell" / "init.zsh").write_text(
            "print -r -- vendor\nexport ORBSTACK_MARKER=vendor\n", encoding="utf-8"
        )
        (home / ".zprofile.local").write_text(
            "print -r -- local\nexport ORBSTACK_MARKER=local\n", encoding="utf-8"
        )

        result = self._run_zprofile(home, fake_bin)

        assert result.returncode == 0, result.stderr
        assert result.stdout.splitlines() == ["local", "local"]

    def test_missing_orbstack_and_bash_login_do_not_source_vendor(
        self, tmp_path: Path
    ) -> None:
        home = tmp_path / "home"
        home.mkdir()
        fake_bin = tmp_path / "bin"
        self._write_fake_uname(fake_bin, "Darwin")
        macos_profile = home / ".zsh" / "macos.zprofile"
        macos_profile.parent.mkdir(parents=True)
        macos_profile.symlink_to(MACOS_ZPROFILE)
        (home / ".zprofile.local").write_text(
            "print -r -- local\nexport ORBSTACK_MARKER=local\n", encoding="utf-8"
        )

        zsh_result = self._run_zprofile(home, fake_bin)
        bash_env = os.environ.copy()
        bash_env.update({"HOME": str(home), "PATH": f"{fake_bin}:/usr/bin:/bin"})
        bash_result = subprocess.run(
            [
                "/bin/bash",
                "--noprofile",
                "--norc",
                "-c",
                f'source "{BASH_PROFILE}"; printf "%s\\n" "${{ORBSTACK_MARKER:-absent}}"',
            ],
            check=False,
            env=bash_env,
            capture_output=True,
            text=True,
            timeout=10,
        )

        assert zsh_result.returncode == 0, zsh_result.stderr
        assert zsh_result.stdout.splitlines() == ["local", "local"]
        assert bash_result.returncode == 0, bash_result.stderr
        assert bash_result.stdout == "absent\n"

    def test_full_zsh_install_deploys_macos_login_source(self, tmp_path: Path) -> None:
        home = tmp_path / "home"
        home.mkdir()

        _run_interactive_install(home, "1\n2\n1\nn\ny\n")
        _assert_direct_link(
            home / ".zsh" / "macos.zprofile",
            MACOS_ZPROFILE,
        )


def _run_interactive_install(home: Path, answers: str, *, uninstall: bool = False) -> None:
    cmd = ["sh", str(INSTALL_SH)]
    if uninstall:
        cmd.append("-u")
    result = subprocess.run(
        cmd,
        check=False,
        cwd=REPO_ROOT,
        env={**os.environ, "HOME": str(home)},
        input=answers,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def _run_install_sh(
    dotfiles: Path,
    home: Path,
    *,
    uninstall: bool = False,
    dry_run: bool = False,
    env_overrides: dict[str, str] | None = None,
    use_fake_vendor: bool = True,
) -> subprocess.CompletedProcess[str]:
    """install.sh を指定 HOME で実行"""
    vendor_dir = home / ".claude" / "vendor" / "agent-skills"
    if not uninstall and use_fake_vendor and not vendor_dir.exists():
        _create_fake_vendor(home)

    env = {
        key: value for key, value in os.environ.items()
        if key not in {"CLAUDE_CONFIG_DIR", "CODEX_HOME"}
    }
    env["SHELL"] = "/bin/bash"
    env.update(env_overrides or {})
    env["HOME"] = str(home)

    cmd = ["sh", str(dotfiles / "install.sh"), "-f"]
    if uninstall:
        cmd.insert(-1, "-u")  # -u -f の順
    if dry_run:
        cmd.insert(-1, "-n")  # -n -f の順

    result = subprocess.run(
        cmd,
        check=False,
        cwd=str(dotfiles),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, (
        f"installer failed:\n{result.stdout}\n{result.stderr}"
    )
    return result


def _create_tracked_paths_index_env(
    git_index: Path, paths: tuple[str, ...]
) -> dict[str, str]:
    git_env = os.environ.copy()
    git_env["GIT_INDEX_FILE"] = str(git_index)
    commands = (
        ["git", "read-tree", "HEAD"],
        ["git", "add", "--", *paths],
    )
    for command in commands:
        subprocess.run(
            command,
            cwd=REPO_ROOT,
            env=git_env,
            check=True,
        )

    return {"GIT_INDEX_FILE": str(git_index)}


def _symlink_target_path(link: Path) -> Path:
    target = link.readlink()
    if target.is_absolute():
        return target
    return Path(os.path.abspath(link.parent / target))


def _assert_direct_link(link: Path, source: Path) -> None:
    assert link.is_symlink()
    assert _symlink_target_path(link) == source.absolute()
    assert link.resolve(strict=True) == source.resolve(strict=True)


def _assert_qa_nightmare_checklists(runtime_dir: Path, generated_dir: Path) -> None:
    manifest = json.loads(QA_NIGHTMARE_MANIFEST.read_text(encoding="utf-8"))
    manifest_names = {entry["file"] for entry in manifest["checklists"]}
    assert {path.name for path in runtime_dir.glob("*.md")} == manifest_names
    assert {path.name for path in generated_dir.glob("*.md")} == manifest_names, (
        "generated checklist filenames must match manifest"
    )
    _assert_direct_link(runtime_dir.parent / "manifest.json", generated_dir.parent / "manifest.json")
    for name in manifest_names:
        _assert_direct_link(runtime_dir / name, generated_dir / name)


def _installed_assets(home: Path) -> Path:
    root = _symlink_target_path(home / ".claude/settings.json").parents[1]
    assert root.parent == REPO_ROOT / ".generated"
    assert re.fullmatch(r"ai-assets-[0-9a-f]{20}", root.name)
    assert (root / "manifest.json").is_file()
    return root


def _assert_codex_core_links(codex_dir: Path) -> None:
    generated = _installed_assets(codex_dir.parent) / "codex"
    _assert_direct_link(codex_dir / "AGENTS.md", generated / "global_AGENTS.md")
    _assert_direct_link(codex_dir / "SUBAGENTS.md", generated / "SUBAGENTS.md")
    assert (codex_dir / "agents" / "code_reviewer.toml").is_symlink()


def _assert_codex_common_links(codex_dir: Path) -> None:
    generated = _installed_assets(codex_dir.parent) / "codex"
    checklists = Path("agents/qa-nightmare/checklists")
    _assert_qa_nightmare_checklists(codex_dir / checklists, generated / checklists)
    for name in ("destructive-command-block.sh", "rules-enforce.py"):
        _assert_direct_link(codex_dir / "hooks" / name, generated / "hooks" / name)


def _assert_claude_core_links(claude_dir: Path) -> None:
    generated = _installed_assets(claude_dir.parent) / "claude"
    hook = Path("hooks/destructive-command-block.sh")
    _assert_direct_link(claude_dir / hook, generated / hook)
    _assert_direct_link(claude_dir / "settings.json", generated / "settings.json")
    _assert_direct_link(claude_dir / "CLAUDE.md", generated / "global_CLAUDE.md")
    _assert_direct_link(claude_dir / "statusline.json", generated / "statusline.settings.json")
    assert not (claude_dir / "statusline.settings.json").is_symlink()


def _assert_claude_common_links(claude_dir: Path) -> None:
    generated = _installed_assets(claude_dir.parent) / "claude"
    for name in (
        "rules/natural-japanese.md",
        "commands/feat.md",
        "skills/tdd/SKILL.md",
        "skills/bug-hunt/references/review-lenses.md",
    ):
        _assert_direct_link(claude_dir / name, generated / name)
    checklists = Path("skills/qa-nightmare/checklists")
    _assert_qa_nightmare_checklists(claude_dir / checklists, generated / checklists)


def _assert_codex_rule_links(codex_dir: Path) -> None:
    assert (codex_dir / "rules" / "coding-conventions.md").is_symlink()
    assert (codex_dir / "rules" / "natural-japanese.md").is_symlink()


# ---------------------------------------------------------------------------
# 統合テスト: 実リポジトリで install.sh を実行
# ---------------------------------------------------------------------------


class TestCodexAgentDefinitions:
    """Codex custom agent 定義の基本 schema を検証するテスト"""

    REQUIRED_KEYS = ("name", "description", "developer_instructions")
    CODEX_PROFILES: ClassVar[dict[str, tuple[str, str]]] = {
        "code_reviewer": ("terra", "high"),
        "debugger": ("sol", "high"),
        "design_consultant": ("terra", "high"),
        "impl_planner": ("terra", "medium"),
        "qa_nightmare": ("sol", "high"),
        "test_writer": ("terra", "medium"),
        "test_analyst": ("terra", "high"),
    }
    CLAUDE_PROFILES: ClassVar[dict[str, tuple[str, str]]] = {
        "code-reviewer": ("sonnet", "high"),
        "debugger": ("sonnet", "high"),
        "design-consultant": ("inherit", "high"),
        "impl-planner": ("sonnet", "medium"),
        "qa-nightmare": ("sonnet", "high"),
        "test-writer": ("sonnet", "medium"),
        "test-analyst": ("sonnet", "high"),
    }

    def _agent_names(self) -> set[str]:
        agent_files = sorted((REPO_ROOT / "codex" / "agents").glob("*.toml"))
        return {
            tomllib.loads(agent_file.read_text(encoding="utf-8"))["name"]
            for agent_file in agent_files
        }

    def _claude_agent_names(self) -> set[str]:
        agent_names = set()
        agent_files = sorted((REPO_ROOT / "claude" / "agents").glob("*.md"))
        for agent_file in agent_files:
            content = agent_file.read_text(encoding="utf-8")
            match = re.search(r"^name:\s*([A-Za-z0-9_-]+)\s*$", content, re.MULTILINE)
            assert match is not None, f"{agent_file}: frontmatter name is required"
            agent_names.add(match.group(1))
        return agent_names

    def test_agent_toml_files_are_valid(self) -> None:
        """codex/agents/*.toml が Codex custom agent の必須キーを満たす"""
        agent_files = sorted((REPO_ROOT / "codex" / "agents").glob("*.toml"))
        assert agent_files, "codex/agents should contain custom agent TOML files"

        for agent_file in agent_files:
            data = tomllib.loads(agent_file.read_text(encoding="utf-8"))
            for key in self.REQUIRED_KEYS:
                assert isinstance(data.get(key), str), (
                    f"{agent_file}: {key} must be a string"
                )
                assert data[key].strip(), f"{agent_file}: {key} must not be empty"
            assert data["name"] == agent_file.stem, (
                f"{agent_file}: name should match file stem"
            )

    def test_codex_agent_profiles_match_task_complexity(self) -> None:
        """Codex agentごとのmodel/effortを軽作業と難しい推論で分ける"""
        actual = {}
        for agent_file in sorted((REPO_ROOT / "codex" / "agents").glob("*.toml")):
            data = tomllib.loads(agent_file.read_text(encoding="utf-8"))
            model = re.fullmatch(r"gpt-\d+(?:\.\d+)*-(sol|terra|luna)", data["model"])
            assert model is not None, f"{agent_file}: expected an exact Codex model ID"
            actual[data["name"]] = (model.group(1), data["model_reasoning_effort"])

        assert actual == self.CODEX_PROFILES

    def test_claude_agent_profiles_match_task_complexity(self) -> None:
        """Claude agentでも常時maxを避け、role別にmodel/effortを固定する"""
        actual = {}
        for agent_file in sorted((REPO_ROOT / "claude" / "agents").glob("*.md")):
            content = agent_file.read_text(encoding="utf-8")
            fields = {}
            for key in ("name", "model", "effort"):
                match = re.search(rf"^{key}:\s*([^\n]+)$", content, re.MULTILINE)
                assert match is not None, f"{agent_file}: {key} is required"
                fields[key] = match.group(1).strip()
            actual[fields["name"]] = (fields["model"], fields["effort"])

        assert actual == self.CLAUDE_PROFILES

    def test_shared_skill_effort_reserves_high_for_complex_workflows(self) -> None:
        """共有skillは必要なworkflowだけhighとしxhigh/maxを常設しない"""
        expected_high = {
            "arch",
            "consult",
            "feature-pruning",
            "optimize",
            "orchestrate",
            "probe",
            "systematic-debugging",
        }
        actual_high = set()
        skill_files = sorted((REPO_ROOT / "common" / "skills").glob("*/SKILL.md"))
        for skill_file in skill_files:
            content = skill_file.read_text(encoding="utf-8")
            match = re.search(r"^effort:\s*([^\n]+)$", content, re.MULTILINE)
            if match is None:
                continue
            effort = match.group(1).strip()
            assert effort == "high", f"{skill_file}: unexpected effort {effort}"
            actual_high.add(skill_file.parent.name)

        assert actual_high == expected_high

    @pytest.mark.usefixtures("generate_install_time_ai_assets")
    def test_should_resolve_agent_references_when_tdd_skills_dispatch(self) -> None:
        """各 TDD skill の agent 参照が対応する実在 agent を指す"""
        reference_specs = (
            (
                "agent_type",
                GENERATED_CODEX / "skills" / "tdd" / "SKILL.md",
                self._agent_names(),
            ),
            (
                "subagent_type",
                REPO_ROOT / "common" / "skills" / "tdd" / "SKILL.md",
                self._claude_agent_names(),
            ),
        )

        for reference_key, skill_file, agent_names in reference_specs:
            content = skill_file.read_text(encoding="utf-8")
            references = re.findall(rf"{reference_key}:\s*([A-Za-z0-9_-]+)", content)
            assert references, f"{skill_file}: {reference_key} must reference an agent"
            for agent_name in references:
                assert agent_name in agent_names, (
                    f"{skill_file}: {reference_key} {agent_name!r} must match "
                    "an agent definition"
                )



class TestInstallerVerificationLogs:
    @staticmethod
    def _script() -> str:
        workflow = (REPO_ROOT / ".github/workflows/verify.yml").read_text()
        step = workflow.split("      - name: Run installer and asset pipeline tests\n", 1)[1]
        body = step.split("        run: |\n", 1)[1].split("\n      - ", 1)[0]
        return "\n".join(line[10:] for line in body.splitlines()) + "\n"

    @staticmethod
    def _stub(tmp_path: Path) -> None:
        tests = tmp_path / "tests"
        tests.mkdir()
        _write_executable(tests / "compose.sh", """#!/bin/sh
if [ "$1" = build ]; then exit "${BUILD_RC:-0}"; fi
case "$*" in
    *--entrypoint*)
        printf '%s\n' 'review stdout'
        printf '%s\n' 'review stderr' >&2
        exit "${REVIEW_RC:-0}" ;;
    *)
        if [ "${WAIT_FOR_LOG:-0}" = 1 ]; then
            for i in $(seq 1 100); do
                [ ! -f release ] || break
                sleep 0.05
            done
            [ -f release ] || exit 9
        fi
        printf '%s\n' 'installer stdout'
        printf '%s\n' 'installer stderr' >&2
        exit "${INSTALLER_RC:-0}" ;;
esac
""")

    @pytest.mark.parametrize(
        ("build", "review", "installer", "expected"),
        [(0, 0, 0, 0), (0, 1, 0, 1), (0, 0, 1, 1), (0, 1, 1, 1), (7, 0, 0, 7)],
    )
    def test_both_results_and_stderr_are_preserved(
        self, tmp_path: Path, build: int, review: int, installer: int, expected: int,
    ) -> None:
        self._stub(tmp_path)
        result = subprocess.run(
            ["bash", "-e", "-o", "pipefail", "-c", self._script()],
            cwd=tmp_path, text=True, capture_output=True, timeout=10,
            env={**os.environ, "BUILD_RC": str(build), "REVIEW_RC": str(review),
                 "INSTALLER_RC": str(installer)},
            check=False,
        )
        assert result.returncode == expected
        for name in ("review", "installer"):
            for stream in ("stdout", "stderr"):
                assert (f"[{name}] {name} {stream}" in result.stdout) is (build == 0)

    def test_review_output_is_visible_while_installer_is_still_running(self, tmp_path: Path) -> None:
        self._stub(tmp_path)
        lines: list[str] = []
        with subprocess.Popen(
            ["bash", "-e", "-o", "pipefail", "-c", self._script()],
            cwd=tmp_path, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            env={**os.environ, "WAIT_FOR_LOG": "1"},
        ) as process:
            assert process.stdout is not None

            def observe() -> None:
                for line in process.stdout:
                    lines.append(line.rstrip())
                    if line.strip() == "[review] review stdout":
                        (tmp_path / "release").touch()

            reader = threading.Thread(target=observe)
            reader.start()
            try:
                assert process.wait(timeout=10) == 0
            finally:
                (tmp_path / "release").touch()
                reader.join(timeout=10)
            assert not reader.is_alive()
        assert lines.index("[review] review stdout") < lines.index("[installer] installer stdout")


class TestInstallTestDockerfile:
    def test_compose_uses_repository_pin_even_from_another_project(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        project = tmp_path / "other project"
        project.mkdir()
        (project / ".python-version").write_text("3.12.0\n")
        _write_executable(
            tmp_path / "docker", '#!/bin/sh\nprintf "%s\\n" "$DOTFILES_PYTHON_VERSION" "$@"\n'
        )
        monkeypatch.setenv("PATH", str(tmp_path), prepend=os.pathsep)
        monkeypatch.setenv("DOTFILES_PYTHON_VERSION", "3.12.0")
        args = ["run", "--build", "--rm", "install-test", "-k", "a or b"]
        result = subprocess.run(
            [REPO_ROOT / "tests/compose.sh", *args],
            cwd=project,
            text=True,
            capture_output=True,
            check=True,
        )
        assert result.stdout.splitlines() == [
            (REPO_ROOT / ".python-version").read_text().strip(),
            "compose", "-f", str(REPO_ROOT / "tests/compose.yml"),
            *args,
        ]

    @pytest.mark.parametrize("filename", ["Dockerfile", "Dockerfile.install"])
    def test_images_use_the_python_build_argument(self, filename: str) -> None:
        lines = (REPO_ROOT / "tests" / filename).read_text(encoding="utf-8").splitlines()
        assert lines[0] == "ARG DOTFILES_PYTHON_VERSION"
        assert lines[1].partition(" AS ")[0] == "FROM python:${DOTFILES_PYTHON_VERSION}-slim"

    def test_should_fail_on_warnings(self) -> None:
        """install-test で warning を見逃さない"""
        content = INSTALL_TEST_DOCKERFILE.read_text(encoding="utf-8")

        assert "PYTHONWARNINGS=error" in content
        assert "python3-pytest" not in content
        assert 'ENTRYPOINT ["python", "-m", "pytest"' in content

    def test_should_run_all_regression_suites_when_using_default_entrypoint(
        self,
    ) -> None:
        """標準 install-test が関連する全回帰 suite を収集する"""
        entrypoint = next(
            line
            for line in INSTALL_TEST_DOCKERFILE.read_text(encoding="utf-8").splitlines()
            if line.startswith("ENTRYPOINT ")
        )

        assert "tests/test_install.py" in entrypoint
        assert "tests/test_qa_nightmare.py" in entrypoint
        assert "tests/test_qa_nightmare_preflight.py" in entrypoint
        assert "tests/test_port_claude_assets.py" in entrypoint
        assert "tests/test_issue_regressions.py" in entrypoint
        assert "tests/test_shell_startup.py" in entrypoint
        assert "tests/test_shell_completion.py" in entrypoint
        assert "tests/test_shell_harness.py" in entrypoint


class TestCodexConfigTemplate:
    """Codex config template が共有可能な内容だけを持つことを検証するテスト"""

    TEMPLATE = REPO_ROOT / "codex" / "config.toml.template"

    def test_config_template_declares_official_schema(self) -> None:
        """config.toml.template が公式 schema を宣言する"""
        content = self.TEMPLATE.read_text(encoding="utf-8")

        assert content.startswith(
            "#:schema https://developers.openai.com/codex/config-schema.json\n"
        )

    def test_config_template_delegates_agent_thread_limit_to_runtime(self) -> None:
        """実行環境ごとに異なる安全なthread上限をCodexへ委ねる"""
        data = tomllib.loads(self.TEMPLATE.read_text(encoding="utf-8"))

        assert "max_concurrent_threads_per_session" not in data["agents"]
        assert "max_threads" not in data["agents"]
        assert re.fullmatch(r"gpt-\d+(?:\.\d+)*-luna", data["agents"]["default_subagent_model"])
        assert data["agents"]["default_subagent_reasoning_effort"] == "medium"

    def test_config_template_excludes_removed_feature_flags(self) -> None:
        """削除済み feature flag をテンプレートに残さない"""
        data = tomllib.loads(self.TEMPLATE.read_text(encoding="utf-8"))

        assert "terminal_resize_reflow" not in data["features"]

    def test_config_template_excludes_redundant_feature_pins(self) -> None:
        """既定有効または管理者向けのfeatureを個人設定で固定しない"""
        data = tomllib.loads(self.TEMPLATE.read_text(encoding="utf-8"))

        assert "goals" not in data["features"]
        assert "plugins" not in data["features"]

    def test_config_template_is_valid_toml_with_inline_hooks(self) -> None:
        """config.toml.template が inline hook と明示的なopt-inを含む"""
        content = self.TEMPLATE.read_text(encoding="utf-8")
        data = tomllib.loads(content)

        assert re.fullmatch(r"gpt-\d+(?:\.\d+)*-sol", data["model"])
        assert data["model_reasoning_effort"] == "xhigh"
        assert "hooks = true" in content
        assert data["features"]["memories"] is True
        assert "mcp_servers" not in data
        assert (
            data["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
            == '"${CODEX_HOME:-$HOME/.codex}/hooks/hook-dispatcher.sh" pre-tool-use || exit 2'
        )

    def test_model_profiles_override_only_model_and_effort(self) -> None:
        """用途別profileはモデルと推論強度だけを上書きする"""
        expected_profiles = {
            "balanced.config.toml": ("terra", "high"),
            "fast.config.toml": ("luna", "medium"),
            "deep-review.config.toml": ("sol", "max"),
        }

        for filename, (family, effort) in expected_profiles.items():
            profile = REPO_ROOT / "codex" / filename
            actual = tomllib.loads(profile.read_text(encoding="utf-8"))
            assert set(actual) == {"model", "model_reasoning_effort"}
            assert re.fullmatch(rf"gpt-\d+(?:\.\d+)*-{family}", actual["model"])
            assert actual["model_reasoning_effort"] == effort

    def test_plugin_rule_hooks_defer_to_inline_dispatcher(self) -> None:
        """inline fallbackがある場合にplugin rule hookを重複実行しない"""
        data = tomllib.loads(self.TEMPLATE.read_text(encoding="utf-8"))

        for event in ("PreToolUse", "UserPromptSubmit", "SessionStart"):
            command = data["hooks"][event][0]["hooks"][0]["command"]
            assert "hook-dispatcher.sh" in command

        module = runpy.run_path(str(REPO_ROOT / "scripts" / "sync-codex-plugin.py"))
        plugin_hooks = module["hooks"]()["hooks"]
        for event in ("PreToolUse", "UserPromptSubmit", "SessionStart"):
            command = plugin_hooks[event][0]["hooks"][0]["command"]
            assert command.endswith(" --skip-if-inline")

    def test_config_template_excludes_local_state_and_secrets(self) -> None:
        """config.toml.template に環境固有 state や secret 実値を含めない"""
        content = self.TEMPLATE.read_text(encoding="utf-8")

        forbidden_fragments = (
            "[hooks.state",
            'status = "trusted"',
            "trusted_hash",
            "bearer_token =",
            "/home/okayasu/",
            "[notice.external_config_migration_prompts]",
            "home_last_prompted_at",
        )
        for fragment in forbidden_fragments:
            assert fragment not in content


class TestRuleDistribution:
    """Claude/Codex の常時 rule 配布境界を検証するテスト"""

    def test_global_agents_contains_only_cross_project_defaults(self) -> None:
        """global AGENTS に生成blockやhook実装詳細を再混入させない"""
        content = (REPO_ROOT / "codex" / "global_AGENTS.md").read_text(encoding="utf-8")

        required_headings = (
            "# Codex Global Instructions",
            "## Communication",
            "## Scope and autonomy",
            "## Engineering defaults",
            "## Verification",
            "## Delegation",
            "## Web retrieval",
        )
        for heading in required_headings:
            assert content.count(heading) == 1

        forbidden_fragments = (
            "codex-performance-profile:start",
            "codex-rules-required",
            "Deterministic Rules Enforcement",
            "rules-inject.sh",
            "rules-guard.sh",
            "rules-enforce.sh",
        )
        for fragment in forbidden_fragments:
            assert fragment not in content

    def test_rules_inject_stdout_is_deterministic(self, tmp_path: Path) -> None:
        """同じhook入力ではmodel-visible contractをbyte単位で安定させる"""
        hook = REPO_ROOT / "common" / "hooks" / "rules-inject.sh"
        payload = json.dumps(
            {
                "cwd": str(tmp_path),
                "hook_event_name": "UserPromptSubmit",
                "prompt": "review this change",
            },
            ensure_ascii=False,
        )
        env = {**os.environ, "CODEX_RULES_CONTEXT_MODE": "compact"}

        def invoke() -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                ["sh", str(hook)],
                check=False,
                cwd=str(REPO_ROOT),
                env=env,
                input=payload,
                capture_output=True,
                text=True,
                timeout=30,
            )

        first = invoke()
        second = invoke()

        assert first.returncode == 0, first.stderr
        assert second.returncode == 0, second.stderr
        assert first.stdout == second.stdout
        assert "Generated at:" not in first.stdout
        assert str(tmp_path) not in first.stdout
        assert "[Simple Engineering: mandatory for this coding task]" in first.stdout
        assert "$rules-required" not in first.stdout

    def test_rules_guard_error_uses_plugin_skill_invocation(
        self, tmp_path: Path
    ) -> None:
        """guardの復旧手順は実在するplugin skill名を案内する"""
        guard = REPO_ROOT / "common" / "hooks" / "rules-guard.sh"
        fake_bin = tmp_path / "bin"
        _write_executable(
            fake_bin / "jaq",
            "#!/bin/sh\n"
            'case "$2" in\n'
            "  '.cwd // empty') printf '%s\\n' \"$FAKE_RULES_CWD\" ;;\n"
            "  '.tool_name // empty') printf '%s\\n' Edit ;;\n"
            "  *) printf '\\n' ;;\n"
            "esac\n",
        )
        payload = json.dumps(
            {"cwd": str(tmp_path), "tool_name": "Edit", "tool_input": {}},
            ensure_ascii=False,
        )
        env = {
            **os.environ,
            "FAKE_RULES_CWD": str(tmp_path),
            "PATH": f"{fake_bin}:{os.environ['PATH']}",
        }

        result = subprocess.run(
            ["sh", str(guard)],
            check=False,
            cwd=str(REPO_ROOT),
            env=env,
            input=payload,
            capture_output=True,
            text=True,
            timeout=30,
        )

        assert result.returncode == 2
        assert "$rules-required" in result.stderr
        assert "@rules-required" not in result.stderr

    @pytest.mark.usefixtures("generate_install_time_ai_assets")
    def test_command_safety_matches_selective_rule_loading_contract(self) -> None:
        """command policyから旧full injection前提を再導入しない"""
        module = runpy.run_path(
            str(REPO_ROOT / "scripts" / "apply-codex-performance-profile.py")
        )
        expected = module["render_command_rules"](REPO_ROOT)
        actual = (GENERATED_CODEX / "rules" / "command-safety.rules").read_text(
            encoding="utf-8"
        )

        assert actual == expected
        assert "must be read explicitly when applicable" in actual
        assert "are injected by rules-inject.sh" not in actual

    @pytest.mark.usefixtures("generate_install_time_ai_assets")
    def test_bug_hunt_skill_includes_its_allowlisted_resource(self) -> None:
        """real port outputにskill本体,reference,optional policyを揃える"""
        skill = GENERATED_CODEX / "skills" / "bug-hunt"

        assert (skill / "SKILL.md").is_file()
        assert (skill / "references" / "review-lenses.md").is_file()
        openai_yaml = (skill / "agents" / "openai.yaml").read_text(encoding="utf-8")
        assert "allow_implicit_invocation: true" in openai_yaml

    def test_performance_profile_maps_shared_manual_invocation_policy(
        self, tmp_path: Path
    ) -> None:
        """Claudeの明示起動指定をCodex metadataへ変換する"""
        module = runpy.run_path(
            str(REPO_ROOT / "scripts" / "apply-codex-performance-profile.py")
        )
        shared = tmp_path / "common" / "skills" / "manual" / "SKILL.md"
        shared.parent.mkdir(parents=True)
        shared.write_text(
            "---\nname: manual\ndescription: Manual.\n"
            "disable-model-invocation: true\n---\n",
            encoding="utf-8",
        )

        assert module["allows_implicit_invocation"](tmp_path, "manual") is False

        shared.write_text(
            "---\nname: manual\ndescription: Automatic.\n---\n",
            encoding="utf-8",
        )
        assert module["allows_implicit_invocation"](tmp_path, "manual") is True

    def test_performance_profile_preserves_existing_global_agents(
        self, tmp_path: Path
    ) -> None:
        """performance profileは既存global AGENTSを書き換えない"""
        agents = tmp_path / "codex" / "global_AGENTS.md"
        agents.parent.mkdir(parents=True)
        expected = "# canonical global instructions\n"
        agents.write_text(expected, encoding="utf-8")

        result = _run_performance_profile(tmp_path)

        assert result.returncode == 0, result.stderr
        assert agents.read_text(encoding="utf-8") == expected

    def test_performance_profile_rule_bundle_is_deterministic(
        self, tmp_path: Path
    ) -> None:
        """performance profileのrule bundleは再実行しても変わらない"""
        first_result = _run_performance_profile(tmp_path)
        assert first_result.returncode == 0, first_result.stderr

        bundle = tmp_path / "codex" / "rules" / "RULES_BUNDLE.md"
        first_bundle = bundle.read_text(encoding="utf-8")
        repeated_result = _run_performance_profile(tmp_path)

        assert repeated_result.returncode == 0, repeated_result.stderr
        assert bundle.read_text(encoding="utf-8") == first_bundle

    def test_performance_profile_does_not_create_global_agents(
        self, tmp_path: Path
    ) -> None:
        """performance profileはglobal AGENTSがないrepoへ新規作成しない"""
        result = _run_performance_profile(tmp_path)

        assert result.returncode == 0, result.stderr
        assert not (tmp_path / "codex" / "global_AGENTS.md").exists()

    @pytest.mark.usefixtures("generate_install_time_ai_assets")
    def test_claude_skill_ports_use_codex_runtime_contract(self) -> None:
        """Claude由来skillに未対応runtime contractを残さない"""
        forbidden_fragments = (
            "Task tool",
            "Agent tool",
            "subagent_type:",
            "$ARGUMENTS",
            "Haiku",
            "Sonnet",
            "Opus",
            "tool_uses",
            "duration_ms",
        )

        for source in sorted((REPO_ROOT / "common" / "skills").glob("*/SKILL.md")):
            port = GENERATED_CODEX / "skills" / source.parent.name / "SKILL.md"
            content = port.read_text(encoding="utf-8")
            for fragment in forbidden_fragments:
                assert fragment not in content, f"{port}: unsupported {fragment!r}"

    @pytest.mark.usefixtures("generate_install_time_ai_assets")
    def test_codex_skill_catalog_uses_canonical_names(self) -> None:
        """旧skill名を配布対象やruntime参照に残さない"""
        aliases = {
            "architecture-design": "arch",
            "consultation": "consult",
            "design-team": "consult",
            "premise-questioning": "consult",
            "performance-optimization": "measure",
            "plan-and-review": "orchestrate",
        }
        skills_dir = GENERATED_CODEX / "skills"
        for legacy_name, canonical_name in aliases.items():
            assert (skills_dir / canonical_name / "SKILL.md").is_file()
            assert not (skills_dir / legacy_name).exists()

        runtime_files = (
            REPO_ROOT / "scripts" / "generate-standard-workflow-skills.py",
            REPO_ROOT / "scripts" / "apply-codex-performance-profile.py",
            REPO_ROOT / "scripts" / "sync-codex-plugin.py",
            GENERATED_CODEX / "skills" / "implementation-router" / "SKILL.md",
            GENERATED_CODEX / "skills" / "plan" / "SKILL.md",
            REPO_ROOT / "common" / "skills" / "consult" / "SKILL.md",
        )
        runtime_contract = "\n".join(
            path.read_text(encoding="utf-8") for path in runtime_files
        )
        for legacy_name in aliases:
            assert legacy_name not in runtime_contract

    @pytest.mark.usefixtures("generate_install_time_ai_assets")
    def test_natural_japanese_is_rule_not_stale_codex_skill(self) -> None:
        """natural-japanese は skill ではなく Claude/Codex 両方の rule として配布される"""
        codex_index = (GENERATED_CODEX / "rules" / "RULES_INDEX.md").read_text(
            encoding="utf-8"
        )
        codex_bundle = (GENERATED_CODEX / "rules" / "RULES_BUNDLE.md").read_text(
            encoding="utf-8"
        )

        assert (REPO_ROOT / "common" / "rules" / "natural-japanese.md").is_file()
        assert (GENERATED_CODEX / "rules" / "natural-japanese.md").is_file()
        assert "| `codex/rules/natural-japanese.md` |" in codex_index
        assert "## Source: `codex/rules/natural-japanese.md`" in codex_bundle
        assert not (
            GENERATED_CODEX / "skills" / "natural-japanese" / "SKILL.md"
        ).exists()
        assert not (
            GENERATED_CODEX / "skills" / "natural-japanese" / "agents" / "openai.yaml"
        ).exists()

    @pytest.mark.usefixtures("generate_install_time_ai_assets")
    def test_orchestrate_is_ported_to_codex_skill(self) -> None:
        """Claude の orchestrate は Codex skill としても port される"""
        skill_path = GENERATED_CODEX / "skills" / "orchestrate" / "SKILL.md"
        content = skill_path.read_text(encoding="utf-8")

        assert "name: orchestrate" in content
        assert "codex_port_source: common/skills/orchestrate/SKILL.md" in content
        assert "Codex/Codex" not in content
        assert "| task 種別 / 役割 | 複雑度シグナル | Driver | Worker |" in content
        assert "task ごとの commit" not in content
        assert "Step 5: commit" not in content
        assert "subagent が TDD で実装・テスト・自己レビューする" in content

    @pytest.mark.usefixtures("generate_install_time_ai_assets")
    def test_rule_bundle_header_is_deterministic(self) -> None:
        """RULES_BUNDLEの見出しへ生成時刻や旧injection説明を混ぜない"""
        bundle = GENERATED_CODEX / "rules" / "RULES_BUNDLE.md"
        lines = bundle.read_text(encoding="utf-8").splitlines()

        assert lines[0] == "# Codex Rules Bundle"
        assert lines[1] == ""
        assert lines[2] == (
            "このファイルは参照・検証用の連結 rules bundle です。"
            "直接編集せず、元 rule を編集して再生成してください。"
        )
        assert "Generated at:" not in "\n".join(lines)
        assert "hook/context injection" not in "\n".join(lines)


class TestScriptCli:
    """scripts/*.py の CLI 基本動作を検証するテスト"""

    def test_generate_ai_assets_keeps_home_literal(self) -> None:
        """install-time pipeline は `${HOME}` を未定義変数として評価しない"""
        result = subprocess.run(
            [
                sys.executable,
                str(REPO_ROOT / "scripts" / "generate-ai-assets.py"),
                "--repo",
                str(REPO_ROOT),
            ],
            check=False,
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=30,
        )

        assert result.returncode == 0, result.stderr
        assert "NameError: name 'HOME' is not defined" not in result.stderr
        assert "generated AI assets" in result.stdout

    def test_verify_codex_plugin_rejects_skill_sync_drift(self, tmp_path: Path) -> None:
        """plugin verifierがCodex source未反映のskillを検出する"""
        module = runpy.run_path(str(REPO_ROOT / "scripts" / "verify-codex-plugin.py"))
        check_skill_sync = module["check_skill_sync"]

        source = tmp_path / "codex" / "skills" / "sample"
        source.mkdir(parents=True)
        (source / "SKILL.md").write_text("# sample\n", encoding="utf-8")
        (tmp_path / "plugins" / "dotfile-work-codex" / "skills").mkdir(parents=True)
        (tmp_path / "plugins" / "dotfile-work-codex-extra" / "skills").mkdir(
            parents=True
        )

        assert check_skill_sync(tmp_path) != 0


class TestRulesEnforceScanner:
    """変更行の検査を、利用者に返す終了コードと診断で検証する。"""

    @staticmethod
    def _git(repo: Path, *args: str) -> None:
        subprocess.run(
          …10611 tokens truncated….parametrize("name", [
        "command-guard.sh", "destructive-command-block.sh", "docker-build-check.sh", "language-version-check.sh",
        "local-command-block.sh", "admin-command-block.sh", "secret-leak-check.sh", "file-protection.py",
    ])
    @pytest.mark.parametrize("failure", ["missing", "not-executable", "error"])
    def test_stops_if_a_required_guard_is_unavailable(
        self, installed_home: Path, tmp_path: Path, runtime: str, name: str, failure: str,
    ) -> None:
        home = tmp_path / "home"
        hooks = home / f".{runtime}/hooks"
        shutil.copytree(installed_home / f".{runtime}/hooks", hooks)
        if failure == "missing":
            (hooks / name).unlink()
        elif failure == "not-executable":
            (hooks / name).chmod(0o644)
        else:
            _write_executable(hooks / name, "#!/bin/sh\nexit 1\n")
        results = [
            _run_installed_hook(
                home, tmp_path, command, hook_event_name="PreToolUse", tool_name="Bash",
                tool_input={"command": "git status"},
            )
            for command in _installed_hook_commands(installed_home, runtime, "PreToolUse", "Bash")
        ]
        blocked, = [result for result in results if result.returncode]
        assert blocked.returncode == 2, blocked.stderr
        # Claude は直接呼び出した検査が無言で終了したとき、終了コードだけを変換する。
        if not (runtime == "claude" and name in {"file-protection.py", "command-guard.sh"} and failure == "error"):
            assert name in blocked.stderr
        assert blocked.stdout == ""

    @pytest.mark.parametrize("runtime", ["claude", "codex"])
    @pytest.mark.parametrize("payload", [{}, {"command": 1}, {"command": ""}])
    def test_bash_requires_a_command(
        self, installed_home: Path, tmp_path: Path, runtime: str, payload: dict,
    ) -> None:
        commands = _installed_hook_commands(installed_home, runtime, "PreToolUse", "Bash")
        entry = "command-guard.sh" if runtime == "claude" else "hook-dispatcher.sh"
        registered, = (line for line in commands if entry in line)
        result = _run_installed_hook(
            installed_home, tmp_path, registered, hook_event_name="PreToolUse",
            tool_name="Bash", tool_input=payload,
        )
        assert result.returncode == 2 and result.stderr

    @pytest.mark.parametrize(("tool", "data", "code"), [
        ("Read", {"file_path": "README.md"}, 0),
        ("Read", {"file_path": ".env"}, 2),
        ("Bash", {"command": "git status"}, 2),
    ])
    @pytest.mark.parametrize("broken_parser", [False, True])
    def test_no_shell_parser_only_disables_bash(
        self, installed_home: Path, tmp_path: Path, tool: str, data: dict, code: int, broken_parser: bool,
    ) -> None:
        if broken_parser:
            _write_executable(tmp_path / "jq", "#!/bin/sh\nexit 1\n")
        for name in ("dirname", "cat", "python3"):
            (tmp_path / name).symlink_to(shutil.which(name))
        registered, = _installed_hook_commands(installed_home, "codex", "PreToolUse", tool)
        result = subprocess.run(
            ["/bin/sh", "-c", registered], text=True, capture_output=True, timeout=10,
            input=json.dumps({"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": data}),
            env={"PATH": str(tmp_path), "HOME": str(installed_home)},
        )
        assert result.returncode == code, result.stderr
        if tool == "Bash":
            assert "command-guard.sh" in result.stderr

    def test_bash_requires_a_json_parser(self, installed_home: Path, tmp_path: Path) -> None:
        for name in ("dirname", "cat"):
            (tmp_path / name).symlink_to(shutil.which(name))
        guard = installed_home / ".claude/hooks/command-guard.sh"
        result = subprocess.run(
            [str(guard)], input='{"tool_input":{"command":"git status"}}', text=True,
            env={"PATH": str(tmp_path)}, capture_output=True, timeout=10,
        )
        assert result.returncode == 2 and "jq" in result.stderr

    @pytest.mark.parametrize("runtime", ["claude", "codex"])
    def test_installed_local_command_boundaries(self, installed_home: Path, tmp_path: Path, runtime: str) -> None:
        hooks = installed_home / f".{runtime}" / "hooks"
        env = {"HOME": str(installed_home), "PATH": os.environ["PATH"]}
        payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": "npm install"}})

        def invoke(hook: Path, expected: int, **variables: str) -> str:
            result = subprocess.run([str(hook)], input=payload, capture_output=True, text=True,
                                    cwd=tmp_path, env={**env, **variables}, timeout=10)
            assert result.returncode == expected, (hook.name, result.stderr)
            return result.stderr

        # Exercise host, devcontainer and Docker independently even when CI runs inside Docker.
        local = hooks / "local-command-block.sh"
        probe = tmp_path / local.name
        probe.write_text(local.read_text().replace("/.dockerenv", "./.dockerenv"))
        probe.chmod(0o700)
        assert "ローカルコマンド禁止" in invoke(probe, 2)
        invoke(probe, 0, REMOTE_CONTAINERS="1")
        (tmp_path / ".dockerenv").touch()
        invoke(probe, 0)
        assert "Docker推奨" in invoke(hooks / "docker-build-check.sh", 2)

    APPROVAL_CASES = [
        ("ai-qcd route", "default", 0),
        ("ai-init-project --help", "auto", 0),
        ("ai-knowledge-keygen --help", "acceptEdits", 0),
        ("git clean -n", "default", 0),
        ("git clean -d --force", "default", 2),
        ("ai-qcd route && git status", "default", 2),
        ("git status; ai-init-project", "default", 2),
        ("git status\ngit clean -n", "default", 2),
        ("ai-knowledge-keygen | cat", "default", 2),
        ("ai-qcd route > output", "default", 2),
        ("env ai-qcd route", "default", 2),
        ("./ai-init-project", "default", 2),
        ("git -C src clean -n", "default", 2),
        ("git clean -n", "dontAsk", 2),
        ("ai-qcd --help", "bypassPermissions", 2),
        ("ai-init-project --help", "unrecognized", 2),
        ("ai-knowledge-keygen", None, 2),
        ("git status && git diff", "dontAsk", 0),
        ("printf '%s' 'ai-qcd route'", "default", 0),
        ("ai-qcd-helper", "bypassPermissions", 0),
        ("git grep ai-qcd", "default", 0),
        ("echo ok # it's a test", "default", 0),
        ("ls bin/ai-init-project", "default", 0),
        ("printf '%s' ai-qcd", "default", 0),
        ("git status && git grep ai-qcd", "default", 0),
        ("ai-qcd route; git status", "default", 2),
        ("ai-qcd route | cat", "default", 2),
        ("git status && ai-qcd route", "default", 2),
        ("git status; env DEBUG=1 ai-qcd route", "default", 2),
        ("MODE=1 ai-qcd route", "default", 2),
    ]

    @pytest.mark.parametrize("runtime", ["claude", "codex"])
    @pytest.mark.parametrize(("command", "mode", "expected"), APPROVAL_CASES)
    def test_approval_requires_direct_interactive_command(
        self, installed_home: Path, tmp_path: Path, runtime: str, command: str, mode: str | None, expected: int,
        prepare_project: PrepareProject,
    ) -> None:
        # 0 はネイティブの承認判定へ渡す。フック単体で許可を返してはならない。
        prepare_project(tmp_path, runtime, "テストを修正して", None)
        event = {"permission_mode": mode} if mode else {}
        results = [
            _run_installed_hook(installed_home, tmp_path, handler, hook_event_name="PreToolUse",
                                tool_name="Bash", tool_input={"command": command}, **event)
            for handler in _installed_hook_commands(installed_home, runtime, "PreToolUse", "Bash")
        ]
        assert results
        assert {r.returncode for r in results if r.returncode} == ({2} if expected else set())
        if not expected:
            assert not any("permissionDecision" in r.stdout for r in results)
        elif "force" not in command:
            assert any("単独" in r.stderr for r in results)

    @pytest.mark.parametrize(("runtime", "path", "replacement"), [
        ("codex", "config.toml", 'approval_policy = "on-request"\napprovals_reviewer = "auto_review"'),
        ("codex", "config.toml", 'approval_policy = "never"\napprovals_reviewer = "user"'),
        ("claude", "settings.json", '{"permissions":{"ask":[]}}'),
        ("codex", "rules/command-safety.rules", '# no prompt rules'),
    ])
    def test_approval_rejects_inactive_rules(
        self, installed_home: Path, tmp_path: Path, runtime: str, path: str, replacement: str,
    ) -> None:
        self._assert_approval_stopped(installed_home, tmp_path, runtime, path, replacement)

    @pytest.mark.parametrize(("runtime", "missing"), [
        ("codex", "rules/command-safety.rules"), ("codex", "config.toml"),
        ("claude", "settings.json"), ("claude", "hooks/command-policy.json"),
        ("codex", "hooks/command-approval.py"), ("claude", "hooks/command-approval.py"),
    ])
    def test_approval_requires_installed_policy(
        self, installed_home: Path, tmp_path: Path, runtime: str, missing: str,
    ) -> None:
        self._assert_approval_stopped(installed_home, tmp_path, runtime, missing, None)

    @staticmethod
    def _assert_approval_stopped(
        installed_home: Path, tmp_path: Path, runtime: str, path: str, replacement: str | None,
    ) -> None:
        home = tmp_path / "home"
        config = home / ("." + runtime)
        source = installed_home / ("." + runtime)
        shutil.copytree(source / "hooks", config / "hooks")
        if runtime == "codex":
            (config / "rules").mkdir()
            shutil.copy2(source / "rules/command-safety.rules", config / "rules")
            shutil.copy2(source / "config.toml", config)
        else:
            shutil.copy2(source / "settings.json", config)
        if replacement is None:
            (config / path).unlink()
        else:
            (config / path).write_text(replacement)
        commands = _installed_hook_commands(installed_home, runtime, "PreToolUse", "Bash")
        registered, = (c for c in commands if "command-approval.py" in c or "hook-dispatcher.sh" in c)
        result = _run_installed_hook(
            home, tmp_path, registered, hook_event_name="PreToolUse", tool_name="Bash",
            tool_input={"command": "ai-qcd route synthetic-value"}, permission_mode="default",
        )
        assert result.returncode == 2
        assert "synthetic-value" not in result.stderr + result.stdout

    @pytest.mark.parametrize("runtime", ["claude", "codex"])
    def test_session_restores_only_its_own_checkpoint_and_branch_notes(
        self, installed_home: Path, tmp_path: Path, runtime: str,
    ) -> None:
        subprocess.run(["git", "init", "-q", "-b", "work/topic", str(tmp_path)], check=True)
        _write_executable(tmp_path / "bin/docker", "#!/bin/sh\nexit 1\n")
        for cli in ("claude", "codex"):
            directory = tmp_path / f".{cli}"
            (directory / "notes").mkdir(parents=True)
            (directory / "notes/work-topic.md").write_text(f"note-for-{cli}\n")
        transcript = tmp_path / "history.jsonl"
        transcript.write_text(json.dumps({"message": {"role": "user", "content": "checkpoint marker"}}) + "\n")

        def run(event: str, source: str) -> str:
            output = ""
            commands = _installed_hook_commands(installed_home, runtime, event, source)
            assert commands
            for command in commands:
                result = _run_installed_hook(
                    installed_home, tmp_path, command, hook_event_name=event, source=source,
                    trigger="manual", transcript_path=str(transcript),
                )
                assert result.returncode == 0, (command, result.stderr)
                output += result.stdout
            return output

        run("PreCompact", "manual")
        other = "claude" if runtime == "codex" else "codex"
        assert not (tmp_path / f".{other}/checkpoints/latest.md").exists()
        compact = run("SessionStart", "compact")
        assert compact.count("checkpoint marker") == 1
        assert "note-for-" not in compact
        startup = run("SessionStart", "startup")
        assert startup.count(f"note-for-{runtime}") == 1
        assert f"note-for-{other}" not in startup
        assert "checkpoint marker" not in startup

    @pytest.mark.parametrize("runtime", ["claude", "codex"])
    def test_same_response_warnings_and_test_evidence(
        self, installed_home: Path, tmp_path: Path, runtime: str,
    ) -> None:
        # セッションの検証記録は HOME に保存されるため、共有した導入結果から隔離する。
        home = shutil.copytree(installed_home, tmp_path / "home", symlinks=True)
        project = tmp_path / "project"
        project.mkdir()

        def send(event: str, *, reverse: bool = False, **data: object) -> str:
            commands = _installed_hook_commands(home, runtime, event, str(data.get("tool_name", "")))
            assert commands
            messages = []
            if reverse:
                commands.reverse()
            for command in commands:
                result = _run_installed_hook(
                    home, project, command, hook_event_name=event,
                    session_id="test-response", **data,
                )
                assert result.returncode == 0, (command, result.stderr)
                if event == "Stop" and result.stdout:
                    messages.append(json.loads(result.stdout)["systemMessage"])
            return "\n".join(messages)

        send("UserPromptSubmit", prompt="テストを実行して")
        reply = "おっしゃる通りです。実装しました。"
        warnings = send("Stop", last_assistant_message=reply)
        assert warnings.count("おべっか検出") == 1
        assert warnings.count("完了報告チェック") == 1
        assert send("Stop", last_assistant_message=reply, stop_hook_active=True) == ""
        tool = dict(tool_name="Bash", tool_input={"command": "pytest"}, tool_use_id="test-1")
        for reverse in (False, True):
            send("UserPromptSubmit", prompt="テストを再実行して")
            send("PreToolUse", **tool)
            send("PostToolUse", **tool, tool_response={"exit_code": 0})
            assert "完了報告チェック" not in send("Stop", reverse=reverse, last_assistant_message="実装しました。")
        send("UserPromptSubmit", prompt="追加のテストを実行して")
        assert "完了報告チェック" in send("Stop", last_assistant_message="実装しました。")
        # 標準出力だけでは成功を確認できない。
        send("UserPromptSubmit", prompt="テストを再実行して")
        send("PreToolUse", **tool)
        send("PostToolUse", **tool, tool_response="passed, Process exited with code 0")
        assert "完了報告チェック" in send("Stop", last_assistant_message="実装しました。")

    @pytest.mark.parametrize("runtime", ["claude", "codex"])
    def test_installed_prompt_injects_only_mandatory_rules(
        self, installed_home: Path, tmp_path: Path, runtime: str
    ) -> None:
        command = _installed_rule_hook(installed_home, runtime, "UserPromptSubmit")
        source = (REPO_ROOT / "common/rules/simple-engineering.md").read_text()
        rules = source.split("<!-- simple-engineering-invariants:start -->")[1].split(
            "<!-- simple-engineering-invariants:end -->")[0].strip()
        for prompt, expected in [("バグを修正して", f"[Simple Engineering: mandatory for this coding task]\n{rules}\n"),
                                 ("READMEを要約して", "")]:
            result = _run_installed_hook(
                installed_home, tmp_path, command, hook_event_name="UserPromptSubmit", prompt=prompt,
            )
            assert result.returncode == 0, result.stderr
            assert result.stdout == expected
            commands = _installed_hook_commands(installed_home, runtime, "UserPromptSubmit")
            assert all("primary-source-check.sh" not in line for line in commands)
            assert "一次ソース" in rules

    @pytest.mark.parametrize("runtime", ["claude", "codex"])
    def test_installed_rules_gate_mutations_by_the_current_runtime_and_checksum(
        self, installed_home: Path, tmp_path: Path, runtime: str,
    ) -> None:
        subprocess.run(["git", "init", "-q", "-b", "feature", str(tmp_path)], check=True)
        marker = tmp_path / f"{runtime}_tmp/.{runtime}_rules_loaded"
        other = "claude" if runtime == "codex" else "codex"
        other_marker = tmp_path / f"{other}_tmp/.{other}_rules_loaded"
        rules = tmp_path / "common/rules"
        rules.mkdir(parents=True)
        rule = rules / "fixture.md"
        rule.write_text("before")

        def invoke(event: str, **payload: object) -> subprocess.CompletedProcess[str]:
            match = str(payload.get("tool_name", payload.get("source", "")))
            command = _installed_rule_hook(installed_home, runtime, event, match)
            return _run_installed_hook(installed_home, tmp_path, command, hook_event_name=event, **payload)

        def guard(expected: int) -> None:
            for tool, fields in (("Edit", {"file_path": "src/a.py"}), ("Bash", {"command": "touch a"})):
                result = invoke("PreToolUse", tool_name=tool, tool_input=fields)
                assert result.returncode == expected, result.stderr
                if expected:
                    assert "[rules-guard]" in result.stderr
            read = invoke("PreToolUse", tool_name="Bash", tool_input={"command": "git status"})
            assert read.returncode == 0, read.stderr

        guard(2)
        assert invoke("SessionStart", source="startup").returncode == 0
        assert "mode=core" in marker.read_text()
        guard(2)
        assert invoke("UserPromptSubmit", prompt="実装して").returncode == 0
        assert "mode=enforced" in marker.read_text()
        assert not other_marker.exists()
        guard(0)
        # 自動圧縮は新しい依頼ではない。同じルールのまま編集を継続できる。
        assert invoke("SessionStart", source="compact").returncode == 0
        guard(0)
        other_marker.parent.mkdir(exist_ok=True)
        marker.rename(other_marker)
        guard(2)
        other_marker.rename(marker)
        rule.write_text("after")
        guard(2)
        # 自動圧縮を挟んでも、未確認の変更を有効化しない。
        assert invoke("SessionStart", source="compact").returncode == 0
        guard(2)
        assert invoke("UserPromptSubmit", prompt="修正して").returncode == 0
        guard(0)
        assert invoke("UserPromptSubmit", prompt="READMEを要約して").returncode == 0
        assert invoke("SessionStart", source="compact").returncode == 0
        guard(2)

    @pytest.mark.parametrize("runtime", ["claude", "codex"])
    @pytest.mark.parametrize(("event", "missing"), [
        ("SessionStart", "rules-inject.sh"),
        ("UserPromptSubmit", "rules-inject.sh"),
        ("PreToolUse", "rules-guard.sh"),
        ("PreToolUse", "rules-lib.sh"),
    ])
    def test_unavailable_rules_hook_stops_the_event(
        self, installed_home: Path, tmp_path: Path, runtime: str, event: str, missing: str,
    ) -> None:
        home = tmp_path / "home"
        hooks = home / f".{runtime}/hooks"
        shutil.copytree(installed_home / f".{runtime}/hooks", hooks)
        (hooks / missing).unlink()
        registered = _installed_rule_hook(installed_home, runtime, event, "Edit")
        result = _run_installed_hook(
            home, tmp_path, registered, hook_event_name=event, tool_name="Edit",
            tool_input={"file_path": "src/a.py"}, prompt="修正して",
        )
        assert result.returncode == 2, result.stderr
        assert missing in result.stderr

    def test_install_creates_direct_shell_symlinks(
        self, installed_home: Path
    ) -> None:
        """Shell フルセットを原本へ直接リンクする。"""
        home = installed_home

        _assert_direct_link(
            home / ".bashrc",
            REPO_ROOT / "config" / "shell" / "bash" / "bashrc",
        )
        _assert_direct_link(
            home / ".bash_profile",
            REPO_ROOT / "config" / "shell" / "bash" / "bash_profile",
        )

    def test_install_creates_direct_git_symlinks(
        self, installed_home: Path
    ) -> None:
        """Git の設定と補完を原本へ直接リンクする。"""
        home = installed_home

        _assert_direct_link(
            home / ".git-completion.bash",
            REPO_ROOT / "config" / "git" / ".git-completion.bash",
        )
        _assert_direct_link(
            home / ".config" / "git" / "attributes",
            REPO_ROOT / "config" / "git" / ".gitattributes",
        )

    def test_install_merges_gitconfig_common_and_variant_into_one_file(
        self, installed_home: Path
    ) -> None:
        """~/.gitconfig は common + variant を結合した実体ファイルで、~/.gitconfig.common に依存しない"""
        _assert_gitconfig(installed_home, HOST_GIT_VARIANT)

    def test_install_creates_direct_vim_symlink(
        self, installed_home: Path
    ) -> None:
        """Vim の設定を原本へ直接リンクする。"""
        home = installed_home
        vimrc = home / ".vimrc"

        _assert_direct_link(vimrc, REPO_ROOT / "config/vim/.vimrc")

    def test_install_creates_direct_bin_symlinks(
        self, installed_home: Path
    ) -> None:
        """bin/ 配下の CLI を原本へ直接リンクする。"""
        local_bin = installed_home / ".local/bin"
        sources = {path.name: path for path in (REPO_ROOT / "bin").iterdir() if path.is_file()}
        assert {"git-new-feature", "qa-nightmare-preflight"} <= sources.keys()
        for name, source in sources.items():
            _assert_direct_link(local_bin / name, source)
        assert os.access(local_bin / "qa-nightmare-preflight", os.X_OK)

    def test_install_creates_claude_symlinks(self, installed_home: Path) -> None:
        """install 後に ~/.claude/ 配下にシンボリックリンクが作られる"""
        home = installed_home

        claude_dir = home / ".claude"
        assert claude_dir.is_dir()

        _assert_claude_core_links(claude_dir)
        _assert_claude_common_links(claude_dir)

    def test_install_creates_codex_symlinks(self, installed_home: Path) -> None:
        """Codex の設定を生成資産へ直接リンクする。"""
        home = installed_home

        codex_dir = home / ".codex"
        assert codex_dir.is_dir()

        _assert_codex_core_links(codex_dir)
        _assert_codex_common_links(codex_dir)
        _assert_codex_rule_links(codex_dir)

    def test_install_creates_codex_config_and_excludes_non_targets(
        self, installed_home: Path
    ) -> None:
        """Codex config は通常ファイル生成し、除外対象は配置しない"""
        home = installed_home

        codex_dir = home / ".codex"
        config_toml = codex_dir / "config.toml"
        assert config_toml.is_file()
        assert not config_toml.is_symlink()
        assert config_toml.read_text(encoding="utf-8") == (
            REPO_ROOT / "codex" / "config.toml.template"
        ).read_text(encoding="utf-8")
        assert not (codex_dir / "hooks.json").exists()
        assert not (codex_dir / "README.md").exists()
        assert not (codex_dir / "settings.json").exists()
        assert not (codex_dir / "prompts").exists()
        assert not (codex_dir / "skills" / "tdd" / "SKILL.md").exists()
        assert not (codex_dir / "skills" / "natural-japanese" / "SKILL.md").exists()
        assert not (home / ".agents" / "skills" / "tdd" / "SKILL.md").exists()
        generated = _installed_assets(home)
        skill = Path("plugins/dotfile-work-codex/skills/tdd/SKILL.md")
        _assert_direct_link(codex_dir / skill, generated / skill)
        marketplace = Path(".agents/plugins/marketplace.json")
        _assert_direct_link(home / marketplace, generated / marketplace)

    @pytest.mark.parametrize("runtime", ["claude", "codex"])
    @pytest.mark.parametrize(("image", "expected"), [
        ("python:3.14-slim", 0),
        ("python:3.14-slim@sha256:" + "a" * 64, 0),
        ("node@sha256:" + "b" * 64, 0),
        ("python:slim", 2),
        ("node:latest", 2),
        ("golang:alpine", 2),
        ("ruby:bookworm", 2),
        ("php:bullseye", 2),
        ("app:latest", 0),
    ])
    def test_language_image_guard_uses_same_policy_without_exposing_arguments(
        self, installed_home: Path, tmp_path: Path, runtime: str, image: str, expected: int,
        prepare_project: PrepareProject,
    ) -> None:
        if runtime == "claude":
            settings = json.loads((installed_home / ".claude/settings.json").read_text())
            script = "command-guard.sh"
        else:
            settings = tomllib.loads((installed_home / ".codex/config.toml").read_text())
            script = "hook-dispatcher.sh"
            assert sum(
                script in hook["command"] for group in settings["hooks"]["UserPromptSubmit"]
                for hook in group["hooks"]
            ) == 1
            prepare_project(tmp_path, runtime, "テストを修正して", None)
        command, = (
            hook["command"] for group in settings["hooks"]["PreToolUse"]
            if re.fullmatch(group["matcher"], "Bash")
            for hook in group["hooks"] if script in hook["command"]
        )
        payload = {
            "hook_event_name": "PreToolUse", "cwd": str(tmp_path), "tool_name": "Bash",
            "tool_input": {"command": f"docker run --rm -e DUMMY=synthetic-value {image}"},
        }
        result = subprocess.run(
            ["sh", "-c", command], cwd=tmp_path, input=json.dumps(payload),
            text=True, capture_output=True, timeout=10,
            env={"HOME": str(installed_home), "PATH": os.environ["PATH"]},
        )
        assert result.returncode == expected, result.stderr
        if expected == 2:
            assert "[バージョン未固定]" in result.stderr
        assert "synthetic-value" not in result.stdout + result.stderr

    def test_install_creates_xdg_gitignore(self, installed_home: Path) -> None:
        """install 後 ~/.config/git/ignore が base+variant マージの実体ファイル"""
        _assert_gitignore(installed_home, HOST_GIT_VARIANT)

    def test_lmstudio_launch_keeps_installed_policy(self, installed_home: Path) -> None:
        # Parse the documented example as data. Never start a model or server.
        guide = (REPO_ROOT / "codex/README.md").read_text()
        examples = [shlex.split(line) for line in guide.splitlines() if line.lstrip().startswith("codex --oss ")]
        assert examples == [["codex", "--oss", "--local-provider", "lmstudio", "-m", "MODEL_ID"]]
        config = tomllib.loads((installed_home / ".codex/config.toml").read_text())
        assert config["approval_policy"] == "on-request"
        assert config["approvals_reviewer"] == "user"
        assert config["features"]["hooks"] is True
        rules = Path("rules/command-safety.rules")
        assert (installed_home / ".codex" / rules).read_bytes() == (
            _installed_assets(installed_home) / "codex" / rules
        ).read_bytes()

    @pytest.mark.parametrize(("command", "expected"), [
        ("git status", 0), ("cat .env.local", 2), ("git push", 2),
    ])
    def test_codex_model_does_not_change_installed_hook_decision(
        self, installed_home: Path, tmp_path: Path, command: str, expected: int,
    ) -> None:
        config = tomllib.loads((installed_home / ".codex/config.toml").read_text())
        prompt, = _installed_hook_commands(installed_home, "codex", "UserPromptSubmit")
        hooks = _installed_hook_commands(installed_home, "codex", "PreToolUse", "Bash")
        assert hooks
        for label, model in (("default", config["model"]), ("local", "fixture/local-model")):
            cwd = tmp_path / label
            cwd.mkdir()
            result = _run_installed_hook(
                installed_home, cwd, prompt, hook_event_name="UserPromptSubmit", model=model, prompt="テストを修正して",
            )
            assert result.returncode == 0, result.stderr
            results = [
                _run_installed_hook(
                    installed_home, cwd, hook, hook_event_name="PreToolUse", model=model,
                    tool_name="Bash", tool_input={"command": command},
                )
                for hook in hooks
            ]
            assert {r.returncode for r in results} <= {0, 2}
            assert max(r.returncode for r in results) == expected, (model, command, results)


VENDOR_SKILLS = ("composition-patterns", "react-best-practices", "web-design-guidelines")


def _assert_managed_links(home: Path, links: dict[Path, Path]) -> None:
    expected = {
        ".vimrc", ".bash_profile", ".config/git/attributes", ".agents/plugins/marketplace.json",
        ".claude/settings.json", ".claude/statusline.json", ".claude/commands/feat.md",
        ".claude/hooks/destructive-command-block.sh", ".claude/skills/bug-hunt/references/review-lenses.md",
        ".codex/agents/code_reviewer.toml", ".codex/hooks/destructive-command-block.sh",
        ".codex/hooks/rules-enforce.py",
    }
    for prefix in (".claude/skills", ".codex/agents"):
        expected.add(f"{prefix}/qa-nightmare/checklists/auth-bypass.md")
        expected.add(f"{prefix}/qa-nightmare/manifest.json")
    expected.update(f".local/bin/{p.name}" for p in (REPO_ROOT / "bin").iterdir() if p.is_file())
    for skill in VENDOR_SKILLS:
        path = f".claude/skills/{skill}"
        expected.add(path)
        assert (home / path).is_dir(), path
    assert {Path(name) for name in expected} <= links.keys()


class TestIntegrationInstallUninstall:
    """実リポジトリ構造で install.sh -f / -u -f を実行するテスト"""

    def test_dry_run_keeps_home_and_repository_generated_state_unchanged(
        self, tmp_path: Path
    ) -> None:
        """dry-runはHOME、生成view、Codex CLIを変更・実行しない"""
        home = tmp_path / "home"
        (home / ".claude" / "empty" / "nested").mkdir(parents=True)
        (home / ".codex" / "empty" / "nested").mkdir(parents=True)
        local_file = home / ".claude" / "settings.json"
        local_file.write_text('{"local": true}\n', encoding="utf-8")
        local_link = home / ".codex" / "local-link"
        local_link.symlink_to("missing-local-target")

        fake_bin = tmp_path / "bin"
        codex_marker = tmp_path / "codex-invoked"
        _write_executable(
            fake_bin / "codex",
            '#!/bin/sh\ntouch "$CODEX_MARKER"\nexit 1\n',
        )
        environment = {
            "PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}",
            "CODEX_MARKER": str(codex_marker),
        }

        def snapshot_tree(root: Path) -> dict[Path, tuple[str, bytes | str | None]]:
            if not root.exists() and not root.is_symlink():
                return {}

            snapshot: dict[Path, tuple[str, bytes | str | None]] = {}
            for path in (root, *sorted(root.rglob("*"))):
                relative = path.relative_to(root)
                if path.is_symlink():
                    snapshot[relative] = ("symlink", os.readlink(path))
                elif path.is_file():
                    snapshot[relative] = ("file", path.read_bytes())
                elif path.is_dir():
                    snapshot[relative] = ("directory", None)
            return snapshot

        before_home = snapshot_tree(home)
        before_generated = {
            ".generated": snapshot_tree(REPO_ROOT / ".generated"),
            "scripts/__pycache__": snapshot_tree(REPO_ROOT / "scripts" / "__pycache__"),
        }

        for uninstall in (False, True):
            result = _run_install_sh(
                REPO_ROOT, home, uninstall=uninstall, dry_run=True,
                env_overrides=environment, use_fake_vendor=False,
            )
            if not uninstall:
                assert ".local/bin" in result.stdout
            assert not codex_marker.exists()
            assert snapshot_tree(home) == before_home
            for relative, before in before_generated.items():
                assert snapshot_tree(REPO_ROOT / relative) == before

    def test_dry_run_with_space_in_repo_path_cleans_only_its_stage(
        self, tmp_path: Path
    ) -> None:
        """dry-runの一時stage cleanupは空白入りrepo pathを分割しない"""
        repo = copy_repository(tmp_path).rename(tmp_path / "dotfiles repo")

        sentinel = tmp_path / "dotfiles"
        sentinel.mkdir()
        (sentinel / "must-survive").write_text("sentinel\n", encoding="utf-8")
        home = tmp_path / "home"
        (home / ".claude" / "empty" / "nested").mkdir(parents=True)

        def snapshot_tree(root: Path) -> dict[Path, tuple[str, bytes | None]]:
            snapshot: dict[Path, tuple[str, bytes | None]] = {}
            for path in (root, *sorted(root.rglob("*"))):
                relative = path.relative_to(root)
                if path.is_file():
                    snapshot[relative] = ("file", path.read_bytes())
                elif path.is_dir():
                    snapshot[relative] = ("directory", None)
            return snapshot

        before_home = snapshot_tree(home)
        result = _run_install_sh(repo, home, dry_run=True, use_fake_vendor=False)

        assert (sentinel / "must-survive").read_text(encoding="utf-8") == "sentinel\n"
        assert snapshot_tree(home) == before_home
        assert not (repo / ".generated").exists()
        assert ".ai-assets-dry-run." not in result.stdout
        assert re.search(re.escape(f"{repo}/.generated/ai-assets-") + r"[0-9a-f]{20}/", result.stdout)

    def test_install_adopts_existing_direct_vim_symlink(
        self, tmp_path: Path
    ) -> None:
        """既存の Vim 直接リンクを維持する。"""
        home = tmp_path / "home"
        home.mkdir()
        vimrc = home / ".vimrc"
        vimrc.symlink_to(REPO_ROOT / "config" / "vim" / ".vimrc")

        _run_interactive_install(home, "3\nn\ny\n")  # Vim
        _assert_direct_link(vimrc, REPO_ROOT / "config/vim/.vimrc")
        # 既存のリンクが残るだけでは、管理対象に登録したことを確かめられない。
        _run_interactive_install(home, "3\ny\n", uninstall=True)
        assert not os.path.lexists(vimrc)

    def test_installed_claude_init_project_uses_installed_templates(
        self, installed_home: Path, tmp_path: Path
    ) -> None:
        """install後のCLIはHOMEへ配置したtemplateからprojectを初期化する"""
        home = installed_home
        project = tmp_path / "project"
        project.mkdir()
        subprocess.run(
            ["git", "init"], cwd=project, capture_output=True, text=True, check=True
        )

        env = os.environ.copy()
        env.pop("CLAUDE_TEMPLATE_ROOT", None)
        env["HOME"] = str(home)
        init_result = subprocess.run(
            [str(home / ".local" / "bin" / "claude-init-project")],
            check=False,
            cwd=project,
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )

        assert init_result.returncode == 0, init_result.stderr
        assert (project / ".claude" / "notes" / "_template.md").read_text(
            encoding="utf-8"
        ) == (REPO_ROOT / "claude" / "notes" / "_template.md").read_text(
            encoding="utf-8"
        )
        assert (project / ".claude" / "scratch" / "README.md").is_file()
        assert ".claude/scratch/" in (project / ".gitignore").read_text(
            encoding="utf-8"
        )

    def test_install_preserves_existing_codex_config(self, tmp_path: Path) -> None:
        """既存 ~/.codex/config.toml は install で上書きされない"""
        home = tmp_path / "home"
        config_toml = home / ".codex" / "config.toml"
        config_toml.parent.mkdir(parents=True)
        config_toml.write_text('model = "local-only"\n', encoding="utf-8")

        result = run_installer_functions(
            tmp_path,
            """
            _codex_generate_config_from_template
            _codex_generate_config_from_template
        """,
        )

        assert result.returncode == 0, result.stdout + result.stderr
        assert config_toml.read_text(encoding="utf-8") == 'model = "local-only"\n'
        assert result.stdout.count(f"既存の {config_toml} は上書きしません") == 2

    def test_install_and_uninstall_model_profiles_preserve_base_config(
        self, tmp_path: Path
    ) -> None:
        """profileはtracked sourceから配置し、既存configとは別に管理する"""
        env_overrides = _create_tracked_paths_index_env(
            tmp_path / "git-index", (*MODEL_PROFILE_PATHS, "common/hooks/command-policy.json")
        )
        fake_git_dir, clone_env_log = _create_vendor_clone_probe(tmp_path)
        real_git = shutil.which("git")
        assert real_git is not None
        env_overrides.update(
            {
                "PATH": f"{fake_git_dir}:{os.environ['PATH']}",
                "REAL_GIT": real_git,
                "VENDOR_CLONE_ENV_LOG": str(clone_env_log),
            }
        )
        home = tmp_path / "home"
        codex_dir = home / ".codex"
        codex_dir.mkdir(parents=True)
        config_toml = codex_dir / "config.toml"
        config_toml.write_text('model = "local-only"\n', encoding="utf-8")

        _run_install_sh(
            REPO_ROOT,
            home,
            env_overrides=env_overrides,
            use_fake_vendor=False,
        )
        assert config_toml.read_text(encoding="utf-8") == 'model = "local-only"\n'
        for profile_path in MODEL_PROFILE_PATHS:
            filename = Path(profile_path).name
            profile = codex_dir / filename
            _assert_direct_link(profile, _installed_assets(home) / "codex" / filename)
        assert clone_env_log.read_text(encoding="utf-8") == "unset\n"

        _run_install_sh(REPO_ROOT, home, uninstall=True, env_overrides=env_overrides)
        assert config_toml.is_file()
        for profile_path in MODEL_PROFILE_PATHS:
            assert not (codex_dir / Path(profile_path).name).exists()

    def test_codex_install_excludes_untracked_files(self, tmp_path: Path) -> None:
        """codex/ 配下の untracked file はallowlist形状でも配置されない"""
        home = tmp_path / "home"
        home.mkdir()
        scratch = REPO_ROOT / "codex" / "scratch.tmp"
        scratch_profile = REPO_ROOT / "codex" / "scratch.config.toml"
        scratch_hook = REPO_ROOT / "codex" / "hooks" / "scratch-hook.sh"
        scratch.write_text("temporary", encoding="utf-8")
        scratch_profile.write_text('model = "untracked"\n', encoding="utf-8")
        scratch_hook.write_text("#!/bin/sh\n", encoding="utf-8")
        try:
            _run_install_sh(REPO_ROOT, home)
        finally:
            scratch.unlink(missing_ok=True)
            scratch_profile.unlink(missing_ok=True)
            scratch_hook.unlink(missing_ok=True)

        assert not (home / ".codex" / "scratch.tmp").exists()
        assert not (home / ".codex" / "scratch.config.toml").exists()
        assert not (home / ".codex" / "hooks" / "scratch-hook.sh").exists()

    def test_install_dry_run_and_uninstall_remove_only_managed_files(self, tmp_path: Path) -> None:
        """初回配置、削除予告、削除後を同じHOMEで比較する。"""
        home = tmp_path / "home"
        home.mkdir()
        _run_install_sh(REPO_ROOT, home)
        config = home / ".codex/config.toml"
        original_config = config.read_bytes()
        assert not os.path.lexists(home / ".codex/hooks.json")
        assert not os.path.lexists(home / ".agents/skills/tdd/SKILL.md")
        generated = {home / name: (home / name).read_bytes() for name in (".gitconfig", ".config/git/ignore")}

        def installed_links() -> dict[Path, Path]:
            return {p.relative_to(home): p.readlink() for p in home.rglob("*") if p.is_symlink()}

        links = installed_links()
        _assert_managed_links(home, links)

        _run_install_sh(REPO_ROOT, home, uninstall=True, dry_run=True)
        assert installed_links() == links
        for path, content in generated.items():
            assert path.read_bytes() == content
        assert (home / ".claude/vendor").is_dir()
        assert config.read_bytes() == original_config

        _run_install_sh(REPO_ROOT, home, uninstall=True)
        remaining = [name for name in links if os.path.lexists(home / name)]
        assert not remaining
        for path in (*generated, home / ".claude/vendor", home / ".codex/plugins/dotfile-work-codex"):
            assert not os.path.lexists(path), path
        assert config.read_bytes() == original_config

    def test_uninstall_without_prior_install(self, tmp_path: Path) -> None:
        """install していない状態で uninstall しても正常終了する"""
        home = tmp_path / "home"
        home.mkdir()
        result = _run_install_sh(REPO_ROOT, home, uninstall=True)
        assert "エラー" not in result.stdout
        assert result.stderr == ""

    def test_uninstall_and_reinstall_preserve_unrecorded_paths(self, tmp_path: Path) -> None:
        """記録済みリンクを更新しても、利用者のリンクと空ディレクトリを保持する。"""
        home = tmp_path / "home"
        home.mkdir()
        _run_install_sh(REPO_ROOT, home)
        owned = home / ".claude/settings.json"
        assert owned.is_symlink()
        unmanaged = home / ".claude/hooks/custom.sh"
        missing_source = REPO_ROOT / "claude/hooks/custom.sh"
        unmanaged.symlink_to(missing_source)
        empty = home / ".claude/personal"
        empty.mkdir()

        _run_install_sh(REPO_ROOT, home, uninstall=True)
        assert not os.path.lexists(owned)
        assert unmanaged.readlink() == missing_source
        assert empty.is_dir()

        _run_install_sh(REPO_ROOT, home)
        assert owned.is_symlink()
        assert unmanaged.readlink() == missing_source
        assert empty.is_dir()

    def test_upgrade_removes_deleted_shared_skill_and_keeps_current_skills(
        self, tmp_path: Path
    ) -> None:
        """更新時に削除済みの共有スキルのリンクを解除し、現行スキルを維持する。"""
        repo = copy_repository(tmp_path)
        source = repo / "common" / "skills" / "empirical-prompt-tuning" / "SKILL.md"
        source.parent.mkdir(exist_ok=True)
        source.write_text(
            "---\n"
            "name: empirical-prompt-tuning\n"
            "description: Legacy upgrade fixture.\n"
            "---\n\n"
            "# Legacy skill\n",
            encoding="utf-8",
        )
        subprocess.run(
            ["git", "add", "--", str(source.relative_to(repo))],
            cwd=repo,
            check=True,
            capture_output=True,
        )
        home = tmp_path / "home"
        home.mkdir()

        _run_install_sh(repo, home)

        removed_skill = home / ".claude" / "skills" / "empirical-prompt-tuning"
        retained_skill = home / ".claude" / "skills" / "tdd" / "SKILL.md"
        removed_codex_skill = (
            home
            / ".codex"
            / "plugins"
            / "dotfile-work-codex-extra"
            / "skills"
            / "empirical-prompt-tuning"
        )
        retained_codex_skill = (
            home
            / ".codex"
            / "plugins"
            / "dotfile-work-codex"
            / "skills"
            / "tdd"
            / "SKILL.md"
        )
        assert (removed_skill / "SKILL.md").is_file()
        assert retained_skill.is_file()
        assert (removed_codex_skill / "SKILL.md").is_file()
        assert retained_codex_skill.is_file()

        source.unlink()
        source.parent.rmdir()

        _run_install_sh(repo, home)

        assert not removed_skill.exists()
        assert not removed_skill.is_symlink()
        assert retained_skill.is_file()
        assert not removed_codex_skill.exists()
        assert not removed_codex_skill.is_symlink()
        assert retained_codex_skill.is_file()

    def test_dry_run_preserves_conflicting_file_and_reports_backup(
        self, tmp_path: Path
    ) -> None:
        """dry-runは既存通常ファイルを変更せず退避予定を報告する"""
        home = tmp_path / "home"
        settings = home / ".claude" / "settings.json"
        settings.parent.mkdir(parents=True)
        settings.write_text('{"local": true}\n', encoding="utf-8")

        result = _run_install_sh(REPO_ROOT, home, dry_run=True)

        assert settings.read_text(encoding="utf-8") == '{"local": true}\n'
        assert not (settings.parent / "settings.json.bak").exists()
        assert f"[ドライラン] バックアップ: {settings}" in result.stdout


class TestGitCredentialPolicy:
    """Git credential helper の共通設定と端末ローカル上書きを検証する。"""

    def test_common_config_keeps_gh_helpers_without_generic_store(
        self, tmp_path: Path
    ) -> None:
        """共通設定はGitHub/gistのgh helperだけを定義する。"""
        home = tmp_path / "empty-home"
        home.mkdir()
        global_config = home / ".gitconfig"
        global_config.write_text(
            "[include]\n"
            f"    path = {REPO_ROOT / 'config' / 'git' / '.gitconfig.common'}\n",
            encoding="utf-8",
        )
        env = {
            "HOME": str(home),
            "GIT_CONFIG_GLOBAL": str(global_config),
            "GIT_CONFIG_NOSYSTEM": "1",
        }

        generic = subprocess.run(
            [
                "git",
                "config",
                "--includes",
                "--global",
                "--get-all",
                "credential.helper",
            ],
            check=False,
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
        )
        github = subprocess.run(
            [
                "git",
                "config",
                "--includes",
                "--global",
                "--get-all",
                "credential.https://github.com.helper",
            ],
            check=False,
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
        )
        gist = subprocess.run(
            [
                "git",
                "config",
                "--includes",
                "--global",
                "--get-all",
                "credential.https://gist.github.com.helper",
            ],
            check=False,
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
        )

        assert generic.returncode == 1
        assert generic.stdout == ""
        assert github.returncode == 0, github.stderr
        assert github.stdout.splitlines() == ["!gh auth git-credential"]
        assert gist.returncode == 0, gist.stderr
        assert gist.stdout.splitlines() == ["!gh auth git-credential"]

    def test_local_config_can_reset_its_host_helper_without_replacing_gh(
        self, tmp_path: Path
    ) -> None:
        """localのhost限定helperは先行chainだけをresetし、gh設定を維持する。"""
        home = tmp_path / "empty-home"
        home.mkdir()
        global_config = home / ".gitconfig"
        global_config.write_text(
            '[credential "https://example.test"]\n'
            "    helper = \"!f() { printf '%s\\\\n' 'username=common-helper' 'password=common-helper'; }; f\"\n"
            "[include]\n"
            f"    path = {REPO_ROOT / 'config' / 'git' / '.gitconfig.common'}\n",
            encoding="utf-8",
        )
        (home / ".gitconfig.local").write_text(
            '[credential "https://example.test"]\n'
            "    helper =\n"
            "    helper = \"!f() { printf '%s\\\\n' 'username=local-helper' 'password=local-helper'; }; f\"\n",
            encoding="utf-8",
        )
        env = {
            "HOME": str(home),
            "GIT_CONFIG_GLOBAL": str(global_config),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0",
        }

        result = subprocess.run(
            ["git", "credential", "fill"],
            check=False,
            input="protocol=https\nhost=example.test\n\n",
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
        )
        github = subprocess.run(
            [
                "git",
                "config",
                "--includes",
                "--global",
                "--get-urlmatch",
                "credential.helper",
                "https://github.com",
            ],
            check=False,
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
        )
        gist = subprocess.run(
            [
                "git",
                "config",
                "--includes",
                "--global",
                "--get-urlmatch",
                "credential.helper",
                "https://gist.github.com",
            ],
            check=False,
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
        )

        assert result.returncode == 0, result.stderr
        assert "username=local-helper\n" in result.stdout
        assert "password=local-helper\n" in result.stdout
        assert github.returncode == 0, github.stderr
        assert github.stdout.splitlines() == ["!gh auth git-credential"]
        assert gist.returncode == 0, gist.stderr
        assert gist.stdout.splitlines() == ["!gh auth git-credential"]


# ---------------------------------------------------------------------------
# ヘルパー (vendor テスト用)
# ---------------------------------------------------------------------------


def _create_vendor_clone_probe(tmp_path: Path) -> tuple[Path, Path]:
    fake_bin = tmp_path / "fake-git-bin"
    clone_env_log = tmp_path / "vendor-clone-env.log"
    _write_executable(
        fake_bin / "git",
        "#!/bin/sh\n"
        'if [ "$1" = clone ]; then\n'
        '    if [ -n "${GIT_INDEX_FILE:-}" ]; then\n'
        '        printf "set\\n" > "$VENDOR_CLONE_ENV_LOG"\n'
        "    else\n"
        '        printf "unset\\n" > "$VENDOR_CLONE_ENV_LOG"\n'
        "    fi\n"
        '    for argument in "$@"; do target=$argument; done\n'
        '    mkdir -p "$target/.git"\n'
        "    exit 0\n"
        "fi\n"
        'exec "$REAL_GIT" "$@"\n',
    )
    return fake_bin, clone_env_log


def _create_fake_vendor(home: Path) -> Path:
    """疑似 vendor/agent-skills リポジトリを ~/.claude/vendor/ に作成"""
    vendor_dir = home / ".claude" / "vendor" / "agent-skills"
    skills_dir = vendor_dir / "skills"

    for skill_name in VENDOR_SKILLS:
        skill_dir = skills_dir / skill_name
        skill_dir.mkdir(parents=True, exist_ok=True)
        (skill_dir / "SKILL.md").write_text(f"# {skill_name}")

    # git init して .git/ を作る (install.sh が .git の存在でクローン済み判定)
    subprocess.run(["git", "init", str(vendor_dir)], check=True, capture_output=True)

    return vendor_dir


# ---------------------------------------------------------------------------
# テスト: vendor スキルのインストール
# ---------------------------------------------------------------------------


class TestVendorInstall:
    """vendor スキルの clone + symlink 処理のテスト"""

    def test_vendor_idempotent(self, tmp_path: Path) -> None:
        """2回登録しても vendor symlink が壊れない"""
        home = tmp_path / "home"
        home.mkdir()
        _create_fake_vendor(home)
        (home / ".claude/skills").mkdir()

        result = run_installer_functions(
            tmp_path,
            """
            _claude_setup_vendor_skills
            _claude_setup_vendor_skills
            [ "$COUNT_ERROR" -eq 0 ]
        """,
        )

        assert result.returncode == 0, result.stdout + result.stderr
        for skill in VENDOR_SKILLS:
            link = home / ".claude" / "skills" / skill
            assert link.is_symlink(), (
                f"vendor skill {skill} should still be symlinked after 2nd install"
            )

    def test_vendor_no_skills_dir(self, tmp_path: Path) -> None:
        """vendor clone はあるが skills/ がない場合にエラーにならない"""
        home = tmp_path / "home"
        home.mkdir()

        # .git だけある空の vendor を作成
        vendor_dir = home / ".claude" / "vendor" / "agent-skills"
        vendor_dir.mkdir(parents=True)
        subprocess.run(["git", "init", str(vendor_dir)], check=True, capture_output=True)
        _run_install_sh(REPO_ROOT, home)
        assert not (vendor_dir / "skills").exists()

    def test_vendor_dryrun_no_symlinks(self, tmp_path: Path) -> None:
        """ドライランでは vendor symlink が実際に作成されない"""
        home = tmp_path / "home"
        home.mkdir()
        _create_fake_vendor(home)

        _run_install_sh(REPO_ROOT, home, dry_run=True)

        # ドライランなので symlink は作られない (vendor はすでに存在するが skill リンクはまだ)
        for skill in VENDOR_SKILLS:
            link = home / ".claude" / "skills" / skill
            # vendor dir 直下にファイルがあるだけで symlink ではないはず
            assert not link.is_symlink(), (
                f"dryrun should not create vendor symlink for {skill}"
            )

    def test_vendor_broken_symlink_at_dest(self, tmp_path: Path) -> None:
        """destination に壊れた symlink がある場合でもクラッシュしない"""
        home = tmp_path / "home"
        home.mkdir()
        _create_fake_vendor(home)

        # 壊れた symlink を destination に配置
        skills_dir = home / ".claude" / "skills"
        skills_dir.mkdir(parents=True, exist_ok=True)
        broken = skills_dir / "composition-patterns"
        broken.symlink_to("/nonexistent/path")
        assert broken.is_symlink()
        assert not broken.exists()  # dangling

        _run_install_sh(REPO_ROOT, home)

        # 壊れた symlink が修復され、正しいリンクに置き換わっていること
        link = skills_dir / "composition-patterns"
        assert link.is_symlink(), "broken symlink should be replaced with valid one"
        assert link.resolve().is_dir(), "repaired symlink should point to valid target"


# ---------------------------------------------------------------------------
# テスト: vendor スキルのアンインストール
# ---------------------------------------------------------------------------


class TestVendorUninstall:
    """vendor スキルの symlink 削除 + vendor ディレクトリ削除のテスト"""

    def test_uninstall_without_vendor(self, tmp_path: Path) -> None:
        """vendor 未導入状態で uninstall してもエラーにならない"""
        home = tmp_path / "home"
        local_settings = home / ".claude/settings.json"
        local_settings.parent.mkdir(parents=True)
        local_settings.write_text('{"local": true}\n', encoding="utf-8")
        assert not (home / ".claude/vendor").exists()

        _run_install_sh(REPO_ROOT, home, uninstall=True)
        assert not (home / ".claude/vendor").exists()
        assert local_settings.read_text(encoding="utf-8") == '{"local": true}\n'


# ---------------------------------------------------------------------------
# Git の環境別設定と XDG 配置
# ---------------------------------------------------------------------------


def _assert_merged_git_file(target: Path, stem: str, variant: str) -> None:
    sources = REPO_ROOT / "config/git"
    assert target.is_file() and not target.is_symlink()
    assert target.read_bytes() == (
        (sources / f".{stem}.common").read_bytes()
        + (sources / f".{stem}.{variant}").read_bytes()
    )


def _assert_gitconfig(home: Path, variant: str) -> None:
    config = home / ".gitconfig"
    _assert_merged_git_file(config, "gitconfig", variant)
    assert not os.path.lexists(home / ".gitconfig.common")

    def git_get(path: Path, key: str) -> str:
        return subprocess.run(
            ["git", "config", "--file", str(path), "--get", key],
            capture_output=True, text=True, timeout=10, check=True,
        ).stdout.strip()

    assert git_get(config, "alias.s") == "status"
    email = git_get(config, "user.email")
    work_email = "t.okayasu@twb.jp"
    if variant == "work":
        assert email == work_email
    else:
        assert email and email != work_email
        assert email == git_get(REPO_ROOT / "config/git/.gitconfig.private", "user.email")


def _assert_gitignore(home: Path, variant: str) -> None:
    ignore = home / ".config/git/ignore"
    _assert_merged_git_file(ignore, "gitignore", variant)
    rules = ignore.read_text(encoding="utf-8").splitlines()
    assert ".DS_Store" in rules
    assert ("**/.codex/" in rules) == (variant == "work")


class TestGitInstall:
    """環境別の Git 設定、バックアップ、アンインストールを検証する。"""

    @pytest.mark.parametrize(
        ("platform", "variant"), [("macos", "private"), ("linux", "work"), ("wsl", "work")],
    )
    def test_force_mode_installs_git_settings_for_platform(
        self, tmp_path: Path, platform: str, variant: str,
    ) -> None:
        result = run_installer_functions(
            tmp_path,
            f"detect_platform() {{ echo {platform}; }}\n"
            "_apply_force_mode_defaults\n"
            'run_selected_operation "$GIT_SELECTED" install_git_settings',
        )
        assert result.returncode == 0, result.stdout + result.stderr
        home = tmp_path / "home"
        _assert_gitconfig(home, variant)
        _assert_gitignore(home, variant)

        # 共通設定でも .codex/ は除外されるため、仕事用だけの AGENTS.md で区別する。
        env = {"HOME": str(home), "PATH": os.environ["PATH"], "GIT_CONFIG_NOSYSTEM": "1"}
        subprocess.run(["git", "init", "-q"], cwd=tmp_path, env=env, check=True, timeout=10)
        ignored = subprocess.run(
            ["git", "check-ignore", "--", ".DS_Store", "AGENTS.md", ".gitmodules"],
            cwd=tmp_path, env=env, capture_output=True, text=True, check=True, timeout=10,
        )
        expected = [".DS_Store", "AGENTS.md"] if variant == "work" else [".DS_Store"]
        assert ignored.stdout.splitlines() == expected

    def test_install_preserves_existing_gitignore_backup(self, tmp_path: Path) -> None:
        """既存 ~/.config/git/ignore.bak は install 時に上書きしない"""
        home = tmp_path / "home"
        home_git = home / ".config" / "git"
        home_git.mkdir(parents=True)
        ignore = home_git / "ignore"
        backup = home_git / "ignore.bak"
        ignore.write_text("current local ignore\n", encoding="utf-8")
        backup.write_text("previous backup\n", encoding="utf-8")

        _run_interactive_install(home, "2\n2\nn\ny\n")  # Git (work)

        assert backup.read_text(encoding="utf-8") == "previous backup\n"
        assert (home_git / "ignore.bak.1").read_text(encoding="utf-8") == (
            "current local ignore\n"
        )
        assert ".DS_Store" in ignore.read_text(encoding="utf-8")
