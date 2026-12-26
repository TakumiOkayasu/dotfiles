#!/bin/sh
# 言語イメージのタグを検査する。診断にコマンドや引数を含めない。

# stdin からJSON入力を読み取る
if [ -t 0 ]; then
    exit 0
fi

INPUT=$(cat)

# jaq優先、jqフォールバック（見つからない場合は空文字→許可）
JQ=$(command -v jaq 2>/dev/null || command -v jq 2>/dev/null || echo "")
if [ -n "$JQ" ]; then
    CMD=$(printf '%s\n' "$INPUT" | "$JQ" -r '.tool_input.command // ""' 2>/dev/null) || CMD=""
else
    CMD=""
fi

# コマンドが空なら即許可
if [ -z "$CMD" ]; then
    exit 0
fi

# docker関連コマンドのみチェック
printf '%s\n' "$CMD" | grep -qE 'docker.*(run|build|pull|from)' || exit 0

# 言語/ランタイムイメージ
LANGS="python|node|golang|go|openjdk|ruby|rust|php|perl|swift|elixir|erlang|haskell|julia|dotnet"

# Claude Code は数値タグを拒否する。Codex は従来どおり引数なしで呼ぶ。
if [ "${1:-}" = "--reject-numbered" ]; then
    if printf '%s\n' "$CMD" | grep -qE "(${LANGS}):[0-9]"; then
        echo "[バージョン固定検知] この設定では言語イメージに数値タグを指定できません。" >&2
        echo "推奨: python:slim, node:slim, golang:alpine 等" >&2
        exit 2
    fi
elif printf '%s\n' "$CMD" | grep -qE "(${LANGS}):(latest|slim|alpine|bookworm|bullseye)([[:space:]\"';]|$)"; then
    echo "[バージョン未固定] プロジェクトで使う言語バージョンをタグに指定してください。" >&2
    echo "例: python:3.14-slim" >&2
    exit 2
fi

exit 0
