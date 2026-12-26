#!/bin/bash
# bin/ スクリプトのテストスイート
# Usage: ./test_bin.sh

unset CLAUDE_CONFIG_DIR CODEX_HOME CLAUDE_TEMPLATE_ROOT

set -uo pipefail

WORKSPACE=${WORKSPACE:-/workspace}

PASS=0
FAIL=0
TOTAL=0
REPO_DIR=""
REMOTE_DIR=""

assert_eq() {
    local desc="$1" expected="$2" actual="$3"
    TOTAL=$((TOTAL + 1))
    if [ "$expected" = "$actual" ]; then
        printf "  PASS: %s\n" "$desc"
        PASS=$((PASS + 1))
    else
        printf "  FAIL: %s (expected=[%s], actual=[%s])\n" "$desc" "$expected" "$actual"
        FAIL=$((FAIL + 1))
    fi
}

# テスト用 Git リポジトリを作成して cd する
setup_repo() {
    REPO_DIR=$(mktemp -d) || exit 1
    REMOTE_DIR=$(mktemp -d) || exit 1
    cd "$REPO_DIR" || exit 1
    git init -qb main || exit 1
    git commit -q --allow-empty -m "initial commit" || exit 1
    git clone -q --bare "$REPO_DIR" "$REMOTE_DIR/origin.git" || exit 1
    git remote add origin "$REMOTE_DIR/origin.git" || exit 1
    git push -qu origin main || exit 1
}

cleanup_repo() {
    cd "$WORKSPACE" || exit 1
    rm -rf "$REPO_DIR" "$REMOTE_DIR"
}

echo "=== git-new-feature ==="
echo ""

echo "=== Codex plugin-only workflow ==="
echo ""

legacy_wrapper_count=0
for legacy_wrapper in codex-cmd codex-feat codex-fix codex-code-review codex-deep-review codex-commit; do
    if [ -e "$WORKSPACE/bin/${legacy_wrapper}" ]; then
        legacy_wrapper_count=$((legacy_wrapper_count + 1))
    fi
done
assert_eq "plugin-only: 旧 Codex prompt wrapper を配布しない" "0" "$legacy_wrapper_count"

echo ""
echo "--- 引数解析 ---"

for flag in -h --help; do
    output=$("$WORKSPACE/bin/git-new-feature" "$flag" 2>&1)
    assert_eq "ヘルプ ($flag)" "0" "$?"
    assert_eq "使い方の表示 ($flag)" "1" "$(grep -c '^使い方: git-new-feature' <<<"$output")"
done

# 引数エラーとリポジトリ外での失敗を区別する。
outside=$(mktemp -d) || exit 1
output=$(cd "$outside" && "$WORKSPACE/bin/git-new-feature" test 2>&1)
assert_eq "Git リポジトリ外でエラー" "1" "$?"
assert_eq "リポジトリ外の診断" "1" "$(grep -c 'Git リポジトリ内で実行' <<<"$output")"
rmdir "$outside"

echo ""
echo "=== claude-init-project ==="
echo ""

TEMPLATE_HOME=$(mktemp -d)
INIT_REPO=$(mktemp -d)
mkdir -p "$TEMPLATE_HOME/.claude/notes" "$TEMPLATE_HOME/.claude/scratch"
cp "$WORKSPACE/claude/notes/_template.md" "$WORKSPACE/claude/notes/README.md" \
    "$TEMPLATE_HOME/.claude/notes/"
cp "$WORKSPACE/claude/scratch/_template.md" "$WORKSPACE/claude/scratch/README.md" \
    "$TEMPLATE_HOME/.claude/scratch/"
git -C "$INIT_REPO" init > /dev/null 2>&1
(cd "$INIT_REPO" && HOME="$TEMPLATE_HOME" "$WORKSPACE/bin/claude-init-project" --dry-run > /dev/null 2>&1)
assert_eq "installerが配置する既定テンプレートを利用" "0" "$?"
rm -rf "$TEMPLATE_HOME" "$INIT_REPO"

echo ""
echo "--- ブランチ作成 ---"

setup_repo

