#!/bin/sh
# Codex hooks regression tests

unset CLAUDE_CONFIG_DIR CODEX_HOME

PASS=0
FAIL=0
TOTAL=0
HOOK_DIR="${HOOK_DIR:-/workspace/hooks}"
BIN_DIR="${BIN_DIR:-/workspace/bin}"
TEST_DIR=$(mktemp -d) || exit 1
trap 'rm -rf "$TEST_DIR"' EXIT
trap 'exit 1' HUP INT TERM
export HOME="$TEST_DIR/home"
mkdir -p "$HOME"

run_hook_test() {
    hook="$1"
    desc="$2"
    input="$3"
    expect_exit="$4"
    cwd="${5:-$TEST_DIR}"

    TOTAL=$((TOTAL + 1))
    actual_exit=0
    run_hook_command "$hook" "$input" "$cwd" || actual_exit=$?

    if [ "$actual_exit" -eq "$expect_exit" ]; then
        printf "  PASS: %s\n" "$desc"
        PASS=$((PASS + 1))
    else
        printf "  FAIL: %s (expected=%d, actual=%d)\n" "$desc" "$expect_exit" "$actual_exit"
        printf "    stderr: %s\n" "$(cat "$TEST_DIR/stderr" 2>/dev/null)"
        FAIL=$((FAIL + 1))
    fi
}

