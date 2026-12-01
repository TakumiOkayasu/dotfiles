# Git設定

Git設定は環境別設定と共通設定を分けて配置する。

| 配置先 | 形式 | 生成元 |
| --- | --- | --- |
| `~/.gitconfig` | 通常ファイル | `config/git/.gitconfig.common` と環境別variant (Linux/WSLでは `.gitconfig.work`、macOSでは `.gitconfig.private`) の結合 |
| `~/.config/git/ignore` | 通常ファイル | `config/git/.gitignore.common` と環境別variantの結合 |
| `~/.config/git/attributes` | シンボリックリンク | `config/git/.gitattributes` |

`~/.gitconfig` とglobal ignoreは生成ファイルなので、正本を変更した後は `./install.sh` を再実行して反映する。
`git config --global` の書込みは生成された `~/.gitconfig` に入り、正本には戻らない。端末固有の値は `~/.gitconfig.local` に置く。

## 共有repositoryのsafe.directory

common設定には `safe.directory` を入れない。Gitは `~/prog` のような親directoryを、その配下のrepositoryまで再帰的にtrustしない。ownershipが異なる共有repositoryだけを `~/.gitconfig.local` で個別に許可する。

```gitconfig
[safe]
    directory = ~/prog/project
```

この例は `~/prog/project` だけを対象にする。`~/prog/*` や `*` を指定してtrust範囲を広げない。

## Credential helper

共通設定は `~/.gitconfig.local` をincludeするため、GitHub/Gist以外のremoteで使うhelperはこの未追跡fileでhostごとに明示する。Gitは空の `credential.helper` を同じhostのhelper listのリセットとして扱う。次は `example.com` でmacOS Keychainを使う例である。Linuxなどでは導入済みのOS credential helper名に置き換える。

```gitconfig
[credential "https://example.com"]
    helper =
    helper = osxkeychain
```

平文fileへの保存は明示的なopt-inであり、保存先を理解して必要な端末でだけ設定する。Gitの `store` helperはcredentialをディスクへ無期限に保存するため、OS credential helperを使えない場合に限る。

```gitconfig
[credential "https://example.com"]
    helper =
    helper = store --file ~/.git-credentials.local
```

現在のhelperは `git config --show-origin --get-all credential.helper` で確認できる。

`[credential]` のようなhostを指定しないresetはGitHub/Gistの `gh` helperも外す。これを使う場合は、同じlocal fileにGitHub/Gist向けの `!gh auth git-credential` を再定義する。

helper chainと `store` の保存特性は [Git credential documentation](https://git-scm.com/docs/gitcredentials) を参照する。
