#!/bin/sh
# SessionStart は session-memory.md の作業状態を CLI ごとに復元する。
case "${1:-}" in claude|codex) ;; *) exit 2 ;; esac
[ ! -t 0 ] || exit 0
parser=$(command -v jaq || command -v jq) || exit 0
input=$(cat) || exit 0
cwd=$(printf '%s\n' "$input" | "$parser" -er '.cwd | strings | select(startswith("/"))' 2>/dev/null) || exit 0
state="$cwd/.$1"
[ -d "$cwd" ] || exit 0
[ ! -L "$state" ] || exit 0
source_event=$(printf '%s\n' "$input" | "$parser" -r '.source // ""') || exit 0
[ "$source_event" != clear ] || exit 0

restored=false
if [ "$source_event" = compact ]; then
    echo "圧縮前の作業状況を確認してください。"
    restored=true
fi

progress="$state/progress.md"
if [ -f "$progress" ] && [ ! -L "$progress" ]; then
    printf '\n## 作業状況 (全文は .%s/progress.md)\n' "$1"
    awk '
        /^## / { task = /現在のタスク/; log_section = /判断ログ/; lines = 0 }
        /^- \[ \]/ { pending++ }
        task || /^- \[ \]/ || (log_section && lines++ < 10) { print }
        END { if (pending) printf "未完了タスク %d件\n", pending }
    ' "$progress"
    restored=true
fi

case "$source_event" in
    resume|compact)
        checkpoint="$state/checkpoints/latest.md"
        if [ ! -L "$state/checkpoints" ] && [ -f "$checkpoint" ] && [ ! -L "$checkpoint" ]; then
            printf '\n## 最終チェックポイント (先頭40行)\n'
            head -n 40 "$checkpoint"
            restored=true
        fi
        ;;
esac

case "$source_event" in
    startup|resume)
        branch=$(git -C "$cwd" branch --show-current 2>/dev/null) || branch=""
        case "$branch" in
            ""|main|master|HEAD) ;;
            *)
                task=$(printf '%s' "$branch" | tr '/' '-')
                note="$state/notes/$task.md"
                if [ ! -L "$state/notes" ] && [ -f "$note" ] && [ ! -L "$note" ]; then
                    printf '\n## 作業ノート (%s)\n' "$task"
                    cat "$note"
                    restored=true
                fi
                ;;
        esac
        ;;
esac

if [ "$restored" = true ]; then
    printf '\n前回の作業を継続し、.%s/progress.md を更新してください。\n' "$1"
fi
