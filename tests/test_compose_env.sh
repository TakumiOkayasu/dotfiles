#!/usr/bin/env bash
# 実データを使わず、Compose の補間と各サービスのファイルを確認する。
set -euo pipefail

cd "$(dirname "$0")/.."
work=$(mktemp -d)
cleanup() {
    if [ -n "${project:-}" ]; then
        ./tests/compose.sh -p "$project" down --rmi local || echo "Cleanup failed: $project" >&2
    fi
    rm -rf "$work"
}
project=
trap cleanup EXIT
git ls-files -z -- . ':(exclude,glob)**/.env' ':(exclude,glob)**/.env.*' |
    tar -cf - --null -T - | tar -xf - -C "$work"
cd "$work"
project="envtest-${RANDOM}-$$"
export COMPOSE_PROJECT_NAME="$project"
unset COMPOSE_DISABLE_ENV_FILE COMPOSE_ENV_FILES
for dir in . tests claude/hooks common/hooks codex/hooks bin codex/bin claude/notes claude/scratch config/shell/zsh; do
    printf 'DOTFILES_PROBE_DEFAULT=dummy\n' > "$dir/.env"
    printf 'DOTFILES_PROBE_LOCAL=dummy\n' > "$dir/.env.local"
done

printf 'DOTFILES_PROBE_CWD=dummy\n' > .env
printf 'DOTFILES_PROBE_PROJECT=dummy\n' > tests/.env

failed=0
check_interpolation() {
    local keys
    keys=$(./tests/compose.sh config --environment | sed -n 's/^\(DOTFILES_PROBE_[A-Z_]*\)=.*/\1/p')
    if [ -n "$keys" ]; then
        echo "FAIL: $1"
        failed=1
    else
        echo "OK: $1"
    fi
}
check_interpolation 'default env'
COMPOSE_ENV_FILES="$work/tests/.env.local" check_interpolation 'inherited env file'

check_service() {
    local service=$1
    shift
    ./tests/compose.sh run -T --rm --entrypoint sh "$service" -ec '
        for input do test -f "/workspace/$input" || exit 1; done
        if env | grep "^DOTFILES_PROBE_" >/dev/null; then exit 42; fi
        found=$(find /workspace \( -name .env -o -name ".env.*" \) -print -quit)
        test -z "$found" || exit 42
    ' sh "$@" || {
        status=$?
        if [ "$status" -ne 42 ]; then exit "$status"; fi
        echo "FAIL: $service"
        failed=1
        return
    }
    echo "OK: $service"
}

./tests/compose.sh build
check_service hooks-test hooks/python-runtime test_hooks.sh
check_service codex-hooks-test hooks/python-runtime bin/codex-rules test_codex_hooks.sh
check_service bin-test bin/ai-init-project claude/notes/_template.md claude/scratch/_template.md
check_service shell-lint-test .shellcheckrc install.sh config/shell/zsh/path.zsh
check_service install-test tests/test_install.py
check_service shell-test tests/test_shell_startup.py
exit "$failed"
