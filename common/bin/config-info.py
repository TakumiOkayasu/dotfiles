#!/usr/bin/env python3
"""SessionStart と手動確認用に登録済み hooks、skills、failure log を表示する。"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shlex
import sys
from typing import Any


def parse_options(runtime: str, argv: list[str]) -> argparse.Namespace:
    name = "Claude Code" if runtime == "claude" else "Codex"
    parser = argparse.ArgumentParser(
        prog=f"{runtime}-config-info.sh", description=f"{name} 設定情報を出力", allow_abbrev=False,
    )
    parser.add_argument("--all", action="store_true", help="すべての情報を表示 (デフォルト)")
    parser.add_argument("--hooks", action="store_true", help="hooks 一覧のみ")
    parser.add_argument("--skills", action="store_true", help="skills 一覧のみ")
    parser.add_argument("--failures", action="store_true", help="failure_log 情報のみ")
    parser.add_argument("--json", action="store_true", help="JSON形式で出力")
    parser.add_argument("--quiet", "-q", action="store_true", help="ヘッダーなしで出力")
    args, unknown = parser.parse_known_args(argv)
    if unknown:
        sys.exit(f"Unknown option: {unknown[0]}")
    if not (args.hooks or args.skills or args.failures):
        args.all = True
    return args


def read_settings(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        with path.open("rb") as source:
            if path.suffix == ".toml":
                try:
                    import tomllib
                except ImportError:
                    print(f"Python 3.11 以上が必要です: {path}", file=sys.stderr)
                    return {}
                settings = tomllib.load(source)
            else:
                settings = json.load(source)
    except (OSError, ValueError):
        # 構文エラーには設定値が含まれることがある。
        print(f"設定を読み込めません: {path}", file=sys.stderr)
        return {}
    hooks = settings.get("hooks") if isinstance(settings, dict) else None
    return hooks if isinstance(hooks, dict) else {}


def command_name(hook: Any) -> str:
    command = hook.get("command") if isinstance(hook, dict) else None
    if not isinstance(command, str):
        return ""
    # 実行・変数展開をせず、環境変数の値や引数は表示しない。
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    try:
        while True:
            start = lexer.instream.tell()
            word = lexer.get_token()
            if not word or "$(" in word or "`" in word or word[0] in "();<>|&":
                return ""
            if not re.match(r"\s*[A-Za-z_][A-Za-z0-9_]*=", command[start:]):
                return Path(word).name
    except ValueError:
        return ""


def collect_hooks(paths: dict[Path, str]) -> list[dict[str, Any]]:
    hooks = []
    for path in paths:
        for event, groups in read_settings(path).items():
            if not isinstance(groups, list):
                continue
            for group in groups:
                if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
                    continue
                commands = [name for hook in group["hooks"] if (name := command_name(hook))]
                matcher = group.get("matcher") or "*"
                if commands and isinstance(matcher, str):
                    hooks.append({
                        "event": event, "matcher": matcher,
                        "commands": commands, "file": str(path),
                    })
    return hooks


def collect_skills(directories: list[Path]) -> dict[str, Any]:
    names = sorted({
        skill.parent.name for directory in directories
        for skill in directory.glob("*/SKILL.md") if skill.is_file()
    })
    return {"count": len(names), "skills": names}


def collect_failures(path: Path) -> dict[str, Any]:
    count, latest = 0, ""
    if path.is_file():
        with path.open(encoding="utf-8", errors="replace") as log:
            for line in log:
                if line.startswith("## "):
                    count += 1
                    latest = line[3:].rstrip("\n")
    return {"count": count, "file": str(path), "latest": latest}


def print_report(
    report: dict[str, Any], labels: dict[Path, str], directories: list[Path], quiet: bool,
) -> None:
    if "hooks" in report:
        if not quiet:
            print("🔗 CONFIGURED HOOKS:")
        current = None
        for hook in report["hooks"]:
            if hook["file"] != current:
                current = hook["file"]
                print(f"  [{labels[Path(current)]}]")
            print(f"    {hook['event']}[{hook['matcher']}]: {','.join(hook['commands'])}")
        if not quiet:
            print()

    if "skills" in report:
        if not quiet:
            print("📚 AVAILABLE SKILLS:")
        skills = report["skills"]["skills"]
        separator = " / " if skills else " or "
        location = separator.join(map(str, directories))
        if len(directories) == 1:
            location += "/"
        if skills:
            print(f"  {len(skills)} skill(s) in {location}")
            print("  " + ", ".join(skills[:10]))
            if len(skills) > 10:
                print(f"  ... and {len(skills) - 10} more")
        else:
            print(f"  No skills found in {location}")
        if not quiet:
            print()

    failures = report.get("failures")
    if failures and failures["count"]:
        if not quiet:
            print("⚠️  FAILURE LOG:")
        print(f"  {failures['count']} failure(s) recorded in {failures['file']}")
        if failures["latest"]:
            print(f"  Latest: {failures['latest']}")
        if not quiet:
            print()


def main(runtime: str, argv: list[str]) -> None:
    args = parse_options(runtime, argv)
    if runtime == "claude":
        root = Path(os.getenv("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
        directories = [root / "skills"]
        project = Path(".claude")
        files = ("settings.json",)
        local = "settings.local.json"
    else:
        root = Path(os.getenv("CODEX_HOME") or Path.home() / ".codex")
        directories = [Path.home() / ".agents/skills", root / "skills"]
        project = Path.cwd() / ".codex"
        files = ("config.toml", "hooks.json")
        local = "hooks.local.json"

    paths = {root / name: f"Global: {root / name}" for name in files}
    if root.absolute() != project.absolute():
        for name in files:
            paths[project / name] = f"Project: .{runtime}/{name}"
    paths[project / local] = f"Local: .{runtime}/{local}"

    report: dict[str, Any] = {}
    if args.all or args.hooks:
        report["hooks"] = collect_hooks(paths)
    if args.all or args.skills:
        report["skills"] = collect_skills(directories)
    if args.all or args.failures:
        report["failures"] = collect_failures(Path(f"{runtime}_tmp/failure_log.md"))

    if args.json:
        print(json.dumps(report, ensure_ascii=False))
    else:
        print_report(report, paths, directories, args.quiet)


if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in ("claude", "codex"):
        sys.exit("Usage: config-info.py {claude,codex} [options]")
    main(sys.argv[1], sys.argv[2:])
