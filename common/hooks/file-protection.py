#!/usr/bin/env -S python3 -I
"""PreToolUse で .env へのアクセスと main/master でのコード変更を検査する。"""

from __future__ import annotations

import json
import re
import subprocess
import sys

TEMPLATES = {".env.example", ".env.sample", ".env.template", ".env.dist"}
DOC_OR_CONFIG = re.compile(r"\.(md|markdown|rst|txt|json|yaml|yml|toml|ini|conf|config)\Z", re.I)
PATCH_PATH = re.compile(r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$", re.M)
EXISTENCE_CHECK = re.compile(r"\s*(?:ls|test\s+-[fedrwx]|\[\s+-[fedrwx])\s+[^;&|<>()`\n]+(?:\s+2>\s*/dev/null)?")


def is_private_env(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return name not in TEMPLATES and re.search(r"\.env(?:\.|$)", name) is not None


def accesses_env(command: str) -> bool:
    # 単独の存在確認だけを除外する。シェルの展開やコマンドの実行は行わない。
    if EXISTENCE_CHECK.fullmatch(command.strip()):
        return False
    words = re.findall(r"""[^\s"';&|<>()`]+""", command)
    return any(is_private_env(word.removeprefix("--env-file=")) for word in words)


def target_paths(tool: str, data: dict) -> list[str]:
    if tool in {"apply_patch", "ApplyPatch"}:
        patch = data.get("command") or data.get("patch")
        return [path.strip() for path in PATCH_PATH.findall(patch)]
    return [data.get("file_path") or data.get("path")]


def deny(message: str) -> int:
    print(message, file=sys.stderr)
    return 2


def check_branch(cwd: str | None) -> int:
    result = subprocess.run(["git", "branch", "--show-current"], cwd=cwd, capture_output=True, text=True)
    branch = result.stdout.strip()
    if branch not in {"main", "master"}:
        return 0
    message = f"現在 {branch} ブランチです。コードファイルの変更は作業ブランチで行ってください。"
    return deny(f"[mainブランチ保護] {message}")


def check(event: dict) -> int:
    tool, data = event["tool_name"], event["tool_input"]
    if not isinstance(tool, str) or not tool.strip():
        return deny("[ファイル保護] 操作の種類を確認できません。")
    blocked = "[.env保護] .env へのアクセスを拒否しました。構造の確認には .env.example を参照してください。"
    if tool == "Bash":
        return deny(blocked) if accesses_env(data["command"]) else 0

    paths = target_paths(tool, data)
    if not paths or not all(isinstance(path, str) and path for path in paths):
        return deny("[ファイル保護] 対象パスを確認できません。")
    if any(map(is_private_env, paths)):
        return deny(blocked)
    if tool == "Read" or all(DOC_OR_CONFIG.search(path) for path in paths):
        return 0
    return check_branch(event.get("cwd"))


if __name__ == "__main__":
    if sys.argv[1:] in (["-h"], ["--help"]):
        print(__doc__)
        sys.exit(0)
    try:
        event = json.load(sys.stdin)
        status = check(event)
        if status == 0 and sys.argv[1:] == ["--tool-kind"]:
            sys.stdout.write("command\n" if event["tool_name"] == "Bash" else "file\n")
        sys.exit(status)
    except (AttributeError, KeyError, OSError, TypeError, ValueError):
        sys.exit(deny("[ファイル保護] 検査に失敗しました。フックの入力と実行環境を確認してください。"))
