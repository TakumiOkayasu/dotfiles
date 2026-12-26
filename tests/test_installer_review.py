"""Safety contracts found by the installer deep review, using disposable homes."""

import os
from pathlib import Path
import shlex
import shutil
import subprocess

import pytest

from tests.install_helpers import ROOT, copy_installer, run_installer_functions


def git_sources(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    directory = repo / "config/git"
    directory.mkdir(parents=True)
    copy_installer(repo)
    for stem in ("gitconfig", "gitignore"):
        for variant, text in (("common", "shared\n"), ("work", "work\n"), ("private", "private\n")):
            (directory / f".{stem}.{variant}").write_text(text)
    return repo


def snapshot(directory: Path) -> dict[str, tuple[str, str]]:
    result = {}
    for path in directory.rglob("*"):
        if path.is_symlink():
            result[str(path.relative_to(directory))] = ("link", str(path.readlink()))
        elif path.is_file():
            result[str(path.relative_to(directory))] = ("file", path.read_text())
    return result


@pytest.mark.parametrize("interpreter", ["sh", "bash"])
def test_git_dry_run_preserves_files_and_backups(tmp_path: Path, interpreter: str) -> None:
    repo = git_sources(tmp_path)
    home = tmp_path / "home"
    (home / ".config/git").mkdir(parents=True)
    (home / ".gitconfig").write_text("shared\nwork\n")
    (home / ".config/git/ignore").write_text("shared\nwork\n")
    for target in (home / ".gitconfig", home / ".config/git/ignore"):
        Path(str(target) + ".bak").write_text("original\n")
    before = snapshot(home)
    result = run_installer_functions(
        tmp_path, f'DOTFILES_DIR={shlex.quote(str(repo))}\nMODE_DRY_RUN=true\n'
        'uninstall_git_settings\n', interpreter=interpreter,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert snapshot(home) == before


def test_git_uninstall_preserves_edited_ignore_and_backup(tmp_path: Path) -> None:
    repo = git_sources(tmp_path)
    home = tmp_path / "home"
    (home / ".config/git").mkdir(parents=True)
    ignore = home / ".config/git/ignore"
    ignore.write_text("personal rules\n")
    backup = Path(str(ignore) + ".bak")
    backup.write_text("original rules\n")
    result = run_installer_functions(tmp_path, f'DOTFILES_DIR={shlex.quote(str(repo))}\nuninstall_git_settings')
    assert result.returncode == 0, result.stdout + result.stderr
    assert ignore.read_text() == "personal rules\n"
    assert backup.read_text() == "original rules\n"


@pytest.mark.parametrize("stem", ["gitconfig", "gitignore"])
def test_uninstall_recognizes_private_variant_without_current_selection(tmp_path: Path, stem: str) -> None:
    repo = git_sources(tmp_path)
    home = tmp_path / "home"
    (home / ".config/git").mkdir(parents=True)
    target = home / (".gitconfig" if stem == "gitconfig" else ".config/git/ignore")
    target.write_text("shared\nprivate\n")
    backup = Path(str(target) + ".bak")
    backup.write_text("original\n")
    result = run_installer_functions(tmp_path, f'DOTFILES_DIR={shlex.quote(str(repo))}\nuninstall_git_settings')
    assert result.returncode == 0, result.stdout + result.stderr
    assert target.read_text() == "original\n"
    assert not backup.exists()


def test_vendor_dry_run_preserves_dangling_link(tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / ".claude/skills").mkdir(parents=True)
    source = tmp_path / "vendor/skills/sample"
    source.mkdir(parents=True)
    target = home / ".claude/skills/sample"
    target.symlink_to("missing-user-skill")
    result = run_installer_functions(tmp_path, f'MODE_DRY_RUN=true\n_claude_vendor_link_skill {shlex.quote(str(tmp_path / "vendor"))} sample')
    assert result.returncode == 0, result.stdout + result.stderr
    assert target.is_symlink()
    assert str(target.readlink()) == "missing-user-skill"


def test_vendor_uninstall_preserves_user_replacement_link(tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / ".claude/skills").mkdir(parents=True)
    source = tmp_path / "custom-skill"
    source.mkdir()
    target = home / ".claude/skills/sample"
    target.symlink_to(source)
    result = run_installer_functions(tmp_path, 'VENDOR_SKILLS=sample\n_claude_unlink_vendor_skills')
    assert result.returncode == 0, result.stdout + result.stderr
    assert target.is_symlink()
    assert target.readlink() == source


@pytest.mark.parametrize("interpreter", ["sh", "bash"])
def test_partial_uninstall_reports_success(tmp_path: Path, interpreter: str) -> None:
    home = tmp_path / "home"
    home.mkdir()
    target = home / ".vimrc"
    result = run_installer_functions(
        tmp_path, 'install_vim_files\nUNINSTALL_VIM=true\nuninstall_files\nprintf "done\\n"',
        interpreter=interpreter,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "done" in result.stdout
    assert not target.is_symlink()


def test_relative_owned_link_is_removed_from_any_cwd(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    source = repo / "config/vim/.vimrc"
    source.parent.mkdir(parents=True)
    source.write_text("set number\n")
    (repo / "scripts/install").mkdir(parents=True)
    shutil.copy2(ROOT / "scripts/install/links.py", repo / "scripts/install/links.py")
    home = tmp_path / "home"
    home.mkdir()
    target = home / ".vimrc"
    select_repo = f'DOTFILES_DIR={shlex.quote(str(repo))}\n'
    installed = run_installer_functions(tmp_path, select_repo + 'install_vim_files')
    assert installed.returncode == 0, installed.stdout + installed.stderr
    target.unlink()
    target.symlink_to(os.path.relpath(source, home))
    result = run_installer_functions(tmp_path, select_repo + 'uninstall_vim_files')
    assert result.returncode == 0, result.stdout + result.stderr
    assert not target.is_symlink()


@pytest.mark.parametrize("interpreter", ["sh", "bash"])
@pytest.mark.parametrize("backend_fails", [False, True])
def test_run_owns_temp_resources_with_space_in_tmpdir(tmp_path: Path, interpreter: str, backend_fails: bool) -> None:
    repo = tmp_path / "repo"
    copy_installer(repo)
    shutil.copytree(ROOT / "config/shell", repo / "config/shell")
    backend = repo / "scripts/install/links.py"
    if backend_fails:
        backend.write_text("raise SystemExit(17)\n")
        backend.chmod(0o755)
    sentinel = tmp_path / "cache"
    sentinel.write_text("keep\n")
    temporary = tmp_path / "cache area"
    temporary.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    result = subprocess.run(
        [interpreter, str(repo / "install.sh")], input="1\n1\n1\nn\ny\n",
        env={**os.environ, "HOME": str(home), "TMPDIR": str(temporary)},
        capture_output=True, text=True, check=False, timeout=30,
    )
    assert (result.returncode != 0) == backend_fails, result.stdout + result.stderr
    assert sentinel.read_text() == "keep\n"
    assert list(temporary.iterdir()) == []


def test_vendor_uninstall_does_not_consume_an_unowned_backup(tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / ".claude/skills").mkdir(parents=True)
    source = home / ".claude/vendor/agent-skills/skills/sample"
    source.mkdir(parents=True)
    target = home / ".claude/skills/sample"
    target.symlink_to(source)
    backup = home / ".claude/skills/sample.bak"
    backup.write_text("user backup\n")
    result = run_installer_functions(tmp_path, 'VENDOR_SKILLS=sample\n_claude_unlink_vendor_skills')
    assert result.returncode == 0, result.stdout + result.stderr
    assert not target.exists()
    assert backup.read_text() == "user backup\n"


def test_uninstall_preserves_hidden_user_files_next_to_recorded_links(tmp_path: Path) -> None:
    result = run_installer_functions(tmp_path, '''
        apply_link_package claude "$HOME" install emit_link_spec config/vim/.vimrc .claude/skills/mixed/config
    ''')
    assert result.returncode == 0, result.stdout + result.stderr
    directory = tmp_path / "home/.claude/skills/mixed"
    hidden = directory / ".user-notes"
    hidden.write_text("keep\n")

    result = run_installer_functions(tmp_path, 'uninstall_claude_config')

    assert result.returncode == 0, result.stdout + result.stderr
    assert not os.path.lexists(directory / "config")
    assert hidden.read_text() == "keep\n"


def test_uninstall_preserves_an_unrecorded_direct_link(tmp_path: Path) -> None:
    """原本を指す直接リンクでも、配置記録がなければ解除の対象外とする。"""
    home = tmp_path / "home"
    home.mkdir()
    vimrc = home / ".vimrc"
    source = ROOT / "config/vim/.vimrc"
    vimrc.symlink_to(source)

    result = run_installer_functions(tmp_path, 'uninstall_vim_files')

    assert result.returncode == 0, result.stdout + result.stderr
    assert vimrc.readlink() == source


def test_generated_gitconfig_preserves_a_conflicting_link(tmp_path: Path) -> None:
    """既存の設定リンクを退避し、生成ファイルの解除後に元のリンクを復元する。"""
    repo = git_sources(tmp_path)
    home = tmp_path / "home"
    home.mkdir()
    external = tmp_path / "external.gitconfig"
    external.write_text("user settings\n")
    target = home / ".gitconfig"
    target.symlink_to(external)
    select_repo = f'DOTFILES_DIR={shlex.quote(str(repo))}\n'

    result = run_installer_functions(tmp_path, select_repo + 'GITCONFIG_VARIANT=work\ninstall_gitconfig')
    assert result.returncode == 0, result.stdout + result.stderr
    assert not target.is_symlink()
    assert target.read_text() == "shared\nwork\n"
    assert (home / ".gitconfig.bak").readlink() == external

    result = run_installer_functions(tmp_path, select_repo + 'uninstall_git_settings')
    assert result.returncode == 0, result.stdout + result.stderr
    assert target.readlink() == external
    assert external.read_text() == "user settings\n"


# #613 直前の雛形と同じフック定義。
PREVIOUS_COMMAND = r'command = "\"${CODEX_HOME:-$HOME/.codex}/hooks/hook-dispatcher.sh\" pre-tool-use"'
CURRENT_COMMAND = PREVIOUS_COMMAND[:-1] + ' || exit 2"'
PREVIOUS_GUARD = f'''[[hooks.PreToolUse]]
matcher = "Bash|Read|Edit|Write|MultiEdit|apply_patch|ApplyPatch"

[[hooks.PreToolUse.hooks]]
type = "command"
{PREVIOUS_COMMAND}  # keep this comment
timeout = 4200
statusMessage = "Checking tool safety"
'''


def test_codex_reinstall_updates_owned_command_only(tmp_path: Path) -> None:
    config = tmp_path / "work profile/config.toml"
    config.parent.mkdir()
    personal = f'''# Personal settings
model = "local-only"
approval_policy = "never"
approvals_reviewer = "auto_review"
notes = """
{PREVIOUS_COMMAND}
"""
[features]
hooks = true
[tui]
status_line = ["model-name"]
[mcp_servers.custom]
command = "local-tool"
env = {{ TOKEN = "synthetic-value" }}
[[hooks.PreToolUse]]
matcher = "Bash"
[[hooks.PreToolUse.hooks]]
type = "command"
command = "custom-hook-dispatcher.sh"
'''
    state = '\n[hooks.state."local"]\ntrusted_hash = "keep-this-state"\n'
    old = (personal + PREVIOUS_GUARD + state).replace('\n', '\r\n').encode()
    expected = (personal + PREVIOUS_GUARD.replace(PREVIOUS_COMMAND, CURRENT_COMMAND) + state).replace('\n', '\r\n').encode()
    config.write_bytes(old)
    config.chmod(0o600)
    config.with_suffix(".toml.bak").write_bytes(b"keep")
    template = tmp_path / "fixture/codex/config.toml.template"
    template.parent.mkdir(parents=True)
    template.write_text(PREVIOUS_GUARD.replace(PREVIOUS_COMMAND, CURRENT_COMMAND))
    command = 'DOTFILES_DIR="$HOME/../fixture"\nCODEX_CONFIG_ROOT="$HOME/../work profile"\n_codex_generate_config_from_template'
    preview = run_installer_functions(tmp_path, "MODE_DRY_RUN=true\n" + command)
    assert preview.returncode == 0, preview.stderr
    assert "PreToolUse" in preview.stdout and "synthetic-value" not in preview.stdout + preview.stderr
    assert config.read_bytes() == old
    assert not config.with_suffix(".toml.bak.1").exists()
    applied = run_installer_functions(tmp_path, command)
    assert applied.returncode == 0, applied.stderr
    assert config.read_bytes() == expected
    assert config.stat().st_mode & 0o777 == 0o600
    assert "/hooks" in applied.stdout and "synthetic-value" not in applied.stdout + applied.stderr
    assert config.with_suffix(".toml.bak").read_bytes() == b"keep"
    assert config.with_suffix(".toml.bak.1").read_bytes() == old
    assert config.with_suffix(".toml.bak.1").stat().st_mode & 0o777 == 0o600
    before = config.stat().st_ino
    again = run_installer_functions(tmp_path, command)
    assert again.returncode == 0, again.stderr
    assert config.read_bytes() == expected and config.stat().st_ino == before
    assert not config.with_suffix(".toml.bak.2").exists()


@pytest.mark.parametrize("original", [
    PREVIOUS_GUARD.replace("pre-tool-use", "pre-tool-use --custom"),
    PREVIOUS_GUARD.replace("PreToolUse", "PostToolUse"),
    PREVIOUS_GUARD.replace("4200", "1234"),
    PREVIOUS_GUARD.replace("type =", "async = true\ntype ="),
    PREVIOUS_GUARD.replace("Bash|Read", "Read"),
    PREVIOUS_GUARD + PREVIOUS_GUARD,
    "[features]\nhooks = false\n" + PREVIOUS_GUARD,
    f'notes = """\n{PREVIOUS_GUARD}"""\n',
])
def test_codex_reinstall_leaves_unmanaged_hooks_intact(tmp_path: Path, original: str) -> None:
    dest = tmp_path / "home/.codex/config.toml"
    dest.parent.mkdir(parents=True)
    dest.write_text(original)
    before = snapshot(dest.parent)
    result = run_installer_functions(tmp_path, "_codex_generate_config_from_template")
    assert result.returncode == 0, result.stderr
    assert snapshot(dest.parent) == before
    assert "確認" in result.stdout


@pytest.mark.parametrize("failure", ["invalid", "symlink", "hardlink", "directory"])
def test_codex_config_keeps_unreadable_or_shared_target(tmp_path: Path, failure: str) -> None:
    dest = tmp_path / "home/.codex/config.toml"
    dest.parent.mkdir(parents=True)
    source = tmp_path / "home/other.toml"
    source.write_text(PREVIOUS_GUARD)
    if failure == "invalid":
        dest.write_text('model = "synthetic-private\n')
    elif failure == "symlink":
        dest.symlink_to(source)
    elif failure == "hardlink":
        dest.hardlink_to(source)
    else:
        dest.mkdir()
    before = snapshot(tmp_path / "home")
    result = run_installer_functions(tmp_path, "_codex_generate_config_from_template")
    assert result.returncode != 0
    assert "config.toml" in result.stdout + result.stderr
    assert "synthetic-private" not in result.stderr + result.stdout
    assert snapshot(tmp_path / "home") == before


def test_codex_linked_root_is_reported_before_deployment(tmp_path: Path) -> None:
    home = tmp_path / "home"
    real = home / "personal"
    real.mkdir(parents=True)
    (real / "config.toml").write_text(PREVIOUS_GUARD)
    (home / ".codex").symlink_to(real)
    result = run_installer_functions(tmp_path, """
        MODE_INTERACTIVE=false
        _apply_force_mode_defaults() { CODEX_SELECTED=true; }
        generate_ai_assets() { echo unexpected-deployment; }
        install_files() { :; }
        _run_install_mode
    """)
    assert result.returncode != 0 and "unexpected-deployment" not in result.stdout
    assert (home / ".codex").is_symlink()


def test_config_changed_during_migration_is_not_replaced(tmp_path: Path) -> None:
    import runpy

    updater = runpy.run_path(str(ROOT / "scripts/install/codex_config.py"))
    path = tmp_path / "config.toml"
    backup = tmp_path / "config.toml.bak"
    path.write_text(PREVIOUS_GUARD)
    info, original = updater["read_config"](path)
    path.write_text('model = "concurrent-change"\n')
    with pytest.raises(ValueError, match="処理中"):
        updater["replace_config"](path, backup, info, original, b"not expected")
    assert path.read_text() == 'model = "concurrent-change"\n'
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize("profile", ["readonly", "extended"])
def test_codex_reinstall_keeps_protected_metadata(tmp_path: Path, profile: str) -> None:
    dest = tmp_path / "home/.codex/config.toml"
    dest.parent.mkdir(parents=True)
    dest.write_text(PREVIOUS_GUARD.replace("4200", "3600"))
    if profile == "readonly":
        dest.chmod(0o444)
    else:
        try:
            os.setxattr(dest, "user.demo", b"keep")
        except (AttributeError, OSError):
            pytest.skip("filesystem lacks user xattrs")
    before = dest.stat()
    result = run_installer_functions(tmp_path, "_codex_generate_config_from_template")
    assert result.returncode == 0 and "属性" in result.stdout
    assert dest.stat().st_ino == before.st_ino
    assert list(dest.parent.iterdir()) == [dest]


@pytest.mark.parametrize("original", [
    'custom_value = nan\n' + PREVIOUS_GUARD.replace("4200", "3600"),
    '[hooks.PreToolUse]\ncommand = "private-command"\n',
    '[features]\nhooks = "custom"\n' + PREVIOUS_GUARD,
    'hooks = "custom"\n',
    PREVIOUS_GUARD.replace("4200", "3600.0"),
])
def test_codex_unrecognized_settings_do_not_interrupt_install(tmp_path: Path, original: str) -> None:
    dest = tmp_path / "home/.codex/config.toml"
    dest.parent.mkdir(parents=True)
    dest.write_text(original)
    result = run_installer_functions(tmp_path, "_codex_generate_config_from_template")
    assert result.returncode == 0 and "確認" in result.stdout
    assert "private-command" not in result.stdout + result.stderr
    assert dest.read_text() == original and list(dest.parent.iterdir()) == [dest]


@pytest.mark.parametrize("legacy_path", [True, False])
def test_codex_reinstall_updates_recognized_legacy_entries_only(tmp_path: Path, legacy_path: bool) -> None:
    import tomllib

    dest = tmp_path / "home/.codex/config.toml"
    dest.parent.mkdir(parents=True)
    other = """
[[hooks.Stop]]
[[hooks.Stop.hooks]]
type = "command"
command = '$HOME/.codex/hooks/hook-dispatcher.sh stop'
timeout = 30
statusMessage = "Final rules compliance check"
[[hooks.UserPromptSubmit]]
[[hooks.UserPromptSubmit.hooks]]
type = "command"
command = "custom-command"
"""
    narrow = PREVIOUS_GUARD.replace("|MultiEdit", "").replace("|ApplyPatch", "").replace("4200", "30")
    if legacy_path:
        narrow = narrow.replace(PREVIOUS_COMMAND, 'command = "$HOME/.codex/hooks/hook-dispatcher.sh pre-tool-use"')
    dest.write_text(narrow + other)
    result = run_installer_functions(tmp_path, "_codex_generate_config_from_template")
    assert result.returncode == 0, result.stderr
    updated = tomllib.loads(dest.read_text())["hooks"]
    expected = tomllib.loads((ROOT / "codex/config.toml.template").read_text())["hooks"]
    assert updated["PreToolUse"] == expected["PreToolUse"]
    assert updated["Stop"][0]["hooks"] == expected["Stop"][0]["hooks"][:1]
    assert updated["UserPromptSubmit"] == tomllib.loads(other)["hooks"]["UserPromptSubmit"]
    assert "PostToolUse" not in updated
    assert all(word in result.stdout for word in ("未登録", "PostToolUse", "個別", "UserPromptSubmit"))
    assert "custom-command" not in result.stdout + result.stderr


def test_codex_legacy_matcher_shared_with_custom_hook_is_preserved(tmp_path: Path) -> None:
    dest = tmp_path / "home/.codex/config.toml"
    dest.parent.mkdir(parents=True)
    narrow = PREVIOUS_GUARD.replace("|MultiEdit", "").replace("|ApplyPatch", "").replace("4200", "30")
    original = narrow + '[[hooks.PreToolUse.hooks]]\ntype = "command"\ncommand = "custom"\n'
    dest.write_text(original)
    result = run_installer_functions(tmp_path, "_codex_generate_config_from_template")
    assert result.returncode == 0 and "個別" in result.stdout
    assert dest.read_text() == original


def test_codex_reinstall_skips_unverifiable_attributes(tmp_path: Path, monkeypatch, capsys) -> None:
    import runpy

    updater = runpy.run_path(str(ROOT / "scripts/install/codex_config.py"))
    path = tmp_path / "config.toml"
    path.write_text(PREVIOUS_GUARD.replace("4200", "3600"))

    def unavailable(*args, **kwargs):
        raise OSError("unsupported")

    monkeypatch.setattr(os, "listxattr", unavailable, raising=False)
    before = path.stat()
    updater["main"](path, ROOT / "codex/config.toml.template", tmp_path / "backup", "apply")
    assert "属性" in capsys.readouterr().out
    assert path.stat().st_ino == before.st_ino and list(tmp_path.iterdir()) == [path]


DIRECT_REVIEW = r'\"${CODEX_HOME:-$HOME/.codex}/hooks/tdd-review.py\"'
PINNED_REVIEW = r'\"${CODEX_HOME:-$HOME/.codex}/hooks/run-python.sh\" tdd-review.py'
POST_REVIEW = f'''[[hooks.PostToolUse]]
matcher = "Bash|apply_patch|Edit|Write|MultiEdit|ApplyPatch"
[[hooks.PostToolUse.hooks]]
type = "command"
command = "{DIRECT_REVIEW} codex design" # keep
async = true
timeout = 3600
'''
STOP_REVIEW = f'''[[hooks.Stop]]
[[hooks.Stop.hooks]]
type = "command"
command = "{DIRECT_REVIEW} codex"
async = true
timeout = 4200
'''


def test_codex_reinstall_migrates_only_distributed_async_commands(tmp_path: Path) -> None:
    dest = tmp_path / "home/.codex/config.toml"
    dest.parent.mkdir(parents=True)
    personal = PINNED_REVIEW.replace("tdd-review.py", "personal.py")
    other = f'[[hooks.Stop.hooks]]\ntype = "command"\ncommand = "{personal}"\n'
    original = 'model = "local"\n' + POST_REVIEW + STOP_REVIEW + other
    dest.write_text(original)
    preview = run_installer_functions(tmp_path, "MODE_DRY_RUN=true\n_codex_generate_config_from_template")
    assert preview.returncode == 0 and "更新" in preview.stdout
    assert dest.read_text() == original
    assert list(dest.parent.iterdir()) == [dest]
    for _ in range(2):
        applied = run_installer_functions(tmp_path, "_codex_generate_config_from_template")
        assert applied.returncode == 0, applied.stderr
        assert dest.read_text() == original.replace(DIRECT_REVIEW, PINNED_REVIEW)
        assert dest.with_suffix(".toml.bak").read_text() == original
    assert not dest.with_suffix(".toml.bak.1").exists()


@pytest.mark.parametrize("custom", [
    POST_REVIEW.replace("3600", "3599"),
    POST_REVIEW.replace("design", "design --custom"),
    POST_REVIEW.replace("Bash|", ""),
    POST_REVIEW.replace("async = true", "async = 1"),
    POST_REVIEW.replace("async = true", "async = false"),
    POST_REVIEW + POST_REVIEW.replace(DIRECT_REVIEW, PINNED_REVIEW),
])
def test_codex_reinstall_preserves_individual_async_settings(tmp_path: Path, custom: str) -> None:
    dest = tmp_path / "home/.codex/config.toml"
    dest.parent.mkdir(parents=True)
    dest.write_text(custom + STOP_REVIEW)
    result = run_installer_functions(tmp_path, "_codex_generate_config_from_template")
    assert result.returncode == 0, result.stderr
    assert "個別設定または重複" in result.stdout
    assert dest.read_text() == custom + STOP_REVIEW.replace(DIRECT_REVIEW, PINNED_REVIEW)
