#!/bin/sh
# codex-config-info.sh - Codex 設定情報を出力するユーティリティ
set -eu

bin=$(CDPATH='' cd -P "$(dirname "$0")" && pwd)
export CODEX_HOME="${CODEX_HOME:-${bin%/*}}"
# install.sh は共通 CLI を同じ bin に配置する。リポジトリ内では正本を使う。
if [ ! -f "$bin/config-info.py" ] && [ ! -L "$0" ]; then
    bin="$bin/../../common/bin"
fi
exec python3 -I "$bin/config-info.py" codex "$@"
