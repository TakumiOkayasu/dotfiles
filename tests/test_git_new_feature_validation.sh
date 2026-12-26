#!/bin/sh
# git-new-feature の入力検証に関する回帰テスト

set -eu

WORKSPACE=${WORKSPACE:-/workspace}
SCRIPT="${WORKSPACE}/bin/git-new-feature"

assert_rejected() {
    expected=$1
    shift
    status=0
    output=$("$SCRIPT" "$@" 2>&1) || status=$?
    if [ "$status" -ne 1 ] || ! printf '%s\n' "$output" | grep -Fq "$expected"; then
        printf 'FAIL: %s (status=%s, expected=%s)\n%s\n' "$*" "$status" "$expected" "$output" >&2
        exit 1
    fi
    printf 'PASS: %s (%s)\n' "$*" "$expected"
}

assert_rejected 'ブランチ名を指定してください'
assert_rejected '不明なオプション' --unknown test
assert_rejected 'ブランチ名は1つだけ' first second
assert_rejected '使用できない文字' '日本語ブランチ'
assert_rejected '使用できない文字' 'test with spaces'

# 文字種としては許容されるが、Gitのrefとして無効な形式。
for name in 'bad..name' 'topic.lock' 'trailing.' 'double//slash' '.leading'; do
    assert_rejected 'Gitで無効なブランチ名' "$name"
done
