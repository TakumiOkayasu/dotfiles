#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "bin" / "ai-qcd"
ROUTES_PATH = ROOT / "common" / "qcd" / "routes.json"
ROUTES = json.loads(ROUTES_PATH.read_text(encoding="utf-8"))["runtimes"]


class TestQcdCli(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.project = Path(directory.name)
        state = self.project / ".ai/state"
        state.mkdir(parents=True)
        (state.parent / "manifest.toml").write_text(
            'schema_version = 1\nowner = "dotfile-work"\nproject_id = "local/test"\n',
        )
        self.log = state / "qcd-observations.jsonl"

    def invoke(self, *args: str, error: str = "") -> str:
        env = os.environ.copy()
        env.pop("AI_QCD_ROUTES", None)
        result = subprocess.run(
            [SCRIPT, *args], cwd=self.project, capture_output=True, text=True, timeout=10,
            env=env,
        )
        self.assertEqual(result.returncode, 1 if error else 0, result.stderr)
        if error:
            self.assertIn(error, result.stderr)
        return result.stdout

    def route(self, runtime: str, task: str, *extra: str) -> dict:
        return json.loads(self.invoke("route", "--runtime", runtime, "--task-class", task, "--json", *extra))

    def record(self, runtime: str, task: str, index: int, *extra: str,
               quality: str = "pass", error: str = "") -> None:
        requested = ROUTES[runtime][task][index]
        self.invoke(
            "record", "--runtime", runtime, "--task-class", task,
            "--requested-model", requested["model"], "--requested-effort", requested["effort"],
            "--quality", quality, "--duration-ms", "1000", "--input-tokens", "1000",
            "--cached-input-tokens", "900", "--output-tokens", "100", *extra, error=error,
        )

    def pair(self, runtime: str, task: str, scenario: int, *, fail: bool = False) -> None:
        for index, quota in enumerate(("0.40", "0.10")):
            selected = ROUTES[runtime][task][index]
            self.record(
                runtime, task, index, "--cohort-id", "paired", "--scenario-id", f"scenario-{scenario}",
                "--effective-model", selected["model"], "--effective-effort", selected["effort"],
                "--quota-delta", quota, quality="fail" if fail and index == 1 else "pass",
            )

    def assert_baseline(self, result: dict, expected: dict) -> None:
        self.assertEqual(result["source"], "baseline")
        self.assertEqual((result["model"], result["effort"]), (expected["model"], expected["effort"]))
        self.assertEqual(result["measured_routes"], [])

    def test_requires_five_paired_passes_and_ignores_later_unpaired_observations(self) -> None:
        baseline, alternative = ROUTES["codex"]["bounded"][:2]
        self.assert_baseline(self.route("codex", "bounded"), baseline)
        for scenario in range(4):
            self.pair("codex", "bounded", scenario)
        self.assert_baseline(self.route("codex", "bounded"), baseline)
        self.pair("codex", "bounded", 4)
        observed = self.route("codex", "bounded", "--cohort-id", "paired")
        self.assertEqual(observed["source"], "observed-paired")
        self.assertEqual(observed["cohort_id"], "paired")
        self.assertEqual(observed["ranking_metric"], "median_quota_delta")
        self.assertEqual((observed["model"], observed["effort"]), (alternative["model"], alternative["effort"]))
        self.assertEqual(observed["winner_stats"]["samples"], 5)
        self.assertEqual(observed["winner_stats"]["median_quota_delta"], 0.1)

        # Keep both groups at five observations. Only their scenario multisets differ.
        rows = [json.loads(line) for line in self.log.read_text().splitlines()]
        with self.log.open("a") as stream:
            for index, row in enumerate(rows):
                later = dict(row, cohort_id="unpaired", timestamp="9999-01-01T00:00:00+00:00")
                if index == 0:
                    later["scenario_id"] = "other"
                stream.write(json.dumps(later) + "\n")
        self.assertEqual(self.route("codex", "bounded"), observed)

    def test_ordinary_telemetry_and_collapsed_effective_routes_cannot_win(self) -> None:
        baseline, alternative = ROUTES["codex"]["bounded"][:2]
        for _ in range(5):
            self.record("codex", "bounded", 1, "--effective-model", alternative["model"],
                        "--effective-effort", alternative["effort"], "--quota-delta", "0.01")
        self.assert_baseline(self.route("codex", "bounded"), baseline)

        for scenario in range(5):
            for index in (0, 1):
                self.record("codex", "bounded", index, "--effective-model", baseline["model"],
                            "--effective-effort", baseline["effort"], "--quota-delta", "0.01",
                            "--cohort-id", "collapsed", "--scenario-id", f"scenario-{scenario}")
        result = self.route("codex", "bounded", "--cohort-id", "collapsed")
        self.assert_baseline(result, baseline)

    def test_one_failed_scenario_disqualifies_the_cheaper_route(self) -> None:
        for scenario in range(5):
            self.pair("claude", "reasoning", scenario, fail=scenario == 2)
        result = self.route("claude", "reasoning", "--cohort-id", "paired")
        self.assert_baseline(result, ROUTES["claude"]["reasoning"][0])

    def test_incomplete_metadata_and_invalid_usage_do_not_create_a_record(self) -> None:
        for flag, value, message in (
            ("--cohort-id", "broken", "supplied together"),
            ("--scenario-id", "broken", "supplied together"),
            ("--effective-model", "fixture", "supplied together"),
            ("--effective-effort", "high", "supplied together"),
            ("--quota-delta", "-1", "must be non-negative"),
        ):
            with self.subTest(flag=flag):
                self.record("codex", "lookup", 0, flag, value, error=message)
                self.assertFalse(self.log.exists())


if __name__ == "__main__":
    unittest.main()
