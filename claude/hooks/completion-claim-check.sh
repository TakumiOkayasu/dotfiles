#!/bin/sh
# completion-claim-check.sh - テスト pass ログ無しの完了報告を警告 (Stop)
#
# 責務:
#   - 直近の実ユーザーターン以降の応答に「完了報告」表現があり、かつ
#     同区間に直近のテスト成功を確認できない場合に警告する (停止はブロックしない)
#   - global_CLAUDE.md「テスト pass のログを示してから完了報告する」と整合させる
#   - 実ユーザーターン判定では isMeta 行とハーネス注入 (task-notification 等) を除外する
#
# 出力: 該当時のみ {"systemMessage":...} を返す。それ以外は exit 0
# 二重発火抑制: stop_hook_active が true の場合は判定を skip
# 依存: jaq or jq, Python 3
#
# 配置先: ~/.claude/hooks/completion-claim-check.sh

# stdin がない場合はスキップ
if [ -t 0 ]; then
    exit 0
fi

INPUT=$(cat)

JQ=$(command -v jaq 2>/dev/null || command -v jq 2>/dev/null || echo "")
if [ -z "$JQ" ]; then
    exit 0
fi

# ループ防止: 既に Stop hook 起因で再実行中なら判定しない
STOP_ACTIVE=$(printf '%s\n' "$INPUT" | "$JQ" -r '.stop_hook_active // false' 2>/dev/null) || STOP_ACTIVE="false"
if [ "$STOP_ACTIVE" = "true" ]; then
    exit 0
fi

TRANSCRIPT_PATH=$(printf '%s\n' "$INPUT" | "$JQ" -r '.transcript_path // ""' 2>/dev/null) || TRANSCRIPT_PATH=""
if [ -z "$TRANSCRIPT_PATH" ] || [ ! -f "$TRANSCRIPT_PATH" ]; then
    exit 0
fi

# --- 直近の実ユーザーターン以降の「応答テキスト全文」と「Bash の呼び出しと結果」を抽出 ---
# 出力形式: text を結合し、最終行に照合用のJSONを置く。実行結果の本文は渡さない。
# shellcheck disable=SC2016
EXTRACT=$(tail -300 "$TRANSCRIPT_PATH" | "$JQ" -s -r '
    [ .[] | select(.isSidechain != true) ] as $rows
    | ( [ $rows | to_entries[]
        | select(.value.type == "user"
            and (.value.isMeta != true)
            and (.value.message.content as $c | ($c | type) as $ct
                | ($ct == "string"
                    and (($c | (startswith("<task-notification>")
                                or startswith("Stop hook feedback:")
                                or startswith("Your tool call was malformed")
                                or startswith("[Request interrupted"))) | not))
                    or ($ct == "array" and ($c | map(.type) | any(. == "text")))))
        | .key ] | (.[-1]) ) as $u
    | (($u // -1) + 1) as $start
    | $rows[$start:] as $resp
    | ([ $resp[] | select(.type == "assistant") | .message.content[]?
        | select(.type == "text") | .text ] | join("\n"))
    + "\n"
    + ([ $resp[] | .type as $role | .message.content | arrays | .[]
        | if $role == "assistant" and .type == "tool_use" and .name == "Bash"
          then {type, id, name, input: {command: .input.command, run_in_background: .input.run_in_background}}
          elif $role == "user" and .type == "tool_result"
          then with_entries(select(.key == "type" or .key == "tool_use_id" or .key == "is_error"
                                    or .key == "exit_code" or .key == "interrupted"))
          else empty end ] | tojson)
' 2>/dev/null) || EXTRACT=""

if [ -z "$EXTRACT" ]; then
    exit 0
fi

RESPONSE_TEXT=${EXTRACT%'
'*}
TEST_EVENTS=${EXTRACT##*'
'}

# --- 完了報告表現の検出 ---
# 誤検知を抑えるため、明確な「完了」断定のみを対象にする
CLAIM=""
for kw in "完了しました" "実装が完了" "修正が完了" "対応が完了" "実装できました" "修正できました" "対応できました" "実装しました" "修正しました" "対応しました" "完成しました" "完了です"; do
    case "$RESPONSE_TEXT" in
        *"$kw"*) CLAIM="$kw"; break ;;
    esac
done

# 完了報告が無ければ何もしない
if [ -z "$CLAIM" ]; then
    exit 0
fi

HOOK_DIR=$(CDPATH='' cd "$(dirname "$0")" && pwd)
if printf '%s\n' "$TEST_EVENTS" | "$HOOK_DIR/run-python.sh" tdd-review.py check-transcript; then
    exit 0
fi

# --- テストの成功を確認できない完了報告 → 警告 (停止はブロックしない) ---
MSG="⚠️ [完了報告チェック] 「${CLAIM}」とありますが、直近のテストが成功したか確認できません。実行結果を確認し、未検証ならその範囲と理由を示してください。"

printf '%s' "$MSG" | "$JQ" -R -s '{systemMessage: .}' 2>/dev/null || exit 0

exit 0
