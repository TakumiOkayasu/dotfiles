# shellcheck shell=sh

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
        print_info "既存の ${CODEX_CONFIG_ROOT}/config.toml は上書きしません。codex/config.toml.template を手動 merge してください"
        COUNT_SKIPPED=$((COUNT_SKIPPED + 1))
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
