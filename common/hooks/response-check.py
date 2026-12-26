#!/usr/bin/env python3
"""Stop で応答の追従句と検証を伴わない完了報告を警告する。"""

import json
from pathlib import Path
import runpy
import subprocess
import sys

OPENINGS = (
    "you're right", "you are right", "you're absolutely right", "good question",
    "great question", "excellent question", "おっしゃる通り", "ご指摘の通り",
    "その通り", "いい質問", "良い質問", "鋭い指摘", "素晴らしい", "さすが",
)
CLAIMS = (
    "完了しました", "実装が完了", "修正が完了", "対応が完了", "実装できました",
    "修正できました", "対応できました", "実装しました", "修正しました",
    "対応しました", "完成しました", "完了です",
)
META = ("<task-notification>", "Stop hook feedback:", "Your tool call was malformed", "[Request interrupted")


def claude_turn(path: Path) -> tuple[str, list[dict]]:
    # 古い形式では最終応答がイベントに含まれない。直近のユーザー入力から集計する。
    lines = subprocess.check_output(["tail", "-n", "300", "--", path], text=True)
    text, tools = [], []
    for line in lines.splitlines():
        row = json.loads(line)
        if row.get("isSidechain") or row.get("isMeta"):
            continue
        role = row.get("type")
        content = row.get("message", {}).get("content", [])
        if isinstance(content, str):
            if role == "user" and not content.startswith(META):
                text.clear()
                tools.clear()
            continue
        for part in content:
            if part.get("type") == "text":
                if role == "user":
                    text.clear()
                    tools.clear()
                elif role == "assistant":
                    text.append(part["text"])
            elif (role, part.get("type")) in {("assistant", "tool_use"), ("user", "tool_result")}:
                tools.append(part)
    return "\n".join(text), tools


def tests_passed(event: dict, runtime: str, tools: list[dict]) -> bool:
    review = runpy.run_path(str(Path(__file__).with_name("tdd-review.py")))
    return review["has_test_evidence"](event, runtime, tools)


def check(event: dict, runtime: str) -> None:
    if event.get("stop_hook_active"):
        return
    text = event.get("last_assistant_message") or ""
    tools = []
    if not text and runtime == "claude" and event.get("transcript_path"):
        path = Path(event["transcript_path"])
        if path.is_file():
            text, tools = claude_turn(path)
    opening = text.lstrip(" \n\t>#*\"'`-")[:90].lower()
    warnings = []
    if any(word in opening for word in OPENINGS):
        warnings.append("[おべっか検出] 応答の冒頭で同意する場合は根拠も示してください。")
    if any(word in text for word in CLAIMS) and not tests_passed(event, runtime, tools):
        warnings.append("[完了報告チェック] テストの成功を確認できません。実行結果か未検証の範囲を示してください。")
    if warnings:
        print(json.dumps({"systemMessage": "\n".join(warnings)}, ensure_ascii=False))


if __name__ == "__main__":
    try:
        check(json.load(sys.stdin), sys.argv[1])
    except (OSError, AttributeError, KeyError, TypeError, ValueError, subprocess.CalledProcessError):
        # 応答上の注意は作業の終了を妨げない。
        sys.exit(0)
