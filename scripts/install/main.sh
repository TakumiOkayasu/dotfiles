# shellcheck shell=sh

resolve_installer_python() {
    # 生成スクリプトの子プロセスにも、作業中のプロジェクトのライブラリを渡さない。
    unset PYTHONHOME PYTHONPATH
    _pin=$(cat "$DOTFILES_DIR/.python-version") || die ".python-version を読み込めません"
    _hint="Python $_pin が必要です。dotfiles で mise install を実行するか、DOTFILES_PYTHON に実行ファイルの絶対パスを指定してください。"
    case "$_pin" in ''|*[!0-9.]*) die ".python-version に正確なバージョンを指定してください" ;; esac
    if [ -n "${DOTFILES_PYTHON:-}" ]; then
        _python=$DOTFILES_PYTHON
    elif command -v mise >/dev/null 2>&1; then
        _python=$(MISE_OFFLINE=1 MISE_AUTO_INSTALL=0 MISE_NOT_FOUND_AUTO_INSTALL=0 \
            mise -C "$DOTFILES_DIR" which python --tool="python@$_pin") || die "$_hint"
    else
        _python=$(command -v python3) || die "$_hint"
    fi
    case "$_python" in /*) ;; *) die "$_hint" ;; esac
    DOTFILES_PYTHON=$("$_python" -I -S -c '
import os
import sys

v = sys.version_info
if v < (3, 14, 11) or v.releaselevel != "final" or ".".join(map(str, v[:3])) != sys.argv[1]:
    sys.exit(1)
print(os.path.realpath(sys.executable))
' "$_pin") || die "$_hint"
    [ -x "$DOTFILES_PYTHON" ] || die "$_hint"
}

check_requirements() {
    for cmd in git ln mkdir rm mv cp cmp; do
        command -v "$cmd" >/dev/null 2>&1 || die "必須コマンドが見つかりません: $cmd"
    done
    resolve_installer_python
}

run_selected_operation() {
    [ "$1" = true ] || return 0
    shift
    "$@"
}

install_files() {
    print_header "dotfilesをインストール: $DOTFILES_DIR"
    run_selected_operation "$SHELL_SELECTED" install_shell_config || return $?
    run_selected_operation "$GIT_SELECTED" install_git_settings || return $?
    run_selected_operation "$VIM_SELECTED" install_vim_files || return $?
    run_selected_operation "$BIN_SELECTED" install_bin_files || return $?
    run_selected_operation "$CLAUDE_SELECTED" install_claude_config || return $?
    run_selected_operation "$CODEX_SELECTED" install_codex_config || return $?
    deploy_external_skills install "$CLAUDE_SELECTED" "$CODEX_SELECTED"
}

uninstall_files() {
    print_header "dotfilesをアンインストール"
    run_selected_operation "$UNINSTALL_SHELL" uninstall_shell_config || return $?
    run_selected_operation "$UNINSTALL_GIT" uninstall_git_settings || return $?
    run_selected_operation "$UNINSTALL_VIM" uninstall_vim_files || return $?
    run_selected_operation "$UNINSTALL_BIN" uninstall_bin_files || return $?
    run_selected_operation "$UNINSTALL_CLAUDE" uninstall_claude_config || return $?
    run_selected_operation "$UNINSTALL_CODEX" uninstall_codex_config || return $?
    deploy_external_skills uninstall "$UNINSTALL_CLAUDE" "$UNINSTALL_CODEX"
}

parse_args() {
    while [ $# -gt 0 ]; do
        case "$1" in
            -h| --help)        show_help; exit 0 ;;
            -i| --interactive) MODE_INTERACTIVE=true; shift ;;
            -f| --force)       MODE_INTERACTIVE=false; shift ;;
            -n| --dry-run)     MODE_DRY_RUN=true; shift ;;
            -u| --uninstall)   MODE_UNINSTALL=true; shift ;;
            *)                die "不明なオプション: $1\nヘルプは -h で表示" ;;
        esac
    done
}

# shellcheck disable=SC2329 # invoked by the INT and TERM traps in main
cleanup() {
    echo ""
    print_info "中断されました"
    exit 130
}

main() {
    trap cleanup INT TERM

    parse_args "$@"
    check_requirements

    [ "$MODE_DRY_RUN" = "true" ] && print_header "ドライランモード - 変更は行われません"

    if [ "$MODE_UNINSTALL" = "true" ]; then
        _run_uninstall_mode
    else
        _run_install_mode
    fi

    _finalize
}

_run_install_mode() {
    if [ "$MODE_INTERACTIVE" = "true" ]; then
        select_files_interactive
        confirm_installation
    else
        _apply_force_mode_defaults
    fi
    run_selected_operation "$CODEX_SELECTED" _codex_check_existing_config || return $?
    generate_ai_assets
    install_files
}

_run_uninstall_mode() {
    if [ "$MODE_INTERACTIVE" = "true" ]; then
        select_uninstall_components
        _confirm_uninstall_unless_dry_run
    else
        _select_all_uninstall_components
    fi
    uninstall_files
}

_apply_force_mode_defaults() {
    SHELL_SELECTED=true
    SHELL_TYPE=$(detect_current_shell)
    SHELL_COMPONENTS="full"
    GIT_SELECTED=true
    VIM_SELECTED=true
    BIN_SELECTED=true
    CLAUDE_SELECTED=true
    CODEX_SELECTED=true

    case "$(detect_platform)" in
        macos) GITCONFIG_VARIANT="private" ;;
        *)     GITCONFIG_VARIANT="work" ;;
    esac

    print_info ".gitconfig: ${GITCONFIG_VARIANT} を自動選択しました"
    print_info "シェル設定: ${SHELL_TYPE} を自動選択しました"
}

_select_all_uninstall_components() {
    UNINSTALL_SHELL=true
    UNINSTALL_GIT=true
    UNINSTALL_VIM=true
    UNINSTALL_BIN=true
    UNINSTALL_CLAUDE=true
    UNINSTALL_CODEX=true
}

_confirm_uninstall_unless_dry_run() {
    [ "$MODE_DRY_RUN" = "true" ] && return 0

    printf "\nアンインストールを実行しますか? [y/N]: "
    read -r _confirm
    case "$_confirm" in
        y|Y) ;;
        *) echo "キャンセルしました。"; exit 0 ;;
    esac
}

_finalize() {
    show_summary
    [ "$COUNT_ERROR" -gt 0 ] && exit 1
    exit 0
}
