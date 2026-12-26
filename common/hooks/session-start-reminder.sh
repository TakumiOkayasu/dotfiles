#!/bin/sh

case "${1:-}" in
    claude) root=${CLAUDE_CONFIG_DIR:-$HOME/.claude}; guides=CLAUDE.md ;;
    codex)  root=${CODEX_HOME:-$HOME/.codex}; guides='AGENTS.md / SUBAGENTS.md' ;;
    *) exit 2 ;;
esac
case "$root" in
    /*) ;;
    *) echo "設定ディレクトリには絶対パスを指定してください。" >&2; exit 2 ;;
esac

printf '%s\n' \
    "$guides と作業に必要なルールを確認し、不明点は一次資料を調べてから相談してください。" \
    'main / master でのコード変更は避け、作業ブランチでテストの失敗を確認してから実装し、リファクタリングしてください。' \
    '実行にはプロジェクトのコマンドかコンテナを使い、管理者権限は使わないでください。' \
    'git commit と git push はユーザーが行います。' ''

info="$root/bin/$1-config-info.sh"
if [ -x "$info" ]; then
    "$info" --all
else
    printf '%s を実行できません。\n' "$info" >&2
fi

# Claude 専用の外部スキルは更新スクリプトが実行間隔を管理する。
if [ "$1" = claude ] && [ -x "$root/bin/skills-update.sh" ]; then
    "$root/bin/skills-update.sh" --quiet 2>&1
fi
exit 0
