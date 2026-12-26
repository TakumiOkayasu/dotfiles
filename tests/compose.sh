#!/bin/sh
set -eu

dir=$(CDPATH='' cd "$(dirname "$0")" && pwd)
DOTFILES_PYTHON_VERSION=$(cat "$dir/../.python-version")
export DOTFILES_PYTHON_VERSION
exec docker compose -f "$dir/compose.yml" "$@"
