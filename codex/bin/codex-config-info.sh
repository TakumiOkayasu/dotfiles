#!/bin/sh
# codex-config-info.sh - Codex 設定情報を出力するユーティリティ
set -eu

bin=$(CDPATH='' cd -P "$(dirname "$0")" && pwd)
# 配置済みのリンクと生成先ではフックと同じ Python を使う。
if [ -L "$0" ] || [ -f "$bin/config-info.py" ]; then
    exec "$bin/../hooks/run-python.sh" ../bin/config-info.py codex "$@"
fi
exec python3 -I "$bin/../../common/bin/config-info.py" codex "$@"
