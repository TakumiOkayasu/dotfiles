#!/bin/sh
# Bash の必須検査。秘密情報を含む入力は、ほかの検査の診断に渡さない。
dir=$(CDPATH='' cd "$(dirname "$0")" && pwd -P) || exit 2
input=$(cat) || exit 2
parser=$(command -v jaq || command -v jq) || {
    echo "command-guard.sh: jaq または jq が必要です。" >&2
    exit 2
}
if ! printf '%s\n' "$input" | "$parser" -e '.tool_input.command | type == "string" and length > 0' >/dev/null 2>&1; then
    echo "command-guard.sh: Bash の入力を検査できません。" >&2
    exit 2
fi

for name in secret-leak-check.sh admin-command-block.sh destructive-command-block.sh \
            docker-build-check.sh language-version-check.sh local-command-block.sh; do
    if [ ! -f "$dir/$name" ] || [ ! -x "$dir/$name" ]; then
        echo "command-guard.sh: $name を実行できません。配置と実行権限を確認してください。" >&2
        exit 2
    fi
    status=0
    printf '%s\n' "$input" | "$dir/$name" || status=$?
    case "$status" in
        0) ;;
        2) exit 2 ;;
        *) echo "command-guard.sh: $name の検査に失敗しました (終了コード $status)。" >&2
           exit 2 ;;
    esac
done
