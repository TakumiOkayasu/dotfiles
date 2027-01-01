#!/usr/bin/env bash
# push 前の明示実行。検査対象は作業ツリーではなく指定コミット。
set -euo pipefail

if [ "$#" -gt 1 ]; then
    echo "Usage: $0 [commit]" >&2
    exit 2
fi

repo=$(CDPATH='' cd "$(dirname "$0")/.." && pwd)
git_vars=$(git rev-parse --local-env-vars)
for name in $git_vars; do unset "$name"; done
commit=$(git -C "$repo" rev-parse --verify --end-of-options "${1:-HEAD}^{commit}")
# 指定コミットと異なるオーケストレーターで検査結果を出さない。
if ! runner_blob=$(git -C "$repo" rev-parse --verify "$commit:tests/verify-local.sh") ||
    [ "$(git -C "$repo" hash-object "$repo/tests/verify-local.sh")" != "$runner_blob" ]; then
    echo "FAIL: commit the local CI runner or use the matching revision" >&2
    exit 1
fi
work=$(mktemp -d)
snapshot="$work/repo"
project="dotfiles-verify-$$-${RANDOM}"
cleanup_project=0

cleanup() {
    local status=$?
    if [ "$cleanup_project" = 1 ]; then
        if ! (cd "$snapshot" && ./tests/compose.sh -p "$project" down --rmi local); then
            echo "FAIL: cleanup of $project" >&2
            status=1
        fi
    fi
    cd /
    if ! rm -rf -- "$work"; then status=1; fi
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# ローカルの Git 設定やテンプレート・認証情報を複製しない。
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
git init --quiet --template= "$snapshot"
git -C "$snapshot" fetch --quiet --update-shallow --no-tags --no-recurse-submodules -- "$repo" "$commit"
git -C "$snapshot" checkout --quiet --detach "$commit"
cd "$snapshot"
export COMPOSE_PROJECT_NAME="$project"
echo "Verifying commit: $commit"
echo "Windows PowerShell: GitHub Actions only (not checked locally)"

failures=()
failed=0
run_check() {
    local label=$1 status
    shift
    printf '\n== %s ==\n' "$label"
    if "$@"; then
        printf 'PASS: %s\n' "$label"
        return 0
    else
        status=$?
        printf 'FAIL: %s (exit %s)\n' "$label" "$status" >&2
        failed=1
        failures+=("$label (exit $status)")
        return "$status"
    fi
}

# 実データを使うビルドより先に、既存の環境隔離検査を通す。
if run_check "Compose environment isolation" bash tests/test_compose_env.sh; then
    cleanup_project=1
    for service in hooks-test codex-hooks-test bin-test shell-lint-test; do
        run_check "$service" ./tests/compose.sh run -T --build --rm "$service" || :
    done

    # 同一イメージで独立した生成物検査と全 installer suite を実行する。
    if run_check "Build install-test" ./tests/compose.sh build install-test; then
        run_check "Generated assets" ./tests/compose.sh run -T --rm --entrypoint bash install-test tests/verify-generated-assets.sh || :
        run_check "Installer regressions" ./tests/compose.sh run -T --rm install-test || :
    else
        echo "SKIP: generated assets and installer regressions (build failed)" >&2
    fi
else
    echo "SKIP: remaining checks (environment isolation failed)" >&2
fi

if [ "$failed" -ne 0 ]; then
    printf '\nFailed checks:\n' >&2
    printf ' - %s\n' "${failures[@]}" >&2
    exit 1
fi
echo "Local checks passed: $commit"
