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
        """Reject quality failures, fallbacks, effort mismatches, unpaired samples and ties."""
        self.catalog["models"].append(model("gpt-2-astra"))
        for target in ("gpt-2-sol", "gpt-2-astra"):
            rows = observations("codex", "lookup", "gpt-1-sol", target)
            for invalid in (
                {"quality_pass": False},
                {"effective_model": "gpt-1-sol"},
                {"effective_verified": False},
                {"effective_effort": "high"},
                {"scenario_id": "different"},
                {"quota_delta": -1},
                {"input_tokens": 1, "cached_input_tokens": 2},
            ):
                with self.subTest(target=target, invalid=invalid):
                    changed = [rows[0], {**rows[1], **invalid}, *rows[2:]]
                    self.assertEqual(self.plan(changed)[0], self.original)
            for reason, invalid_rows in (
                ("unpaired", rows[:-1]),
                ("four pairs", rows[:-2]),
                ("equal cost", [dict(row, quota_delta=0.5) for row in rows]),
            ):
                with self.subTest(target=target, reason=reason):
                    self.assertEqual(self.plan(invalid_rows)[0], self.original)

    def test_cross_family_discovery_uses_latest_official_compatible_model_per_family(self):
        """Only an eligible latest model per unrepresented family is proposed for the primary."""
        config = json.loads(self.original)
        config["runtimes"]["codex"]["lookup"].append({"model": "gpt-1-sol", "effort": "low"})
        self.original = json.dumps(config)
        self.path.write_text(self.original)
        self.catalog["models"] += [
            model("gpt-1-astra"),
            dict(model("gpt-2-astra"), supported_reasoning_levels=[{"effort": "medium"}, {"effort": "low"}]),
            dict(model("gpt-3-astra"), visibility="hide"),
            dict(model("gpt-4-astra"), available_in_plans=["other"]),
            dict(model("gpt-5-astra"), minimal_client_version="0.300.0"),
            model("gpt-1-terra"),
            dict(model("gpt-2-terra"), supported_reasoning_levels=[{"effort": "low"}]),
        ]
        updated, report = self.plan()
        self.assertEqual(updated, self.original)
        self.assertIn("codex/lookup: `gpt-1-sol` / `medium` → `gpt-2-astra`", report)
        self.assertNotIn("`low` → `gpt-2-astra`", report)
        for excluded in ("gpt-1-astra", "gpt-3-astra", "gpt-4-astra", "gpt-5-astra",
                         "gpt-1-terra", "gpt-2-terra"):
            self.assertNotIn(excluded, report)

    def test_cross_family_evidence_changes_only_primary_and_remains_candidate_for_other_tasks(self):
        """A measured primary replacement cannot alter fallback routes or consume another task's candidate."""
        config = json.loads(self.original)
        config["runtimes"]["codex"]["lookup"].append({"model": "gpt-1-sol", "effort": "low"})
        self.path.write_text(json.dumps(config))
        self.catalog["models"].append(
            dict(model("gpt-2-astra"), supported_reasoning_levels=[{"effort": "medium"}, {"effort": "low"}]))
        rows = observations("codex", "lookup", "gpt-1-sol", "gpt-2-astra")
        fallback = observations("codex", "lookup", "gpt-1-sol", "gpt-2-astra")
        for row in fallback:
            row.update(requested_effort="low", effective_effort="low")
        updated, report = self.plan(rows + fallback)
        config["runtimes"]["codex"]["lookup"][0]["model"] = "gpt-2-astra"
        self.assertEqual(json.loads(updated), config)
        self.assertIn("median_quota_delta", report)
        self.path.write_text(updated)
        after, report = self.plan(rows)
        self.assertEqual(after, updated)
        self.assertIn("codex/bounded: `gpt-1-sol` / `medium` → `gpt-2-astra`", report)
        self.assertNotIn("codex/lookup: `gpt-1-sol` / `low` → `gpt-2-astra`", report)

    def test_cross_family_already_represented_in_task_is_not_proposed(self):
        """Keep existing routes and don't compare a family already available as a fallback."""
        config = json.loads(self.original)
        config["runtimes"]["codex"]["lookup"].append({"model": "gpt-1-astra", "effort": "low"})
        original = json.dumps(config)
        self.path.write_text(original)
        self.catalog["models"] += [model("gpt-1-astra"), model("gpt-2-astra")]
        rows = observations("codex", "lookup", "gpt-1-sol", "gpt-2-astra")
        updated, report = self.plan(rows)
        self.assertEqual(updated, original)
        self.assertNotIn("codex/lookup: `gpt-1-sol` / `medium` → `gpt-2-astra`", report)

    def test_competing_qualified_candidates_do_not_replace_primary(self):
        """Pairwise improvement over a baseline does not establish the winner among candidates."""
        self.catalog["models"] += [model("gpt-2-astra"), model("gpt-2-terra")]
        for first, second in (("gpt-2-sol", "gpt-2-astra"), ("gpt-2-astra", "gpt-2-terra")):
            rows = observations("codex", "lookup", "gpt-1-sol", first)
            rows += observations("codex", "lookup", "gpt-1-sol", second)[1::2]
            with self.subTest(first=first, second=second):
                updated, report = self.plan(rows)
                self.assertEqual(updated, self.original)
                self.assertIn("multiple qualified candidates", report)

    def test_cross_family_rejects_incompatible_current_cli(self):
        """Even qualifying observations cannot replace a primary unavailable on the selected CLI."""
        self.catalog["models"][0]["minimal_client_version"] = "0.300.0"
        self.catalog["models"].append(model("gpt-2-astra"))
        rows = observations("codex", "lookup", "gpt-1-sol", "gpt-2-astra")
        updated, report = self.plan(rows)
        self.assertEqual(updated, self.original)
        self.assertIn("requires Codex CLI", report)
        self.assertNotIn("gpt-2-astra", report)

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

    def test_newer_failed_or_ambiguous_cohort_blocks_stale_success(self):
        self.catalog["models"] += [model("gpt-2-astra"), model("gpt-2-terra")]
        for target in ("gpt-2-sol", "gpt-2-astra"):
            with self.subTest(target=target):
                rows = observations("codex", "lookup", "gpt-1-sol", target)
                updated, report = self.plan(rows)
                expected = json.loads(self.original)
                expected["runtimes"]["codex"]["lookup"][0]["model"] = target
                self.assertEqual(json.loads(updated), expected)
                self.assertIn("median_quota_delta", report)
                self.assertEqual(self.path.read_text(), self.original)
                later = [dict(row, cohort_id="later") for row in rows]
                self.assertEqual(self.plan(rows + later)[0], self.original)
                for row in later:
                    row["timestamp"] = "2026-03-01T00:00:00Z"
                later[1]["quality_pass"] = False
                self.assertEqual(self.plan(rows + later)[0], self.original)
                for row in later[1::2]:
                    row.update(requested_model="gpt-2-terra", effective_model="gpt-2-terra")
                self.assertEqual(self.plan(rows + later)[0], self.original)
                rows[0]["timestamp"] = "zzz"
                self.assertEqual(self.plan(rows)[0], self.original)

    def test_documentation_label_must_match_exact_id(self):
        with self.assertRaises(ValueError):
            MODULE["claude_candidates"](MODELS.replace("claude-sonnet-9-3", "claude-sonnet-9-1"), CONFIG)

    def test_export_only_selected_cohort_and_no_identifying_fields(self):
        rows = observations("codex", "lookup", "gpt-1-sol", "gpt-2-sol")
        for row in rows:
            row.update(cohort_id="private-cohort", task_id="private-task",
                       scenario_id="private-" + row["scenario_id"], prompt="private")
        excluded = dict(rows[0], cohort_id="other")
        payload = MODULE["export_cohort"](rows + [excluded], "private-cohort")
        exported = [json.loads(line) for line in payload.splitlines()]
        self.assertEqual({row["cohort_id"] for row in exported}, {"submitted"})
        scenarios = [row["scenario_id"] for row in exported]
        self.assertEqual(len(set(scenarios)), 5)
        self.assertEqual(scenarios[::2], scenarios[1::2])
        self.assertEqual(len(exported), len(rows))
        self.assertNotIn("private", payload)
        self.assertEqual(self.plan(exported)[0], self.plan(rows)[0])
        with self.assertRaises(ValueError):
            MODULE["export_cohort"](rows, "absent")

    def test_cli_preview_write_and_idempotence(self):
        """Explicit writes still need evidence; preview alone does not apply it."""
        evidence = self.repo / "observations.jsonl"
        self.catalog["models"].append(model("gpt-2-astra"))
        main = MODULE["main"]
        args = ["--repo", str(self.repo), "--plan", "test"]
        with patch.dict(main.__globals__["CODEX"], {
            "fetch_catalog": lambda: (self.catalog, "0.200.0", "test"),
            "read_text": lambda url: MODELS if url.endswith("/CHANGELOG.md") else CONFIG,
            "read_json": lambda url: ({"sha": "a" * 40} if url.endswith("/commits/main") else
                                      {"tag_name": "v2.1.100", "draft": False, "prerelease": False}),
        }), contextlib.redirect_stdout(io.StringIO()):
            for target in ("gpt-2-sol", "gpt-2-astra"):
                with self.subTest(target=target):
                    self.path.write_text(self.original)
                    rows = observations("codex", "lookup", "gpt-1-sol", target)
                    evidence.write_text(MODULE["export_cohort"](rows, "paired"))
                    main([*args, "--write"])
                    self.assertEqual(self.path.read_text(), self.original)
                    main([*args, "--observations", str(evidence)])
                    self.assertEqual(self.path.read_text(), self.original)
                    main([*args, "--observations", str(evidence), "--write"])
                    actual = self.path.read_text()
                    expected = json.loads(self.original)
                    expected["runtimes"]["codex"]["lookup"][0]["model"] = target
                    self.assertEqual(json.loads(actual), expected)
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
        response = HTTPError("https://example.invalid/effort", 403, "Forbidden", None, None)
        self.addCleanup(response.close)

        def read_text(url):
            calls.append(url)
            if url.endswith("/CHANGELOG.md"):
                return MODELS
            raise response

        with patch.dict(fetch.__globals__["CODEX"], {"read_json": lambda url: ({"sha": "a" * 40} if url.endswith("/commits/main") else release), "read_text": read_text}):
            candidates, source, effort_source = fetch()
            self.assertTrue(response.closed)
            self.assertIsNone(effort_source)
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
