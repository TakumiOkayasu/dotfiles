#!/bin/sh
# Focused regression tests for Simple Engineering through the UserPromptSubmit dispatcher.
unset CLAUDE_CONFIG_DIR CODEX_HOME PLUGIN_ROOT CODEX_RULES_FORCE_ENFORCED CODEX_RULES_CONTEXT_MODE CODEX_PRIMARY_SOURCE_CHECK_MODE

set -eu

HOOK_DIR="${HOOK_DIR:-/workspace/hooks}"
WD=$(mktemp -d)
trap 'rm -rf "$WD"' EXIT
trap 'exit 1' HUP INT TERM

write_rules() {
    dir="$1"
    invariant="$2"
    mkdir -p "$dir"
    cat > "$dir/RULES_CORE.md" <<'EOF_CORE'
# RULES_CORE
core rule
EOF_CORE
    cat > "$dir/simple-engineering.md" <<EOF_SIMPLE
# Simple Engineering
PORTABILITY_NOISE
<!-- simple-engineering-invariants:start -->
## Mandatory invariants
- $invariant
<!-- simple-engineering-invariants:end -->
EOF_SIMPLE
}

write_rules "$WD/home/.codex/rules" "HOME_ONLY_INVARIANT"
write_rules "$WD/repo/.codex/rules" "REPO_INVARIANT"

CODING_INPUT=$(jq -n --arg cwd "$WD/repo" '{
    hook_event_name: "UserPromptSubmit",
    cwd: $cwd,
    prompt: "バグを修正して"
}')
NON_CODING_INPUT=$(jq -n --arg cwd "$WD/repo" '{
    hook_event_name: "UserPromptSubmit",
    cwd: $cwd,
    prompt: "READMEを要約して"
}')

# コーディング依頼ではプロジェクトの必須ルールだけを出力する。
# 一次ソース確認のリマインダーや他のルール全文が混入した場合も失敗する。
run_prompt() {
    printf '%s\n' "$1" | env HOME="$WD/home" \
        "$HOOK_DIR/hook-dispatcher.sh" user-prompt-submit
}

run_prompt "$CODING_INPUT" > "$WD/coding.out" 2> "$WD/coding.err"
cat > "$WD/expected.out" <<'EOF_EXPECTED'
[Simple Engineering: mandatory for this coding task]
## Mandatory invariants
- REPO_INVARIANT
EOF_EXPECTED
diff -u "$WD/expected.out" "$WD/coding.out"
grep -Fxq 'mode=enforced' "$WD/repo/codex_tmp/.codex_rules_loaded"

run_prompt "$NON_CODING_INPUT" > "$WD/non-coding.out" 2> "$WD/non-coding.err"
[ ! -s "$WD/non-coding.out" ]
grep -Fxq 'mode=core' "$WD/repo/codex_tmp/.codex_rules_loaded"

cat > "$WD/repo/.codex/rules/simple-engineering.md" <<'EOF_BROKEN'
# Simple Engineering
mandatory markers are missing
EOF_BROKEN
set +e
run_prompt "$CODING_INPUT" > "$WD/broken.out" 2> "$WD/broken.err"
BROKEN_EXIT=$?
set -e
[ "$BROKEN_EXIT" -eq 2 ]
[ ! -s "$WD/broken.out" ]
[ ! -e "$WD/repo/codex_tmp/.codex_rules_loaded" ]
grep -Fq 'missing the mandatory invariant markers' "$WD/broken.err"

printf '%s\n' "Simple Engineering hook tests passed"
