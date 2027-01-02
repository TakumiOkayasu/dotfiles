"""Dagger実験版のローカル契約テスト。Engineを必要としない。"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import verify_dagger as runner

ROOT = Path(__file__).resolve().parent


class SnapshotTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name) / "source with spaces"
        self.repo.mkdir()
        self.git("init", "--quiet")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.invalid")
        (self.repo / "tests").mkdir()
        shutil.copy2(ROOT / "verify_dagger.py", self.repo / "tests/verify_dagger.py")
        (self.repo / "tracked.txt").write_text("selected")
        self.git("add", ".")
        self.git("commit", "--quiet", "-m", "selected")
        self.commit = self.git("rev-parse", "HEAD")

    def git(self, *args: str) -> str:
        return subprocess.check_output(
            ["git", "-C", str(self.repo), *args], text=True,
            env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"},
        ).strip()

    def test_selected_commit_is_isolated_and_cleaned(self) -> None:
        (self.repo / "tracked.txt").write_text("new")
        self.git("commit", "-am", "new", "--quiet")
        (self.repo / "tracked.txt").write_text("dirty")
        (self.repo / ".env").write_text("dummy")
        (self.repo / "staged").write_text("dummy")
        self.git("add", "staged")
        before = self.git("status", "--porcelain")
        with runner.snapshot(self.repo, self.commit) as (commit, copy):
            self.assertEqual(commit, self.commit)
            self.assertEqual((copy / "tracked.txt").read_text(), "selected")
            self.assertFalse((copy / ".env").exists())
            self.assertFalse((copy / "staged").exists())
            self.assertEqual(subprocess.check_output(["git", "-C", str(copy), "remote"]), b"")
            self.assertEqual(subprocess.check_output(["git", "-C", str(copy), "rev-parse", "HEAD"], text=True).strip(), commit)
            self.assertEqual(subprocess.check_output(["git", "-C", str(copy), "rev-list", "--count", "HEAD"], text=True).strip(), "1")
        self.assertFalse(copy.exists())
        self.assertEqual(self.git("status", "--porcelain"), before)

    def test_committed_env_is_rejected_before_use(self) -> None:
        (self.repo / "tests/.env.local").write_text("dummy")
        self.git("add", "tests/.env.local")
        self.git("commit", "-m", "dummy", "--quiet")
        with self.assertRaisesRegex(ValueError, "environment file"):
            with runner.snapshot(self.repo, "HEAD"):
                self.fail("unexpected snapshot")

    def test_gate_and_local_engine_boundary(self) -> None:
        log = Path(self.temp.name) / "calls.log"
        gate = self.repo / "tests/test_compose_env.sh"
        gate.write_text('printf "gate\\n" >> "$PROBE_LOG"\nexit "${GATE_STATUS:-0}"\n')
        self.git("add", "tests/test_compose_env.sh")
        self.git("commit", "-m", "gate", "--quiet")
        bin_dir = Path(self.temp.name) / "bin"
        bin_dir.mkdir()
        dagger = bin_dir / "dagger"
        dagger.write_text(
            '#!/bin/sh\nset -eu\n'
            'test -z "${DAGGER_CLOUD_TOKEN-}"\n'
            'test -z "${DAGGER_ENGINE-}"\n'
            'test "$DAGGER_LEAVE_OLD_ENGINE" = true\n'
            'test -z "${OTEL_EXPORTER_OTLP_ENDPOINT-}"\n'
            'test "$1 $2 $3" = "api with-session --engine=image+kiri://?container=dotfiles-dagger-experiment-v1-0-0&volume=dotfiles-dagger-experiment-v1-0-0-cache&cleanup=false"\n' 
            'printf "dagger\\n" >> "$PROBE_LOG"\n'
        )
        dagger.chmod(0o755)
        env = {"PATH": str(bin_dir) + os.pathsep + os.environ["PATH"],
               "PROBE_LOG": str(log), "DAGGER_CLOUD_TOKEN": "dummy", "DAGGER_ENGINE": "cloud",
               "DAGGER_LEAVE_OLD_ENGINE": "false", "OTEL_EXPORTER_OTLP_ENDPOINT": "dummy"}
        with patch.dict(os.environ, {**env, "GATE_STATUS": "17"}):
            self.assertEqual(runner.verify(self.repo, "HEAD", "image+kiri://"), 1)
        self.assertEqual(log.read_text().splitlines(), ["gate"])
        log.unlink()
        with patch.dict(os.environ, env):
            self.assertEqual(runner.verify(self.repo, "HEAD", "image+kiri://"), 0)
            with self.assertRaises(ValueError):
                runner.verify(self.repo, "HEAD", "cloud")
        self.assertEqual(log.read_text().splitlines(), ["gate", "dagger"])

    def test_modified_or_invalid_runner_cannot_be_used(self) -> None:
        with self.assertRaises(subprocess.CalledProcessError):
            with runner.snapshot(self.repo, "missing"):
                self.fail("unexpected snapshot")
        (self.repo / "tests/verify_dagger.py").write_text("modified")
        with self.assertRaisesRegex(ValueError, "matching revision"):
            with runner.snapshot(self.repo, "HEAD"):
                self.fail("unexpected snapshot")


class PipelineTests(unittest.IsolatedAsyncioTestCase):
    async def test_independent_failures_are_not_swallowed(self) -> None:
        events = []

        class Container:
            def __init__(self, target):
                self.target = target

            async def sync(self):
                events.append(("build", self.target))
                if self.target == "lint":
                    raise RuntimeError("build failed")

            def with_env_variable(self, name, value):
                events.append(("nonce", name, value))
                return self

            def with_exec(self, args, **kwargs):
                events.append(("exec", self.target, tuple(args), kwargs))
                return self

            async def stdout(self):
                if self.target == "claude-hooks":
                    raise RuntimeError("execution failed")
                return "ran"

        reports = []
        def build(group):
            return Container(group.target)
        ok = await runner.run_groups(runner.GROUPS, build, reports.append)
        self.assertFalse(ok)
        self.assertTrue(any("FAIL: hooks-test" in message for message in reports))
        self.assertTrue(any("SKIP: shell-lint-test" in message for message in reports))
        self.assertTrue(any("PASS: Installer regressions" in message for message in reports))
        self.assertTrue(any("PASS: Generated assets" in message for message in reports))
        self.assertIn("Failed checks: Build lint, hooks-test", reports)
        self.assertIn("Skipped checks: shell-lint-test", reports)
        executed = [x for x in events if x[0] == "exec"]
        self.assertEqual(len(executed), 5)
        self.assertTrue(all(x[3]["disable_dagger_in_dagger"] for x in executed))
        self.assertTrue(any(x[2] == ("bash", "tests/verify-generated-assets.sh") and not x[3]["use_entrypoint"] for x in executed))
        self.assertTrue(any(x[1] == "" and x[3]["use_entrypoint"] for x in executed))

    async def test_single_failure_fails_overall(self) -> None:
        for failure in ("build", "execute"):
            with self.subTest(failure=failure):
                class Container:
                    async def sync(self):
                        if failure == "build":
                            raise RuntimeError("failed")
                    def with_env_variable(self, name, value): return self
                    def with_exec(self, args, **kwargs): return self
                    async def stdout(self):
                        if failure == "execute":
                            raise RuntimeError("failed")
                        return "ran"
                self.assertFalse(await runner.run_groups(
                    (runner.GROUPS[0],), lambda group: Container(), lambda line: None,
                ))

    async def test_each_verification_has_fresh_exec_cache_key(self) -> None:
        nonces = []
        class Container:
            async def sync(self): pass
            def with_env_variable(self, name, value):
                nonces.append(value)
                return self
            def with_exec(self, args, **kwargs): return self
            async def stdout(self): return "ran"
        for _ in range(2):
            self.assertTrue(await runner.run_groups(runner.GROUPS, lambda group: Container(), lambda line: None))
        self.assertEqual(len(nonces), 12)
        self.assertNotEqual(set(nonces[:6]), set(nonces[6:]))
        self.assertTrue(set(nonces[:6]).isdisjoint(nonces[6:]))

    def test_scope_matches_existing_runner(self) -> None:
        import re
        baseline = (ROOT / "verify-local.sh").read_text()
        services = set(re.search(r"for service in (.+); do", baseline)[1].split())
        self.assertEqual({g.checks[0].name for g in runner.GROUPS if g.target}, services)
        compose = (ROOT / "compose.yml").read_text()
        for group in runner.GROUPS:
            if group.target:
                self.assertIn(f"  {group.checks[0].name}:\n    build:\n      <<: *build\n      target: {group.target}\n", compose)
                self.assertEqual(group.dockerfile, "tests/Dockerfile")
        installer = [g for g in runner.GROUPS if not g.target]
        self.assertEqual(len(installer), 1)
        self.assertEqual(installer[0].dockerfile, "tests/Dockerfile.install")
        self.assertEqual(next(c for c in installer[0].checks if c.name == "Installer regressions").command, ())
        self.assertEqual({c.name for c in installer[0].checks}, {"Generated assets", "Installer regressions"})

    def test_env_patterns_include_root_and_nested(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / ".dockerignore"
            p.write_text("**/.env\n**/.env.*\n")
            self.assertTrue({".env", ".env.*", "**/.env", "**/.env.*"} <= set(runner.excluded(p)))
            p.write_text("!.env\n")
            with self.assertRaises(ValueError):
                runner.excluded(p)

if __name__ == "__main__":
    unittest.main()