run_hook_command() {
    hook="$1"
    input="$2"
    cwd="$3"
    hook_command=${hook%% *}
    hook_arg=${hook#"$hook_command"}
    hook_arg=${hook_arg# }

    if [ -n "$hook_arg" ]; then
        (cd "$cwd" && printf '%s\n' "$input" | "$hook_command" "$hook_arg" > "$TEST_DIR/stdout" 2> "$TEST_DIR/stderr")
    else
        (cd "$cwd" && printf '%s\n' "$input" | "$hook_command" > "$TEST_DIR/stdout" 2> "$TEST_DIR/stderr")
    fi
}

write_test_rules() {
    rules_dir="$1"
    mkdir -p "$rules_dir"
    cat > "$rules_dir/RULES_CORE.md" <<'EOF_RULE'
# RULES_CORE
core rule
EOF_RULE
    cat > "$rules_dir/coding-conventions.md" <<'EOF_RULE'
# Coding Conventions
strict equality
EOF_RULE
    cat > "$rules_dir/simple-engineering.md" <<'EOF_RULE'
<!-- simple-engineering-invariants:start -->
Confirm the source before editing.
<!-- simple-engineering-invariants:end -->
EOF_RULE
}

check_rule_bytes() (
    # shellcheck disable=SC1091
    . "$HOOK_DIR/rules-lib.sh"
    list="$TEST_DIR/files"
    printf '%s\n' "$TEST_DIR/missing.md" > "$list"
    [ "$(rules_total_bytes "$list")" = 0 ] || return 1

    printf 'あ' > "$TEST_DIR/空 白.md"
    printf '%s\n' "$TEST_DIR/空 白.md" >> "$list"
    [ "$(rules_total_bytes "$list")" = 3 ] || return 1

    # Count real wc calls without timing the host. Include a partial final batch.
    wc() {
        printf '%s ' "$(( $# - 1 ))" >> "$TEST_DIR/calls"
        command wc "$@"
    }
    i=0
    while [ "$i" -lt 32 ]; do
        printf '%*s' "$i" '' > "$TEST_DIR/$i.md"
        printf '%s\n' "$TEST_DIR/$i.md" >> "$list"
        i=$((i + 1))
    done
    # 3 UTF-8 bytes plus files of size 0 through 31.
    [ "$(rules_total_bytes "$list")" = "$((3 + 31 * 32 / 2))" ] || return 1
    [ "$(cat "$TEST_DIR/calls")" = '32 1 ' ]
)

run_rules_checksum_stability_test() {
    TOTAL=$((TOTAL + 1))
    wd=$(mktemp -d)
    write_test_rules "$wd/home/.codex/rules"
    write_test_rules "$wd/repo/codex/rules"
    write_test_rules "$wd/plugin/rules"

    prompt_input=$(jq -n --arg cwd "$wd/repo" '{hook_event_name: "UserPromptSubmit", cwd: $cwd, prompt: "修正して"}')
    tool_input=$(jq -n --arg cwd "$wd/repo" '{tool_name: "apply_patch", cwd: $cwd, tool_input: {patch: "*** Begin Patch\n*** Add File: x\n+ok\n*** End Patch"}}')

    actual_exit=0
    printf '%s\n' "$prompt_input" | env HOME="$wd/home" PLUGIN_ROOT="$wd/plugin" "$HOOK_DIR/rules-inject.sh" >/dev/null || actual_exit=$?
    with_plugin=$(grep '^checksum=' "$wd/repo/codex_tmp/.codex_rules_loaded" | head -n 1)
    printf '%s\n' "$tool_input" | env -u PLUGIN_ROOT HOME="$wd/home" "$HOOK_DIR/rules-guard.sh" >/dev/null || actual_exit=$?

    printf '%s\n' "$prompt_input" | env -u PLUGIN_ROOT HOME="$wd/home" "$HOOK_DIR/rules-inject.sh" >/dev/null || actual_exit=$?
    without_plugin=$(grep '^checksum=' "$wd/repo/codex_tmp/.codex_rules_loaded" | head -n 1)
    printf '%s\n' "$tool_input" | env HOME="$wd/home" PLUGIN_ROOT="$wd/plugin" "$HOOK_DIR/rules-guard.sh" >/dev/null || actual_exit=$?

    expected_bytes=$(cat "$wd/repo/codex/rules/"*.md | wc -c | awk '{print $1}')
    if [ "$actual_exit" -eq 0 ] && [ -n "$with_plugin" ] && [ "$with_plugin" = "$without_plugin" ] &&
        grep -Fxq "bytes=$expected_bytes" "$wd/repo/codex_tmp/.codex_rules_loaded"; then
        printf "  PASS: rules checksum stable across plugin/home/repo mirrors\n"
        PASS=$((PASS + 1))
    else
        printf "  FAIL: rules checksum stable across plugin/home/repo mirrors\n"
        printf "    with_plugin: %s\n" "$with_plugin"
        printf "    without_plugin: %s\n" "$without_plugin"
        printf "    exit: %s\n" "$actual_exit"
        FAIL=$((FAIL + 1))
    fi
    rm -rf "$wd"
}

run_codex_rules_refresh_test() {
    TOTAL=$((TOTAL + 1))
    wd=$(mktemp -d)
    write_test_rules "$wd/repo/codex/rules"
    mkdir -p "$wd/home"

    actual_exit=0
    (
        cd "$wd/repo" || exit 1
        env HOME="$wd/home" CODEX_RULES_CONTEXT_MODE=none "$BIN_DIR/codex-rules" refresh >/dev/null
    ) || actual_exit=$?
    mode=$(grep '^mode=' "$wd/repo/codex_tmp/.codex_rules_loaded" 2>/dev/null | head -n 1)

    if [ "$actual_exit" -eq 0 ] && [ "$mode" = "mode=enforced" ]; then
        printf "  PASS: codex-rules refresh writes enforced marker\n"
        PASS=$((PASS + 1))
    else
        printf "  FAIL: codex-rules refresh writes enforced marker (mode=%s exit=%s)\n" "$mode" "$actual_exit"
        FAIL=$((FAIL + 1))
    fi
    rm -rf "$wd"
}

run_plugin_rule_hook_inline_fallback_test() {
    TOTAL=$((TOTAL + 1))
    wd=$(mktemp -d)
    write_test_rules "$wd/codex/rules"
    mkdir -p "$wd/home/.codex"
    cat > "$wd/home/.codex/config.toml" <<'EOF_CONFIG'
[[hooks.PreToolUse.hooks]]
command = "$HOME/.codex/hooks/hook-dispatcher.sh pre-tool-use"
[[hooks.UserPromptSubmit.hooks]]
command = "$HOME/.codex/hooks/hook-dispatcher.sh user-prompt-submit"
[[hooks.SessionStart.hooks]]
command = "$HOME/.codex/hooks/hook-dispatcher.sh session-start"
EOF_CONFIG
    tool_input=$(jq -n --arg cwd "$wd" '{
        tool_name: "apply_patch",
        cwd: $cwd,
        tool_input: {patch: "*** Begin Patch\n*** Add File: src/app.py\n+ok\n*** End Patch"}
    }')
    prompt_input=$(jq -n --arg cwd "$wd" '{
        hook_event_name: "UserPromptSubmit",
        cwd: $cwd,
        prompt: "修正して"
    }')

    guard_exit=0
    inject_exit=0
    printf '%s\n' "$tool_input" | env HOME="$wd/home" \
        "$HOOK_DIR/rules-guard.sh" --skip-if-inline >/dev/null || guard_exit=$?
    printf '%s\n' "$prompt_input" | env HOME="$wd/home" \
        "$HOOK_DIR/rules-inject.sh" --skip-if-inline >/dev/null || inject_exit=$?

    if [ "$guard_exit" -eq 0 ] && [ "$inject_exit" -eq 0 ] && \
        [ ! -e "$wd/codex_tmp/.codex_rules_loaded" ]; then
        printf "  PASS: plugin rule hooks defer to inline dispatcher\n"
        PASS=$((PASS + 1))
    else
        printf "  FAIL: plugin rule hooks defer to inline dispatcher (guard=%s inject=%s)\n" \
            "$guard_exit" "$inject_exit"
        FAIL=$((FAIL + 1))
    fi
    rm -rf "$wd"
}

run_dispatcher_hook_closure_test() {
    TOTAL=$((TOTAL + 1))
    missing_hooks=""

    for hook in run-python.sh $(sed -n '
        s/^[[:space:]]*run_hook \([^[:space:]]*\).*$/\1/p
        s/.*run_python \([^[:space:]]*\.py\).*/\1/p
    ' "$HOOK_DIR/hook-dispatcher.sh" | sort -u); do
        if [ ! -x "$HOOK_DIR/$hook" ]; then
            missing_hooks="${missing_hooks} ${hook}"
        fi
    done

    if [ -z "$missing_hooks" ]; then
        printf "  PASS: dispatcher references only installed hooks\n"
        PASS=$((PASS + 1))
    else
        printf "  FAIL: dispatcher references missing hooks:%s\n" "$missing_hooks"
        FAIL=$((FAIL + 1))
    fi
}

make_input() {
    tool="$1"
    field="$2"
    value="$3"
    jq -n --arg tool "$tool" --arg field "$field" --arg value "$value" \
        '{tool_name: $tool, tool_input: {($field): $value}}'
}

echo "=== Codex hooks ==="

FILE_HOOK="${HOOK_DIR}/run-python.sh file-protection.py"
PATCH_ENV='*** Begin Patch
*** Update File: .env
@@
+TOKEN=x
*** End Patch'
PATCH_ENV_EXAMPLE='*** Begin Patch
*** Update File: .env.example
@@
+TOKEN=
*** End Patch'

run_hook_test "$FILE_HOOK" "apply_patch blocks .env edits" "$(make_input apply_patch command "$PATCH_ENV")" 2
run_hook_test "$FILE_HOOK" "apply_patch allows .env.example" "$(make_input apply_patch command "$PATCH_ENV_EXAMPLE")" 0
run_hook_test "$FILE_HOOK" "Write blocks .env edits" "$(make_input Write file_path ".env.local")" 2
run_hook_test "$FILE_HOOK" "rejects a missing operation name" "$(make_input "" file_path "README.md")" 2

PATCH_MIXED='*** Begin Patch
*** Update File: .env.sample
*** Move to: .env.local
*** End Patch'
run_hook_test "$FILE_HOOK" "ApplyPatch checks every move destination" "$(make_input ApplyPatch patch "$PATCH_MIXED")" 2
run_hook_test "$FILE_HOOK" "MultiEdit blocks .env edits" "$(make_input MultiEdit path ".env")" 2

REPO_DIR="$TEST_DIR/repo"
git init -b main "$REPO_DIR" >/dev/null 2>&1

PATCH_CODE='*** Begin Patch
*** Add File: src/app.py
@@
+print("x")
*** End Patch'
PATCH_DOC='*** Begin Patch
*** Update File: README.md
@@
+note
*** End Patch'

run_hook_test "$FILE_HOOK" "main branch apply_patch blocks code files" "$(make_input apply_patch command "$PATCH_CODE")" 2 "$REPO_DIR"
run_hook_test "$FILE_HOOK" "main branch apply_patch allows docs" "$(make_input apply_patch command "$PATCH_DOC")" 0 "$REPO_DIR"
git -C "$REPO_DIR" switch -c feat/test >/dev/null 2>&1
run_hook_test "$FILE_HOOK" "feature branch apply_patch allows code files" "$(make_input apply_patch command "$PATCH_CODE")" 0 "$REPO_DIR"

LANG_HOOK="${HOOK_DIR}/language-version-check.sh"
run_hook_test "$LANG_HOOK" "blocks floating language image tag" "$(make_input Bash command "docker run --rm python:slim python -V")" 2
run_hook_test "$LANG_HOOK" "allows pinned language image tag" "$(make_input Bash command "docker run --rm python:3.12-slim python -V")" 0

DISPATCHER="${HOOK_DIR}/hook-dispatcher.sh"
export CODEX_HOOK_TEST_MODE=1
run_dispatcher_hook_closure_test
run_hook_test "$DISPATCHER pre-tool-use" "dispatcher allows runner build command" "$(make_input Bash command "npm run build")" 0
run_hook_test "$DISPATCHER pre-tool-use" "dispatcher blocks package install command" "$(make_input Bash command "npm install")" 2
run_hook_test "$DISPATCHER pre-tool-use" "dispatcher blocks base64 long decode" "$(make_input Bash command "echo cHl0aG9uMw== | base64 --decode | sh")" 2
run_hook_test "$DISPATCHER pre-tool-use" "dispatcher blocks tabbed branch force delete" "$(make_input Bash command "$(printf 'git branch\t--delete\t--force feat/old')")" 2
run_hook_test "$DISPATCHER pre-tool-use" "dispatcher blocks tabbed admin flag" "$(make_input Bash command "$(printf 'tool\t--admin')")" 2
run_hook_test "$DISPATCHER pre-tool-use" "dispatcher blocks tabbed secret flag" "$(make_input Bash command "$(printf 'curl\t--api-key\tabcdefghijkl')")" 2
TOTAL=$((TOTAL + 1))
if check_rule_bytes; then
    printf '  PASS: rule byte totals across batches\n'
    PASS=$((PASS + 1))
else
    printf '  FAIL: rule byte totals across batches\n'
    FAIL=$((FAIL + 1))
fi
run_rules_checksum_stability_test
run_codex_rules_refresh_test
run_plugin_rule_hook_inline_fallback_test

echo ""
echo "=== Codex bin ==="

SECRET_HOOK="${HOOK_DIR}/secret-leak-check.sh"
run_hook_test "$SECRET_HOOK" "blocks Authorization bearer literal" "$(make_input Bash command "curl -H 'Authorization: Bearer abcdefghijklmnop' https://example.com")" 2
run_hook_test "$SECRET_HOOK" "allows token via environment variable" "$(make_input Bash command "curl --token \"\$TOKEN\" https://example.com")" 0

echo ""
printf "Total: %d, Pass: %d, Fail: %d\n" "$TOTAL" "$PASS" "$FAIL"

if [ "$FAIL" -ne 0 ]; then
    exit 1
fi