for case in "feat:test-feature:" "fix:test-fix:-f" "docs:test-docs:-d" "refactor:test-refactor:-r" "chore:test-chore:-c"; do
    prefix="${case%%:*}"
    rest="${case#*:}"
    name="${rest%%:*}"
    flag="${rest#*:}"

    "$WORKSPACE/bin/git-new-feature" ${flag:+"$flag"} "$name" > /dev/null 2>&1
    assert_eq "${prefix}/ 作成結果" "0" "$?"
    branch=$(git branch --show-current)
    assert_eq "${prefix}/ プレフィックス" "${prefix}/${name}" "$branch"
    git checkout -q main || exit 1
done

cleanup_repo

echo ""
echo "--- リモートなしブランチ作成 ---"

REPO_DIR=$(mktemp -d)
cd "$REPO_DIR" || exit 1
git init -qb main || exit 1
git commit --allow-empty -m "initial commit" > /dev/null 2>&1

output=$("$WORKSPACE/bin/git-new-feature" test-no-remote 2>&1)
exit_code=$?
branch=$(git branch --show-current)
has_warning=$(echo "$output" | grep -c "リモート.*未設定" || true)
assert_eq "リモートなしでブランチ作成: exit 0" "0" "$exit_code"
assert_eq "リモートなしでブランチ作成: 正しいブランチ名" "feat/test-no-remote" "$branch"
assert_eq "リモートなしでブランチ作成: 警告メッセージ表示" "1" "$has_warning"

cd "$WORKSPACE" || exit 1
rm -rf "$REPO_DIR"

echo ""
echo "=== git-cleanup-branch ==="
echo ""
# 通常マージとスカッシュ、push 済みとローカルのみを同じ手順で確認する。
check_merged_cleanup() {
    local kind=$1 published=$2 branch="feat/$1-$2" note="feat-$1-$2.md" change
    setup_repo
    git checkout -qb "$branch" || exit 1
    for change in first second; do
        printf '%s\n' "$change" > "$change.txt"
        git add "$change.txt" && git commit -qm "$change" || exit 1
    done
    if [ "$published" = pushed ]; then
        git push -qu origin "$branch" || exit 1
    fi
    git checkout -q main || exit 1
    if [ "$kind" = squash ]; then
        git merge --squash -q "$branch" && git commit -qm squash || exit 1
    else
        git merge -q --no-edit "$branch" || exit 1
    fi
    if [ "$published" = pushed ]; then
        git push -q origin main || exit 1
    fi
    mkdir -p .claude/notes
    printf '%s\n' "$branch" > ".claude/notes/$note"
    printf 'y\n' | "$WORKSPACE/bin/git-cleanup-branch" "$branch" >/dev/null 2>&1
    assert_eq "$branch 削除結果" 0 "$?"
    git show-ref --verify --quiet "refs/heads/$branch"
    assert_eq "$branch ローカルに残らない" 1 "$?"
    if [ "$published" = pushed ]; then
        git --git-dir="$REMOTE_DIR/origin.git" show-ref --verify --quiet "refs/heads/$branch"
        assert_eq "$branch リモートに残らない" 1 "$?"
    fi
    assert_eq "$branch メモを保存" "$branch" "$(cat ".claude/notes/archive/$note")"
    test ! -e ".claude/notes/$note"
    assert_eq "$branch メモの移動元" 0 "$?"
    cleanup_repo
}

for kind in normal squash; do
    check_merged_cleanup "$kind" pushed
    check_merged_cleanup "$kind" local
done

echo "--- default ブランチ以外にだけマージされたブランチ ---"

setup_repo

git checkout -qb feat/only-other || exit 1
echo unmerged > change.txt
git add change.txt && git commit -qm "feat: only merged into other branch" || exit 1
git push -qu origin feat/only-other || exit 1
git checkout -qb feat/other-head || exit 1

mkdir -p .claude/notes
echo keep > .claude/notes/feat-only-other.md
printf 'y\nn\n' | "$WORKSPACE/bin/git-cleanup-branch" feat/only-other > /dev/null 2>&1
assert_eq "未マージの強制削除を拒否" 1 "$?"
assert_eq "削除しなければメモを残す" keep "$(cat .claude/notes/feat-only-other.md)"
git show-ref --verify --quiet refs/heads/feat/only-other
assert_eq "default ブランチに未マージ: ローカルブランチを残す" 0 "$?"
git --git-dir="$REMOTE_DIR/origin.git" show-ref --verify --quiet refs/heads/feat/only-other
assert_eq "default ブランチに未マージ: リモートブランチを残す" 0 "$?"

cleanup_repo

