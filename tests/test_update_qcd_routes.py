"""Offline contracts for official candidates and measured QCD proposals."""
from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parents[1]
MODULE = runpy.run_path(str(ROOT / "scripts" / "update-qcd-routes.py"))

MODELS = """## 2.1.100
- Added Claude Opus 9.2 (`claude-opus-9-2`), now the default Opus model
- Added Claude Sonnet 9.3 (`claude-sonnet-9-3`), now the default Sonnet model on the Anthropic API
"""
CONFIG = """| Model | Model ID | Context |
|---|---|---|
| Claude Opus 9.2 | `claude-opus-9-2` | 1M |
| Claude Sonnet 9.3 | `claude-sonnet-9-3` | 1M |

| Model | Thinking config | Effort levels |
|---|---|---|
| Claude Opus 9.2 | adaptive | `low`/`medium`/`high`/`xhigh`/`max` |
| Claude Sonnet 9.3 | adaptive | `low`/`medium`/`high`/`xhigh`/`max` - default `high` |
"""


def model(slug: str) -> dict:
    return {"slug": slug, "visibility": "list", "available_in_plans": ["test"],
            "minimal_client_version": "0.100.0",
            "supported_reasoning_levels": [{"effort": "medium"}]}


def observations(runtime: str, task: str, baseline: str, target: str, *,
                 effective_baseline: str | None = None) -> list[dict]:
    return [
        {"schema_version": 1, "runtime": runtime, "task_class": task,
         "cohort_id": "paired", "scenario_id": f"scenario-{scenario}",
         "requested_model": requested, "requested_effort": "medium",
         "effective_model": effective, "effective_effort": "medium",
         "effective_verified": True, "quality_pass": True,
         "quota_delta": quota, "duration_ms": 1000, "timestamp": "2026-01-01T00:00:00Z"}
        for scenario in range(5)
        for requested, effective, quota in (
            (baseline, effective_baseline or baseline, 0.5), (target, target, 0.2))
    ]


