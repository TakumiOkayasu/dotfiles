#!/usr/bin/env bash
set -euo pipefail

if [ "$#" -ne 2 ] || [[ "$1" != import && "$1" != export ]]; then
    echo "Usage: $0 import|export CACHE_DIR" >&2
    exit 2
fi

mode=$1
cache_dir=$2
dir=$(CDPATH='' cd "$(dirname "$0")" && pwd)
context=$(mktemp -d)
trap 'rm -rf "$context"' EXIT

# 依存定義だけを渡し、ソース・Git metadata・環境ファイルをcacheに含めない。
mkdir "$context/tests"
cp "$dir/Dockerfile" "$dir/Dockerfile.install" "$dir/requirements.txt" "$context/tests/"
version=$(cat "$dir/../.python-version")

for target in base dependencies; do
    dockerfile=tests/Dockerfile
    if [ "$target" = dependencies ]; then dockerfile=tests/Dockerfile.install; fi
    if [ "$mode" = import ]; then
        cache_args=(--cache-from "type=local,src=$cache_dir/$target")
    else
        cache_args=(--cache-to "type=local,dest=$cache_dir/$target,mode=min")
    fi
    docker buildx build --builder default --progress plain --output type=cacheonly \
        --file "$context/$dockerfile" --target "$target" \
        --build-arg "DOTFILES_PYTHON_VERSION=$version" "${cache_args[@]}" "$context"
done
