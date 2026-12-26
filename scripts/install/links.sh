# shellcheck shell=sh

# Categories declare links on stdout. This service owns batch files, backend
# invocation and result accounting.
emit_link_spec() {
    printf '%s:%s\n' "$1" "$2"
}

apply_link_package() {
    ensure_installer_workspace || return 1
    set -- "$(installer_temp_file)" "$@"
    if [ "$4" = install ]; then
        write_package_specs "$@" > "$1" || return $?
    fi
    apply_link_specs "$2" "$3" "$4" "$1"
}

write_package_specs() {
    shift 4
    "$@"
}

apply_link_specs() {
    case "$3" in install|uninstall) ;; *) print_error "不明なリンク操作: $3"; return 1 ;; esac
    [ -x "$DOTFILES_DIR/scripts/install/links.py" ] || {
        print_error "リンク配置scriptが見つからないか実行できません: $DOTFILES_DIR/scripts/install/links.py"
        COUNT_ERROR=$((COUNT_ERROR + 1))
        return 1
    }
    ensure_installer_workspace || return 1
    set -- "$@" "$(installer_temp_file)"
    _link_status=0
    _link_preview=
    if [ "$MODE_DRY_RUN" = true ]; then _link_preview="[ドライラン] "; fi
    execute_link_backend "$1" "$2" "$3" "$4" > "$5" || _link_status=$?
    while IFS= read -r _link_event; do
        case "$_link_event" in
            "backup "*)
                print_info "${_link_preview}バックアップ: ${_link_event#backup }"
                COUNT_BACKUP=$((COUNT_BACKUP + 1)) ;;
            "skip "*)
                print_skip "スキップ: ${_link_event#skip } (ファイルが存在しません)"
                COUNT_SKIPPED=$((COUNT_SKIPPED + 1)) ;;
            "preview "*) print_info "[ドライラン] 設定リンク: ${_link_event#preview }" ;;
            "remove "*) print_info "[ドライラン] 設定リンク削除: ${_link_event#remove }" ;;
            done) record_link_package "$1" "$3" ;;
        esac
    done < "$5"
    if [ "$_link_status" -ne 0 ]; then
        print_error "設定リンク処理失敗: $1"
        COUNT_ERROR=$((COUNT_ERROR + 1))
    fi
    return "$_link_status"
}

execute_link_backend() (
    case "$3" in
        install) set -- --repo "$DOTFILES_DIR" --target "$2" --package "$1" --specs "$4" ;;
        uninstall) set -- --repo "$DOTFILES_DIR" --target "$2" --package "$1" --uninstall ;;
    esac
    if [ "$MODE_DRY_RUN" = true ]; then
        set -- "$@" --dry-run
        if [ -n "$_AI_ASSET_STAGE" ]; then
            set -- "$@" --preview-source "${AI_ASSET_ROOT#"$DOTFILES_DIR"/}" "$AI_ASSET_ROOT_REL"
        fi
    fi
    "$DOTFILES_PYTHON" -I "$DOTFILES_DIR/scripts/install/links.py" "$@"
)

record_link_package() {
    if [ "$2" = uninstall ]; then
        if [ "$MODE_DRY_RUN" = true ]; then
            print_info "[ドライラン] 設定リンク削除: $1"
        else
            print_success "設定リンク削除: $1"
            COUNT_REMOVED=$((COUNT_REMOVED + 1))
        fi
    else
        if [ "$MODE_DRY_RUN" = true ]; then print_info "[ドライラン] 設定リンク作成: $1"
        else print_success "設定リンク作成: $1"; fi
        COUNT_CREATED=$((COUNT_CREATED + 1))
    fi
}
