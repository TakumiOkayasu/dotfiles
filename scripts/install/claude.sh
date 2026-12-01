# shellcheck shell=sh

install_claude_config() {
    [ "$CLAUDE_SELECTED" != "true" ] && return 0
    print_header "Claude設定をインストール"

    deploy_runtime_assets claude "${CLAUDE_CONFIG_ROOT}" install || return $?
    _claude_setup_vendor_skills || return $?
}

_claude_setup_vendor_skills() {
    _vendor_dir="${CLAUDE_CONFIG_ROOT}/vendor"
    _agent_skills_dir="${_vendor_dir}/agent-skills"
    ensure_dir "$_vendor_dir" || return $?

    _claude_vendor_clone_if_missing "$_agent_skills_dir"

    [ -d "$_agent_skills_dir/skills" ] || return 0
    for _skill in $VENDOR_SKILLS; do
        _claude_vendor_link_skill "$_agent_skills_dir" "$_skill" || return $?
    done
}

_claude_vendor_clone_if_missing() {
    [ -d "${1}/.git" ] && return 0

    if [ "$MODE_DRY_RUN" = "true" ]; then
        print_info "[ドライラン] vendor: agent-skills を取得"
        return 0
    fi

    if (
        unset GIT_INDEX_FILE
        git clone --depth 1 --quiet "https://github.com/vercel-labs/agent-skills.git" "$1" 2>/dev/null
    ); then
        print_success "取得: vendor/agent-skills"
    else
        print_skip "vendor/agent-skills の取得に失敗（オフライン？）"
    fi
}

_claude_vendor_link_skill() {
    install_optional_link "$1/skills/$2" "$CLAUDE_CONFIG_ROOT/skills/$2"
}

uninstall_claude_config() {
    print_header "Claude設定をアンインストール"

    deploy_runtime_assets claude "${CLAUDE_CONFIG_ROOT}" uninstall || return $?
    [ ! -L "$CLAUDE_CONFIG_ROOT" ] || return 0
    _claude_unlink_vendor_skills
}

_claude_unlink_vendor_skills() {
    for _skill in $VENDOR_SKILLS; do
        remove_owned_link "$CLAUDE_CONFIG_ROOT/vendor/agent-skills/skills/$_skill" "$CLAUDE_CONFIG_ROOT/skills/$_skill" || return $?
    done

    if has_symlink_parent "${CLAUDE_CONFIG_ROOT}/vendor/agent-skills"; then return 0; fi
    [ -d "${CLAUDE_CONFIG_ROOT}/vendor/agent-skills" ] || return 0
    if [ "$MODE_DRY_RUN" = "true" ]; then
        print_info "[ドライラン] 削除: ${CLAUDE_CONFIG_ROOT}/vendor/agent-skills"
    else
        if rm -rf "${CLAUDE_CONFIG_ROOT}/vendor/agent-skills"; then
            print_success "削除: ${CLAUDE_CONFIG_ROOT}/vendor/agent-skills"
        else
            print_error "削除失敗: ${CLAUDE_CONFIG_ROOT}/vendor/agent-skills"
            COUNT_ERROR=$((COUNT_ERROR + 1))
            return 1
        fi
        rmdir "${CLAUDE_CONFIG_ROOT}/vendor" 2>/dev/null || true
    fi
}
