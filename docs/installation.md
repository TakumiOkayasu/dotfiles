# インストール

## 実行方法

macOS、Linux、WSLではリポジトリのルートから `install.sh` を実行する。GitとPython 3が必要。WindowsのPowerShell 7は[プロファイルの導入手順](shell-configuration.md#windows-powershellプロファイル)を参照する。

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
