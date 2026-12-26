#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "bin" / "ai-knowledge-sync"
PROJECT_REF_RE = re.compile(r"^[0-9a-f]{20}$")
FILE_REF_RE = re.compile(r"^[0-9a-f]{20}\.(?:md|txt|json|jsonl|toml|yaml|yml)$")
HIGH_ENTROPY_ALIAS = "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789_-aBcDeFgHiJ"


def run(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        [*args],
        text=True,
        capture_output=True,
        check=False, timeout=15,
    )
    if check and result.returncode != 0:
        raise AssertionError(
            f"command failed ({result.returncode}): {' '.join(args)}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


def git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return run("git", "-C", str(repo), *args)


def init_repo(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q")
    git(path, "config", "user.email", "test@example.com")
    git(path, "config", "user.name", "Test")
    (path / "README.md").write_text("test\n", encoding="utf-8")
    git(path, "add", "--", "README.md")
    git(path, "commit", "-q", "-m", "initial")


def write_manifest(
    project: Path,
    project_id: str,
    *,
    enabled: bool,
    include_inbox: bool = False,
    owner: str = "dotfile-work",
) -> None:
    ai = project / ".ai"
    (ai / "state").mkdir(parents=True, exist_ok=True)
    (ai / "inbox").mkdir(parents=True, exist_ok=True)
    (ai / "knowledge").mkdir(parents=True, exist_ok=True)
    (ai / "manifest.toml").write_text(
        "\n".join(
            [
                "schema_version = 1",
                f'owner = "{owner}"',
                f'project_id = "{project_id}"',
                "",
                "[export]",
                f"enabled = {'true' if enabled else 'false'}",
                f"include_inbox = {'true' if include_inbox else 'false'}",
                "",
            ]
        ),
        encoding="utf-8",
    )


def make_project(
    root: Path,
    name: str,
    project_id: str,
    *,
    include_inbox: bool = False,
    owner: str = "dotfile-work",
) -> Path:
    project = root / name
    init_repo(project)
    write_manifest(
        project,
        project_id,
        enabled=True,
        include_inbox=include_inbox,
        owner=owner,
    )
    (project / ".ai" / "knowledge" / "finding.md").write_text(
        f"# {name}\n\nReusable finding.\n", encoding="utf-8"
    )
    (project / ".ai" / "inbox" / "candidate.md").write_text(
        f"# {name} candidate\n\nUnverified finding.\n", encoding="utf-8"
    )
    return project


def make_key(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("k" * 64 + "\n", encoding="utf-8")
    if os.name == "posix":
        path.chmod(0o600)


def sync(
    source: Path,
    repository: Path,
    key: Path,
    *extra: str,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    return run(
        str(SCRIPT),
        "--source-root",
        str(source),
        "--repository",
        str(repository),
        "--redaction-key-file",
        str(key),
        "--no-push", *extra,
        check=check,
    )


def index(repository: Path) -> dict[str, object]:
    return json.loads((repository / "index.json").read_text(encoding="utf-8"))


def exported_files(repository: Path) -> list[Path]:
    return sorted(path for path in (repository / "projects").rglob("*") if path.is_file())


class TestKnowledgeSync(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.source = self.root / "prog"
        self.source.mkdir()
        self.alias = self.root / HIGH_ENTROPY_ALIAS
        self.alias.symlink_to(self.source, target_is_directory=True)
        self.key = self.root / "config/redaction.key"
        make_key(self.key)
        self.project = make_project(self.source, "project-a", "github.com/example/project-a")
        self.repository = self.source / "ai-knowledge-private"
        init_repo(self.repository)

    def assert_unchanged(self, head: str) -> None:
        self.assertEqual(git(self.repository, "rev-parse", "HEAD").stdout, head)
        self.assertEqual(git(self.repository, "status", "--porcelain").stdout, "")

    def test_only_managed_siblings_are_exported_and_opt_out_removes_their_files(self) -> None:
        source, repository = self.source, self.repository
        # The collector itself must remain excluded even when it has a managed manifest.
        write_manifest(repository, "local/collector", enabled=True)
        git(repository, "add", "-f", "--", ".ai/manifest.toml")
        git(repository, "commit", "-q", "-m", "managed collector")
        project_b = make_project(source, "project-b", "github.com/example/project-b", include_inbox=True)
        make_project(source, "foreign-ai", "github.com/example/foreign-ai", owner="another-tool")
        make_project(source / "group", "nested-project", "github.com/example/nested")
        self.write_finding()
        for name in (".claude", ".codex", "claude_tmp", "codex_tmp"):
            runtime = self.project / name
            runtime.mkdir()
            (runtime / "local.md").write_text("local runtime note")

        first = sync(self.alias, repository, self.key)
        self.assertIn("projects exported: 2", first.stdout)
        self.assertIn("committed: yes", first.stdout)
        data = index(repository)
        projects = data["projects"]
        self.assertEqual(set(data), {"schema_version", "projects"})
        self.assertEqual(data["schema_version"], 2)
        self.assertEqual(len(projects), 2)
        for item in projects:
            self.assertEqual(set(item), {"path", "project_ref"})
            self.assertRegex(item["project_ref"], PROJECT_REF_RE)
            self.assertEqual(item["path"], f"projects/{item['project_ref']}")
        self.assert_sanitized_export()
        head = git(repository, "rev-parse", "HEAD").stdout
        second = sync(self.alias, repository, self.key)
        self.assertIn("committed: no", second.stdout)
        self.assert_unchanged(head)

        previous_paths = {item["path"] for item in projects}
        write_manifest(project_b, "github.com/example/project-b", enabled=False, include_inbox=True)
        preview = sync(self.alias, repository, self.key, "--dry-run")
        self.assertIn("would prune:", preview.stdout)
        self.assert_unchanged(head)
        sync(self.alias, repository, self.key)
        remaining, = index(repository)["projects"]
        removed, = previous_paths - {remaining["path"]}
        self.assertFalse((repository / removed).exists())
        kept, = exported_files(repository)
        self.assertIn("Sanitized reusable finding", kept.read_text())

    def write_finding(self) -> None:
        project_a, source_alias = self.project, self.alias
        (project_a / ".ai" / "knowledge" / "finding.md").write_text(
            "\n".join(
                [
                    "# Sanitized reusable finding",
                    "",
                    "Customer {{private:customer:Acme Corporation}} hit a reusable lock pattern.",
                    "Ticket {{redact:INC-12345}} supplied the original evidence.",
                    f"Local path: {source_alias / project_a.name}/src/Worker.php",
                    "Project metadata: github.com/example/project-a",
                    "",
                ]
            ),
            encoding="utf-8",
        )
        # State is local durable state, not an export source. Secrets here must not be copied.
        (project_a / ".ai" / "state" / "qcd-observations.jsonl").write_text(
            '{"token":"state-only-secret-value"}\n', encoding="utf-8"
        )

    def assert_sanitized_export(self) -> None:
        files = exported_files(self.repository)
        self.assertCountEqual([p.parent.name for p in files], ["inbox", "knowledge", "knowledge"])
        for path in files:
            self.assertRegex(path.name, FILE_REF_RE)
            self.assertRegex(path.relative_to(self.repository).as_posix(), r"^projects/[0-9a-f]{20}/(knowledge|inbox)/[^/]+$")
        corpus = "\n".join(path.read_text(encoding="utf-8") for path in files)
        for excluded in ("Acme Corporation", "INC-12345", "github.com/example/project-a",
                         str(self.project), str(self.alias / self.project.name), "state-only-secret-value"):
            self.assertNotIn(excluded, corpus)
        self.assertRegex(corpus, r"Customer <customer:[0-9a-f]{12}>")
        self.assertIn("<redacted>", corpus)
        self.assertIn("$PROJECT/src/Worker.php", corpus)
        self.assertRegex(corpus, r"<project:[0-9a-f]{20}>")

    def test_rejected_content_never_changes_the_export(self) -> None:
        sync(self.alias, self.repository, self.key)
        head = git(self.repository, "rev-parse", "HEAD").stdout
        path = self.project / ".ai/knowledge/rejected.md"
        alias = self.alias / self.project.name
        token = "ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ1234567890"
        entropy = "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789_+/=aBcDeFgHiJ"
        # Inspect raw markers and suffixes even when a known root can be pseudonymized.
        for example, content, message in (
            ("assignment", "password=super-secret-value-123", "credential assignment detected"),
            ("path", f"Local path: {alias}/{token}", "GitHub token detected"),
            ("entropy", f"Standalone value: {entropy}", "high-entropy token detected"),
            ("suffix", f"Path: {alias}/notes/{HIGH_ENTROPY_ALIAS}", "high-entropy token detected"),
            ("malformed", "{{private:customer}}", "malformed redaction marker"),
            ("private", "{{private:customer:" + token + "}}", "GitHub token detected"),
            ("redact", "{{redact:" + token + "}}", "GitHub token detected"),
            ("redact-entropy", "{{redact:" + entropy + "}}", "high-entropy token detected"),
        ):
            with self.subTest(example=example):
                path.write_text(content + "\n")
                result = sync(self.alias, self.repository, self.key, check=False)
                self.assertEqual(result.returncode, 1)
                self.assertIn(message, result.stderr)
                self.assertNotIn(content, result.stderr + result.stdout)
                self.assert_unchanged(head)

    def test_duplicate_identifiers_leave_the_last_export_intact(self) -> None:
        sync(self.alias, self.repository, self.key)
        head = git(self.repository, "rev-parse", "HEAD").stdout
        make_project(self.source, "duplicate", "github.com/example/project-a")
        result = sync(self.alias, self.repository, self.key, check=False)
        self.assertEqual(result.returncode, 1)
        self.assertIn("duplicate project_id", result.stderr)
        self.assert_unchanged(head)

    def test_legacy_index_must_be_rebuilt(self) -> None:
        legacy = self.repository
        (legacy / "index.json").write_text(json.dumps({
            "schema_version": 1,
            "projects": [{"project_id": "github.com/example/leaked-name", "path": "projects/leaked-name--123"}],
        }))
        git(legacy, "add", "--", "index.json")
        git(legacy, "commit", "-q", "-m", "legacy")
        head = git(legacy, "rev-parse", "HEAD").stdout
        result = sync(self.alias, legacy, self.key, check=False)
        self.assertEqual(result.returncode, 1)
        self.assertIn("legacy knowledge index schema 1", result.stderr)
        self.assert_unchanged(head)

    def test_missing_or_weak_keys_prevent_export(self) -> None:
        head = git(self.repository, "rev-parse", "HEAD").stdout
        weak = self.root / "weak.key"
        weak.write_text("too-short\n")
        weak.chmod(0o600)
        for key, message in ((weak, "at least 32 bytes"), (self.root / "missing.key", "redaction key not found")):
            with self.subTest(key=key.name):
                result = sync(self.alias, self.repository, key, check=False)
                self.assertEqual(result.returncode, 1)
                self.assertIn(message, result.stderr)
                self.assert_unchanged(head)

    def test_uncommitted_work_is_preserved(self) -> None:
        note = self.repository / "local-note.txt"
        note.write_text("unsaved\n")
        result = sync(self.alias, self.repository, self.key, check=False)
        self.assertEqual(result.returncode, 1)
        self.assertIn("uncommitted changes", result.stderr)
        self.assertEqual(note.read_text(), "unsaved\n")
        self.assertFalse((self.repository / "index.json").exists())


if __name__ == "__main__":
    unittest.main()
