#!/bin/sh
# hook-dispatcher.sh - Codex hook entrypoint aggregator
#
# Codex requires hook commands to be reviewed before execution. Registering every
# small guard script separately makes first-run review noisy, so inline hooks in
# config.toml call this dispatcher once per event to run the local guard set.

# set -e を使わない（個別 hook の exit 2 を正しく伝播するため）

EVENT="${1:-}"

if SCRIPT_DIR=$(cd "$(dirname "$0")" 2>/dev/null && pwd -P); then
    :
else
    SCRIPT_DIR=$(dirname "$0")
fi

if [ -t 0 ]; then
    INPUT=""
else
    INPUT=$(cat)
fi

JQ=$(command -v jaq 2>/dev/null || command -v jq 2>/dev/null || echo "")
if [ -n "$INPUT" ] && [ -n "$JQ" ]; then
    TOOL_NAME=$(printf '%s\n' "$INPUT" | "$JQ" -r '.tool_name // ""' 2>/dev/null) || TOOL_NAME=""
else
    TOOL_NAME=""
fi

run_hook() {
    _hook="$1"
    if [ ! -f "${SCRIPT_DIR}/${_hook}" ] || [ ! -x "${SCRIPT_DIR}/${_hook}" ]; then
        [ "${2:-}" = required ] || return 0
        echo "hook-dispatcher.sh: ${_hook} を実行できません。フックの配置と実行権限を確認してください。" >&2
        exit 2
    fi

    if [ -n "$INPUT" ]; then
        printf '%s\n' "$INPUT" | "${SCRIPT_DIR}/${_hook}"
    else
        "${SCRIPT_DIR}/${_hook}"
    fi
    _status=$?

    # exit 2 は Codex/Claude hook の明示ブロックとして扱う。
    [ "$_status" -eq 2 ] && exit 2
    if [ "$_status" -ne 0 ]; then
        if [ "${2:-}" = required ]; then
            echo "hook-dispatcher.sh: ${_hook} の検査に失敗しました (終了コード ${_status})。" >&2
            exit 2
        fi
        echo "hook-dispatcher.sh: ${_hook} exited with ${_status}; continuing" >&2
    fi
    return 0
}

case "$EVENT" in
    pre-tool-use)
        run_hook rules-guard.sh
        run_hook file-protection.py required
        case "$TOOL_NAME" in
            Bash|"")
                run_hook destructive-command-block.sh
                run_hook docker-build-check.sh
                run_hook language-version-check.sh
                run_hook local-command-block.sh
                run_hook admin-command-block.sh required
                run_hook secret-leak-check.sh required >&2
                ;;
        esac
        if [ "$TOOL_NAME" = Bash ]; then
            run_hook command-approval.py required
        fi
        run_hook tdd-review.py
        ;;
    post-tool-use)
        run_hook tdd-review.py
        run_hook rules-enforce.sh
        ;;
    user-prompt-submit)
        run_hook tdd-review.py
        CODEX_RULES_CONTEXT_MODE=simple-engineering
        export CODEX_RULES_CONTEXT_MODE
        run_hook rules-inject.sh
        unset CODEX_RULES_CONTEXT_MODE
        ;;
    pre-compact)
        run_hook pre-compact-backup.sh
        ;;
    stop)
        run_hook rules-enforce.sh
        ;;
    session-start)
        run_hook rules-inject.sh
        run_hook session-start-reminder.sh
        run_hook session-resume.sh
        run_hook project-environment-check.sh
        run_hook primary-source-reminder.sh
        ;;
    *)
        echo "hook-dispatcher.sh: unknown event: ${EVENT}" >&2
        exit 0
        ;;
esac

exit 0
