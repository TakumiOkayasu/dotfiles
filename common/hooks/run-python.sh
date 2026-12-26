#!/bin/sh
# 作業ディレクトリの PATH や仮想環境を使わず、導入時の Python で起動する。
set -eu

fail() {
    echo "Python で ${1:-フック} を起動できません。dotfiles を再インストールしてください。" >&2
    exit 2
}

[ "$#" -gt 0 ] || fail
dir=${0%/*}
binding="$dir/python-runtime"
[ -r "$binding" ] || fail "$1"
{
    IFS= read -r python && IFS= read -r version
} < "$binding" || fail "$1"
case "$python" in /*) ;; *) fail "$1" ;; esac
[ -f "$python" ] || fail "$1"
[ -x "$python" ] || fail "$1"
script="$dir/$1"
[ -f "$script" ] || fail "$1"
[ -x "$script" ] || fail "$1"
shift

exec "$python" -I -S -c '
import runpy
import sys

version = sys.argv[1]
del sys.argv[:2]
if sys.version.split()[0] != version or sys.version_info.releaselevel != "final":
    print("Python の版が一致しません。dotfiles を再インストールしてください。", file=sys.stderr)
    sys.exit(2)
runpy.run_path(sys.argv[0], run_name="__main__")
' "$version" "$script" "$@"
