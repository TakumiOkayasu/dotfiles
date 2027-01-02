"""指定コミットをローカルDagger Engineで検証する試験用runner。"""
from __future__ import annotations

import argparse
import asyncio
import os
import subprocess
import sys
import tempfile
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Iterator

if TYPE_CHECKING:
    from dagger_clients.core import Container


@dataclass(frozen=True)
class Check:
    name: str
    command: tuple[str, ...] = ()


@dataclass(frozen=True)
class Group:
    dockerfile: str
    target: str
    checks: tuple[Check, ...]


GROUPS = (
    Group("tests/Dockerfile", "claude-hooks", (Check("hooks-test"),)),
    Group("tests/Dockerfile", "codex-hooks", (Check("codex-hooks-test"),)),
    Group("tests/Dockerfile", "cli", (Check("bin-test"),)),
    Group("tests/Dockerfile", "lint", (Check("shell-lint-test"),)),
    Group("tests/Dockerfile.install", "", (
        Check("Generated assets", ("bash", "tests/verify-generated-assets.sh")),
        Check("Installer regressions"),
    )),
)


def git_environment() -> dict[str, str]:
    keys = subprocess.check_output(
        ["git", "rev-parse", "--local-env-vars"], text=True,
    ).splitlines()
    env = {k: v for k, v in os.environ.items() if k not in keys and not k.startswith("GIT_CONFIG_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    return env


def git(repo: Path, *args: str, env: dict[str, str]) -> str:
    return subprocess.check_output(
        ["git", "-C", str(repo), *args], text=True, env=env,
    ).strip()


def is_env_file(path: str) -> bool:
    name = Path(path).name
    return name == ".env" or name.startswith(".env.")


@contextmanager
def snapshot(repo: Path, revision: str) -> Iterator[tuple[str, Path]]:
    env = git_environment()
    commit = git(repo, "rev-parse", "--verify", "--end-of-options", revision + "^{commit}", env=env)
    blob = git(repo, "rev-parse", "--verify", commit + ":tests/verify_dagger.py", env=env)
    if git(repo, "hash-object", "tests/verify_dagger.py", env=env) != blob:
        raise ValueError("commit the Dagger runner or use the matching revision")
    # 追跡済み環境ファイルや過去のGitオブジェクトもEngineへ送らない。
    paths = git(repo, "ls-tree", "-r", "-z", "--name-only", commit, env=env).split("\0")
    if any(is_env_file(path) for path in paths):
        raise ValueError("tracked environment file in selected commit")
    with tempfile.TemporaryDirectory(prefix="dotfiles-dagger-") as work:
        copy = Path(work) / "repo"
        copy.mkdir()
        git(copy, "init", "--quiet", "--template=", env=env)
        git(copy, "fetch", "--quiet", "--depth=1", "--update-shallow", "--no-tags",
            "--no-recurse-submodules", "--", str(repo), commit, env=env)
        git(copy, "checkout", "--quiet", "--detach", commit, env=env)
        yield commit, copy


def excluded(path: Path) -> list[str]:
    patterns = [line.strip().rstrip("/") for line in path.read_text().splitlines()
                if line.strip() and not line.lstrip().startswith("#")]
    if any(pattern.startswith("!") or not pattern for pattern in patterns):
        raise ValueError("unsupported .dockerignore pattern")
    return list(dict.fromkeys([*patterns, ".env", ".env.*", "**/.env", "**/.env.*"]))


async def run_groups(
    groups: tuple[Group, ...], build: Callable[[Group], Container], report: Callable[[str], None],
) -> bool:
    nonce = uuid.uuid4().hex
    failed: list[str] = []
    skipped: list[str] = []

    async def run_check(image: Container, check: Check) -> bool:
        try:
            # ビルドキャッシュは再利用し、検査の実行結果は再利用しない。
            result = image.with_env_variable("DOTFILES_VERIFY_NONCE", nonce).with_exec(
                list(check.command), use_entrypoint=not check.command,
                disable_dagger_in_dagger=True,
            )
            report(await result.stdout())
        except Exception as error:
            failed.append(check.name)
            report(f"FAIL: {check.name}: {error}")
            return False
        report(f"PASS: {check.name}")
        return True

    async def run_group(group: Group) -> bool:
        try:
            image = build(group)
            await image.sync()
        except Exception as error:
            label = f"Build {group.target or group.dockerfile}"
            failed.append(label)
            report(f"FAIL: {label}: {error}")
            for check in group.checks:
                skipped.append(check.name)
                report(f"SKIP: {check.name} (build failed)")
            return False
        return all(await asyncio.gather(*(run_check(image, check) for check in group.checks)))

    passed = all(await asyncio.gather(*(run_group(group) for group in groups)))
    if failed:
        report("Failed checks: " + ", ".join(sorted(failed)))
    if skipped:
        report("Skipped checks: " + ", ".join(sorted(skipped)))
    return passed


async def run_dagger(copy: Path) -> int:
    import dagger
    from dagger_clients.core import BuildArg, core

    patterns = excluded(copy / ".dockerignore")
    async with dagger.connection():
        # 実入力には書き込まず、別の一時領域のダミーだけで転送境界を確認する。
        with tempfile.TemporaryDirectory(prefix="dotfiles-dagger-probe-") as work:
            probe_path = Path(work)
            nested = probe_path / "nested" / "deep"
            nested.mkdir(parents=True)
            for folder in (probe_path, nested):
                (folder / "marker.txt").write_text("dummy")
                for name in (".env", ".env.local"):
                    (folder / name).write_text("DOTFILES_PROBE_DAGGER=dummy\n")
            probe = core().host().directory(work, exclude=patterns)
            for folder in (probe, probe.directory("nested/deep")):
                entries = await folder.entries()
                if "marker.txt" not in entries or any(is_env_file(name) for name in entries):
                    raise ValueError("Dagger environment isolation probe failed")
        source = core().host().directory(str(copy), exclude=patterns)
        for folder in (source, source.directory("tests")):
            if any(is_env_file(name) for name in await folder.entries()):
                raise ValueError("Dagger input contains an environment file")
        print("PASS: Dagger environment isolation", flush=True)
        version = (copy / ".python-version").read_text().strip()
        def build(group: Group) -> Container:
            return source.docker_build(
                dockerfile=group.dockerfile,
                target=group.target,
                build_args=[BuildArg(name="DOTFILES_PYTHON_VERSION", value=version)],
            )
        return 0 if await run_groups(GROUPS, build, lambda line: print(line, flush=True)) else 1


def local_engine(value: str) -> str:
    if value not in ("image+docker://", "image+kiri://"):
        raise ValueError("choose only a local Docker or Kiri engine")
    # 通常利用しているEngine/volumeに接続せず、旧版のEngineも消さない。
    return value + ("?container=dotfiles-dagger-experiment-v1-0-1"
                    "&volume=dotfiles-dagger-experiment-v1-0-1-cache&cleanup=false")


def verify(repo: Path, revision: str, engine: str) -> int:
    engine = local_engine(engine)
    with snapshot(repo, revision) as (commit, copy):
        print(f"Verifying commit: {commit}", flush=True)
        print("Windows PowerShell: GitHub Actions only (not checked locally)", flush=True)
        env = git_environment()
        # 既存Composeの隔離検査が失敗した場合は、Daggerを起動しない。
        gate = subprocess.run(["bash", "tests/test_compose_env.sh"], cwd=copy, env=env)
        if gate.returncode:
            print("FAIL: Compose environment isolation; SKIP: Dagger", file=sys.stderr)
            return 1
        env = {k: v for k, v in env.items() if not k.startswith(("DAGGER_", "_EXPERIMENTAL_DAGGER_", "OTEL_"))}
        with tempfile.TemporaryDirectory(prefix="dotfiles-dagger-config-") as config:
            env["XDG_CONFIG_HOME"] = config
            env["DAGGER_LEAVE_OLD_ENGINE"] = "true"
            # CI・実機のCloud認証や外部Engineの設定を引き継がない。
            return subprocess.run(
                ["dagger", "api", "with-session", f"--engine={engine}", "--",
                 sys.executable, str(copy / "tests/verify_dagger.py"), "--session", str(copy)],
                cwd=copy, env=env,
            ).returncode


def main() -> int:
    if len(sys.argv) == 3 and sys.argv[1] == "--session":
        if not (os.environ.get("DAGGER_SESSION_PORT") and os.environ.get("DAGGER_SESSION_TOKEN")):
            raise ValueError("missing Dagger session")
        return asyncio.run(run_dagger(Path(sys.argv[2])))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("revision", nargs="?", default="HEAD")
    parser.add_argument("--engine", default=os.environ.get("DOTFILES_DAGGER_ENGINE", "image+docker://"))
    args = parser.parse_args()
    return verify(Path(__file__).resolve().parents[1], args.revision, args.engine)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, subprocess.CalledProcessError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        raise SystemExit(1)
