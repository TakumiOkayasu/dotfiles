#!/usr/bin/env python3
from __future__ import annotations

import ast
import contextlib
import io
import json
import os
import runpy
import shutil
import stat
import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
GENERATED = ROOT / ".generated" / "ai-assets"
COMMANDS = ("ai-init-project", "ai-knowledge-keygen", "ai-qcd")
PROMPT = [[command] for command in COMMANDS] + [["git", "clean"]]
FORBIDDEN = [
    ["git", "commit"], ["git", "push"], ["git", "reset", "--hard"],
    ["git", "clean", "-f"], ["git", "clean", "-fd"],
    ["git", "clean", "-xfd"], ["git", "clean", "--force"],
    ["rm", "-rf"], ["sudo"], ["su"], ["doas"],
    ["docker", "system", "prune"], ["docker", "volume", "rm"], ["gh", "repo", "delete"],
]
INVOCATIONS = [
    [command, *args]
    for command in COMMANDS
    for args in ([], ["--help"], ["--unknown"])
] + [["ai-init-project", "--dry-run"], ["ai-qcd", "route"], ["ai-qcd", "record"]]


def safety_rules() -> str:
    return (GENERATED / "codex/rules/command-safety.rules").read_text(encoding="utf-8")


class TestApproval(unittest.TestCase):
    # CIの単体実行では直前に生成済み。pytestでは他の検査と生成結果を共有する。
    if __name__ != "__main__":
        import pytest

        pytestmark = pytest.mark.usefixtures("generate_install_time_ai_assets")

    def test_both_runtimes_install_the_same_non_executable_policy(self) -> None:
        expected = {"prompt": PROMPT, "forbidden": FORBIDDEN}
        for runtime in ("claude", "codex"):
            policy = GENERATED / runtime / "hooks/command-policy.json"
            self.assertEqual(expected, json.loads(policy.read_text()))
            self.assertEqual(0, policy.stat().st_mode & 0o111)

    def test_claude_requires_approval(self) -> None:
        # Keep all native file protections and broad Bash access.
        expected = json.loads((ROOT / "claude/settings.json").read_text())["permissions"]
        for key, prefixes in (("ask", PROMPT), ("deny", FORBIDDEN)):
            expected.setdefault(key, []).extend(f"Bash({' '.join(args)} *)" for args in prefixes)
        permissions = json.loads((GENERATED / "claude/settings.json").read_text())["permissions"]
        self.assertEqual(expected, permissions)
        self.assertIn("Bash", permissions["allow"])
        self.assertIn("Read(.env)", permissions["deny"])
        self.assertIn("Edit(.env)", permissions["deny"])

    def test_codex_template_and_rules(self) -> None:
        config = tomllib.loads((ROOT / "codex/config.toml.template").read_text())
        self.assertEqual("on-request", config.get("approval_policy"))
        self.assertEqual("user", config.get("approvals_reviewer"))
        rules = []
        for call in ast.parse(safety_rules()).body:
            if isinstance(call, ast.Expr) and isinstance(call.value, ast.Call):
                self.assertEqual("prefix_rule", call.value.func.id)
                rule = {kw.arg: ast.literal_eval(kw.value) for kw in call.value.keywords}
                rules.append((rule["pattern"], rule["decision"]))
        expected = [(prefix, "prompt") for prefix in PROMPT]
        expected += [(prefix, "forbidden") for prefix in FORBIDDEN]
        self.assertCountEqual(expected, rules)
        plugin = GENERATED / "plugins/dotfile-work-codex/rules/command-safety.rules"
        self.assertEqual(safety_rules(), plugin.read_text())

    @unittest.skipUnless(shutil.which("codex"), "Codex CLI unavailable")
    def test_codex_execpolicy(self) -> None:
        # The real parser must preserve prohibitions, prompt on all direct forms, and not broaden matches.
        with tempfile.TemporaryDirectory() as tmp:
            rules = Path(tmp) / "command-safety.rules"
            rules.write_text(safety_rules())
            cases = [(args, "prompt") for args in INVOCATIONS]
            cases += [(args, "forbidden") for args in FORBIDDEN]
            cases += [(["rm", "-rf", "fixture"], "forbidden"), (["sudo", "true"], "forbidden")]
            cases += [(["su", "someone"], "forbidden"), (["git", "clean"], "prompt"),
                      (["git", "clean", "-n"], "prompt"), (["git", "status"], None),
                      (["ai-qcd-helper"], None)]
            for args, expected in cases:
                with self.subTest(args=args):
                    result = subprocess.run(
                        ["codex", "execpolicy", "check", "--rules", str(rules), "--", *args],
                        text=True, capture_output=True, check=True,
                        env={**os.environ, "HOME": tmp, "CODEX_HOME": tmp},
                    )
                    self.assertEqual(expected, json.loads(result.stdout).get("decision"))


