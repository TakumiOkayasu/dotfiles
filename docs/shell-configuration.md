# シェル設定

## シェル設定を変更する

フルセット (`./install.sh -f`、または対話モードで選択) は
`~/.bashrc`、`~/.zshrc`などをリポジトリの原本へ直接リンクする。
追記先は `config/shell/bash/bashrc`、`config/shell/zsh/zshrc`、共通設定は
`config/shell/common.sh`。原本への変更は `git diff` で確認してcommitする。

既存設定を保持する「追記モード」ではホームのrcファイルはGit管理されない。
再利用するツール設定はリポジトリ側の `config/shell/common.sh` に記述する。
秘密情報や端末固有の設定は `.bashrc.local` / `.zshrc.local` に分け、commitしない。
エディタやツールがリンクを通常ファイルへ置き換えた場合、その変更は原本に反映されない。
`test -L ~/.bashrc` と `git diff` で確認してから、必要な変更を原本に取り込む。

ログイン / 対話 Zsh の両方に必要な PATH 設定は `config/shell/zsh/path.zsh` に置く。
対話シェルでは `.zshrc.local` の後に読み込み、非対話のログインシェルでは `.zprofile.local` の後に読み込む。
Kiri の実行ファイルがある場合は `~/.kiri/bin` を PATH の末尾に一度だけ追加し、既存の `docker` を優先する。
管理済みの rc を使う端末で `kiri setup` が `~/.zprofile` と `~/.zshrc` に追記した場合は、`git diff` で確認し、重複する Kiri の追記を取り除く。

既存の起動ファイルから PATH の静的な代入を移すには、`scripts/migrate-shell-path.py` を使う。
次の例は、`~/.bashrc` の12行目から14行目を `~/.config/shell/path/bashrc.sh` に移し、同じ位置でそのファイルを読み込むパッチを表示する。

```sh
python3 scripts/migrate-shell-path.py .bashrc 12:14
```

対象は HOME 直下にある通常の Bash/Zsh 起動ファイルと、連続した `export PATH="$HOME/bin:$PATH"` や `PATH="$PATH:/opt/tool/bin"` 形式の行。
条件式やコマンド置換を含む設定、シンボリックリンクで配置した設定は、その設定の原本で管理する。
パッチは選択した行だけを含み、起動ファイルの内容を実行せずに構文を確認する。
適用する場合は、保存したパッチを `git -C "$HOME" apply --unidiff-zero --check <パッチファイル>` で検証し、同じコマンドから `--check` を外して実行する。

## Windows PowerShellプロファイル

PowerShell 7 (`pwsh`) 用の雛形を `config/shell/powershell/profile.ps1` で管理する。Windows標準のWindows PowerShell 5.1とは別のプロファイルを使用する。

PowerShell 7でリポジトリのルートから実行する。

```powershell
./installer.ps1 -WhatIf
./installer.ps1
. $PROFILE.CurrentUserAllHosts
```

コマンドプロンプトからは `installer.cmd` を実行する。同じ引数を使える。どちらも PowerShell 7 のプロファイルだけを対象とし、コマンドプロンプト自体の設定や `install.sh` の全カテゴリは扱わない。

`$PROFILE.CurrentUserAllHosts` に、リポジトリ内の正本をdot-sourceする1行を作成する。Documentsのリダイレクトにも追従し、管理者権限やsymlinkは不要。再実行は同じ内容なら何もしない。既存の異なるプロファイルは上書きせず、手動で追加する読み込み行を表示して終了する。その場合は表示された行を既存プロファイルへ追加する。リポジトリを移動した場合は、この行のパスも更新する。

雛形はbash設定から履歴とGit操作を引き継ぎ、PowerShellの組み込みalias (`gc`, `gp`, `gl`, `ls` など) を維持する。Git用に `g`, `gs`, `ga`, `gd`, `gco`, `gb`, `glog`、移動用に `..`, `...` を用意する。

