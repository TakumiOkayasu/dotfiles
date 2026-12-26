#!/bin/sh
# PreCompact ではセッションの保存先を CLI ごとに分ける。
set -eu
case "${1:-}" in claude|codex) ;; *) exit 2 ;; esac
[ ! -t 0 ] || exit 0
parser=$(command -v jaq || command -v jq) || exit 0
input=$(cat)
cwd=$(printf '%s\n' "$input" | "$parser" -er '.cwd | strings | select(startswith("/"))' 2>/dev/null) || exit 0
state="$cwd/.$1"
directory="$state/checkpoints"
[ -d "$cwd" ] || exit 0
[ ! -L "$state" ] || exit 0
[ ! -L "$directory" ] || exit 0
[ ! -L "$directory/latest.md" ] || exit 0
[ ! -d "$directory/latest.md" ] || exit 0
transcript=$(printf '%s\n' "$input" | "$parser" -r '.transcript_path // ""')
trigger=$(printf '%s\n' "$input" | "$parser" -r '.trigger // "unknown"')

# 書き込みが完了するまで手動のチェックポイントを残す。
mkdir -p "$directory"
summary=$(mktemp "$directory/.latest.XXXXXX")
trap 'rm -f "$summary"' EXIT
{
    echo "# Pre-Compact Backup"
    echo ""
    echo "- **Timestamp:** $(date '+%Y-%m-%d %H:%M:%S')"
    printf '%s\n' "- **Trigger:** $trigger"
    echo "- **Branch:** $(git -C "$cwd" branch --show-current 2>/dev/null || echo 'N/A')"
    echo ""

    if [ -f "$transcript" ]; then
        echo "## User Requests (recent)"
        echo ""
        tail -n 500 "$transcript" | "$parser" -Rr '
            fromjson? | objects | .message | objects | select(.role == "user") | .content
            | if type == "array" then (.[] | objects | select(.type == "text") | .text) else . end
            | strings | gsub("\n"; " ") | "- " + .[0:200]
        '
        echo ""
    fi

    echo "## Recent Changes"
    echo ""
    if git -C "$cwd" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
        echo "### Uncommitted"
        git -C "$cwd" diff --name-only | head -n 20 | sed 's/^/- /'
        git -C "$cwd" diff --cached --name-only | head -n 20 | sed 's/^/- (staged) /'
        echo ""
        echo "### Recent Commits"
        git -C "$cwd" log --oneline -10 2>/dev/null | sed 's/^/- /'
    else
        echo "- (not a git repo)"
    fi
    echo ""

    if [ -f "$state/progress.md" ] && [ ! -L "$state/progress.md" ]; then
        echo "## PROGRESS.md (at compact time)"
        echo ""
        cat "$state/progress.md"
    fi
} > "$summary"

mv -f "$summary" "$directory/latest.md"
for old in "$directory"/progress-*.md "$directory"/pre-compact-*.md; do
    if [ -f "$old" ]; then rm -f "$old"; fi
done
