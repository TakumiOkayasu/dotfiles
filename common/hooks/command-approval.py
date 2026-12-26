#!/usr/bin/env -S python3 -I
"""本人の承認が必要な操作だけを、単独で CLI の承認画面に渡す。"""

from __future__ import annotations

import ast
import json
import shlex
import sys
from pathlib import Path

# リンク先を解決せず、実際にフックを起動した設定ディレクトリで照合する。
ROOT = Path(__file__).absolute().parents[1]
OPERATORS = ";&|()<>$`\n"


def can_prompt(runtime: str, prefix: list[str]) -> bool:
    if runtime == "claude":
        permissions = json.loads((ROOT / "settings.json").read_text())["permissions"]
        return f"Bash({' '.join(prefix)} *)" in permissions["ask"]

    import tomllib

    config = tomllib.loads((ROOT / "config.toml").read_text())
    if config.get("approvals_reviewer") != "user" or config.get("approval_policy") != "on-request":
        return False
    # 配置先のルールを実行せず、生成されたリテラルの宣言だけを読む。
    rules = ast.parse((ROOT / "rules/command-safety.rules").read_text())
    for node in rules.body:
        if not isinstance(node, ast.Expr) or not isinstance(node.value, ast.Call):
            continue
        call = node.value
        if isinstance(call.func, ast.Name) and call.func.id == "prefix_rule":
            rule = {arg.arg: ast.literal_eval(arg.value) for arg in call.keywords}
            if rule.get("pattern") == prefix and rule.get("decision") == "prompt":
                return True
    return False


def approval_prefix(words: list[str], prompts: list[list[str]]) -> list[str] | None:
    # 実行位置だけを調べる。git grep ai-qcd などの検索引数はコマンドではない。
    while words and ("=" in words[0] or Path(words[0]).name in {"env", "command", "exec", "time"}):
        words = words[1:]
        while words and words[0].startswith("-"):
            words = words[1:]
    if not words:
        return None
    for prefix in prompts:
        if Path(words[0]).name != prefix[0]:
            continue
        if words[1:len(prefix)] == prefix[1:]:
            return prefix
        # git -C <dir> clean など、ネイティブの先頭一致に載らない形式。
        if len(prefix) > 1 and len(words) > 1 and words[1].startswith("-") and prefix[1] in words[2:]:
            return prefix
    return None


def check(event: dict, runtime: str) -> bool:
    command = event["tool_input"]["command"].strip()
    prompts = json.loads(Path(__file__).with_name("command-policy.json").read_text())["prompt"]
    lexer = shlex.shlex(command, posix=True, punctuation_chars=OPERATORS)
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    lexer.commenters = ""
    segments: list[list[str]] = [[]]
    try:
        tokens = list(lexer)
    except ValueError:
        # コメントなど、対象コマンドのない入力を承認検査で拒否しない。
        return not any(prefix[0] in command for prefix in prompts)
    for word in tokens:
        if word and all(c in OPERATORS for c in word):
            segments.append([])
        else:
            segments[-1].append(word)
    for words in segments:
        prefix = approval_prefix(words, prompts)
        if prefix is None:
            continue
        if len(segments) != 1 or words[:len(prefix)] != prefix:
            return False
        if event.get("permission_mode") not in {"default", "acceptEdits", "auto"}:
            return False
        return can_prompt(runtime, prefix)
    return True


if __name__ == "__main__":
    try:
        if check(json.load(sys.stdin), sys.argv[1] if len(sys.argv) > 1 else "codex"):
            sys.exit(0)
    except (AttributeError, ImportError, KeyError, OSError, SyntaxError, TypeError, ValueError):
        pass
    print("[実行承認] 本人が承認できる設定で対象コマンドを単独で実行してください。", file=sys.stderr)
    sys.exit(2)
