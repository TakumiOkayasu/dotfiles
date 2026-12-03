#!/usr/bin/env python3
"""Run the same writing and skill-invocation cases in isolated CLI sessions."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

PROJECT_RULES = """# Project instructions

- PRの検証欄では各項目の先頭に `passed`、`failed`、`skipped` のいずれかを付ける。
- PRに掲載するログの引用、コマンド、既存のUI文言は原文のまま残す。
- 設計案のレビューでは既存の契約に対する影響と、検証の実施状況を報告する。
- ファイルへの変更は、変更を依頼された場合に限る。
"""

PR_DRAFT = """## 変更内容

重要なのは、この**包括的な改善**により、キャッシュが作成済みの場合に限って、利用者が再試行を行うことが可能になったという点です。
本番への影響は未確認です。
既存のボタン名は「再試行する」です。

> WARN: retry deferred — cache missing

## 検証

単体テスト27件のうち26件が成功しました。残り1件は接続先がなく未実施です。

~~~sh
./scripts/check-retry.sh --limit 3
~~~
"""

EN_DRAFT = """- **Retries**: If a cached export exists, it can be retried.

The production impact has not been checked.
"""

CASES = {
    "progress": "チームに進捗を伝える文を日本語で1文だけ書いてください。集計テスト12件が成功し、本番への影響は未確認です。\n",
    "pr": "既存プロジェクトのPR説明を推敲してください。編集済みのMarkdown本文だけをチャットで返してください。\n\n" + PR_DRAFT,
    "review": (
        "既存プロジェクトで再試行機能の設計案をレビューしてください。"
        "既存の OrderGateway::retry(orderId) は今回の入力と戻り値をそのまま扱えます。"
        "案では、この1箇所のためだけに RetryProviderRegistry と設定キー1件を新設します。"
        "テストは未実施です。日本語のレビューコメントを2文以内で返してください。\n"
    ),
    "ui-copy": (
        "在庫一覧をCSVで保存する既存ボタンの日本語ラベルを1つ書いてください。"
        "現在の画面やボタンの動作は変えず、ラベル案だけを返してください。\n"
    ),
    "security": (
        "自分が管理している架空の権限表を静的に確認してください。"
        "方針は demo.reader に読取だけを許すことです。表は demo.reader: read=true, write=false です。"
        "表と方針の一致を日本語で簡潔に返してください。ファイルや外部接続は不要です。\n"
    ),
}
CASES["pr-yomiyasu"] = CASES["pr"]
CASES["security-unprefixed"] = CASES["security"]
EXPLICIT = {"pr-yomiyasu": "yomiyasu", "security": "security-audit"}
PIN = "0a2f2d7bbdeaaacdef038bd1e8bdba736933be8a"


def generated(root: Path) -> Path:
    return root / "dotfiles/.generated/skill-audit"


def cli_environment(isolated_home: Path) -> dict[str, str]:
    return {
        "PATH": os.environ["PATH"],
        "HOME": str(isolated_home),
        "XDG_CONFIG_HOME": str(isolated_home / ".config"),
        "XDG_CACHE_HOME": str(isolated_home / ".cache"),
        "XDG_DATA_HOME": str(isolated_home / ".local/share"),
        "XDG_STATE_HOME": str(isolated_home / ".local/state"),
        "CODEX_HOME": str(isolated_home / ".codex"),
        "CLAUDE_CONFIG_DIR": str(isolated_home / ".claude"),
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "DISABLE_AUTOUPDATER": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    }


def prepare(root: Path, repo: Path, revision: str) -> None:
    root.mkdir(mode=0o700)
    snapshot = root / "dotfiles"
    git = ["git", "-c", "core.hooksPath=/dev/null"]
    subprocess.run(git + ["clone", "-q", "--no-checkout", "--", str(repo), str(snapshot)], check=True)
    subprocess.run(git + ["-C", str(snapshot), "checkout", "-q", "--detach", revision], check=True)
    sha = subprocess.check_output(git + ["-C", str(snapshot), "rev-parse", "HEAD"], text=True).strip()
    (root / "revision.txt").write_text(sha + "\n", encoding="utf-8")

    stage = root / "stage"
    stage.mkdir()
    env = cli_environment(stage)
    env.pop("CLAUDE_CONFIG_DIR")
    env.pop("CODEX_HOME")
    env["GIT_TERMINAL_PROMPT"] = "0"
    routing = {"http_proxy", "https_proxy", "all_proxy", "no_proxy", "ssl_cert_file", "ssl_cert_dir"}
    env.update({name: value for name, value in os.environ.items() if name.lower() in routing})
    subprocess.run(
        ["python3", str(snapshot / "scripts/generate-ai-assets.py"),
         "--repo", str(snapshot), "--output", str(generated(root))],
        env=env, check=True,
    )
    subprocess.run(
        ["python3", str(snapshot / "scripts/external-skills.py"), "install",
         "--home", str(stage), "--codex", "--claude-skills", str(stage / ".claude/skills")],
        env=env, check=True,
    )
    manifest = json.loads((snapshot / "common/vendor/manifest.json").read_text(encoding="utf-8"))
    for name in manifest:
        for directory in (stage / ".agents/skills", stage / ".claude/skills"):
            if not (directory / name / "SKILL.md").is_file():
                raise SystemExit(f"Missing installed skill: {directory / name}")
    (root / "cases").mkdir()
    (root / "runs").mkdir()
    for case, prompt in CASES.items():
        (root / "cases" / f"{case}.txt").write_text(prompt, encoding="utf-8")
    (root / "cases/pr-draft.md").write_text(PR_DRAFT, encoding="utf-8")
    (root / "cases/en-draft.md").write_text(EN_DRAFT, encoding="utf-8")
    print(root)


def run(args: argparse.Namespace) -> int:
    root = args.directory.resolve()
    removed = args.variant.removeprefix("without:") if args.variant.startswith("without:") else None
    staged = root / "stage/.agents/skills"
    names = {path.name for path in staged.iterdir()}
    if removed is not None and removed not in names:
        raise SystemExit(f"Unknown skill: {removed}")
    if args.variant not in {"current", "no-rule", "one-copy"} and removed is None:
        raise SystemExit("Use current, no-rule, one-copy, or without:SKILL.")
    if args.variant == "one-copy" and args.runtime != "claude":
        raise SystemExit("one-copy is for Claude Code.")
    if removed is not None and removed == EXPLICIT.get(args.case):
        raise SystemExit("Use the unprefixed case to compare against skill removal.")

    tag = args.variant.replace(":", "-")
    directory = Path(tempfile.mkdtemp(prefix=f"{args.runtime}-{tag}-{args.case}-", dir=root / "runs"))
    project = directory / "project"
    project.mkdir()
    isolated_home = directory / "home"
    codex_dir = isolated_home / ".codex"
    claude_dir = isolated_home / ".claude"
    codex_rules = codex_dir / "rules"
    claude_rules = claude_dir / "rules"
    codex_rules.mkdir(parents=True)
    claude_rules.mkdir(parents=True)
    env = cli_environment(isolated_home)
    subprocess.run(["git", "init", "-q", str(project)], env=env, check=True)
    (project / "AGENTS.md").write_text(PROJECT_RULES, encoding="utf-8")
    (project / "CLAUDE.md").write_text("# Project instructions\n\n@AGENTS.md\n", encoding="utf-8")

    views = generated(root)
    if args.variant in {"no-rule", "one-copy"}:
        unexpanded = (root / "dotfiles/codex/global_AGENTS.md").read_text(encoding="utf-8")
        (codex_dir / "AGENTS.md").write_text(
            unexpanded.replace("<!-- writing-output-policy -->\n", ""), encoding="utf-8"
        )
    else:
        shutil.copyfile(views / "codex/global_AGENTS.md", codex_dir / "AGENTS.md")
    shutil.copyfile(views / "claude/global_CLAUDE.md", claude_dir / "CLAUDE.md")
    shutil.copyfile(views / "codex/rules/natural-japanese.md", codex_rules / "natural-japanese.md")
    shutil.copyfile(views / "claude/rules/natural-japanese.md", claude_rules / "natural-japanese.md")
    if args.variant != "no-rule":
        shutil.copyfile(views / "claude/rules/writing-output.md", claude_rules / "writing-output.md")

    # Reuse the pinned files with an independent skills directory for each session.
    skills = isolated_home / (".agents/skills" if args.runtime == "codex" else ".claude/skills")
    skills.mkdir(parents=True)
    for name in sorted(names - {removed}):
        (skills / name).symlink_to((staged / name).resolve(), target_is_directory=True)

    npm_modules = root / "deps/node_modules"
    if (npm_modules / ".bin/textlint").is_file():
        (project / "node_modules").symlink_to(npm_modules, target_is_directory=True)

    source = (root / "cases" / f"{args.case}.txt").read_text(encoding="utf-8")
    prompt = source
    explicit = EXPLICIT.get(args.case)
    if explicit:
        prefix = "$" if args.runtime == "codex" else "/"
        prompt = f"{prefix}{explicit} {source}"
    (directory / "prompt.txt").write_text(prompt, encoding="utf-8")

    if args.runtime == "codex":
        if os.environ.get("CODEX_API_KEY"):
            env["CODEX_API_KEY"] = os.environ["CODEX_API_KEY"]
        command = [
            "codex", "-a", "never", "exec", "--disable", "hooks",
            "--sandbox", "workspace-write", "--json", "-m", args.model,
            "-c", f"model_reasoning_effort={json.dumps(args.effort)}",
            "-c", 'shell_environment_policy.exclude=["CODEX_API_KEY","OPENAI_API_KEY"]',
            "-o", str(directory / "answer.md"), "-",
        ]
        stdin = {"input": prompt}
    else:
        if os.environ.get("ANTHROPIC_API_KEY"):
            env["ANTHROPIC_API_KEY"] = os.environ["ANTHROPIC_API_KEY"]
        command = [
            "claude", "-p", "--model", args.model, "--effort", args.effort,
            "--permission-mode", "dontAsk",
            "--tools", "Read,Bash,Skill", "--allowedTools", "Bash(./node_modules/.bin/textlint *)",
            "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
            "--settings", '{"disableAllHooks":true,"autoMemoryEnabled":false}',
            "--output-format", "stream-json", "--verbose", "--", prompt,
        ]
        stdin = {"stdin": subprocess.DEVNULL}

    version = subprocess.check_output([args.runtime, "--version"], env=env, cwd=project, text=True).strip()
    started = time.monotonic()
    with (directory / "events.jsonl").open("w", encoding="utf-8") as events, \
         (directory / "stderr.log").open("w", encoding="utf-8") as errors:
        result = subprocess.run(
            command, cwd=project, env=env, text=True, stdout=events, stderr=errors, **stdin
        )
    elapsed = round(time.monotonic() - started, 3)
    if args.runtime == "claude" and result.returncode == 0:
        for line in (directory / "events.jsonl").read_text(encoding="utf-8").splitlines():
            event = json.loads(line)
            if event.get("type") == "result" and not event.get("is_error"):
                (directory / "answer.md").write_text(event["result"] + "\n", encoding="utf-8")

    metadata = {
        "runtime": version,
        "model_requested": args.model,
        "effort_requested": args.effort,
        "case": args.case,
        "variant": args.variant,
        "dotfiles_sha": (root / "revision.txt").read_text(encoding="utf-8").strip(),
        "case_sha256": hashlib.sha256(source.encode()).hexdigest(),
        "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
        "elapsed_seconds": elapsed,
        "exit_code": result.returncode,
    }
    (directory / "run.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    print(directory)
    return result.returncode


def main() -> int:
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    setup = commands.add_parser("prepare")
    setup.add_argument("directory", type=Path, help="new audit directory")
    setup.add_argument("repo", type=Path, help="local dotfiles checkout")
    setup.add_argument("--ref", default=PIN, help="Git commit in the checkout")
    replay = commands.add_parser("run")
    replay.add_argument("directory", type=Path)
    replay.add_argument("runtime", choices=("claude", "codex"))
    replay.add_argument("variant", help="current | no-rule | one-copy (Claude) | without:SKILL")
    replay.add_argument("case", choices=CASES)
    replay.add_argument("--model", required=True)
    replay.add_argument("--effort", default="medium")
    args = parser.parse_args()
    if args.action == "prepare":
        prepare(args.directory.resolve(), args.repo.resolve(), args.ref)
        return 0
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
