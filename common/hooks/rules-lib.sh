#!/bin/sh
# Shared helpers for markdown rule discovery and checksum calculation.

rules_select_runtime() {
    case "${1:-}" in
        claude)
            RULES_RUNTIME=claude
            RULES_HOME="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"
            ;;
        *)
            RULES_RUNTIME=codex
            RULES_HOME="${CODEX_HOME:-$HOME/.codex}"
            ;;
    esac
}

# Existing Codex callers, including codex-rules and plugin hooks, pass no runtime.
rules_select_runtime codex

rules_marker() {
    printf '%s/%s_tmp/.%s_rules_loaded\n' "$1" "$RULES_RUNTIME" "$RULES_RUNTIME"
}

rules_inline_dispatcher_registered() {
    _event="$1"
    _config="${RULES_HOME}/config.toml"
    [ -f "$_config" ] || return 1
    grep -Fq "hook-dispatcher.sh ${_event}" "$_config" ||
        grep -Fq "hook-dispatcher.sh\\\" ${_event}" "$_config"
}

rules_hash_cmd() {
    if command -v sha256sum >/dev/null 2>&1; then sha256sum | awk '{print $1}'
    elif command -v shasum >/dev/null 2>&1; then shasum -a 256 | awk '{print $1}'
    else cksum | awk '{print $1}'
    fi
}

rules_mktemp_file() {
    _name="${1:-tmp}"
    mktemp 2>/dev/null || printf '%s\n' "/tmp/codex-rules.$$.$_name"
}

rules_mktemp_dir() {
    _name="${1:-tmp}"
    _dir=$(mktemp -d 2>/dev/null || printf '%s\n' "/tmp/codex-rules.$$.$_name")
    mkdir -p "$_dir" 2>/dev/null || return 1
    printf '%s\n' "$_dir"
}

rules_add_rule_dir() {
    _dir="$1"
    _pairs="$2/pairs"
    _seen="$2/seen"
    [ -d "$_dir" ] || return 0

    # Keep the first path for the marker. Only successful scans can be reused.
    _physical=$(CDPATH='' cd -P "$_dir" 2>/dev/null && pwd -P) || _physical=$_dir
    while IFS= read -r _prior; do
        [ "$_physical" = "$_prior" ] && return 0
    done < "$2/dirs"

    if find -L "$_dir" -maxdepth 1 -type f -name '*.md' \
        ! -name 'RULES_BUNDLE.md' ! -name 'RULES_INDEX.md' > "$2/files" 2>/dev/null; then
        printf '%s\n' "$_physical" >> "$2/dirs"
    fi
    if [ -s "$2/files" ]; then
        while IFS= read -r _file; do
            [ -f "$_file" ] || continue
            _base=${_file##*/}
            _seen_file="${_seen}/${_base}"
            [ -e "$_seen_file" ] && continue
            : > "$_seen_file"
            printf '%s\t%s\n' "$_base" "$_file" >> "$_pairs"
        done < "$2/files"
    fi
}

rules_collect_rule_files() {
    _cwd="$1"
    _out="$2"
    _code_root="${3:-}"
    _state=$(rules_mktemp_dir collect) || return 1
    mkdir -p "$_state/seen" 2>/dev/null || return 1
    : > "$_state/dirs"
    : > "$_state/pairs"
    : > "$_out"

    _git_root=""
    if command -v git >/dev/null 2>&1; then
        _git_root=$(git -C "$_cwd" rev-parse --show-toplevel 2>/dev/null || echo "")
    fi

    # Higher-priority rule locations are registered first. Duplicate basenames
    # are ignored after the first match, so plugin/home/repo mirrors do not
    # change the active checksum.
    for _relative in ".$RULES_RUNTIME/rules" "common/rules" "$RULES_RUNTIME/rules"; do
        rules_add_rule_dir "$_cwd/$_relative" "$_state"
        if [ -n "$_git_root" ] && [ "$_git_root" != "$_cwd" ]; then
            rules_add_rule_dir "$_git_root/$_relative" "$_state"
        fi
    done
    rules_add_rule_dir "$RULES_HOME/rules" "$_state"
    [ -n "$_code_root" ] && rules_add_rule_dir "$_code_root/../common/rules" "$_state"
    [ -n "$_code_root" ] && rules_add_rule_dir "$_code_root/rules" "$_state"
    if [ "$RULES_RUNTIME" = codex ] && [ -n "${PLUGIN_ROOT:-}" ]; then
        rules_add_rule_dir "${PLUGIN_ROOT}/rules" "$_state"
    fi

    # Names are unique within a directory. Sort once after applying precedence.
    sort "$_state/pairs" | awk -F '	' '{print $2}' > "$_out"
    rm -rf "$_state"
}

rules_checksum_file_list() {
    _files="$1"
    while IFS= read -r _file; do
        [ -f "$_file" ] || continue
        printf 'FILE:%s\n' "${_file##*/}"
        cat "$_file"
    done < "$_files" | rules_hash_cmd
}

rules_total_bytes() {
    _files="$1"
    # Bound the argument list. The last wc line is the count or the batch total.
    while :; do
        set --
        while [ "$#" -lt 32 ] && IFS= read -r _file; do
            [ -f "$_file" ] && set -- "$@" "$_file"
        done
        [ "$#" -gt 0 ] || break
        wc -c "$@" | tail -n 1
    done < "$_files" | awk '{s+=$1} END{print s+0}'
}
