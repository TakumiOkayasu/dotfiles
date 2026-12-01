# shellcheck shell=sh

canonicalize_path() (
    [ -z "$1" ] && return 0
    readlink -f "$1" 2>/dev/null || realpath "$1" 2>/dev/null || {
        _cp_dir=$(cd -P "$(dirname "$1")" 2>/dev/null && pwd -P) || { echo "$1"; return; }
        echo "${_cp_dir}/$(basename "$1")"
    }
)

ensure_dir() {
    _dir="$1"

    if [ -L "$_dir" ]; then
        if [ "$MODE_DRY_RUN" = "true" ]; then
            print_info "[ドライラン] 既存リンク削除: $_dir"
        else
            rm "$_dir" 2>/dev/null || true
        fi
    fi

    [ -d "$_dir" ] && return 0

    if [ "$MODE_DRY_RUN" = "true" ]; then
        print_info "[ドライラン] ディレクトリ作成: $_dir"
        return 0
    fi

    if ! mkdir -p "$_dir" 2>/dev/null; then
        print_error "ディレクトリ作成失敗: $_dir"
        COUNT_ERROR=$((COUNT_ERROR + 1))
        return 1
    fi
    return 0
}

absolute_path_without_following_leaf() (
    _path="$1"
    _base="$2"

    case "$_path" in
        /*) _abs_path="$_path" ;;
        *)  _abs_path="${_base}/$_path" ;;
    esac

    _abs_dir=$(cd -P "$(dirname "$_abs_path")" 2>/dev/null && pwd -P) || {
        printf '%s\n' "$_abs_path"
        return 0
    }
    printf '%s/%s\n' "$_abs_dir" "$(basename "$_abs_path")"
)

next_backup_path() (
    _target="$1"
    _backup="${_target}.bak"

    if [ ! -e "$_backup" ] && [ ! -L "$_backup" ]; then
        printf '%s\n' "$_backup"
        return 0
    fi

    _index=1
    while :; do
        _backup="${_target}.bak.${_index}"
        if [ ! -e "$_backup" ] && [ ! -L "$_backup" ]; then
            printf '%s\n' "$_backup"
            return 0
        fi
        _index=$((_index + 1))
    done
)

has_symlink_parent() (
    _parent=${1%/*}
    while [ -n "$_parent" ] && [ "$_parent" != "$HOME" ]; do
        [ ! -L "$_parent" ] || return 0
        case "$_parent" in "$CLAUDE_CONFIG_ROOT"|"$CODEX_CONFIG_ROOT") break ;; esac
        _parent=${_parent%/*}
    done
    return 1
)

remove_owned_link() {
    if has_symlink_parent "$2"; then return 0; fi
    [ -e "$2" ] || [ -L "$2" ] || return 0
    if [ ! -L "$2" ]; then
        print_skip "スキップ: $2 (シンボリックリンクではありません)"
        COUNT_SKIPPED=$((COUNT_SKIPPED + 1))
        return 0
    fi
    if ! link_targets_source "$2" "$1"; then
        print_skip "スキップ: $2 (別の場所を指しています)"
        COUNT_SKIPPED=$((COUNT_SKIPPED + 1))
        return 0
    fi
    if [ "$MODE_DRY_RUN" = true ]; then
        print_info "[ドライラン] 削除: $2"
        return 0
    fi
    if rm "$2" 2>/dev/null; then
        print_success "削除: $2"
        COUNT_REMOVED=$((COUNT_REMOVED + 1))
    else
        print_error "削除失敗: $2"
        COUNT_ERROR=$((COUNT_ERROR + 1))
        return 1
    fi
}

install_optional_link() {
    [ -e "$1" ] || return 0
    # Existing vendor installs repair dangling links, but previews must not.
    if [ -L "$2" ] && [ ! -e "$2" ]; then
        if [ "$MODE_DRY_RUN" = true ]; then
            print_info "[ドライラン] リンク: $2"
            return 0
        fi
        if ! rm "$2"; then
            print_error "既存リンク削除失敗: $2"
            COUNT_ERROR=$((COUNT_ERROR + 1))
            return 1
        fi
    fi
    { [ -e "$2" ] || [ -L "$2" ]; } && return 0
    if [ "$MODE_DRY_RUN" = true ]; then
        print_info "[ドライラン] リンク: $2"
        return 0
    fi
    if ln -s "$1" "$2"; then
        print_success "作成: $2"
    else
        print_error "リンク作成失敗: $2"
        COUNT_ERROR=$((COUNT_ERROR + 1))
        return 1
    fi
}

detect_platform() {
    if [ -f /proc/sys/fs/binfmt_misc/WSLInterop ] || [ -n "${WSL_DISTRO_NAME:-}" ] || grep -qi microsoft /proc/version 2>/dev/null; then
        echo "wsl"
    elif [ "$(uname)" = "Darwin" ]; then
        echo "macos"
    else
        case "$(uname -s)" in
            CYGWIN*|MINGW*|MSYS*) echo "windows" ;;
            *) echo "linux" ;;
        esac
    fi
}

# Ownership queries never modify the caller's scratch variables.
link_targets_source() (
    [ -L "$1" ] || return 1
    _link_value=$(readlink "$1") || return 1
    _link_path=$(absolute_path_without_following_leaf "$_link_value" "$(dirname "$1")")
    [ "$(canonicalize_path "$_link_path")" = "$(canonicalize_path "$2")" ]
)