PATH上にある `mise`, `oh-my-posh`, `zoxide` はこの順に自動初期化する。miseを有効化した後は、通常どおり各コマンドを直接呼び出せる。ツールのインストールやバージョン指定は行わず、各プロジェクトのmise設定を使用する。未導入のツールは省略し、初期化失敗は警告する。Oh My Poshのテーマは、環境変数 `OH_MY_POSH_CONFIG`、`-OhMyPosh` で選んだ[同梱テーマ](../poshthemes/00_custom_shell.omp.json)、Oh My Poshの既定テーマの優先順で決まる。

同梱テーマを使うには `./installer.ps1 -OhMyPosh` または `installer.cmd -OhMyPosh` を実行する。配置済みの読み込み行を切り替える場合は、表示された行で置き換える。Oh My Posh本体は自動導入しない。未導入なら [公式のWindows手順](https://ohmyposh.dev/docs/installation/windows) に従う。

PowerShell と WSL でテーマを共有するには、Windows のユーザー環境変数 `OH_MY_POSH_CONFIG` にテーマファイルの絶対パスを設定し、`WSLENV` のコロン区切りの一覧に `OH_MY_POSH_CONFIG/pu` を追加する。
Windows Terminal などの起動元を開き直してから Windows 側で WSL を起動すると、パスが Linux 形式に変換される。
Bash / Zsh が Oh My Posh を初期化するときは、`OH_MY_POSH_CONFIG` がテーマ名の指定より優先される。
Prezto がすでに Zsh のプロンプトを設定している場合は、そのプロンプトを使う。

端末固有の設定は `~/.powershell.local.ps1` に置くと最後に読み込まれる。別のファイルを使う場合は読み込み行に `-LocalProfilePath 'パス'` を指定する。実行ポリシーは変更しないため、スクリプト実行が制限された端末では組織のルールに従って署名等を設定する。解除時は追加した読み込み行だけを削除する (installerが新規作成した1行だけのファイルなら、そのファイルを削除する)。

## CLIエイリアス

Bash/Zsh の `ni` / `nr` / `ns` / `nt` は pnpm を呼ぶ。各シェルのローカル設定で上書きできる。

## WSLのプロンプト

Ubuntu on WSL の Bash / Zsh は既定で `poshthemes/wsl.omp.json` を使う。パスと Git ブランチを1行目に表示し、5秒以上かかったコマンドはその右に実行時間を表示する。入力行の先頭は一般ユーザーが macOS の見本と同じ紫 `#A093C7` の `$`、root が落ち着いた赤の `#` になる。
作業ツリーやステージに変更があると、ブランチ名に赤い `*` が付く。最後に取得した上流ブランチに未取り込みのコミットがあると `↓` (pullable) が付く。履歴が分岐していても、上流に未取り込みのコミットがあれば表示する。プロンプトの表示時に通信は行わない。
Windows からテーマを共有している場合に WSL の既定テーマを使うには、WSL の `~/.local.sh` に `unset OH_MY_POSH_CONFIG OH_MY_POSH_THEME` を追加する。

## 詳細一覧

Bash / Zsh の `ls -l`、`ll`、`lla` は、更新日時を `YYYY-MM-DD HH:mm` で表示し、サイズを読みやすい単位に換算する。一覧には所有者、グループ、ハードリンク数が並ぶ。
eza または GNU ls を使う詳細一覧では、ディレクトリに続いてファイルを名前昇順で表示する。シンボリックリンクはファイル側に並び、`リンク名 -> /絶対パス` の形式で表示する。
Ubuntu on WSL で eza を使うと、既定のディレクトリ色は macOS の見本と同じ青 `#91ACD1` になる。利用者自身の eza テーマや環境変数による色指定が優先される。
端末では一覧の出力が始まるまで300ミリ秒以上かかると、読み込み表示が出る。ファイルやパイプへの出力では詳細一覧だけを出力する。

## ロケール

Shell の locale は既存の `LANG` / `LC_*` を尊重し、`LC_ALL` やカテゴリ別の値を一律に設定しない。`LANG` が未設定の場合だけ、導入済みの `ja_JP.UTF-8`、`C.UTF-8`、`C` の順に選ぶ。日本語表示などを明示したい場合は、利用可能な locale を `locale -a` で確認して `~/.local.sh` に設定する。既に開いている shell に旧設定の `LC_*` が残っている場合は、新しいログインセッションで確認する。
