# インストール

## Python の選択

版を更新するときは、リポジトリ直下の [`.python-version`](../.python-version) だけを変更する。最低互換版は 3.14.11。インストールと CI ではパッチ番号まで一致する正式版を使う。

1. mise を使う場合は、リポジトリ直下で `mise.toml` を確認してから `mise trust` と `mise install` を実行する。dotfiles 内だけで `.python-version` の読み込みが有効になる。
2. 別の管理ツールを使う場合は、インストーラーに Python の絶対パスを渡せる。たとえば uv への移行時は、リポジトリ直下で次を実行する。

```sh
uv python install
python_path=$(uv python find --managed-python --system "$(cat .python-version)") &&
    DOTFILES_PYTHON="$python_path" ./install.sh -n -f
```

プレビュー後は同じ指定で `-n` を外して再インストールする。以前の管理ツールの削除は動作確認後に行う。

`DOTFILES_PYTHON` の指定がなければ mise に問い合わせる。mise がない環境では `PATH` の `python3` を検証する。別の版や未導入の版が選ばれた場合は、ホームに配置する前に停止する。

## 実行方法

macOS、Linux、WSLではリポジトリのルートから `install.sh` を実行する。Gitと上記のPythonが必要。WindowsのPowerShell 7は[プロファイルの導入手順](shell-configuration.md#windows-powershellプロファイル)を参照する。

```sh
./install.sh              # 対話モード (カテゴリ選択)
./install.sh -f           # 全カテゴリをインストール
./install.sh -n           # 変更内容を表示
./install.sh -u           # 対話モードでアンインストール
./install.sh -u -f        # 全カテゴリをアンインストール
```

`-n` は `-u` や `-f` と併用できる。Claude Code・Codexのインストールをプレビューする場合は、AI資産を一時ディレクトリで生成・検証し、終了時に一時データを片付ける。

## リンクとバックアップ

シェル、Gitの補助設定、Vim、CLIツールはリポジトリ内の原本へ直接リンクする。Claude CodeとCodexは生成資産へリンクする。配置先に通常ファイルやディレクトリ、別の場所を指すリンクがあれば `.bak` に退避する。同名の退避先がある場合は `.bak.1` 以降を使う。

インストーラーは `.generated/link-manifests/` に配置先とカテゴリごとの `SRC:DEST` を保存する。再インストールでは配置対象から外れたリンクを、アンインストールでは記録済みのリンクを、現在のリンク先と照合して解除する。原本が削除された場合も記録を使って解除できる。利用者がファイルや別のリンクに差し替えた配置先と、退避した `.bak*` は利用者が管理する。

`~/.gitconfig` と `~/.config/git/ignore` は[生成ファイル](git-configuration.md)として扱う。内容が現在の共通設定と環境別設定を結合したものに一致する場合に解除し、`.bak` があれば復元する。

## 実装の構成

`install.sh` が `scripts/install/library.sh` から各モジュールを読み込み、`main.sh` がカテゴリごとの実行順と終了ステータスを扱う。
`apply_link_package` はインストール時の配置仕様を一時ファイルにまとめ、`scripts/install/links.py` に渡す。リンクの検証、退避、配置、解除と配置記録の更新はこのスクリプトが行う。`deploy_runtime_assets` は[ランタイム設定ディレクトリ](ai-runtime-configuration.md#設定ディレクトリを指定する)と共有資産の配置先を指定する。

検証コマンドは[テストの実行と選び方](testing.md)を参照する。
