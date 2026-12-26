#!/usr/bin/env bash
set -euo pipefail

if [[ -n "${AI_INIT_PROJECT_SCRIPT:-}" ]]; then
    script="$AI_INIT_PROJECT_SCRIPT"
elif [[ -x /workspace/bin/ai-init-project ]]; then
    script=/workspace/bin/ai-init-project
else
    repo_root=$(cd "$(dirname "$0")/.." && pwd -P)
    script="$repo_root/bin/ai-init-project"
fi

[[ -x "$script" ]] || {
    printf 'ai-init-project not executable: %s\n' "$script" >&2
    exit 1
}

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

project="$work/project"
mkdir -p "$project"
git -C "$project" init -q
git -C "$project" remote add origin git@github.com:example/example-project.git

(
    cd "$project"
    "$script"
)

for path in .ai/state .ai/inbox .ai/knowledge; do
    [[ -d "$project/$path" ]] || {
        printf 'missing directory: %s\n' "$path" >&2
        exit 1
    }
done

manifest="$project/.ai/manifest.toml"
python3 -I - "$manifest" <<'PYTHON'
import sys
import tomllib
from pathlib import Path

manifest = tomllib.loads(Path(sys.argv[1]).read_text())
assert type(manifest["schema_version"]) is int and manifest["schema_version"] == 1
assert manifest["owner"] == "dotfile-work"
assert manifest["project_id"] == "github.com/example/example-project"
assert manifest["export"]["enabled"] is True
PYTHON

# 設定変更を維持し、不足したディレクトリだけを復元する。
sed 's/^enabled = true$/enabled = false/' "$manifest" > "$work/expected"
grep -qx 'enabled = false' "$work/expected"
cp "$work/expected" "$manifest"
rmdir "$project/.ai/inbox"
(cd "$project" && "$script")
cmp "$work/expected" "$manifest"
[[ -d "$project/.ai/inbox" ]]

# Dry-run must not create state.
dry="$work/dry"
mkdir -p "$dry"
git -C "$dry" init -q
(
    cd "$dry"
    output=$("$script" --dry-run)
    [[ ! -e .ai ]]
    [[ "$output" == *'.ai/manifest.toml'* ]]
)

# 所有者が異なる場合と manifest がない場合は既存の状態に触れない。
for kind in missing foreign; do
    foreign="$work/$kind"
    mkdir -p "$foreign/.ai"
    git -C "$foreign" init -q
    if [[ $kind == foreign ]]; then
        printf 'schema_version = 1\nowner = "another-tool"\n' > "$foreign/.ai/manifest.toml"
    fi
    cp -R "$foreign/.ai" "$foreign/expected"
    status=0
    (cd "$foreign" && "$script") >"$work/refusal" 2>&1 || status=$?
    [[ $status -eq 1 ]]
    grep -Fq 'refusing to claim' "$work/refusal"
    diff -r "$foreign/expected" "$foreign/.ai"
done

printf 'test_ai_init_project: PASS\n'