echo ""
echo "--- リモートなしマージ ---"

REPO_DIR=$(mktemp -d)
cd "$REPO_DIR" || exit 1
git init -qb main || exit 1
git commit --allow-empty -m "initial commit" > /dev/null 2>&1
# リモート未設定
git checkout -b feat/no-remote > /dev/null 2>&1
git commit --allow-empty -m "feat: no remote" > /dev/null 2>&1
git checkout main > /dev/null 2>&1
git merge feat/no-remote --no-edit > /dev/null 2>&1
git checkout feat/no-remote > /dev/null 2>&1

output=$(echo "y" | "$WORKSPACE/bin/git-cleanup-branch" 2>&1)
exit_code=$?
branch_exists=$(git branch --list feat/no-remote)
has_pull_warning=$(echo "$output" | grep -c "リモート.*未設定.*pull" || true)
has_push_warning=$(echo "$output" | grep -c "リモート.*未設定.*リモートブランチ" || true)
has_push_error=$(echo "$output" | grep -c "fatal.*remote" || true)
assert_eq "リモートなしマージ後の削除: exit 0" "0" "$exit_code"
assert_eq "リモートなしマージ後の削除: ブランチなし" "" "$branch_exists"
assert_eq "リモートなしマージ後の削除: pull スキップ警告" "1" "$has_pull_warning"
assert_eq "リモートなしマージ後の削除: push スキップ警告" "1" "$has_push_warning"
assert_eq "リモートなしマージ後の削除: push エラーなし" "0" "$has_push_error"

cd "$WORKSPACE" || exit 1
rm -rf "$REPO_DIR"

echo ""
echo "--- メインブランチ保護 ---"

setup_repo

git checkout -qb feat/cancel-test || exit 1
git commit -q --allow-empty -m unmerged || exit 1
output=$(printf 'y\n' | "$WORKSPACE/bin/git-cleanup-branch" main 2>&1)
assert_eq "main ブランチ削除はエラー" 1 "$?"
assert_eq "main ブランチ保護の診断" 1 "$(grep -c 'メインブランチ (main) は削除できません' <<<"$output")"
git show-ref --quiet --verify refs/heads/main
assert_eq "main ブランチを残す" 0 "$?"

echo "--- キャンセル ---"
printf 'n\n' | "$WORKSPACE/bin/git-cleanup-branch" > /dev/null 2>&1
assert_eq "キャンセル: exit 0" 0 "$?"
assert_eq "キャンセル: ブランチを移動しない" "feat/cancel-test" "$(git branch --show-current)"

cleanup_repo

echo ""
echo "=== gh-setup-repo ==="
echo ""

FAKE_GH_DIR=$(mktemp -d) || exit 1
FAKE_GH_CALLS="$FAKE_GH_DIR/calls"
FAKE_GH_PAYLOAD="$FAKE_GH_DIR/payload"
cat > "$FAKE_GH_DIR/gh" <<'EOF'
#!/bin/bash
set -u

printf '%s\n' "$*" >> "$FAKE_GH_CALLS"

if [[ "$1" == "auth" && "$2" == "status" ]]; then
    exit 0
fi

if [[ "$1" != "api" ]]; then
    exit 1
fi

case " $* " in
    *" --jq .delete_branch_on_merge "*) echo true; exit 0 ;;
    *" --jq .default_branch "*)
        printf '%s\n' "${FAKE_GH_DEFAULT_BRANCH:-main}"
        exit 0
        ;;
esac

case " $* " in
    *" -X PATCH "*)
        if [[ "${FAKE_GH_PATCH_MODE:-ok}" == "error" ]]; then
            echo "gh: Forbidden (HTTP 403)" >&2
            exit 1
        fi
        exit 0
        ;;
    *" -X PUT "*)
        cat > "$FAKE_GH_PAYLOAD"
        exit 0
        ;;
esac

if [[ "${FAKE_GH_PROTECTION_MODE:-ok}" == "error" ]]; then
    echo "gh: Forbidden (HTTP 403)" >&2
    exit 1
fi

if [[ "${FAKE_GH_PROTECTION_MODE:-ok}" == "unprotected" ]]; then
    echo "gh: Branch not protected (HTTP 404)" >&2
    exit 1
fi

printf '%s\n' "$FAKE_GH_PROTECTION_JSON"
EOF
chmod +x "$FAKE_GH_DIR/gh" || exit 1

