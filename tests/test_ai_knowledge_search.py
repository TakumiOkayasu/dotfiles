#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import hmac
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "bin" / "ai-knowledge-search"


def make_ai(project: Path, project_id: str) -> None:
    (project / ".ai" / "knowledge").mkdir(parents=True)
    (project / ".ai" / "inbox").mkdir(parents=True)
    (project / ".ai" / "manifest.toml").write_text(
        f'schema_version = 1\nowner = "dotfile-work"\nproject_id = "{project_id}"\n',
        encoding="utf-8",
    )


def make_key(path: Path) -> bytes:
    value = b"s" * 64
    path.write_bytes(value + b"\n")
    if os.name == "posix":
        path.chmod(0o600)
    return value


def project_ref(key: bytes, project_id: str) -> str:
    payload = f"project\0{project_id}".encode("utf-8")
    return hmac.new(key, payload, hashlib.sha256).hexdigest()[:20]


class TestKnowledgeSearch(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = self.root = Path(directory.name)
        key_file = root / "redaction.key"
        key = make_key(key_file)
        self.current_id = "github.com/example/current"
        self.other_ref = project_ref(key, "github.com/example/other")

        self.current = root / "current"
        self.repository = root / "central"
        self.prepare_sources(project_ref(key, self.current_id))

    def prepare_sources(self, current_ref: str) -> None:
        current, repository = self.current, self.repository
        current_id, other_ref = self.current_id, self.other_ref
        make_ai(current, current_id)
        (current / ".ai" / "knowledge" / "local.md").write_text(
            "# Atomic publish\n\nUse an atomic tree after validation.\n",
            encoding="utf-8",
        )
        (current / ".ai" / "inbox" / "candidate.md").write_text(
            "# Candidate\n\nAtomic candidate not verified.\n",
            encoding="utf-8",
        )

        other = repository / "projects" / other_ref
        (other / "knowledge").mkdir(parents=True)
        (other / "knowledge" / "a1b2c3d4e5f6a7b8c9d0.md").write_text(
            "# Cross project\n\nAtomic generation prevents partial state.\n",
            encoding="utf-8",
        )
        (other / "inbox").mkdir(parents=True)
        (other / "inbox" / "b1b2c3d4e5f6a7b8c9d0.md").write_text(
            "Remote candidate is still a candidate.\n",
            encoding="utf-8",
        )

        duplicate = repository / "projects" / current_ref
        (duplicate / "knowledge").mkdir(parents=True)
        (duplicate / "knowledge" / "c1b2c3d4e5f6a7b8c9d0.md").write_text(
            "Atomic current copy should be skipped.\n",
            encoding="utf-8",
        )

        (repository / "index.json").write_text(json.dumps({
            "schema_version": 2,
            "projects": [{"project_ref": ref, "path": f"projects/{ref}"} for ref in (other_ref, current_ref)],
        }))

    def search(self, *args: str, repository: Path | None = None,
               key: str = "redaction.key", from_env: bool = False, error: str = "") -> list[dict]:
        folder = str(repository or self.repository)
        key_file = str(self.root / key)
        env = os.environ.copy()
        command = [str(SCRIPT), *args, "--json"]
        if from_env:
            env.update(AI_KNOWLEDGE_REPOSITORY=folder, AI_KNOWLEDGE_REDACTION_KEY_FILE=key_file)
        else:
            command.extend(["--repository", folder, "--redaction-key-file", key_file])
        result = subprocess.run(command, cwd=self.current, env=env, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 1 if error else 0, result.stderr)
        if error:
            self.assertIn(error, result.stderr)
            self.assertEqual(result.stdout, "")
            return []
        return json.loads(result.stdout)

    def test_ranked_results_exclude_inbox_and_current_project_copy(self) -> None:
        results = self.search("atomic", "generation")
        self.assertEqual([(r["project_id"], r["kind"]) for r in results],
                         [(self.other_ref, "knowledge"), (self.current_id, "knowledge")])
        self.assertEqual(results[0]["line"], 3)
        self.assertEqual(results[0]["snippet"], "Atomic generation prevents partial state.")
        self.assertEqual(self.search("atomic", "generation", "--limit", "1"), results[:1])
        self.search("atomic", "--limit", "0", error="--limit must be positive")

    def test_distinct_query_coverage_precedes_repeated_partial_match(self) -> None:
        knowledge = self.current / ".ai" / "knowledge"
        (knowledge / "complete.md").write_text(
            "再試行は重複登録を防ぐ条件で行う。", encoding="utf-8"
        )
        (knowledge / "repeated.md").write_text("再試行 " * 30, encoding="utf-8")
        results = self.search("再試行", "重複")
        self.assertEqual([Path(r["path"]).name for r in results], ["complete.md", "repeated.md"])
        self.assertGreater(results[0]["score"], results[1]["score"])
        self.assertEqual(self.search("再試行", "重複", "--limit", "1"), results[:1])
        self.assertEqual(self.search("再試行", "重複", "再試行"), results)

    def test_duplicate_casefolded_terms_do_not_change_results(self) -> None:
        self.assertEqual(self.search("atomic", " generation "),
                         self.search("ATOMIC", "atomic", " generation "))

    def test_snippet_prefers_a_line_with_more_distinct_terms(self) -> None:
        path = self.current / ".ai" / "knowledge" / "timeout.md"
        path.write_text("timeout " * 30 + "\nTimeout retry is prohibited.\n", encoding="utf-8")
        result = self.search("timeout", "retry")[0]
        self.assertEqual((result["line"], result["snippet"]), (2, "Timeout retry is prohibited."))

    def test_single_term_frequency_and_short_japanese_terms_remain_searchable(self) -> None:
        knowledge = self.current / ".ai" / "knowledge"
        (knowledge / "frequent.md").write_text("鍵 " * 20, encoding="utf-8")
        (knowledge / "single.md").write_text("鍵を管理する。", encoding="utf-8")
        self.assertEqual([Path(r["path"]).name for r in self.search("鍵")],
                         ["frequent.md", "single.md"])
        self.assertEqual([Path(r["path"]).name for r in self.search("管理")], ["single.md"])

    def test_equal_coverage_preserves_frequency_and_deterministic_ties(self) -> None:
        knowledge = self.current / ".ai" / "knowledge"
        for name, text in (
            ("b.md", "schema rollback\nschema rollback\n"),
            ("a.md", "schema rollback\nschema rollback\n"),
            ("c.md", "schema rollback"),
        ):
            (knowledge / name).write_text(text, encoding="utf-8")
        results = self.search("schema", "rollback")
        self.assertEqual([Path(r["path"]).name for r in results], ["a.md", "b.md", "c.md"])
        self.assertEqual(results[0]["score"], results[1]["score"])
        self.assertGreater(results[1]["score"], results[2]["score"])
        self.assertEqual(results[0]["line"], 1)
        self.assertEqual(results[0]["snippet"], "schema rollback")

    def test_inbox_requires_opt_in_for_both_sources(self) -> None:
        self.assertEqual(self.search("candidate"), [])
        results = self.search("candidate", "--include-inbox")
        self.assertCountEqual([(r["project_id"], r["kind"]) for r in results],
                              [(self.current_id, "inbox"), (self.other_ref, "inbox")])

    def test_environment_selects_central_knowledge(self) -> None:
        results = self.search("partial", "state", from_env=True)
        self.assertEqual([r["project_id"] for r in results], [self.other_ref])

    def test_missing_key_only_blocks_central_search(self) -> None:
        self.search("atomic", key="missing.key", error="redaction key not found")
        results = self.search("atomic", key="missing.key", repository=self.root / "no-central")
        self.assertEqual([r["project_id"] for r in results], [self.current_id])

    def test_rejects_legacy_index(self) -> None:
        # Legacy central indexes are deliberately refused rather than exposing raw identifiers.
        legacy = self.root / "legacy"
        legacy.mkdir()
        (legacy / "index.json").write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "projects": [
                        {"project_id": "github.com/example/other", "path": "projects/other--123"}
                    ],
                }
            ),
            encoding="utf-8",
        )
        self.search("atomic", repository=legacy, error="legacy knowledge index schema 1")


if __name__ == "__main__":
    unittest.main()