class TestKey(unittest.TestCase):
    def invoke(self, path: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(ROOT / "bin/ai-knowledge-keygen"), "--path", str(path)],
            text=True, capture_output=True,
        )

    def test_existing_key_unchanged(self) -> None:
        # Refusal must preserve both the existing key and its parent's mode.
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "existing"
            folder.mkdir()
            folder.chmod(0o755)
            key = folder / "fixture.key"
            key.write_text("fixture\n")
            result = self.invoke(key)
            self.assertEqual(1, result.returncode)
            self.assertIn("refusing to overwrite existing key", result.stderr)
            self.assertEqual("fixture\n", key.read_text())
            self.assertEqual(0o755, stat.S_IMODE(folder.stat().st_mode))

    def test_new_private_key(self) -> None:
        # Verify private permissions and format without logging the generated secret.
        with tempfile.TemporaryDirectory() as tmp:
            key = Path(tmp) / "private" / "fixture.key"
            installed = Path(tmp) / "ai-knowledge-keygen"
            installed.symlink_to(ROOT / "bin/ai-knowledge-keygen")
            result = subprocess.run(
                [str(installed), "--path", str(key)],
                text=True, capture_output=True,
            )
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertRegex(key.read_text(), r"^[0-9a-f]{64}\n$")
            self.assertNotIn(key.read_text().strip(), result.stdout + result.stderr)
            self.assertEqual(0o600, stat.S_IMODE(key.stat().st_mode))
            self.assertEqual(0o700, stat.S_IMODE(key.parent.stat().st_mode))

    def test_shared_directory_unchanged(self) -> None:
        # A writable shared directory is refused, not silently chmod'ed.
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "shared"
            folder.mkdir()
            folder.chmod(0o777)
            key = folder / "fixture.key"
            self.assertEqual(1, self.invoke(key).returncode)
            self.assertFalse(key.exists())
            self.assertEqual(0o777, stat.S_IMODE(folder.stat().st_mode))

    def test_native_windows_keygen_refused(self) -> None:
        # Unsupported native Windows must fail before touching the destination.
        main = runpy.run_path(str(ROOT / "bin/ai-knowledge-keygen"))["main"]
        path = Mock(side_effect=AssertionError("Path lookup before platform rejection"))
        with patch.dict(main.__globals__, {
            "os": SimpleNamespace(name="nt"),
            "parse_args": lambda: SimpleNamespace(path="fixture"),
            "Path": path,
        }), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(1, main())
        path.assert_not_called()

    def test_native_windows_read_refused(self) -> None:
        # Neither reader may read a key when POSIX permission checks are unavailable.
        for script, error_name in (("ai-knowledge-sync", "SyncError"), ("ai-knowledge-search", "SearchError")):
            with self.subTest(script=script):
                module = runpy.run_path(str(ROOT / "bin" / script))
                loader = module["load_redaction_key"]
                path = Mock()
                read_key = loader.__globals__["read_redaction_key"]
                with patch.dict(read_key.__globals__, {"os": SimpleNamespace(name="nt")}):
                    with self.assertRaises(module[error_name]):
                        loader(path)
                path.expanduser.assert_not_called()

    def test_readers_share_private_key_contract(self) -> None:
        # Both callers accept the same private fixture and reject unsafe or malformed keys.
        with tempfile.TemporaryDirectory() as tmp:
            key = Path(tmp) / "fixture.key"
            key.write_bytes(b"k" * 64 + b"\n")
            key.chmod(0o600)
            alias = Path(tmp) / "alias.key"
            alias.symlink_to(key)
            for script, error_name in (("ai-knowledge-sync", "SyncError"), ("ai-knowledge-search", "SearchError")):
                with self.subTest(script=script):
                    module = runpy.run_path(str(ROOT / "bin" / script))
                    loader, error = module["load_redaction_key"], module[error_name]
                    self.assertEqual(b"k" * 64, loader(key))
                    with self.assertRaisesRegex(error, "regular non-symlink"):
                        loader(alias)
                    key.chmod(0o644)
                    with self.assertRaisesRegex(error, "permissions must be 0600"):
                        loader(key)
                    key.chmod(0o600)
                    key.write_bytes(b"short")
                    with self.assertRaisesRegex(error, "at least 32 bytes"):
                        loader(key)
                    key.write_bytes(b"k" * 64 + b"\n")
                    with self.assertRaisesRegex(error, "redaction key not found"):
                        loader(Path(tmp) / "missing.key")

    def test_wsl_filesystem(self) -> None:
        # Check the nearest existing resolved parent before creation; deny other mounts and unavailable checks.
        module = runpy.run_path(str(ROOT / "common/lib/ai_knowledge_key.py"))
        check = module["require_wsl_key_filesystem"]
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp).resolve()
            path = folder / "not-created" / "fixture.key"
            with patch.dict(check.__globals__, {
                "sys": SimpleNamespace(platform="linux"),
                "os": SimpleNamespace(uname=lambda: SimpleNamespace(release="microsoft-standard-WSL2"), environ={}),
            }), patch.object(subprocess, "run") as findmnt:
                for fs in ("9p", "drvfs", "ntfs", ""):
                    findmnt.return_value = SimpleNamespace(stdout=fs+"\n")
                    with self.subTest(fs=fs), self.assertRaises(PermissionError):
                        check(path)
                findmnt.return_value = SimpleNamespace(stdout="ext4\n")
                check(path)
                self.assertEqual(str(folder), findmnt.call_args.args[0][-1])
                destination = folder / "target"
                destination.mkdir()
                link = folder / "link"
                link.symlink_to(destination, target_is_directory=True)
                check(link / "fixture.key")
                self.assertEqual(str(destination), findmnt.call_args.args[0][-1])
                for failure in (FileNotFoundError("findmnt"), subprocess.CalledProcessError(1, "findmnt")):
                    with self.subTest(failure=type(failure).__name__):
                        findmnt.side_effect = failure
                        with self.assertRaises(PermissionError):
                            check(path)
            self.assertFalse(path.parent.exists())

    def test_wsl_symlink_loop_refused(self) -> None:
        # An unresolvable path must be refused before probing its filesystem.
        module = runpy.run_path(str(ROOT / "common/lib/ai_knowledge_key.py"))
        check = module["require_wsl_key_filesystem"]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "loop"
            path.symlink_to(path)
            with patch.dict(check.__globals__, {
                "sys": SimpleNamespace(platform="linux"),
                "os": SimpleNamespace(uname=lambda: SimpleNamespace(release="microsoft-standard-WSL2"), environ={}),
            }), patch.object(subprocess, "run") as findmnt:
                with self.assertRaises(PermissionError):
                    check(path / "fixture.key")
                findmnt.assert_not_called()

    def test_non_wsl_needs_no_findmnt(self) -> None:
        # Linux/macOS without WSL must not require a Linux mount inspection command.
        check = runpy.run_path(str(ROOT / "common/lib/ai_knowledge_key.py"))["require_wsl_key_filesystem"]
        for platform in ("linux", "darwin"):
            with self.subTest(platform=platform), patch.dict(check.__globals__, {
                "sys": SimpleNamespace(platform=platform),
                "os": SimpleNamespace(uname=lambda: SimpleNamespace(release="ordinary-kernel"), environ={}),
            }), patch.object(subprocess, "run") as findmnt:
                check(Path("fixture.key"))
                findmnt.assert_not_called()

    def test_key_permissions_failure_precedes_secret_generation(self) -> None:
        # If permissions cannot be established and checked, no secret or partial key may remain.
        main = runpy.run_path(str(ROOT / "bin/ai-knowledge-keygen"))["main"]
        for failed_check in ("fchmod", "fstat"):
            with self.subTest(failed_check=failed_check), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "fixture.key"
                token_hex = Mock()
                failure = (Mock(side_effect=PermissionError("permission change refused"))
                           if failed_check == "fchmod" else Mock(return_value=SimpleNamespace(st_mode=0o644)))
                with patch.dict(main.__globals__, {
                    "parse_args": lambda: SimpleNamespace(path=str(path)),
                    "secrets": SimpleNamespace(token_hex=token_hex),
                }), patch.object(os, failed_check, failure), contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(1, main())
                token_hex.assert_not_called()
                self.assertFalse(path.exists())

    def test_wsl_guard_precedes_keygen_and_read(self) -> None:
        # A filesystem rejection must prevent creation and must stop both readers before I/O.
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "not-created" / "fixture.key"
            main = runpy.run_path(str(ROOT / "bin/ai-knowledge-keygen"))["main"]
            reject = Mock(side_effect=PermissionError("unsupported mount"))
            with patch.dict(main.__globals__, {
                "parse_args": lambda: SimpleNamespace(path=str(path)),
                "require_wsl_key_filesystem": reject,
            }), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(1, main())
            reject.assert_called_once_with(path)
            self.assertFalse(path.parent.exists())
            for script, error_name in (("ai-knowledge-sync", "SyncError"), ("ai-knowledge-search", "SearchError")):
                with self.subTest(script=script):
                    module = runpy.run_path(str(ROOT / "bin" / script))
                    loader = module["load_redaction_key"]
                    path_mock = Mock()
                    path_mock.expanduser.return_value = path_mock
                    reject = Mock(side_effect=PermissionError("unsupported mount"))
                    read_key = loader.__globals__["read_redaction_key"]
                    with patch.dict(read_key.__globals__, {"require_wsl_key_filesystem": reject}):
                        with self.assertRaises(module[error_name]):
                            loader(path_mock)
                    reject.assert_called_once_with(path_mock)
                    path_mock.read_bytes.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