export FAKE_GH_CALLS FAKE_GH_PAYLOAD
export FAKE_GH_DEFAULT_BRANCH='release/東京'
export FAKE_GH_PROTECTION_JSON='{
  "url":"https://api.github.test/protection",
  "required_status_checks":{"url":"x","contexts_url":"x","strict":true,"contexts":["unit"],"checks":[{"context":"unit","app_id":42}]},
  "enforce_admins":{"url":"x","enabled":true},
  "required_pull_request_reviews":{"url":"x","dismiss_stale_reviews":true,"require_code_owner_reviews":true,"required_approving_review_count":2,"require_last_push_approval":true,"dismissal_restrictions":{"url":"x","users":[{"login":"octocat"}],"teams":[{"slug":"maintainers"}],"apps":[{"slug":"review-bot"}]},"bypass_pull_request_allowances":{"users":[{"login":"octocat"}],"teams":[{"slug":"maintainers"}],"apps":[{"slug":"merge-bot"}]}},
  "restrictions":{"url":"x","users":[{"login":"octocat"}],"teams":[{"slug":"maintainers"}],"apps":[{"slug":"deploy-bot"}]},
  "required_signatures":{"url":"x","enabled":false},
  "required_linear_history":{"enabled":true},
  "allow_force_pushes":{"enabled":false},
  "allow_deletions":{"enabled":false},
  "block_creations":{"enabled":true},
  "required_conversation_resolution":{"enabled":true},
  "lock_branch":{"enabled":false},
  "allow_fork_syncing":{"enabled":false}
}'

PATH="$FAKE_GH_DIR:$PATH" "$WORKSPACE/bin/gh-setup-repo" octo/example > /dev/null 2>&1
exit_code=$?
encoded_path_count=$(grep -c 'branches/release%2F%E6%9D%B1%E4%BA%AC/protection' "$FAKE_GH_CALLS" || true)
preserved_policy=$(jq -c '[
    .required_status_checks.strict,
    .required_status_checks.contexts,
    .required_status_checks.checks,
    .enforce_admins,
    .required_pull_request_reviews.required_approving_review_count,
    .required_pull_request_reviews.require_code_owner_reviews,
    .required_pull_request_reviews.dismissal_restrictions.users,
    .required_pull_request_reviews.bypass_pull_request_allowances.apps,
    .restrictions.teams,
    .required_linear_history,
    .block_creations,
    .required_conversation_resolution
]' "$FAKE_GH_PAYLOAD")
assert_eq "既存保護を保持して更新: exit 0" "0" "$exit_code"
assert_eq "保護 API のブランチ名を URL エンコード" "2" "$encoded_path_count"
assert_eq "既存保護を保持して更新: policy" '[true,["unit"],[{"context":"unit","app_id":42}],true,2,true,["octocat"],["merge-bot"],["maintainers"],true,true,true]' "$preserved_policy"
typed_auto_delete_count=$(grep -c -- '-F delete_branch_on_merge=true' "$FAKE_GH_CALLS" || true)
assert_eq "自動削除設定は boolean field を送信" "1" "$typed_auto_delete_count"

: > "$FAKE_GH_CALLS"
FAKE_GH_PATCH_MODE=error PATH="$FAKE_GH_DIR:$PATH" "$WORKSPACE/bin/gh-setup-repo" octo/example > /dev/null 2>&1
exit_code=$?
protection_write_count=$(grep -c -- '-X PUT' "$FAKE_GH_CALLS" || true)
assert_eq "自動削除 PATCH 失敗: exit 1" "1" "$exit_code"
assert_eq "自動削除 PATCH 失敗: 保護設定を書き込まない" "0" "$protection_write_count"

: > "$FAKE_GH_CALLS"
FAKE_GH_PROTECTION_JSON='{
  "required_status_checks": null,
  "enforce_admins": {"enabled": true},
  "required_pull_request_reviews": null,
  "restrictions": null
}'
PATH="$FAKE_GH_DIR:$PATH" "$WORKSPACE/bin/gh-setup-repo" octo/example > /dev/null 2>&1
exit_code=$?
required_pr=$(jq -c '.required_pull_request_reviews' "$FAKE_GH_PAYLOAD")
assert_eq "既存保護で不足する PR 要件を追加: exit 0" "0" "$exit_code"
assert_eq "既存保護で不足する PR 要件を追加: policy" '{"dismiss_stale_reviews":false,"require_code_owner_reviews":false,"required_approving_review_count":0,"require_last_push_approval":false}' "$required_pr"

