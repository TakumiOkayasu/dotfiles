#!/bin/sh
set -eu

dir=$(CDPATH='' cd "$(dirname "$0")" && pwd)
DOTFILES_PYTHON_VERSION=$(cat "$dir/../.python-version")
export DOTFILES_PYTHON_VERSION
unset COMPOSE_ENV_FILES
export COMPOSE_DISABLE_ENV_FILE=1
exec docker compose -f "$dir/compose.yml" "$@"
