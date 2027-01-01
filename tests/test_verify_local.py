"""Contracts for the opt-in, commit-specific local CI runner."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / "tests/verify-local.sh"


def git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True,
        env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"},
    )
    return result.stdout.strip()


@pytest.fixture
def project(tmp_path: Path) -> tuple[Path, Path, str]:
    repo = tmp_path / "source with spaces"
    repo.mkdir()
    git(repo, "init", "--quiet")
    git(repo, "config", "user.name", "Local CI Test")
    git(repo, "config", "user.email", "local-ci@example.invalid")
    tests = repo / "tests"
    tests.mkdir()
    shutil.copy2(RUNNER, tests / RUNNER.name)
    (repo / "tracked.txt").write_text("committed\n")
    (tests / "verify-generated-assets.sh").write_text("#!/bin/bash\n")
    (tests / "test_compose_env.sh").write_text(
        '#!/bin/bash\nprintf "probe:%s\\n" "$(git rev-parse HEAD)" >> "$PROBE_LOG"\n'
        'exit "${PROBE_STATUS:-0}"\n'
    )
    compose = tests / "compose.sh"
    compose.write_text(r'''#!/bin/bash
set -eu
printf '%s\t%s\t%s\t%s\n' "$COMPOSE_PROJECT_NAME" "$(git rev-parse HEAD)" "$(cat tracked.txt)" "$*" >> "$PROBE_LOG"
test ! -e untracked.env && test ! -e staged.txt
test -z "$(git remote)"
git log -1 --oneline >/dev/null
case "$*" in
    *"down --rmi local"*) exit "${CLEANUP_STATUS:-0}" ;;
    *"build install-test"*) exit "${BUILD_STATUS:-0}" ;;
    *"${FAILED_SERVICE:-never-match}"*) exit 17 ;;
esac
''')
    compose.chmod(0o755)
    git(repo, "add", ".")
    git(repo, "commit", "--quiet", "-m", "baseline")
    commit = git(repo, "rev-parse", "HEAD")
    (repo / "tracked.txt").write_text("uncommitted\n")
    (repo / "staged.txt").write_text("staged\n")
    git(repo, "add", "staged.txt")
    (repo / "untracked.env").write_text("dummy\n")
    return repo, tmp_path / "calls.log", commit


def invoke(project: tuple[Path, Path, str], **extra: str) -> subprocess.CompletedProcess[str]:
    repo, log, commit = project
    return subprocess.run(
        ["bash", str(repo / "tests/verify-local.sh"), commit],
        cwd=repo.parent, capture_output=True, text=True, check=False, timeout=30,
        env={**os.environ, "PROBE_LOG": str(log), "COMPOSE_PROJECT_NAME": "external-project", **extra},
    )


def test_checks_only_selected_commit_and_uses_scoped_project(project: tuple[Path, Path, str]) -> None:
    repo, log, commit = project
    before = git(repo, "status", "--porcelain")
    result = invoke(project)
    assert result.returncode == 0, result.stdout + result.stderr
    rows = log.read_text().splitlines()
    assert rows[0] == f"probe:{commit}"
    calls = [line.split("\t") for line in rows[1:]]
    assert {row[1] for row in calls} == {commit}
    assert {row[2] for row in calls} == {"committed"}
    assert len({row[0] for row in calls}) == 1
    assert calls[0][0].startswith("dotfiles-verify-")
    assert calls[0][0] != "external-project"
    assert [row[3] for row in calls] == [
        "run -T --build --rm hooks-test",
        "run -T --build --rm codex-hooks-test",
        "run -T --build --rm bin-test",
        "run -T --build --rm shell-lint-test",
        "build install-test",
        "run -T --rm --entrypoint bash install-test tests/verify-generated-assets.sh",
        "run -T --rm install-test",
        f"-p {calls[0][0]} down --rmi local",
    ]
    assert "Windows PowerShell" in result.stdout
    assert git(repo, "status", "--porcelain") == before
    assert (repo / "untracked.env").read_text() == "dummy\n"


def test_explicit_old_commit_not_current_head(project: tuple[Path, Path, str]) -> None:
    repo, log, commit = project
    git(repo, "commit", "--quiet", "-m", "new HEAD")
    assert git(repo, "rev-parse", "HEAD") != commit
    result = invoke(project)
    assert result.returncode == 0, result.stdout + result.stderr
    assert log.read_text().splitlines()[0] == f"probe:{commit}"


def test_shallow_checkout_can_be_verified(
    project: tuple[Path, Path, str], tmp_path: Path,
) -> None:
    repo, _, commit = project
    (repo / "safe.txt").write_text("second commit\n")
    git(repo, "add", "safe.txt")
    git(repo, "commit", "--quiet", "-m", "new HEAD", "--only", "--", "safe.txt")
    head = git(repo, "rev-parse", "HEAD")
    assert head != commit
    shallow = tmp_path / "shallow"
    git(tmp_path, "clone", "--quiet", "--depth=1", repo.as_uri(), str(shallow))
    assert git(shallow, "rev-parse", "--is-shallow-repository") == "true"
    result = invoke((shallow, tmp_path / "shallow.log", head))
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(
    ("failed", "expected_count"),
    [("generate-ai-assets.py", 1), ("test_ai_qcd.py", 8), ("diff", 8), ("none", 8)],
)
def test_generated_assets_gate_and_collect_failures(
    tmp_path: Path, failed: str, expected_count: int,
) -> None:
    commands = tmp_path / "bin"
    commands.mkdir()
    log = tmp_path / "log"
    for name in ("python3", "git"):
        command = commands / name
        command.write_text(
            '#!/bin/bash\nprintf "%s\\n" "$*" >> "$PROBE_LOG"\n'
            'case "$*" in *"$FAILED"*) exit 5 ;; esac\n'
        )
        command.chmod(0o755)
    result = subprocess.run(
        ["bash", str(ROOT / "tests/verify-generated-assets.sh")],
        cwd=tmp_path, capture_output=True, text=True, check=False, timeout=10,
        env={**os.environ, "PATH": f"{commands}:{os.environ['PATH']}",
             "PROBE_LOG": str(log), "FAILED": failed},
    )
    calls = log.read_text().splitlines()
    assert len(calls) == expected_count
    assert calls[0] == "scripts/generate-ai-assets.py --repo ."
    if expected_count > 1:
        assert calls[-1] == "diff --exit-code"
    assert (result.returncode == 0) == (failed == "none")



@pytest.mark.parametrize(
    ("env", "expected_present", "expected_absent"),
    [
        ({"FAILED_SERVICE": "hooks-test"}, "run -T --rm install-test", None),
        ({"BUILD_STATUS": "7"}, "build install-test", "run -T --rm install-test"),
        ({"PROBE_STATUS": "42"}, "probe:", "run -T"),
        ({"CLEANUP_STATUS": "6"}, "down --rmi local", None),
    ],
)
def test_failures_remain_failures_and_independent_checks_continue(
    project: tuple[Path, Path, str], env: dict[str, str], expected_present: str, expected_absent: str | None,
) -> None:
    result = invoke(project, **env)
    assert result.returncode != 0, result.stdout + result.stderr
    content = project[1].read_text()
    assert expected_present in content
    if expected_absent:
        assert expected_absent not in content
    if "PROBE_STATUS" not in env:
        assert "down --rmi local" in content


def test_modified_runner_is_not_used_to_verify_commit(
    project: tuple[Path, Path, str],
) -> None:
    repo, log, _ = project
    with (repo / "tests/verify-local.sh").open("a") as file:
        file.write("\n# Uncommitted runner change\n")
    result = invoke(project)
    assert result.returncode != 0
    assert not log.exists()


def test_invalid_ref_cannot_run_checks(project: tuple[Path, Path, str]) -> None:
    repo, log, _ = project
    result = subprocess.run(
        ["bash", str(repo / "tests/verify-local.sh"), "not-a-real-ref"],
        cwd=repo, capture_output=True, text=True, check=False, timeout=10,
        env={**os.environ, "PROBE_LOG": str(log)},
    )
    assert result.returncode != 0
    assert not log.exists()


def test_local_and_github_checks_have_the_same_scope() -> None:
    workflow = (ROOT / ".github/workflows/verify.yml").read_text()
    runner = RUNNER.read_text()
    generated = (ROOT / "tests/verify-generated-assets.sh").read_text()
    task = tomllib.loads((ROOT / "mise.toml").read_text())["tasks"]["verify:local"]
    assert task["run"] == "bash tests/verify-local.sh"
    pattern = r"python3 (tests/test_[a-z_]+\.py)"
    assert set(re.findall(pattern, generated)) == set(re.findall(pattern, workflow))
    assert "python3 scripts/generate-ai-assets.py --repo ." in generated
    assert "git diff --exit-code" in generated
    assert "bash tests/test_compose_env.sh" in runner
    services = set(re.findall(r"compose\.sh run --build --rm ([a-z-]+-test)", workflow))
    declared = re.search(r"for service in (.+); do", runner)
    assert declared is not None
    assert set(declared[1].split()) == services
    entrypoint = next(
        line.removeprefix("ENTRYPOINT ")
        for line in (ROOT / "tests/Dockerfile.install").read_text().splitlines()
        if line.startswith("ENTRYPOINT ")
    )
    tests = set(json.loads(entrypoint))
    split = re.search(r"suites=\((.+)\)", workflow)
    assert split is not None
    assert set(split[1].split()) <= tests
    assert "tests/test_verify_local.py" in tests
