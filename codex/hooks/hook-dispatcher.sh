#!/bin/sh
# hook-dispatcher.sh - Codex hook entrypoint aggregator
#
# Codex requires hook commands to be reviewed before execution. Registering every
# small guard script separately makes first-run review noisy, so inline hooks in
# config.toml call this dispatcher once per event to run the local guard set.

# set -e を使わない（個別 hook の exit 2 を正しく伝播するため）

EVENT="${1:-}"

SCRIPT_DIR=$(CDPATH='' cd "$(dirname "$0")" && pwd -P) || exit 2

if [ -t 0 ]; then
    INPUT=""
else
    INPUT=$(cat) || exit 2
fi

run_python() {
    printf '%s\n' "$INPUT" | "$SCRIPT_DIR/run-python.sh" "$@" || exit 2
}

run_hook() {
    _hook="$1"
    _required="$2"
    shift 2
    if [ ! -f "${SCRIPT_DIR}/${_hook}" ] || [ ! -x "${SCRIPT_DIR}/${_hook}" ]; then
        [ "$_required" = required ] || return 0
        echo "hook-dispatcher.sh: ${_hook} を実行できません。フックの配置と実行権限を確認してください。" >&2
        exit 2
    fi

    if [ -n "$INPUT" ]; then
        printf '%s\n' "$INPUT" | "${SCRIPT_DIR}/${_hook}" "$@"
    else
        "${SCRIPT_DIR}/${_hook}" "$@"
    fi
    _status=$?

    # exit 2 は Codex/Claude hook の明示ブロックとして扱う。
    [ "$_status" -eq 2 ] && exit 2
    if [ "$_status" -ne 0 ]; then
        if [ "$_required" = required ]; then
            echo "hook-dispatcher.sh: ${_hook} の検査に失敗しました (終了コード ${_status})。" >&2
            exit 2
        fi
        echo "hook-dispatcher.sh: ${_hook} exited with ${_status}; continuing" >&2
    fi
    return 0
}

case "$EVENT" in
    pre-tool-use)
        run_hook rules-guard.sh required
        # ファイル保護で検査した入力をそのまま分類する。ファイル操作に jq は不要。
        kind=$(run_python file-protection.py --tool-kind) || exit 2
        case "$kind" in
            command)
                run_hook command-guard.sh required >&2
                run_python command-approval.py
                ;;
            file) ;;
            *) echo "file-protection.py: 操作の種類を判別できません。" >&2; exit 2 ;;
        esac
        run_python tdd-review.py
        ;;
    post-tool-use)
        run_python tdd-review.py
        run_python rules-enforce.py
        ;;
    user-prompt-submit)
        run_python tdd-review.py
        run_hook rules-inject.sh required
        ;;
    pre-compact)
        run_hook pre-compact-backup.sh optional codex
        ;;
    stop)
        run_python rules-enforce.py
        run_python response-check.py codex
        ;;
    session-start)
        run_hook rules-inject.sh required
        run_hook session-start-reminder.sh optional codex
        run_hook session-resume.sh optional codex
        run_hook project-environment-check.sh optional
        run_hook primary-source-reminder.sh optional
        ;;
    *)
        echo "hook-dispatcher.sh: unknown event: ${EVENT}" >&2
        exit 0
        ;;
esac

exit 0
