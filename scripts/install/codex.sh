# shellcheck shell=sh

_codex_check_existing_config() {
    if [ -L "$CODEX_CONFIG_ROOT" ]; then
        print_error "config.toml の配置先がシンボリックリンクです: $CODEX_CONFIG_ROOT"
        return 1
    fi
    _dest="$CODEX_CONFIG_ROOT/config.toml"
    if [ -e "$_dest" ] || [ -L "$_dest" ]; then
        "$DOTFILES_PYTHON" -I "$INSTALLER_LIB_DIR/codex_config.py" "$_dest" "" "" check
    fi
}

install_codex_config() {
    [ "$CODEX_SELECTED" != "true" ] && return 0
    print_header "Codex設定をインストール"

    deploy_runtime_assets codex "${CODEX_CONFIG_ROOT}" install || return $?
    _codex_generate_config_from_template || return $?
    _codex_verify_hooks_feature
}

_codex_generate_config_from_template() {
    _template="${DOTFILES_DIR}/codex/config.toml.template"
    _dest="${CODEX_CONFIG_ROOT}/config.toml"

    if [ ! -f "$_template" ]; then
        print_skip "スキップ: codex/config.toml.template (ファイルが存在しません)"
        COUNT_SKIPPED=$((COUNT_SKIPPED + 1))
        return 0
    fi

    if [ -e "$_dest" ] || [ -L "$_dest" ]; then
        _config_mode=apply
        _preview=""
        if [ "$MODE_DRY_RUN" = true ]; then
            _config_mode=preview
            _preview="[ドライラン] "
        fi
        _backup=$(next_backup_path "$_dest")
        _notice=$("$DOTFILES_PYTHON" -I "$INSTALLER_LIB_DIR/codex_config.py" "$_dest" "$_template" "$_backup" "$_config_mode") || return $?
        case "$_notice" in
            update*)
                print_info "${_preview}更新: $_dest - ${_notice#update }"
                print_info "${_preview}バックアップ: $_backup"
                print_info "反映後は Codex を再起動し、作業前に /hooks で変更したフックを確認してください。"
                COUNT_BACKUP=$((COUNT_BACKUP + 1)) ;;
            *)
                print_info "既存の $_dest は上書きしません。$_notice"
                COUNT_SKIPPED=$((COUNT_SKIPPED + 1)) ;;
        esac
        return 0
    fi

    if [ "$MODE_DRY_RUN" = "true" ]; then
        print_info "[ドライラン] 生成: ${CODEX_CONFIG_ROOT}/config.toml <- codex/config.toml.template"
        COUNT_CREATED=$((COUNT_CREATED + 1))
        return 0
    fi

    ensure_dir "$(dirname "$_dest")" || return 1
    if cp "$_template" "$_dest" 2>/dev/null; then
        print_success "生成: ${CODEX_CONFIG_ROOT}/config.toml"
        COUNT_CREATED=$((COUNT_CREATED + 1))
    else
        print_error "生成失敗: ${CODEX_CONFIG_ROOT}/config.toml"
        COUNT_ERROR=$((COUNT_ERROR + 1))
        return 1
    fi
}

_codex_verify_hooks_feature() {
    [ "$MODE_DRY_RUN" = "true" ] && return 0

    command -v codex >/dev/null 2>&1 || return 0

    if codex features list 2>/dev/null | grep -q '^hooks[[:space:]]'; then
        print_success "Codex hooks feature: 利用可能"
    fi
}

uninstall_codex_config() {
    print_header "Codex設定をアンインストール"

    deploy_runtime_assets codex "${CODEX_CONFIG_ROOT}" uninstall
}
