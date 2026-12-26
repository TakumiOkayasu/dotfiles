#!/usr/bin/env python3
"""Repository issue regressions that cross existing test-suite boundaries."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tests.install_helpers import run_link_backend

REPO_ROOT = Path(__file__).resolve().parent.parent
GENERATED_CODEX = REPO_ROOT / ".generated" / "ai-assets" / "codex"
INSTALL_SH = REPO_ROOT / "install.sh"
CLAUDE_SETTINGS = REPO_ROOT / "claude" / "settings.json"
CODEX_HOOK_DISPATCHER = REPO_ROOT / "codex" / "hooks" / "hook-dispatcher.sh"
CLAUDE_METHODOLOGY_HOOK = (
    REPO_ROOT / "claude" / "hooks" / "methodology-skill-reminder.sh"
)
CODEX_METHODOLOGY_HOOK = REPO_ROOT / "codex" / "hooks" / "methodology-skill-reminder.sh"
CCSTATUSLINE_UPDATER = REPO_ROOT / ".github" / "workflows" / "update-ccstatusline.yml"
GH_REPO_AUTO_SETUP_HOOK = REPO_ROOT / "claude" / "hooks" / "gh-repo-auto-setup.sh"
COMMON_AUDIT_SKILL = (
    REPO_ROOT / "common" / "skills" / "instruction-surface-audit" / "SKILL.md"
)
CODEX_AUDIT_SKILL = (
    GENERATED_CODEX / "skills" / "instruction-surface-audit" / "SKILL.md"
)
CODEX_AUDIT_METADATA = (
    GENERATED_CODEX / "skills" / "instruction-surface-audit" / "agents" / "openai.yaml"
)
CLAUDE_CODE_REVIEWER = REPO_ROOT / "claude" / "agents" / "code-reviewer.md"
CODEX_CODE_REVIEWER = REPO_ROOT / "codex" / "agents" / "code_reviewer.toml"
AGENTS_MD = REPO_ROOT / "AGENTS.md"
TEST_COVERAGE_GUARD = (
    REPO_ROOT / "common" / "skills" / "test-coverage-guard" / "SKILL.md"
)

EXPLICIT_ONLY_SKILLS = (
    "measure",
    "orchestrate",
    "probe",
    "refactoring",
    "semantic-generation",
    "systematic-debugging",
)


@pytest.mark.usefixtures("generate_install_time_ai_assets")
def test_session_memory_policy_name_and_runtime_paths_match_generated_views() -> None:
    """Both runtimes receive the current policy and their own failure-log paths."""
    common_rule = REPO_ROOT / "common" / "rules" / "session-memory.md"
    assert common_rule.is_file()
    assert not (common_rule.parent / "opus-47-policy.md").exists()

    for runtime in ("claude", "codex"):
        generated = REPO_ROOT / ".generated" / "ai-assets" / runtime
        rule = generated / "rules" / "session-memory.md"
        assert rule.is_file(), runtime
        assert not (rule.parent / "opus-47-policy.md").exists(), runtime
        policy = rule.read_text(encoding="utf-8")
        skill = (generated / "skills" / "failure-logging" / "SKILL.md").read_text(
            encoding="utf-8"
        )
        failure_log = f"{runtime}_tmp/failure_log/"
        assert failure_log in policy, runtime
        assert failure_log in skill, runtime
        assert "project-ai-knowledge.md" in policy, runtime

    active_references = (
        "bin/claude-init-project",
        "bin/git-new-feature",
        "bin/git-cleanup-branch",
        "common/hooks/session-resume.sh",
        "claude/notes/README.md",
        "claude/notes/_template.md",
        "claude/scratch/README.md",
    )
    for relative in active_references:
        content = (REPO_ROOT / relative).read_text(encoding="utf-8")
        assert "session-memory.md" in content, relative
        assert "opus-47-policy.md" not in content, relative


@pytest.mark.usefixtures("generate_install_time_ai_assets")
def test_global_output_style_limits_workflow_to_applicable_tasks() -> None:
    """Installed defaults preserve concise answers without mandatory extra work."""
    for path in (
        REPO_ROOT / "codex" / "global_AGENTS.md",
        GENERATED_CODEX / "global_AGENTS.md",
    ):
        content = path.read_text(encoding="utf-8")
        assert "手順説明が必要な場合だけ" in content, path
        assert "継続中の作業では" in content, path
        assert "未完の作業に必要な場合だけ" in content, path
        assert "各ターンにおいて進捗状況を明示" not in content, path
        assert "2分未満で実行可能な次のアクション" not in content, path
        assert "日本語で応答する" in content, path
        assert "未承認の破壊的" in content, path


def test_uninstall_before_install_returns_zero(tmp_path: Path) -> None:
    """A clean HOME is already in the desired uninstalled state."""
    home = tmp_path / "home"
    home.mkdir()
    env = {**os.environ, "HOME": str(home)}

    result = subprocess.run(
        ["sh", str(INSTALL_SH), "-u", "-f"],
        check=False,
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert result.returncode == 0, result.stdout + result.stderr


def test_uninstall_preserves_unmanaged_symlinks(tmp_path: Path) -> None:
    """Uninstall may remove dotfiles-owned links, never unrelated HOME links."""
    home = tmp_path / "home"
    home.mkdir()
    source = "common/skills/tdd/SKILL.md"
    destination = ".claude/skills/tdd/SKILL.md"
    installed = run_link_backend(REPO_ROOT, home, "claude", f"{source}:{destination}")
    assert installed.returncode == 0, installed.stdout + installed.stderr
    managed_link = home / destination
    assert managed_link.readlink() == REPO_ROOT / source

    external_target = tmp_path / "external-skill"
    external_target.mkdir()
    unrelated_home_link = home / "unrelated-home-link"
    unrelated_skill_link = managed_link.parent / "unrelated-skill-link"
    unrelated_home_link.symlink_to(external_target, target_is_directory=True)
    unrelated_skill_link.symlink_to(external_target, target_is_directory=True)

    env = {key: value for key, value in os.environ.items() if key not in {"CLAUDE_CONFIG_DIR", "CODEX_HOME"}}
    env["HOME"] = str(home)
    result = subprocess.run(
        ["sh", str(INSTALL_SH), "-u", "-f"],
        check=False,
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert unrelated_home_link.readlink() == external_target
    assert unrelated_skill_link.readlink() == external_target
    assert not os.path.lexists(managed_link)


def test_repository_setup_is_explicit_not_a_post_tool_side_effect() -> None:
    """GitHub repository mutations must go through the explicit gh-setup-repo CLI."""
    settings = json.loads(CLAUDE_SETTINGS.read_text(encoding="utf-8"))
    serialized_hooks = json.dumps(settings.get("hooks", {}), ensure_ascii=False)

    assert "gh-repo-auto-setup.sh" not in serialized_hooks
    assert not GH_REPO_AUTO_SETUP_HOOK.exists()
    assert (REPO_ROOT / "bin" / "gh-setup-repo").is_file()


def test_ccstatusline_tracks_latest_without_an_update_bot() -> None:
    """The explicit floating-version policy must not retain a pinned-version updater."""
    settings = json.loads(CLAUDE_SETTINGS.read_text(encoding="utf-8"))

    assert settings["statusLine"]["command"] == "bunx -y ccstatusline@latest"
    assert not CCSTATUSLINE_UPDATER.exists()


@pytest.mark.usefixtures("generate_install_time_ai_assets")
def test_instruction_surface_audit_is_explicit_and_ported() -> None:
    """The audit must remain read-only, explicit, and generated from common."""
    common = COMMON_AUDIT_SKILL.read_text(encoding="utf-8")
    codex = CODEX_AUDIT_SKILL.read_text(encoding="utf-8")
    metadata = CODEX_AUDIT_METADATA.read_text(encoding="utf-8")

    assert "name: instruction-surface-audit" in common
    assert "disable-model-invocation: true" in common
    assert "This audit is read-only." in common
    assert (
        "codex-port: managed; source=common/skills/instruction-surface-audit/SKILL.md"
    ) in codex
    assert "allow_implicit_invocation: false" in metadata


def test_code_review_requires_human_review_for_prohibited_operations() -> None:
    """AI review cannot approve prohibited or irreversible operations alone."""
    paths = (AGENTS_MD, CLAUDE_CODE_REVIEWER, CODEX_CODE_REVIEWER)

    for path in paths:
        content = path.read_text(encoding="utf-8")
        assert "HUMAN_REVIEW_REQUIRED" in content, path
        assert "人間" in content, path
        assert "rollback" in content, path
        assert "テスト" in content, path


def test_methodology_skills_are_not_keyword_injected() -> None:
    """Modern models choose methodology from task evidence, not broad keyword hooks."""
    settings = json.loads(CLAUDE_SETTINGS.read_text(encoding="utf-8"))
    dispatcher = CODEX_HOOK_DISPATCHER.read_text(encoding="utf-8")
    serialized_hooks = json.dumps(settings.get("hooks", {}), ensure_ascii=False)

    assert "methodology-skill-reminder.sh" not in serialized_hooks
    assert "methodology-skill-reminder.sh" not in dispatcher
    assert not CLAUDE_METHODOLOGY_HOOK.exists()
    assert not CODEX_METHODOLOGY_HOOK.exists()


@pytest.mark.parametrize(("event", "tool", "scripts"), [
    ("pre-tool-use", "Read", ["file-protection.py", "tdd-review.py"]),
    ("pre-tool-use", "Bash", ["file-protection.py", "command-approval.py", "tdd-review.py"]),
    ("post-tool-use", "Bash", ["tdd-review.py", "rules-enforce.py"]),
    ("user-prompt-submit", "", ["tdd-review.py"]),
    ("stop", "", ["rules-enforce.py", "response-check.py"]),
])
def test_codex_dispatcher_requires_the_python_launcher(
    tmp_path: Path, event: str, tool: str, scripts: list[str],
) -> None:
    hooks = tmp_path / "test hooks"
    shutil.copytree(REPO_ROOT / "common/hooks", hooks)
    shutil.copytree(CODEX_HOOK_DISPATCHER.parent, hooks, dirs_exist_ok=True)
    (hooks / "python-runtime").write_text(f"{sys.executable}\n{sys.version.split()[0]}\n")
    runner = hooks / "run-python.sh"
    runner.rename(hooks / "real-runner")
    runner.write_text(
        '#!/bin/sh\n'
        'echo "$1" >> calls\n'
        '[ "$1" != "$FAIL_HOOK" ] || exit 42\n'
        'exec "$(dirname "$0")/real-runner" "$@"\n'
    )
    runner.chmod(0o755)
    foreign = tmp_path / "python3"
    foreign.write_text("#!/bin/sh\necho unexpected >> calls\nexit 1\n")
    foreign.chmod(0o755)
    calls = tmp_path / "calls"
    payload = {"tool_name": tool, "tool_input": {"command": "git status", "file_path": "README.md"}}
    for failed in ["", *scripts]:
        calls.write_text("")
        result = subprocess.run(
            [hooks / CODEX_HOOK_DISPATCHER.name, event], cwd=tmp_path,
            input=json.dumps(payload), text=True, capture_output=True, timeout=10,
            env={"HOME": str(tmp_path), "PATH": f"{tmp_path}:{os.environ['PATH']}",
                 "FAIL_HOOK": failed},
        )
        expected = scripts[:scripts.index(failed) + 1] if failed else scripts
        assert calls.read_text().splitlines() == expected, result.stderr
        assert result.returncode == (2 if failed else 0), result.stderr
        assert result.stdout == ""


@pytest.mark.usefixtures("generate_install_time_ai_assets")
def test_design_decisions_are_discoverable_and_have_one_shared_source() -> None:
    assets = GENERATED_CODEX.parent
    core = assets / "plugins/dotfile-work-codex/skills"
    for directory in (assets / "claude/skills", core, GENERATED_CODEX / "skills"):
        skill = (directory / "consult/SKILL.md").read_text(encoding="utf-8")
        assert "disable-model-invocation: true" not in skill
        for term in ("設計相談", "肯定", "中立", "反対", "古典", "最新", "一次資料", "利点", "欠点", "未確認", "引き継ぎ"):
            assert term in skill, (term, directory)
    for retired in ("design-team", "premise-questioning"):
        assert not (REPO_ROOT / "common/skills" / retired / "SKILL.md").exists()
        assert not list(assets.glob(f"**/skills/{retired}/SKILL.md"))
    metadata = (core / "consult/agents/openai.yaml").read_text(encoding="utf-8")
    assert "allow_implicit_invocation: true" in metadata
    assert "設計相談" in metadata and "$consult" in metadata
    for entry in ("arch", "interface-first-design", "ui-design-review"):
        for runtime in ("claude", "codex"):
            text = (assets / runtime / "skills" / entry / "SKILL.md").read_text(encoding="utf-8")
            assert "consult" in text, (runtime, entry)
    for path in ("claude/agents/design-consultant.md", "codex/agents/design_consultant.toml"):
        agent = (REPO_ROOT / path).read_text(encoding="utf-8")
        assert "consult" in agent and "日本語" in agent and "実装は行わない" in agent
        assert "必ず2案" not in agent
    assert "consult" in (core / "plan/SKILL.md").read_text(encoding="utf-8")


def test_advisory_methodology_skills_are_explicit_only() -> None:
    """Advisory workflows must not override normal model reasoning implicitly."""
    for skill_name in EXPLICIT_ONLY_SKILLS:
        skill = REPO_ROOT / "common" / "skills" / skill_name / "SKILL.md"
        content = skill.read_text(encoding="utf-8")
        assert "disable-model-invocation: true" in content, skill


def test_orchestration_is_only_an_explicit_compatibility_workflow() -> None:
    """Runtime catalog compatibility must not make orchestration implicit."""
    skill = REPO_ROOT / "common" / "skills" / "orchestrate" / "SKILL.md"
    content = skill.read_text(encoding="utf-8")

    assert "disable-model-invocation: true" in content
    assert "通常のtask分解" in content
    assert "人数やround数を固定しない" in content


def test_referent_rule_does_not_require_generation_ceremony() -> None:
    """Referent clarity remains a principle without a mandatory two-stage artifact flow."""
    rule = (REPO_ROOT / "common" / "rules" / "referent-before-label.md").read_text(
        encoding="utf-8"
    )

    assert "IMPORTANT:" not in rule
    assert "対応表なしの本文提出は禁止" not in rule
    assert "本文を破棄" not in rule


@pytest.mark.usefixtures("generate_install_time_ai_assets")
def test_review_skills_keep_fixed_reports_after_audit() -> None:
    """Source and generated Codex views retain the established report contract."""
    cases = {
        "bug-hunt": (
            "## 確定バグ",
            "## 検証内容",
            "## 調査範囲",
            "CRITICAL",
            "HIGH",
            "MEDIUM",
            "LOW",
        ),
        "test-coverage-guard": (
            "### 🔴 要修正",
            "### 🟡 改善推奨",
            "### 🟢 問題なし",
            "### 📊 サマリー",
        ),
    }
    for name, required in cases.items():
        source = (REPO_ROOT / "common" / "skills" / name / "SKILL.md").read_text(
            encoding="utf-8"
        )
        generated = (GENERATED_CODEX / "skills" / name / "SKILL.md").read_text(
            encoding="utf-8"
        )
        assert f"source=common/skills/{name}/SKILL.md" in generated
        for label in required:
            assert label in source, (name, label)
            assert label in generated, (name, label)


@pytest.mark.usefixtures("generate_install_time_ai_assets")
def test_test_coverage_guard_delegations_resolve_in_shared_and_codex_catalogs() -> None:
    """Named delegation targets must be available in both distributed catalogs."""
    source = TEST_COVERAGE_GUARD.read_text(encoding="utf-8")
    codex = (GENERATED_CODEX / "skills" / "test-coverage-guard" / "SKILL.md").read_text(
        encoding="utf-8"
    )

    delegated_from_non_target = set(re.findall(r"→ `([a-z0-9-]+)`", source))
    related_section = source.split("## 関連スキルとの連携", maxsplit=1)[1]
    delegated_from_related = set(
        re.findall(r"\| \*\*([a-z0-9-]+)\*\* \|", related_section)
    )
    delegated = delegated_from_non_target | delegated_from_related

    shared_catalog = {
        path.parent.name
        for path in (REPO_ROOT / "common" / "skills").glob("*/SKILL.md")
    }
    codex_catalog = {
        path.parent.name for path in (GENERATED_CODEX / "skills").glob("*/SKILL.md")
    }

    assert delegated == {"tdd", "measure"}
    assert delegated <= shared_catalog
    assert delegated <= codex_catalog
    assert "→ `tdd`" in codex


@pytest.mark.usefixtures("generate_install_time_ai_assets")
def test_commit_policy_has_no_unreachable_checkpoint_hook() -> None:
    """Denied commits must not leave a parser on every successful Bash call."""
    for root in (REPO_ROOT / "claude", REPO_ROOT / ".generated/ai-assets/claude"):
        settings = json.loads((root / "settings.json").read_text(encoding="utf-8"))
        commands = {
            hook["command"]
            for entries in settings["hooks"].values()
            for entry in entries
            for hook in entry["hooks"]
        }
        assert '"${CLAUDE_CONFIG_DIR:-$HOME/.claude}/hooks/command-guard.sh" || exit 2' in commands
        assert "$HOME/.claude/hooks/commit-checkpoint.sh" not in commands
        assert not (root / "hooks/commit-checkpoint.sh").exists()
        if root == REPO_ROOT / "claude":
            policy = json.loads((REPO_ROOT / "common/hooks/command-policy.json").read_text())
            assert ["git", "commit"] in policy["forbidden"]
            assert ["git", "push"] in policy["forbidden"]
        else:
            assert "Bash(git commit *)" in settings["permissions"]["deny"]
            assert "Bash(git push *)" in settings["permissions"]["deny"]
        for event, name in (
            ("PreCompact", "pre-compact-backup.sh"),
            ("SessionStart", "session-resume.sh"),
        ):
            assert any(
                hook["command"] == '"${CLAUDE_CONFIG_DIR:-$HOME/.claude}/hooks/' + name + '" claude'
                for entry in settings["hooks"][event]
                for hook in entry["hooks"]
            ), (root, event, name)


def run_session_hook(name: str, runtime: str, cwd: Path | str, **fields: str) -> str:
    return subprocess.run(
        [REPO_ROOT / "common/hooks" / name, runtime],
        input=json.dumps({"cwd": str(cwd), **fields}),
        text=True, capture_output=True, timeout=10, check=True,
    ).stdout


@pytest.mark.parametrize("runtime", ["claude", "codex"])
def test_session_resume_scopes_context_by_event_and_runtime(tmp_path: Path, runtime: str) -> None:
    project = tmp_path / "project with spaces"
    subprocess.run(["git", "init", "-qb", "feat/task", project], check=True)
    for owner in ("claude", "codex"):
        state = project / f".{owner}"
        (state / "notes").mkdir(parents=True)
        (state / "notes/feat-task.md").write_text(f"{owner}-notes")
        (state / "checkpoints").mkdir()
        (state / "checkpoints/latest.md").write_text(f"{owner}-manual\n" * 40 + "line-41\n")
        (state / "progress.md").write_text(f"## 現在のタスク\n- [ ] {owner}-task\n## 完了\nhistory\n")

    for source in ("startup", "resume", "compact", "clear"):
        output = run_session_hook("session-resume.sh", runtime, project, source=source)
        assert output.count(f"{runtime}-notes") == int(source in ("startup", "resume"))
        assert output.count(f"{runtime}-manual") == (40 if source in ("resume", "compact") else 0)
        assert output.count(f"{runtime}-task") == int(source != "clear")
        assert ("codex-" if runtime == "claude" else "claude-") not in output
        assert "line-41" not in output and "history" not in output


@pytest.mark.parametrize("branch", ["main", "master"])
def test_session_resume_skips_default_branch_notes(tmp_path: Path, branch: str) -> None:
    subprocess.run(["git", "init", "-qb", branch, tmp_path], check=True)
    notes = tmp_path / ".codex/notes"
    notes.mkdir(parents=True)
    (notes / f"{branch}.md").write_text("not a task")
    assert run_session_hook("session-resume.sh", "codex", tmp_path, source="startup") == ""


@pytest.mark.parametrize("runtime", ["claude", "codex"])
def test_session_backup_keeps_only_user_text_in_own_checkpoint(tmp_path: Path, runtime: str) -> None:
    transcript = tmp_path / "transcript.jsonl"
    transcript.write_text(
        '{"message":{"role":"user","content":[{"type":"text","text":"依頼"},'
        '{"type":"tool_result","content":"tool output"}]}}\n'
        '{"message":{"role":"assistant","content":"reply"}}\n'
        '{"message":"unknown event"}\n'
    )
    run_session_hook("pre-compact-backup.sh", runtime, tmp_path, trigger="manual",
                     transcript_path=str(transcript))
    other = "codex" if runtime == "claude" else "claude"
    assert not (tmp_path / f".{other}").exists()
    # 復元時に表示される先頭40行より後ろも保存内容の検査対象。
    saved = (tmp_path / f".{runtime}/checkpoints/latest.md").read_text()
    restored = run_session_hook("session-resume.sh", runtime, tmp_path, source="compact")
    for content in (saved, restored):
        assert content.count("依頼") == 1
        assert "tool output" not in content and "reply" not in content


@pytest.mark.parametrize("runtime", ["claude", "codex"])
def test_session_backup_replaces_manual_checkpoint_without_transcript(tmp_path: Path, runtime: str) -> None:
    state = tmp_path / f".{runtime}"
    checkpoint = state / "checkpoints/latest.md"
    checkpoint.parent.mkdir(parents=True)
    checkpoint.write_text("manual checkpoint")
    for source in ("startup", "clear"):
        assert run_session_hook("session-resume.sh", runtime, tmp_path, source=source) == ""

    progress = state / "progress.md"
    progress.write_text("## 現在のタスク\n- [ ] compact progress marker\n")
    run_session_hook("pre-compact-backup.sh", runtime, tmp_path, trigger="manual")
    progress.unlink()
    output = run_session_hook("session-resume.sh", runtime, tmp_path, source="compact")
    assert "Pre-Compact Backup" in output and "compact progress marker" in output
    assert "manual checkpoint" not in output


def test_session_hooks_keep_linked_state_separate(tmp_path: Path) -> None:
    target = tmp_path / ".codex/checkpoints"
    target.mkdir(parents=True)
    (target / "latest.md").write_text("manual checkpoint")
    (tmp_path / ".claude").symlink_to(tmp_path / ".codex", target_is_directory=True)
    run_session_hook("pre-compact-backup.sh", "claude", tmp_path)
    assert (target / "latest.md").read_text() == "manual checkpoint"
    assert run_session_hook("session-resume.sh", "claude", tmp_path, source="resume") == ""


@pytest.mark.parametrize("cwd", ["", ".", None])
def test_session_hooks_ignore_invalid_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cwd: str | None,
) -> None:
    monkeypatch.chdir(tmp_path)
    if cwd is None:
        cwd = str(tmp_path / "missing")
    assert run_session_hook("pre-compact-backup.sh", "claude", cwd) == ""
    assert run_session_hook("session-resume.sh", "claude", cwd, source="compact") == ""
    assert not list(tmp_path.iterdir())
