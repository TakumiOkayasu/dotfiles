#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
GENERATOR = REPO_ROOT / "scripts" / "generate-ai-assets.py"
ASSET_MANIFEST_NAME = "ai-assets-manifest.json"
NATIVE_EXTRAS = ("dig", "fix-ci", "decomposition", "deslop")


def copy_repository(destination: Path) -> Path:
    repo = destination / "repo"
    shutil.copytree(
        REPO_ROOT,
        repo,
        ignore=shutil.ignore_patterns(
            ".git",
            ".generated",
            "plugins",
            "__pycache__",
            ".venv",
            ".pytest_cache",
            ".ruff_cache",
        ),
    )
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(
        [
            "git",
            "add",
            "--",
            "common",
            "claude",
            "codex",
            "scripts",
            "install.sh",
        ],
        cwd=repo,
        check=True,
    )
    return repo


def run_generator(repo: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(repo / "scripts" / GENERATOR.name), "--repo", str(repo)],
        cwd=repo,
        env={
            key: value for key, value in os.environ.items()
            if key not in {"CLAUDE_CONFIG_DIR", "CODEX_HOME"}
        },
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def tree_digest(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(candidate for candidate in root.rglob("*") if candidate.is_file()):
        digest.update(path.relative_to(root).as_posix().encode())
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


class TestUiLayoutGuidance(unittest.TestCase):
    def test_comparison_and_grouping_guidance_has_applicable_official_references(self) -> None:
        path = REPO_ROOT / "common/skills/ui-design-review/references/patterns.md"
        patterns = path.read_text(encoding="utf-8")
        for heading, terms in (
            ("## 情報のまとまりと余白", (
                "https://fluent2.microsoft.design/layout",
                "https://atlassian.design/foundations/spacing/",
                "必須情報", "トークン", "枠",
            )),
            ("## 数値、統計、グラフ", (
                "https://ant.design/docs/spec/alignment/",
                "右揃え", "小数", "識別子",
            )),
        ):
            with self.subTest(heading=heading):
                section = patterns.partition(heading)[2].partition("\n## ")[0]
                self.assertTrue(section, heading)
                for term in terms:
                    self.assertIn(term, section)


class TestGenerateAiAssets(unittest.TestCase):
    def test_command_prefix_changes_reach_both_cli_rules_and_instructions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = copy_repository(Path(tmp))
            path = repo / "common/hooks/command-policy.json"
            policy = json.loads(path.read_text())
            policy["prompt"].append(["fixture-ai"])
            policy["forbidden"].append(["fixture", "delete"])
            path.write_text(json.dumps(policy))
            result = run_generator(repo)
            self.assertEqual(0, result.returncode, result.stderr)
            generated = repo / ".generated/ai-assets"
            permissions = json.loads((generated / "claude/settings.json").read_text())["permissions"]
            self.assertIn("Bash(fixture-ai *)", permissions["ask"])
            self.assertIn("Bash(fixture delete *)", permissions["deny"])
            rules = (generated / "codex/rules/command-safety.rules").read_text()
            self.assertIn('pattern = ["fixture-ai"],\n    decision = "prompt"', rules)
            self.assertIn('pattern = ["fixture", "delete"],\n    decision = "forbidden"', rules)
            for instructions in ("claude/global_CLAUDE.md", "codex/global_AGENTS.md"):
                text = (generated / instructions).read_text()
                self.assertNotIn("<!-- command-policy -->", text)
                self.assertRegex(text, r"`fixture-ai`.*毎回.*承認")
                self.assertRegex(text, r"`fixture delete`.*禁止")

    def test_python_pin_is_checked_before_replacing_installed_hooks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = copy_repository(Path(tmp))
            result = run_generator(repo)
            self.assertEqual(0, result.returncode, result.stderr)
            generated = repo / ".generated/ai-assets"
            published = generated.resolve()
            pin = (repo / ".python-version").read_text().strip()
            for runtime in ("claude", "codex"):
                binding = generated / runtime / "hooks/python-runtime"
                self.assertEqual([str(Path(sys.executable).resolve()), pin], binding.read_text().splitlines())
            (repo / ".python-version").write_text("3.13.5\n")
            result = run_generator(repo)
            self.assertNotEqual(0, result.returncode)
            self.assertIn("3.13.5", result.stderr)
            self.assertEqual(published, generated.resolve())

    def test_invalid_command_policy_cannot_replace_the_last_complete_tree(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = copy_repository(Path(tmp))
            result = run_generator(repo)
            self.assertEqual(0, result.returncode, result.stderr)
            generated = repo / ".generated/ai-assets"
            last = generated.resolve()
            path = repo / "common/hooks/command-policy.json"
            policy = json.loads(path.read_text())
            for prefixes in ([], [[]], ["tool"], [["tool *"]], [["git", "commit"]]):
                with self.subTest(prefixes=prefixes):
                    path.write_text(json.dumps({**policy, "prompt": prefixes}))
                    result = run_generator(repo)
                    self.assertNotEqual(0, result.returncode)
                    self.assertIn("command-policy", result.stderr)
                    self.assertEqual(last, generated.resolve())

    def test_direct_claude_command_exceptions_cannot_diverge_from_codex(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = copy_repository(Path(tmp))
            path = repo / "claude/settings.json"
            original = path.read_text()
            for key in ("allow", "ask", "deny"):
                with self.subTest(key=key):
                    settings = json.loads(original)
                    settings["permissions"].setdefault(key, []).append("Bash(fixture-ai *)")
                    path.write_text(json.dumps(settings))
                    result = run_generator(repo)
                    self.assertNotEqual(0, result.returncode)
                    self.assertIn("command-policy", result.stderr)

    def test_rejects_missing_or_duplicate_reporting_marker(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repo = copy_repository(Path(directory))
            template = repo / "codex/global_AGENTS.md"
            original = template.read_text(encoding="utf-8")
            marker = "<!-- review-reporting-policy -->"
            for count in (0, 2):
                with self.subTest(count=count):
                    template.write_text(original.replace(marker, marker * count), encoding="utf-8")
                    result = run_generator(repo)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("expected one review-reporting marker", result.stderr)

    def assert_generated_views(self, generated: Path) -> None:
        claude_skill = generated / "claude" / "skills" / "tdd" / "SKILL.md"
        codex_skill = generated / "codex" / "skills" / "tdd" / "SKILL.md"
        plugin_skill = (
            generated
            / "plugins"
            / "dotfile-work-codex"
            / "skills"
            / "tdd"
            / "SKILL.md"
        )
        self.assertIn("INSTALL_GENERATION_SENTINEL", claude_skill.read_text())
        self.assertIn("INSTALL_GENERATION_SENTINEL", codex_skill.read_text())
        self.assertIn("INSTALL_GENERATION_SENTINEL", plugin_skill.read_text())
        self.assertFalse((generated / "claude" / "skills" / "untracked-only").exists())
        self.assertFalse((generated / "codex" / "skills" / "untracked-only").exists())
        self.assert_marketplace(generated)

    def assert_marketplace(self, generated: Path) -> None:
        plugins = json.loads((generated / ".agents/plugins/marketplace.json").read_text())["plugins"]
        self.assertEqual(
            {
                plugin["source"]["path"]
                for plugin in plugins
                if plugin["source"]["source"] == "local"
            },
            {
                "./.codex/plugins/dotfile-work-codex",
                "./.codex/plugins/dotfile-work-codex-extra",
            },
        )
        external = {
            item["name"]: item for item in plugins if item["source"]["source"] != "local"
        }
        self.assertEqual(
            {name: plugin["source"]["url"] for name, plugin in external.items()},
            {
                "yomiyasu": "https://github.com/nanaism/yomiyasu.git",
                "ponytail": "https://github.com/DietrichGebert/ponytail.git",
                "i-have-adhd": "https://github.com/ayghri/i-have-adhd.git",
                "design": "https://github.com/anthropics/knowledge-work-plugins.git",
                "data": "https://github.com/anthropics/knowledge-work-plugins.git",
                "pdf-viewer": "https://github.com/anthropics/knowledge-work-plugins.git",
                "security-guidance": "https://github.com/anthropics/claude-plugins-official.git",
            },
        )
        self.assertEqual(
            {
                name: plugin["source"]["path"]
                for name, plugin in external.items()
                if plugin["source"]["source"] == "git-subdir"
            },
            {
                "design": "./design", "data": "./data", "pdf-viewer": "./pdf-viewer",
                "security-guidance": "./plugins/security-guidance",
            },
        )
        for plugin in external.values():
            self.assertRegex(plugin["source"]["ref"], r"^[0-9a-f]{40}$")
            self.assertEqual(plugin["policy"]["installation"], "AVAILABLE")

    def test_repository_tracks_sources_not_generated_codex_views(self) -> None:
        tracked = subprocess.run(
            ["git", "ls-files", "-z", "--", "codex/skills", "codex/rules"],
            cwd=REPO_ROOT,
            capture_output=True,
            check=True,
        ).stdout
        paths = {
            path
            for raw in tracked.split(b"\0")
            if raw
            for path in (raw.decode("utf-8"),)
            if (REPO_ROOT / path).is_file()
        }

        self.assertEqual(
            paths,
            {
                "codex/skills/rules-compliance-review/SKILL.md",
                *(
                    f"codex/skills/{name}/{resource}"
                    for name in NATIVE_EXTRAS
                    for resource in ("SKILL.md", "LICENSE", "references/upstream.md")
                ),
            },
        )

    @unittest.skipUnless(os.name == "posix", "Requires POSIX directory symlink replacement")
    def test_generates_claude_codex_and_plugin_views_from_tracked_common(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repo = copy_repository(Path(directory))
            shared_skill = repo / "common" / "skills" / "tdd" / "SKILL.md"
            shared_skill.write_text(
                shared_skill.read_text(encoding="utf-8") + "\nINSTALL_GENERATION_SENTINEL\n",
                encoding="utf-8",
            )
            subprocess.run(
                ["git", "add", "--", "common/skills/tdd/SKILL.md"],
                cwd=repo,
                check=True,
            )
            untracked_skill = repo / "common" / "skills" / "untracked-only"
            untracked_skill.mkdir()
            (untracked_skill / "SKILL.md").write_text(
                "---\nname: untracked-only\ndescription: must stay local\n---\n",
                encoding="utf-8",
            )

            result = run_generator(repo)

            self.assertEqual(result.returncode, 0, result.stderr)
            generated = repo / ".generated" / "ai-assets"
            self.assert_generated_views(generated)

            first_digest = tree_digest(generated)
            repeated = run_generator(repo)
            self.assertEqual(repeated.returncode, 0, repeated.stderr)
            self.assertEqual(tree_digest(generated), first_digest)

    def test_visual_explanation_preserves_decision_facts_without_diagrams(self) -> None:
        relative = Path("rules/natural-japanese.md")
        policy = (REPO_ROOT / "common" / relative).read_text(encoding="utf-8")
        section = policy.partition("## 説明に合う表現を選ぶ\n")[2].split("\n## ", 1)[0]
        for requirement in (
            "短文や既存の表で足りる", "図を非表示", "判断や操作に必要な事実",
            "分岐と戻り先", "外部素材や依存を必須にしない",
            "表示を確認", "できなかった範囲を報告",
        ):
            with self.subTest(requirement=requirement):
                self.assertIn(requirement, section)

    @unittest.skipUnless(os.name == "posix", "Requires POSIX directory symlink replacement")
    def test_dads_rule_reaches_both_runtimes_and_core_plugin(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repo = copy_repository(Path(directory))
            rule_name = "dads-design.md"
            source = repo / "common" / "rules" / rule_name
            original = source.read_text(encoding="utf-8")
            updated = original + "\nDADS_UPDATE_SENTINEL\n"
            for expected in (original, updated):
                source.write_text(expected, encoding="utf-8")
                result = run_generator(repo)
                self.assertEqual(result.returncode, 0, result.stderr)
                generated = repo / ".generated" / "ai-assets"
                self.assertEqual(
                    (generated / "claude" / "rules" / rule_name).read_text(), expected
                )
                for view in ("codex", "plugins/dotfile-work-codex"):
                    rule = (generated / view / "rules" / rule_name).read_text()
                    self.assertIn("# DADS Design Baseline", rule)
                    self.assertIn("Yellow-300", rule)
                    self.assertEqual("DADS_UPDATE_SENTINEL" in rule, expected == updated)
                    for name in ("RULES_INDEX.md", "RULES_BUNDLE.md"):
                        self.assertIn(
                            rule_name, (generated / view / "rules" / name).read_text()
                        )
                self.assertIn(
                    rule_name, (generated / "codex" / "global_AGENTS.md").read_text()
                )
                manifest = json.loads((generated / "manifest.json").read_text())
                for target, destination in (
                    ("claude", f".claude/rules/{rule_name}"),
                    ("codex", f".codex/rules/{rule_name}"),
                    ("codex", f".codex/plugins/dotfile-work-codex/rules/{rule_name}"),
                ):
                    entries = [
                        entry for entry in manifest["targets"][target]
                        if entry["destination"] == destination
                    ]
                    self.assertEqual(len(entries), 1, destination)
                    content = (generated / entries[0]["source"]).read_bytes()
                    self.assertEqual(
                        entries[0]["sha256"], hashlib.sha256(content).hexdigest()
                    )
                self.assertEqual(source.read_text(), expected)

    def test_failed_generation_preserves_last_complete_tree(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repo = copy_repository(Path(directory))
            first = run_generator(repo)
            self.assertEqual(first.returncode, 0, first.stderr)
            generated = repo / ".generated" / "ai-assets"
            previous_target = generated.readlink()
            before = tree_digest(generated)

            invalid_resource = repo / "common" / "skills" / "tdd" / "invalid.bin"
            invalid_resource.write_bytes(b"unsupported tracked resource")
            subprocess.run(
                ["git", "add", "--", "common/skills/tdd/invalid.bin"],
                cwd=repo,
                check=True,
            )

            failed = run_generator(repo)

            self.assertNotEqual(failed.returncode, 0)
            self.assertIn("unsupported Claude skill resource: tdd/invalid.bin", failed.stderr)
            self.assertEqual(generated.readlink(), previous_target)
            self.assertEqual(tree_digest(generated), before)

    @unittest.skipUnless(os.name == "posix", "install.sh requires POSIX (use WSL on Windows)")
    def test_installer_stops_before_home_changes_when_generation_fails(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo = copy_repository(root)
            home = root / "home"
            home.mkdir()
            invalid_resource = repo / "common" / "skills" / "tdd" / "invalid.bin"
            invalid_resource.write_bytes(b"unsupported tracked resource")
            subprocess.run(
                ["git", "add", "--", "common/skills/tdd/invalid.bin"],
                cwd=repo,
                check=True,
            )

            result = subprocess.run(
                ["sh", str(repo / "install.sh"), "-f"],
                cwd=repo,
                env={
                    **{key: value for key, value in os.environ.items()
                       if key not in {"CLAUDE_CONFIG_DIR", "CODEX_HOME"}},
                    "HOME": str(home),
                    "DOTFILES_PYTHON": sys.executable,
                },
                check=False,
                capture_output=True,
                text=True,
                timeout=60,
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("unsupported Claude skill resource: tdd/invalid.bin", result.stderr)
            self.assertEqual(list(home.iterdir()), [])


class TestWritingQualityPolicy(unittest.TestCase):
    def test_source_comparison_requires_meaning_dimensions(self) -> None:
        policy = (REPO_ROOT / "common/rules/writing-output.md").read_text(encoding="utf-8")
        comparison = policy.partition("原文と照合する。")[0].rsplit("\n", 1)[-1]
        for term in (
            "符号", "単位", "集計指標", "数え方", "対象範囲", "対応関係",
            "完了状態", "行為者", "因果関係", "許可", "義務", "禁止", "約束",
        ):
            with self.subTest(term=term):
                self.assertIn(term, comparison)
        self.assertIn("途中の下書きだけでなく元資料とも照合", policy)
        self.assertIn("依頼にない作業や約束を追加しない", policy)


class TestGeneratedViews(unittest.TestCase):
    """読み取り専用の検査だけで、同じ正本から生成した配布物を共有する。"""

    @classmethod
    def setUpClass(cls) -> None:
        root = cls.enterClassContext(tempfile.TemporaryDirectory())
        cls.repo = copy_repository(Path(root))
        result = run_generator(cls.repo)
        if result.returncode:
            raise AssertionError(result.stderr)
        cls.generated = cls.repo / ".generated/ai-assets"

    def test_native_optional_skills_keep_license_and_provenance(self) -> None:
        manifest = json.loads((self.repo / "scripts" / ASSET_MANIFEST_NAME).read_text())
        for name in NATIVE_EXTRAS:
            with self.subTest(skill=name):
                self.assertIn(name, manifest["codex_native_skills"])
                self.assertNotIn(name, manifest["core_skills"])
                relative = Path("skills") / name
                source = self.repo / "codex" / relative
                plugin = self.generated / "plugins/dotfile-work-codex-extra" / relative
                for resource in ("SKILL.md", "LICENSE", "references/upstream.md"):
                    original = (source / resource).read_bytes()
                    self.assertEqual((plugin / resource).read_bytes(), original, resource)
                self.assertIn(b"GNU GENERAL PUBLIC LICENSE", (source / "LICENSE").read_bytes())
                self.assertFalse((self.generated / "claude" / relative).exists())
                self.assertFalse((self.generated / "plugins/dotfile-work-codex" / relative).exists())
                metadata = (plugin / "agents/openai.yaml").read_text()
                self.assertIn("allow_implicit_invocation: false", metadata)

    def test_deslop_preserves_behavior_and_assertion_coverage_before_removal(self) -> None:
        extra = self.generated / "plugins/dotfile-work-codex-extra/skills"
        core = self.generated / "plugins/dotfile-work-codex/skills"
        cleanup = (extra / "deslop/SKILL.md").read_text()
        section = cleanup.partition("## 3.")[2].partition("## Final report")[0]
        for term in ("tdd", "executable logic", "assertions", "before", "after", "same contract", "keep", "comments", "formatting", "reuse"):
            self.assertIn(term, section)
        self.assertTrue((core / "tdd/SKILL.md").is_file())
        self.assertIn("allow_implicit_invocation: false", (extra / "deslop/agents/openai.yaml").read_text())
        self.assertIn("Follow project authorization rules", section)

    def test_should_apply_the_same_output_review_to_both_runtimes(self) -> None:
        relative = Path("rules/writing-output.md")
        policy = (self.repo / "common" / relative).read_text(encoding="utf-8")
        for term in ("日本語のみ", "進捗", "質問", "委譲", "識別子", "既存のコメント"):
            self.assertIn(term, policy)
        instructions = (self.generated / "codex/global_AGENTS.md").read_text(encoding="utf-8")
        self.assertNotIn("別の言語を指定しない限り", instructions)
        self.assertNotIn("paths:", policy)
        self.assertEqual((self.generated / "claude" / relative).read_text(encoding="utf-8"), policy)
        self.assertEqual(instructions.count(policy.partition("\n")[2].strip()), 1)
        self.assertNotIn("<!-- writing-output-policy -->", instructions)

        self.assertIn("個別手順の形式と必須項目を優先", policy)
        self.assertIn("進捗と完了報告は字数より必要情報の保持を優先", policy)
        self.assertIn("直してから表示、保存、送信する", policy)
        self.assertIn("記載のない項目は補わない", policy)
        items = policy.split("\n- ")
        for topic, requirements in (
            ("設計相談", ("共通の前提は一度", "推奨", "利点", "欠点")),
            ("レビュー", ("同じ原因", "まとめ", "影響", "修正", "検証", "入力と期待値", "未実行", "別の文で")),
            ("進捗", ("完了", "次", "残件", "待ちの理由", "担当", "未定")),
            ("完了報告", ("検証の結果", "反映先", "失敗", "未確認", "操作", "期限")),
        ):
            with self.subTest(topic=topic):
                item = next((s for s in items if s.startswith(topic)), "")
                for term in requirements:
                    self.assertIn(term, item)
                if topic == "レビュー":
                    self.assertNotRegex(item, r"三文|100字")

        for phrase in (
            "直接編集", "何から何を生成", "どこに変更が反映", "食い違った", "何を優先", "推測で決めない",
            "カタカナのほうが伝わりやすい",
        ):
            self.assertIn(phrase, policy)
        for runtime in ("claude", "codex"):
            guide = (self.generated / runtime / "rules/natural-japanese.md").read_text(encoding="utf-8")
            self.assertNotIn("後で参照しない固有名", guide, runtime)
            self.assertIn("一度しか出てこなくても書く", guide, runtime)

        manifest = json.loads((self.generated / "manifest.json").read_text(encoding="utf-8"))
        for runtime, destination in (
            ("claude", ".claude/rules/writing-output.md"), ("codex", ".codex/AGENTS.md"),
        ):
            self.assertIn(destination, {entry["destination"] for entry in manifest["targets"][runtime]})

    def test_known_risks_are_in_both_default_instructions_and_review_workflows(self) -> None:
        targets = json.loads((self.generated / "manifest.json").read_text(encoding="utf-8"))["targets"]
        files = {
            entry["destination"]: self.generated / entry["source"]
            for runtime in ("claude", "codex")
            for entry in targets[runtime]
        }
        rule = "review-reporting.md"
        policy = (self.repo / "common/rules" / rule).read_text(encoding="utf-8").strip()
        self.assertTrue(policy.startswith("# "))
        self.assertNotIn("paths:", policy)
        self.assertIn("見つけた時点でユーザーに伝える", policy)
        self.assertRegex(policy, r"PR作成前.*完了報告.*照合")
        self.assertRegex(policy, r"CI.*検出できない")
        claude = files[f".claude/rules/{rule}"].read_text(encoding="utf-8")
        self.assertEqual(claude.strip(), policy)
        instructions = files[".codex/AGENTS.md"].read_text(encoding="utf-8")
        self.assertEqual(instructions.count(f"#{policy}"), 1)
        self.assertNotIn("<!-- review-reporting-policy -->", instructions)
        for workflow in (
            ".claude/commands/deep-review.md",
            ".codex/plugins/dotfile-work-codex/skills/deep-review/SKILL.md",
        ):
            with self.subTest(workflow=workflow):
                self.assertIn(rule, files[workflow].read_text(encoding="utf-8"))

    def test_ci_repair_routes_to_diagnosis_and_regression_only_when_needed(self) -> None:
        extra = self.generated / "plugins/dotfile-work-codex-extra/skills"
        core = self.generated / "plugins/dotfile-work-codex/skills"
        repair = (extra / "fix-ci/SKILL.md").read_text()
        diagnosis = repair.partition("## 3.")[2].partition("## 4.")[0]
        for term in (
            "systematic-debugging", "unknown", "competing", "previous repair",
            "steps 1-4", "Defer regression tests and repairs to section 4",
            "Reuse evidence", "syntax", "permissions",
        ):
            self.assertIn(term, diagnosis)
        edit = repair.partition("## 4.")[2].partition("## 5.")[0]
        for term in ("tdd", "behavior", "assertions", "reuse", "configuration-only"):
            self.assertIn(term, edit)
        self.assertTrue((core / "tdd/SKILL.md").is_file())
        self.assertTrue((core / "systematic-debugging/SKILL.md").is_file())
        self.assertIn("allow_implicit_invocation: false", (core / "systematic-debugging/agents/openai.yaml").read_text())
        self.assertIn("Commit and push only if", repair)
        self.assertIn("Never merge automatically", repair)
        for skills in (self.generated / "claude/skills", core):
            workflow = (skills / "systematic-debugging/SKILL.md").read_text()
            for term in ("再発", "knowledge-reuse", "読み取り", "現在の証拠", "初期化しない"):
                self.assertIn(term, workflow)

    def test_ui_design_review_is_required_for_screen_work_in_both_runtimes(self) -> None:
        """両環境で画面作業の必須指示から手順と判断例をたどれることを確認する。"""
        targets = json.loads((self.generated / "manifest.json").read_text())["targets"]
        relative = "skills/ui-design-review"
        source = self.repo / "common" / relative
        _, body = (source / "SKILL.md").read_text(encoding="utf-8").split("\n---\n", 1)
        # Codex は先頭の見出しの後にランタイム固有の説明を挿入する。
        steps = body.lstrip().partition("\n")[2].strip()
        references = ("references/decisions.md", "references/patterns.md")
        self.assertTrue(steps, "Missing review instructions")

        for runtime, home in (("claude", ".claude"), ("codex", ".codex/plugins/dotfile-work-codex")):
            with self.subTest(runtime=runtime):
                files = {entry["destination"]: self.generated / entry["source"] for entry in targets[runtime]}
                rule = files[f".{runtime}/rules/dads-design.md"].read_text(encoding="utf-8")
                scope = rule.partition("## 適用")[2].partition("## 設計前")[0]
                self.assertRegex(
                    scope,
                    r"UIや画面の設計・実装・変更・レビュー.*明示指定を待たずに `ui-design-review` を必ず適用する",
                )
                self.assertRegex(scope, r"バックエンドのみ.*文章校正のみ.*対象外")
                self.assertIn("画面に関わる部分だけ", scope)
                self.assertNotIn(steps, rule)

                prefix = f"{home}/{relative}"
                instructions = files[f"{prefix}/SKILL.md"].read_text(encoding="utf-8")
                header = instructions.split("\n---\n", 1)[0]
                self.assertIn("name: ui-design-review", header)
                self.assertRegex(header, r"(?m)^description:[ \t]+\S")
                self.assertIn(steps, instructions)
                for reference in references:
                    with self.subTest(reference=reference):
                        examples = (source / reference).read_text(encoding="utf-8").partition("\n")[2].strip()
                        self.assertTrue(examples, f"Missing reference content: {reference}")
                        self.assertIn(f"]({reference})", instructions)
                        self.assertIn(examples, files[f"{prefix}/{reference}"].read_text(encoding="utf-8"))
                if runtime == "claude":
                    self.assertNotIn("disable-model-invocation: true", instructions)
                else:
                    global_text = files[".codex/AGENTS.md"].read_text(encoding="utf-8")
                    self.assertRegex(global_text, r"設計・実装・変更・レビュー.*dads-design[.]md")
                    self.assertNotIn(steps, global_text)
                    policy = files[f"{prefix}/agents/openai.yaml"].read_text(encoding="utf-8")
                    self.assertIn("allow_implicit_invocation: true", policy)
                    self.assertNotIn("Explicit invocation recommended.", policy)

    def test_reconcile_schema_before_design_in_both_runtimes(self) -> None:
        for relative in (
            "claude/commands/feat.md",
            "plugins/dotfile-work-codex/skills/feat/references/claude-command.md",
        ):
            with self.subTest(relative=relative):
                content = (self.generated / relative).read_text(encoding="utf-8")
                section = content.partition("### 2.")[2].partition("\n##")[0]
                for term in ('DB設計案', 'ER図', 'マイグレーション', 'エンティティ', '新設', '無効状態', '矛盾'):
                    self.assertIn(term, section)

    def test_design_dependencies_and_testability_are_available_by_default(self) -> None:
        targets = json.loads((self.generated / "manifest.json").read_text())["targets"]
        core = self.generated / "plugins/dotfile-work-codex/skills"
        extra = self.generated / "plugins/dotfile-work-codex-extra/skills"
        for name in ("arch", "interface-first-design", "knowledge-reuse"):
            relative = f"skills/{name}/SKILL.md"
            for runtime, destination in (
                ("claude", f".claude/{relative}"),
                ("codex", f".codex/plugins/dotfile-work-codex/{relative}"),
            ):
                with self.subTest(runtime=runtime, skill=name):
                    self.assertIn(destination, {entry["destination"] for entry in targets[runtime]})
                    self.assertTrue((self.generated / runtime / relative).is_file())
            self.assertFalse((extra / name).exists())
            self.assertTrue((core / name / "SKILL.md").is_file())
            metadata = (core / name / "agents/openai.yaml").read_text()
            self.assertIn("allow_implicit_invocation: true", metadata)
            self.assertNotIn("Explicit invocation recommended.", metadata)
        for skills in (self.generated / "claude/skills", core):
            with self.subTest(skills=skills):
                consult = (skills / "consult/SKILL.md").read_text()
                self.assertRegex(consult, r"契約.*変更.*`interface-first-design`")
                self.assertRegex(consult, r"責務.*`arch`")
                self.assertIn("同じ判断では再実行しない", consult)
                self.assertIn("進行中なら、その比較に合流する", consult)
                design = (skills / "interface-first-design/SKILL.md").read_text()
                walkthrough = design.partition("### Step 4:")[2].partition("### Step 5:")[0]
                for term in ("../test-analysis/SKILL.md", "期待結果", "検証する層", "未確定", "読み取り", "再利用"):
                    self.assertIn(term, walkthrough)
                self.assertTrue((skills / "interface-first-design/../test-analysis/SKILL.md").is_file())
                arch = (skills / "arch/SKILL.md").read_text()
                self.assertIn("確定済みの契約とテスト条件を再利用", arch)

    def test_should_distribute_grilling_with_provenance_as_an_explicit_extra_skill(self) -> None:
        relative = Path("skills/grilling")
        source = self.repo / "common" / relative
        body = (source / "SKILL.md").read_text(encoding="utf-8").split("\n---\n", 1)[1]
        contract = body.lstrip().partition("\n")[2]
        provenance = (source / "references/upstream.md").read_text(encoding="utf-8")

        for runtime in ("claude", "codex", "plugins/dotfile-work-codex-extra"):
            with self.subTest(runtime=runtime):
                skill = self.generated / runtime / relative
                self.assertTrue((skill / "SKILL.md").read_text().endswith(contract))
                notice = (skill / "references/upstream.md").read_text()
                self.assertTrue(notice.endswith(provenance.partition("\n")[2]))
                if runtime == "claude":
                    self.assertIn("disable-model-invocation: true", (skill / "SKILL.md").read_text())
                else:
                    self.assertIn("allow_implicit_invocation: false", (skill / "agents/openai.yaml").read_text())
        self.assertFalse((self.generated / "plugins/dotfile-work-codex" / relative).exists())
        manifest = json.loads((self.generated / "manifest.json").read_text())
        for runtime, prefix in (
            ("claude", ".claude/skills/grilling"),
            ("codex", ".codex/plugins/dotfile-work-codex-extra/skills/grilling"),
        ):
            destinations = {entry["destination"] for entry in manifest["targets"][runtime]}
            self.assertIn(f"{prefix}/SKILL.md", destinations)
            self.assertIn(f"{prefix}/references/upstream.md", destinations)
        self.assertNotIn(
            ".codex/skills/grilling/SKILL.md",
            {entry["destination"] for entry in manifest["targets"]["codex"]},
        )

    def test_should_preserve_test_design_runtime_contracts_in_generated_views(self) -> None:
        relative = Path("skills/tdd/references/test-design-review.md")
        contract = (self.repo / "common" / relative).read_text(encoding="utf-8").partition("\n")[2]

        for runtime in ("claude", "codex", "plugins/dotfile-work-codex"):
            with self.subTest(runtime=runtime):
                output = (self.generated / runtime / relative).read_text(encoding="utf-8")
                self.assertTrue(output.endswith(contract), runtime)

    def test_should_ship_test_analysis_alongside_tdd(self) -> None:
        for runtime in ("claude", "plugins/dotfile-work-codex"):
            with self.subTest(runtime=runtime):
                skills = self.generated / runtime / "skills"
                tdd = (skills / "tdd/SKILL.md").read_text(encoding="utf-8")
                reference = "../test-analysis/SKILL.md"
                self.assertIn(f"]({reference})", tdd)
                linked_skill = (skills / "tdd" / reference).read_text(encoding="utf-8")
                self.assertIn("\nname: test-analysis\n", linked_skill)

        manifest = json.loads((self.generated / "manifest.json").read_text(encoding="utf-8"))
        for runtime, destination in (
            ("claude", ".claude/skills/test-analysis/SKILL.md"),
            ("codex", ".codex/plugins/dotfile-work-codex/skills/test-analysis/SKILL.md"),
        ):
            self.assertIn(destination, {entry["destination"] for entry in manifest["targets"][runtime]})

    def test_tdd_distributes_required_review_phases_in_both_runtimes(self) -> None:
        manifest = json.loads((self.generated / "manifest.json").read_text())
        for runtime, skill_root, qa_root in (
            ("claude", "claude/skills", "claude/skills/qa-nightmare"),
            ("codex", "plugins/dotfile-work-codex/skills", "codex/agents/qa-nightmare"),
        ):
            with self.subTest(runtime=runtime):
                skills = self.generated / skill_root
                tdd = (skills / "tdd/SKILL.md").read_text()
                test_list = tdd.partition("### Test list")[2].partition("### Independent")[0]
                verify = tdd.partition("### VERIFY")[2].partition("## Test doubles")[0]
                for section, phase, name in (
                    (test_list, "RED前", "test-analysis"),
                    (verify, "GREEN・REFACTOR後", "test-coverage-guard"),
                ):
                    reference = f"../{name}/SKILL.md"
                    self.assertRegex(section, rf"{phase}[^。\n]*必ず[^。\n]*\]\({reference}\)")
                    self.assertIn(f"\nname: {name}\n", (skills / "tdd" / reference).read_text())
                self.assertIn("必ず `qa-nightmare-preflight --checklist-only`", test_list)
                for term in ("全チェックリスト", "対象外", "未確認", "隔離", "本番", "再帰"):
                    self.assertIn(term, test_list)
                self.assertIn("失敗・利用不能ならチェックリストを直接読まず、未確認", test_list)
                self.assertIn("ソース来歴を持たないため、専用エージェントのdispatchには使わない", test_list)
                qa = self.generated / qa_root
                self.assertEqual(
                    (qa / "manifest.json").read_bytes(),
                    (self.repo / "common/qa-nightmare/manifest.json").read_bytes(),
                )
                for entry in json.loads((qa / "manifest.json").read_text())["checklists"]:
                    self.assertTrue((qa / "checklists" / entry["file"]).is_file())
                self.assertIn("同一サイクルのREDへ戻り", verify)
                self.assertIn("仕様未確定・環境不足・承認待ちは理由を示して保留", verify)
                self.assertIn("再現RED", verify)
                self.assertIn("全件mutationや追加reviewを一律に要求しない", verify)
                destination = (
                    ".claude/skills/test-coverage-guard/SKILL.md" if runtime == "claude"
                    else ".codex/plugins/dotfile-work-codex/skills/test-coverage-guard/SKILL.md"
                )
                self.assertIn(destination, {entry["destination"] for entry in manifest["targets"][runtime]})
        self.assertFalse(
            (self.generated / "plugins/dotfile-work-codex-extra/skills/test-coverage-guard").exists()
        )

    def test_refactoring_is_the_only_distributed_structure_workflow(self) -> None:
        source_manifest = json.loads((self.repo / "scripts" / ASSET_MANIFEST_NAME).read_text())
        self.assertNotIn("refactor", source_manifest["codex_native_skills"])
        self.assertNotIn("refactor", source_manifest["core_skills"])
        self.assertIn("refactoring", source_manifest["core_skills"])
        targets = json.loads((self.generated / "manifest.json").read_text())["targets"]
        for entries in targets.values():
            self.assertFalse(any("/skills/refactor/" in entry["destination"] for entry in entries))
        for runtime in ("claude", "codex", "plugins/dotfile-work-codex", "plugins/dotfile-work-codex-extra"):
            with self.subTest(runtime=runtime):
                self.assertFalse((self.generated / runtime / "skills/refactor").exists())
        core = self.generated / "plugins/dotfile-work-codex/skills"
        extra = self.generated / "plugins/dotfile-work-codex-extra/skills"
        self.assertFalse((extra / "refactoring").exists())
        self.assertIn("allow_implicit_invocation: false", (core / "refactoring/agents/openai.yaml").read_text())
        router = (core / "implementation-router/SKILL.md").read_text()
        self.assertIn("`refactoring`", router)
        self.assertNotIn("`refactor`", router)
        for skills in (self.generated / "claude/skills", core):
            body = (skills / "refactoring/SKILL.md").read_text()
            for term in (
                "適用する規則", "変更前", "baseline", "意味のある変更ごと",
                "編集前に `tdd`", "test-analysis", "QA Nightmare", "test-coverage-guard",
                "別サイクルを起動しない", "`feat`", "`fix`", "承認",
            ):
                self.assertIn(term, body)
        for runtime, destination in (
            ("claude", ".claude/skills/refactoring/SKILL.md"),
            ("codex", ".codex/plugins/dotfile-work-codex/skills/refactoring/SKILL.md"),
        ):
            self.assertIn(destination, {entry["destination"] for entry in targets[runtime]})

    def test_implementation_and_test_workflows_delegate_to_tdd(self) -> None:
        paths = [
            "claude/commands/feat.md",
            "claude/commands/fix.md",
            "claude/skills/refactoring/SKILL.md",
            "plugins/dotfile-work-codex/skills/refactoring/SKILL.md",
            *(
                f"plugins/dotfile-work-codex/skills/{name}/SKILL.md"
                for name in ("feat", "fix", "test")
            ),
        ]
        for relative in paths:
            with self.subTest(workflow=relative):
                content = (self.generated / relative).read_text()
                self.assertRegex(content, r"編集前に[^。\n]*`tdd`[^。\n]*読み")
                self.assertIn("test-analysis", content)
                self.assertIn("test-coverage-guard", content)
                self.assertIn("QA Nightmare", content)

    def test_link_acceptance_to_observations_in_both_runtimes(self) -> None:
        for relative in (
            "claude/skills/test-analysis/SKILL.md",
            "plugins/dotfile-work-codex/skills/test-analysis/SKILL.md",
        ):
            with self.subTest(relative=relative):
                content = (self.generated / relative).read_text(encoding="utf-8")
                section = content.partition("## ケースとレビュー")[2].partition("\n##")[0]
                for term in ('要件ID', 'テスト名', '根拠', '未検証', '受付', '配信'):
                    self.assertIn(term, section)
                verify = (self.generated / relative.replace("/test-analysis/", "/tdd/")).read_text()
                self.assertIn("要件ID", verify.partition("### VERIFY")[2].partition("\n##")[0])

    def test_renamed_asset_manifest_preserves_default_pipeline_contract(self) -> None:
        """default生成は正本manifestのcommandとtier分類に従う。"""

        manifest = json.loads(
            (self.repo / "scripts" / ASSET_MANIFEST_NAME).read_text(encoding="utf-8")
        )
        self.assertTrue(manifest["commands"])

        install_manifest = json.loads(
            (self.generated / "manifest.json").read_text(encoding="utf-8")
        )
        codex_destinations = {
            entry["destination"] for entry in install_manifest["targets"]["codex"]
        }
        for mapping in manifest["commands"]:
            skill = mapping["skill"]
            reference = mapping["reference"]
            source = mapping["source"]
            plugin = (
                "dotfile-work-codex"
                if skill in manifest["core_skills"]
                else "dotfile-work-codex-extra"
            )
            generated_reference = (
                self.generated / "codex" / "skills" / skill / reference
            )
            self.assertIn(
                f"source={source}", generated_reference.read_text(encoding="utf-8")
            )
            self.assertIn(
                f".codex/plugins/{plugin}/skills/{skill}/{reference}",
                codex_destinations,
            )

    def test_stop_repeated_hook_rejections_in_both_runtimes(self) -> None:
        for runtime in ("claude", "plugins/dotfile-work-codex-extra"):
            text = (self.generated / runtime / "skills/failure-logging/SKILL.md").read_text(encoding="utf-8")
            for term in ('PreToolUse', '2回', '再試行', '原文', '秘密', '解除条件'):
                self.assertIn(term, text, runtime)

    def test_visual_explanation_policy_reaches_both_runtimes(self) -> None:
        relative = Path("rules/natural-japanese.md")
        policy = (self.repo / "common" / relative).read_text(encoding="utf-8")
        heading = "## 説明に合う表現を選ぶ\n"
        section = policy.partition(heading)[2].split("\n## ", 1)[0].strip()
        self.assertTrue(section)
        for runtime in ("claude", "codex", "plugins/dotfile-work-codex"):
            with self.subTest(runtime=runtime):
                generated = (self.generated / runtime / relative).read_text(encoding="utf-8")
                actual = generated.partition(heading)[2].split("\n## ", 1)[0].strip()
                self.assertEqual(actual, section)

    def test_check_comments_against_behavior_in_both_runtimes(self) -> None:
        for relative in (
            "claude/commands/deep-review.md",
            "plugins/dotfile-work-codex/skills/deep-review/references/claude-command.md",
        ):
            with self.subTest(relative=relative):
                content = (self.generated / relative).read_text(encoding="utf-8")
                section = content.partition("### 2.")[2].partition("\n##")[0]
                for term in ("コメント", "APIドキュメント", "実装", "呼び出し側", "テスト", "影響"):
                    self.assertIn(term, section)

    def test_keep_commit_planning_read_only_in_both_runtimes(self) -> None:
        for relative in (
            "claude/commands/commit.md",
            "plugins/dotfile-work-codex/skills/commit-msg/references/claude-command.md",
        ):
            with self.subTest(relative=relative):
                content = (self.generated / relative).read_text(encoding="utf-8")
                section = content.partition("### 1.")[2].partition("\n##")[0]
                for term in ('分割案', '未ステージ', '未追跡', '依存順', 'git add', 'git reset'):
                    self.assertIn(term, section)
        native = (self.generated / "plugins/dotfile-work-codex/skills/commit-msg/SKILL.md").read_text()
        self.assertIn("split plan", native)
        self.assertIn("Do not stage", native)
        self.assertNotIn("If staged diff is empty, stop.", native)

    def test_check_test_scope_and_report_results_in_both_runtimes(self) -> None:
        for runtime in ("claude", "plugins/dotfile-work-codex"):
            text = (self.generated / runtime / "skills/tdd/SKILL.md").read_text(encoding="utf-8")
            with self.subTest(runtime=runtime):
                red = text.partition("### RED")[2].partition("\n##")[0]
                verify = text.partition("### VERIFY")[2].partition("\n##")[0]
                for term in ("実行前", "展開後", "存在", "全件実行"):
                    self.assertIn(term, red)
                for term in ("構文検査", "振る舞いのテスト", "0件"):
                    self.assertIn(term, verify)

    def test_measure_outcomes_without_guessing_in_both_runtimes(self) -> None:
        for relative in (
            "claude/skills/instruction-surface-audit/SKILL.md",
            "plugins/dotfile-work-codex-extra/skills/instruction-surface-audit/SKILL.md",
        ):
            with self.subTest(relative=relative):
                content = (self.generated / relative).read_text(encoding="utf-8")
                section = content.partition("## 1.")[2].partition("\n##")[0]
                for term in (
                    "初回承認率", "要件の再説明", "人が発見した見落とし", "同一原因の再発",
                    "フックの誤拒否率", "完了時間", "分母が0", "不明", "重複", "中央値",
                ):
                    self.assertIn(term, section)

    def test_measurement_routes_to_probes_and_coverage_only_if_necessary(self) -> None:
        core = self.generated / "plugins/dotfile-work-codex/skills"
        extra = self.generated / "plugins/dotfile-work-codex-extra/skills"
        for skills in (self.generated / "claude/skills", extra):
            optimize = (skills / "optimize/SKILL.md").read_text()
            self.assertIn("同条件の実測値があれば再利用", optimize)
            self.assertIn("計測が許可された", optimize)
            measure = (skills / "measure/SKILL.md").read_text()
            for term in ("`probe`", "仮説を区別", "局所", "承認", "撤去", "再計測"):
                self.assertIn(term, measure)
            for term in ("test-coverage-guard", "テスト削除の判断基準", "同じ契約違反", "正常", "旧検査を残す", "計測だけなら"):
                self.assertIn(term, measure)
        claude = self.generated / "claude/skills"
        self.assertTrue((claude / "test-coverage-guard/SKILL.md").is_file())
        guard_paths = [root / "test-coverage-guard/SKILL.md" for root in (core, extra)]
        self.assertEqual(sum(path.is_file() for path in guard_paths), 1)
        for name in ("measure", "probe"):
            self.assertIn("disable-model-invocation: true", (claude / name / "SKILL.md").read_text())
        for name in ("measure", "probe"):
            self.assertTrue((extra / name / "SKILL.md").is_file())
            self.assertIn("allow_implicit_invocation: false", (extra / name / "agents/openai.yaml").read_text())

    def test_generated_manifest_lists_link_sources_for_ai_targets(self) -> None:
        targets = json.loads((self.generated / "manifest.json").read_text())["targets"]
        for target, prefixes in (("claude", (".claude/",)), ("codex", (".codex/", ".agents/"))):
            listed = subprocess.run(
                [sys.executable, self.repo / "scripts" / GENERATOR.name, "--repo", self.repo,
                 "--list-target", target],
                cwd=self.repo, capture_output=True, text=True, timeout=60, check=True,
            )
            expected = []
            destinations = set()
            for entry in targets[target]:
                source = self.generated / entry["source"]
                destination = entry["destination"]
                self.assertTrue(destination.startswith(prefixes), destination)
                self.assertNotIn(destination, destinations)
                destinations.add(destination)
                self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), entry["sha256"], source)
                expected.append(f"{source.relative_to(self.repo)}:{destination}")
            self.assertTrue(expected, target)
            self.assertCountEqual(listed.stdout.splitlines(), expected, target)


class TestDadsDesignPolicy(unittest.TestCase):
    """Check the instruction contract, not the quality of model-generated designs."""

    def read_rule(self) -> str:
        path = REPO_ROOT / "common" / "rules" / "dads-design.md"
        self.assertTrue(path.is_file(), "The shared DADS rule must be distributed")
        return path.read_text(encoding="utf-8")

    def test_rule_is_unscoped_and_global_instructions_route_design_work(self) -> None:
        global_text = (REPO_ROOT / "codex" / "global_AGENTS.md").read_text()
        self.assertIn("dads-design.md", global_text)
        self.assertIn("DADS", global_text)
        rule = self.read_rule()
        self.assertTrue(rule.startswith("# DADS Design Baseline\n"))
        self.assertNotIn("paths:", rule)
        self.assertIn("明示的にDADSを指定しなくても", rule)
        self.assertIn("API/DB設計", rule)

    def test_all_foundations_have_primary_sources(self) -> None:
        rule = self.read_rule()
        base = "https://design.digital.go.jp/dads/foundations/"
        rows = rule.partition("## 基本デザインの確認項目")[2].partition("## 設計・実装中")[0].splitlines()
        for topic in (
            "color", "typography", "icon", "layout", "link-text", "spacing",
            "corner-shapes", "elevation", "alt-text",
        ):
            with self.subTest(topic=topic):
                self.assertTrue(
                    any(row.startswith("| ") and f"{base}{topic}/" in row for row in rows),
                    f"Missing foundation row: {topic}",
                )
        self.assertIn("確認日:", rule)
        self.assertIn("必須・推奨・作例", rule)

    def test_policy_covers_design_delegation_and_evidence_before_completion(self) -> None:
        rule = self.read_rule()
        for section in ("## 適用", "## 設計前", "## 設計・実装中", "## 出力前"):
            self.assertIn(section, rule)
        for required in ("委譲", "passed", "failed", "unverified", "not-applicable"):
            self.assertIn(required, rule)
        self.assertIn("未検証を準拠済みと報告しない", rule)
        self.assertIn("スクリーンショット", rule)
        self.assertIn("キーボード", rule)
        self.assertIn("無関係な画面", rule)

    def test_critical_constraints_do_not_turn_examples_into_requirements(self) -> None:
        rule = self.read_rule()
        for required in ("4.5:1", "3:1", "Yellow-300", "Black", "44x44", "24x24"):
            self.assertIn(required, rule)
        self.assertIn("システムフォント", rule)
        self.assertIn("768px", rule)
        self.assertIn("8px", rule)
        self.assertIn("固定しない", rule)

    def test_rule_does_not_bind_external_design_skill_names(self) -> None:
        rule = self.read_rule()
        for name in ("Product Design", "Claude Design", "frontend-design", "@Design"):
            self.assertNotIn(name, rule)
        self.assertIn("特定の製品名・スキル名", rule)


class TestCodexPluginCli(unittest.TestCase):
    def test_config_info_uses_the_bundled_launcher_and_selected_account(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo = copy_repository(root)
            result = run_generator(repo)
            self.assertEqual(result.returncode, 0, result.stderr)
            plugin = repo / ".generated/ai-assets/plugins/dotfile-work-codex"
            cli = plugin / "bin/codex-config-info.sh"
            home = root / "home"
            other = root / "other account"
            env = {"HOME": str(home), "PATH": f"{root}:{os.environ['PATH']}"}
            (root / "python3").write_text("#!/bin/sh\nexit 81\n")
            (root / "python3").chmod(0o755)
            for account, name in ((home / ".codex", "default"), (other, "selected")):
                skill = account / "skills" / name
                skill.mkdir(parents=True)
                (skill / "SKILL.md").touch()
                if account == other:
                    env["CODEX_HOME"] = str(other)
                with self.subTest(account=name):
                    result = subprocess.run([cli, "--skills", "--json"], cwd=root, env=env,
                                            capture_output=True, text=True, timeout=10)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(json.loads(result.stdout)["skills"]["skills"], [name])
            invalid = subprocess.run([cli, "--hoo"], cwd=root, env=env, capture_output=True, text=True, timeout=10)
            self.assertEqual(invalid.returncode, 1)
            self.assertEqual(invalid.stderr, "Unknown option: --hoo\n")


class TestUiMotionGuidance(unittest.TestCase):
    def test_motion_guidance_requires_reduced_motion_and_operation_checks(self) -> None:
        path = REPO_ROOT / "common/skills/ui-design-review/references/patterns.md"
        section = path.read_text(encoding="utf-8").partition("## 状態変化とモーション")[2]
        self.assertTrue(section)
        for term in (
            "prefers-reduced-motion", "2.3.3", "(Level AAA)", "2.2.2", "(Level A)",
            "5秒の条件がなく", "更新頻度の制御",
            "フォーカス", "連打", "transitionend", "transition: all",
        ):
            with self.subTest(term=term):
                self.assertIn(term, section)


if __name__ == "__main__":
    unittest.main()