assert_protection_error() {
    local description=$1 mode=$2 response=$3 output
    shift 3
    : > "$FAKE_GH_CALLS"
    output=$(FAKE_GH_PROTECTION_MODE="$mode" FAKE_GH_PROTECTION_JSON="$response" \
        PATH="$FAKE_GH_DIR:$PATH" "$WORKSPACE/bin/gh-setup-repo" "$@" octo/example 2>&1)
    assert_eq "$description $* 取得失敗" 1 "$?"
    assert_eq "$description $* 書き込みなし" 0 "$(grep -Ec -- '-X (PATCH|PUT)' "$FAKE_GH_CALLS")"
    if [[ $# -ne 0 ]]; then
        assert_eq "$description 有効と誤表示しない" 0 "$(grep -c 'ブランチ保護: 有効' <<<"$output")"
        assert_eq "$description 取得失敗を表示" 1 "$(grep -c 'ブランチ保護: 取得に失敗' <<<"$output")"
    fi
}

for response in '{}' 'null'; do
    assert_protection_error "$response" ok "$response"
    assert_protection_error "$response" ok "$response" --check
done
assert_protection_error "HTTP 403" error '' --check
assert_protection_error "HTTP 403" error ''
assert_protection_error "不正な型" ok '{
  "required_status_checks": [],
  "enforce_admins": {"enabled": false},
  "required_pull_request_reviews": null,
  "restrictions": null
}'
# 必須項目が揃っていても未知の設定を上書きしない。
assert_protection_error "未知の既存保護" ok "$(jq '.unknown_policy = {"enabled":true}' <<<"$FAKE_GH_PROTECTION_JSON")"

: > "$FAKE_GH_CALLS"
FAKE_GH_PROTECTION_JSON='{
  "required_status_checks": null,
  "enforce_admins": {"enabled": false},
  "required_pull_request_reviews": null,
  "restrictions": null,
  "required_signatures": {"enabled": true}
}'
PATH="$FAKE_GH_DIR:$PATH" "$WORKSPACE/bin/gh-setup-repo" octo/example > /dev/null 2>&1
exit_code=$?
assert_eq "署名必須の既存保護: 更新の呼び出し" 1 "$(grep -c -- '-X PUT' "$FAKE_GH_CALLS")"
signature_endpoint_count=$(grep -c 'required_signatures' "$FAKE_GH_CALLS" || true)
assert_eq "署名必須の既存保護: 更新を継続" "0" "$exit_code"
assert_eq "署名必須の既存保護: 専用 endpoint は変更しない" "0" "$signature_endpoint_count"

# 確認モードは通常応答でも設定を書き換えない。
: > "$FAKE_GH_CALLS"
output=$(PATH="$FAKE_GH_DIR:$PATH" "$WORKSPACE/bin/gh-setup-repo" --check octo/example 2>&1)
assert_eq "確認のみ: exit 0" 0 "$?"
assert_eq "確認のみ: 保護有効" 1 "$(grep -c 'ブランチ保護: 有効' <<<"$output")"
assert_eq "確認のみ: 書き込みなし" 0 "$(grep -Ec -- '-X (PATCH|PUT)' "$FAKE_GH_CALLS")"

# 保護なしを明示する応答では既定の保護を新設する。
: > "$FAKE_GH_PAYLOAD"
FAKE_GH_PROTECTION_MODE=unprotected PATH="$FAKE_GH_DIR:$PATH" "$WORKSPACE/bin/gh-setup-repo" octo/example >/dev/null 2>&1
assert_eq "保護なし: exit 0" 0 "$?"
jq -es 'length == 1 and (.[0] | .required_pull_request_reviews != null and .allow_force_pushes == false and .allow_deletions == false)' \
    "$FAKE_GH_PAYLOAD" >/dev/null
assert_eq "保護なし: PR を必須化して強制更新と削除を無効化" 0 "$?"
rm -rf "$FAKE_GH_DIR"

echo ""
echo "=== 結果: ${PASS}/${TOTAL} passed, ${FAIL} failed ==="

if [ "$FAIL" -gt 0 ]; then
    exit 1
fi
exit 0
