# shellcheck shell=sh

install_git_settings() {
    apply_link_package git "$HOME" install git_link_specs || return $?
    install_gitconfig || return $?
    install_gitignore
}

uninstall_git_settings() {
    apply_link_package git "$HOME" uninstall || return $?
    remove_generated_file "$HOME/.gitconfig" git_content_matches gitconfig || return $?
    remove_generated_file "$HOME/.config/git/ignore" git_content_matches gitignore
}

git_link_specs() {
    emit_link_spec config/git/.git-completion.bash .git-completion.bash || return 1
    emit_link_spec config/git/.git-prompt.sh .git-prompt.sh || return 1
    emit_link_spec config/git/.git-prompt.sh .config/git/.git-prompt.sh || return 1
    emit_link_spec config/git/.gitattributes .config/git/attributes
}

emit_git_content() {
    case "$2" in work|private) ;; *) print_error "不正なGit設定variant: $2" >&2; return 1 ;; esac
    cat "$DOTFILES_DIR/config/git/.$1.common" "$DOTFILES_DIR/config/git/.$1.$2"
}

git_content_matches() (
    _expected=$(installer_temp_file) || return 1
    for _variant in work private; do
        [ -f "$DOTFILES_DIR/config/git/.$1.common" ] || continue
        [ -f "$DOTFILES_DIR/config/git/.$1.$_variant" ] || continue
        emit_git_content "$1" "$_variant" > "$_expected" || return 1
        cmp -s "$_expected" "$2" && return 0
    done
    return 1
)

install_gitconfig() {
    [ -n "$GITCONFIG_VARIANT" ] || return 0
    install_generated_file "$HOME/.gitconfig" "base + $GITCONFIG_VARIANT" emit_git_content gitconfig "$GITCONFIG_VARIANT"
}

install_gitignore() {
    [ -n "$GITCONFIG_VARIANT" ] || return 0
    install_generated_file "$HOME/.config/git/ignore" "base + $GITCONFIG_VARIANT" emit_git_content gitignore "$GITCONFIG_VARIANT"
}