class TestQcdRouteUpdates(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.repo = Path(directory.name)
        self.path = self.repo / "common/qcd/routes.json"
        self.path.parent.mkdir(parents=True)
        routes = {runtime: {task: [{"model": name, "effort": "medium"}]
                            for task in ("lookup", "bounded", "reasoning", "critical")}
                  for runtime, name in (("codex", "gpt-1-sol"), ("claude", "sonnet"))}
        self.original = json.dumps({"schema_version": 1, "runtimes": routes}) + "\n"
        self.path.write_text(self.original, encoding="utf-8")
        self.catalog = {"models": [model("gpt-1-sol"), model("gpt-2-sol")]}
        self.claude = MODULE["claude_candidates"](MODELS, CONFIG)

    def plan(self, rows: list[dict] | None = None):
        return MODULE["plan_updates"](self.path, self.catalog, "test", "0.200.0", self.claude, rows or [])

    def test_discovery_without_measurement_never_updates(self):
        """Both official candidates are reported; no actual route is changed."""
        updated, report = self.plan()
        self.assertEqual(updated, self.original)
        self.assertIn("gpt-2-sol", report)
        self.assertIn("claude-sonnet-9-3", report)
        self.assertIn("evaluation pending", report)
        self.assertEqual(self.path.read_text(), self.original)

    def test_only_measured_task_and_effort_change(self):
        """A qualifying cohort replaces one route, not other tasks or runtimes."""
        rows = observations("codex", "lookup", "gpt-1-sol", "gpt-2-sol")
        updated, report = self.plan(rows)
        expected = json.loads(self.original)
        expected["runtimes"]["codex"]["lookup"][0]["model"] = "gpt-2-sol"
        self.assertEqual(json.loads(updated), expected)
        self.assertIn("median_quota_delta", report)
        self.assertEqual(self.path.read_text(), self.original)

    def test_alias_requires_concrete_verified_effective_baseline(self):
        """Alias observations are usable only with one concrete actual model."""
        target = "claude-sonnet-9-3"
        rows = observations("claude", "lookup", "sonnet", target, effective_baseline="claude-sonnet-9-2")
        updated, report = self.plan(rows)
        self.assertEqual(json.loads(updated)["runtimes"]["claude"]["lookup"][0]["model"], target)
        self.assertIn("claude-sonnet-9-2", report)
        for index in range(0, len(rows), 2):
            rows[index]["effective_model"] = "sonnet"
        self.assertEqual(self.plan(rows)[0], self.original)

    def test_invalid_comparisons_never_change_routes(self):
        """Reject a failed quality check, fallback, unpaired samples and ties."""
        for mutation in (
            lambda rows: rows[1].update(quality_pass=False),
            lambda rows: rows[1].update(effective_model="gpt-1-sol"),
            lambda rows: rows[1].update(effective_verified=False),
            lambda rows: rows[1].update(scenario_id="different"),
            lambda rows: rows.pop(),
            lambda rows: [row.update(quota_delta=0.5) for row in rows],
        ):
            rows = observations("codex", "lookup", "gpt-1-sol", "gpt-2-sol")
            mutation(rows)
            with self.subTest(mutation=mutation):
                self.assertEqual(self.plan(rows)[0], self.original)

    def test_mixed_alias_versions_and_collapsed_effective_route_do_not_qualify(self):
        target = "claude-sonnet-9-3"
        rows = observations("claude", "lookup", "sonnet", target, effective_baseline="claude-sonnet-9-2")
        rows[0]["effective_model"] = "claude-sonnet-9-1"
        self.assertEqual(self.plan(rows)[0], self.original)
        rows = observations("claude", "lookup", "sonnet", target, effective_baseline=target)
        self.assertEqual(self.plan(rows)[0], self.original)

    def test_alias_cannot_downgrade_verified_effective_model(self):
        rows = observations("claude", "lookup", "sonnet", "claude-sonnet-9-3",
                            effective_baseline="claude-sonnet-9-4")
        self.assertEqual(self.plan(rows)[0], self.original)

    def test_partial_metric_does_not_make_candidate_look_cheaper(self):
        rows = observations("codex", "lookup", "gpt-1-sol", "gpt-2-sol")
        for row in rows:
            del row["quota_delta"]
            row.update(input_tokens=1000, output_tokens=100)
            if row["requested_model"] == "gpt-2-sol":
                row["cached_input_tokens"] = 500
        self.assertEqual(self.plan(rows)[0], self.original)

    def test_derived_metric_overflow_cannot_qualify(self):
        rows = observations("codex", "lookup", "gpt-1-sol", "gpt-2-sol")
        for row in rows:
            del row["quota_delta"]
            count = 1e308 if row["requested_model"] == "gpt-1-sol" else 10
            row.update(input_tokens=count, cached_input_tokens=0, output_tokens=count)
        self.assertEqual(self.plan(rows)[0], self.original)

    def test_newer_failed_or_malformed_cohort_blocks_stale_success(self):
        rows = observations("codex", "lookup", "gpt-1-sol", "gpt-2-sol")
        later = observations("codex", "lookup", "gpt-1-sol", "gpt-2-sol")
        for row in later:
            row.update(cohort_id="later", timestamp="2026-03-01T00:00:00Z")
        later[1]["quality_pass"] = False
        self.assertEqual(self.plan(rows + later)[0], self.original)
        rows[0]["timestamp"] = "zzz"
        self.assertEqual(self.plan(rows)[0], self.original)

    def test_documentation_label_must_match_exact_id(self):
        with self.assertRaises(ValueError):
            MODULE["claude_candidates"](MODELS.replace("claude-sonnet-9-3", "claude-sonnet-9-1"), CONFIG)

    def test_export_only_selected_cohort_and_no_identifying_fields(self):
        rows = observations("codex", "lookup", "gpt-1-sol", "gpt-2-sol")
        for row in rows:
            row.update(task_id="private-task", scenario_id="private-" + row["scenario_id"], prompt="private")
        excluded = dict(rows[0], cohort_id="other")
        payload = MODULE["export_cohort"](rows + [excluded], "paired")
        exported = [json.loads(line) for line in payload.splitlines()]
        self.assertEqual(len(exported), len(rows))
        self.assertNotIn("private", payload)
        self.assertEqual(self.plan(exported)[0], self.plan(rows)[0])
        with self.assertRaises(ValueError):
            MODULE["export_cohort"](rows, "absent")

    def test_cli_preview_write_and_idempotence(self):
        """Explicit writes still need evidence; preview alone does not apply it."""
        evidence = self.repo / "observations.jsonl"
        rows = observations("codex", "lookup", "gpt-1-sol", "gpt-2-sol")
        evidence.write_text("\n".join(json.dumps(row) for row in rows) + "\n")
        main = MODULE["main"]
        args = ["--repo", str(self.repo), "--plan", "test"]
        with patch.dict(main.__globals__["CODEX"], {
            "fetch_catalog": lambda: (self.catalog, "0.200.0", "test"),
            "read_text": lambda url: MODELS if url.endswith("/CHANGELOG.md") else CONFIG,
            "read_json": lambda url: ({"sha": "a" * 40} if url.endswith("/commits/main") else
                                      {"tag_name": "v2.1.100", "draft": False, "prerelease": False}),
        }), contextlib.redirect_stdout(io.StringIO()):
            main([*args, "--write"])
            self.assertEqual(self.path.read_text(), self.original)
            main([*args, "--observations", str(evidence)])
            self.assertEqual(self.path.read_text(), self.original)
            main([*args, "--observations", str(evidence), "--write"])
            actual = self.path.read_text()
            self.assertNotEqual(actual, self.original)
            main([*args, "--observations", str(evidence), "--write"])
            self.assertEqual(self.path.read_text(), actual)

    def test_existing_candidate_does_not_create_duplicate_routes(self):
        config = json.loads(self.original)
        config["runtimes"]["codex"]["lookup"].append({"model": "gpt-2-sol", "effort": "medium"})
        original = json.dumps(config)
        self.path.write_text(original)
        rows = observations("codex", "lookup", "gpt-1-sol", "gpt-2-sol")
        self.assertEqual(self.plan(rows)[0], original)

    def test_stable_claude_release_discovery_survives_effort_docs_403(self):
        release = {"tag_name": "v2.1.100", "draft": False, "prerelease": False}
        fetch = MODULE["fetch_claude_candidates"]
        calls = []

        def read_text(url):
            calls.append(url)
            if url.endswith("/CHANGELOG.md"):
                return MODELS
            raise HTTPError(url, 403, "Forbidden", None, None)

        with patch.dict(fetch.__globals__["CODEX"], {"read_json": lambda url: ({"sha": "a" * 40} if url.endswith("/commits/main") else release), "read_text": read_text}):
            candidates, source, effort_source = fetch()
            self.assertEqual(source, calls[0])
            self.assertIn("/v2.1.100/CHANGELOG.md", source)
            self.assertEqual(candidates["sonnet"], ("claude-sonnet-9-3", None))
            release["prerelease"] = True
            with self.assertRaises(ValueError):
                fetch()

    def test_claude_docs_unavailable_reports_candidate_but_never_writes(self):
        self.claude = MODULE["claude_candidates"](MODELS, None)
        rows = observations("claude", "lookup", "sonnet", "claude-sonnet-9-3", effective_baseline="claude-sonnet-9-2")
        updated, report = self.plan(rows)
        self.assertEqual(updated, self.original)
        self.assertIn("claude-sonnet-9-3", report)
        self.assertIn("official effort unverified", report)

    def test_effort_table_requires_matching_api_id_and_uses_only_explicit_levels(self):
        wrong_id = CONFIG.replace("claude-sonnet-9-3", "claude-sonnet-9-1")
        self.assertIsNone(MODULE["claude_candidates"](MODELS, wrong_id)["sonnet"][1])
        levels = CONFIG.replace("`low`/`medium`/`high`/`xhigh`/`max` - default `high`",
                                "`low`/`medium` - `xhigh` is unsupported")
        self.assertEqual(MODULE["claude_candidates"](MODELS, levels)["sonnet"][1], {"low", "medium"})

    def test_requires_official_exact_id_and_documented_effort(self):
        with self.assertRaises(ValueError):
            MODULE["claude_candidates"](MODELS.replace("now the default", "preview"), CONFIG)
        missing = MODULE["claude_candidates"](MODELS, CONFIG.replace("Sonnet 9.3", "Sonnet 8.3"))
        self.assertIsNone(missing["sonnet"][1])
        self.claude = MODULE["claude_candidates"](MODELS, CONFIG.replace('`medium`/', ''))
        rows = observations("claude", "lookup", "sonnet", "claude-sonnet-9-3", effective_baseline="claude-sonnet-9-2")
        updated, report = self.plan(rows)
        self.assertEqual(updated, self.original)
        self.assertIn("unsupported effort", report)


if __name__ == "__main__":
    unittest.main()
