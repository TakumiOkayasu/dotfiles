# dotfiles

個人用dotfilesリポジトリ。Shell/Git/Vim設定とClaude Code/Codex設定を、`install.sh` でシンボリックリンクまたは通常ファイルとして配置する。

## クイックスタート

```bash
./install.sh -n           # ドライラン (プレビュー)
./install.sh -f           # 全ファイルインストール
source ~/.bashrc          # 設定反映
```

## インストールオプション

```bash
./install.sh              # 対話モード (カテゴリ選択)
./install.sh -f           # 全ファイル強制インストール
./install.sh -n           # ドライラン
./install.sh -u           # アンインストール (リンク削除、バックアップ復元)
```

### 設定の変更をGitで管理する

GNU Stowは不要。フルセット (`./install.sh -f`、または対話モードで選択) は
`~/.bashrc`、`~/.zshrc`などをリポジトリの原本へ直接リンクする。
既存の通常ファイルは `.bak` (既にあれば `.bak.1` 以降) に退避する。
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

旧Stowのリンクは再インストールで直接リンクへ移行する。`.stow-work` は
旧配置との互換性と削除対象の識別用に保持するが、Stowの実行は行わない。
旧配置内のリンクが通常ファイルに置き換わっていた場合は、内容を消さずに停止する。
表示されたファイルの変更を原本へ取り込むか別の場所へ退避してから、再実行する。

> **Windows (WSL)**: `install.sh` はWSL内で実行する。例: PowerShellから `wsl bash ./install.sh -f`。WindowsネイティブのPowerShell設定は次の手順で導入する。

### Windows PowerShellプロファイル

PowerShell 7 (`pwsh`) 用の雛形を `config/shell/powershell/profile.ps1` で管理する。Windows標準のWindows PowerShell 5.1とは別のプロファイルを使用する。

PowerShell 7でリポジトリのルートから実行する。

```powershell
./scripts/install-powershell.ps1 -WhatIf
./scripts/install-powershell.ps1
. $PROFILE.CurrentUserAllHosts
```

`$PROFILE.CurrentUserAllHosts` に、リポジトリ内の正本をdot-sourceする1行を作成する。Documentsのリダイレクトにも追従し、管理者権限やsymlinkは不要。再実行は同じ内容なら何もしない。既存の異なるプロファイルは上書きせず、手動で追加する読み込み行を表示して終了する。その場合は表示された行を既存プロファイルへ追加する。リポジトリを移動した場合は、この行のパスも更新する。

雛形はbash設定から履歴とGit操作を引き継ぎ、PowerShellの組み込みalias (`gc`, `gp`, `gl`, `ls` など) を維持する。Git用に `g`, `gs`, `ga`, `gd`, `gco`, `gb`, `glog`、移動用に `..`, `...` を用意する。

PATH上にある `mise`, `oh-my-posh`, `zoxide` はこの順に自動初期化する。miseを有効化した後は、通常どおり各コマンドを直接呼び出せる。ツールのインストールやバージョン指定は行わず、各プロジェクトのmise設定を使用する。未導入のツールは省略し、初期化失敗は警告する。Oh My Poshは既定テーマ、または環境変数 `OH_MY_POSH_CONFIG` で指定した設定を使用する。

PowerShell と WSL でテーマを共有するには、Windows のユーザー環境変数 `OH_MY_POSH_CONFIG` にテーマファイルの絶対パスを設定し、`WSLENV` のコロン区切りの一覧に `OH_MY_POSH_CONFIG/pu` を追加する。
Windows Terminal などの起動元を開き直してから Windows 側で WSL を起動すると、パスが Linux 形式に変換される。
Bash / Zsh が Oh My Posh を初期化するときは、`OH_MY_POSH_CONFIG` がテーマ名の指定より優先される。
Prezto がすでに Zsh のプロンプトを設定している場合は、そのプロンプトを使う。

Ubuntu on WSL の Bash / Zsh は既定で `poshthemes/wsl.omp.json` を使う。パスと Git ブランチを1行目に表示し、5秒以上かかったコマンドはその右に実行時間を表示する。入力行の先頭は一般ユーザーが macOS の見本と同じ紫 `#A093C7` の `$`、root が落ち着いた赤の `#` になる。
作業ツリーやステージに変更があると、ブランチ名に赤い `*` が付く。最後に取得した上流ブランチに未取り込みのコミットがあると `↓` (pullable) が付く。履歴が分岐していても、上流に未取り込みのコミットがあれば表示する。プロンプトの表示時に通信は行わない。
Windows からテーマを共有している場合に WSL の既定テーマを使うには、WSL の `~/.local.sh` に `unset OH_MY_POSH_CONFIG OH_MY_POSH_THEME` を追加する。

端末固有の設定は `~/.powershell.local.ps1` に置くと最後に読み込まれる。別のファイルを使う場合は読み込み行に `-LocalProfilePath 'パス'` を指定する。実行ポリシーは変更しないため、スクリプト実行が制限された端末では組織のルールに従って署名等を設定する。解除時は追加した読み込み行だけを削除する (installerが新規作成した1行だけのファイルなら、そのファイルを削除する)。

## 構成

| ディレクトリ | 配置先 | 内容 |
| --- | --- | --- |
| `config/shell/` | `~/`, `$PROFILE.CurrentUserAllHosts` | bash/zsh設定、共通aliases/env、PowerShell雛形 |
| `config/git/` | `~/`, `~/.config/git/` | Git設定、補完、global ignore、attributes |
| `config/vim/` | `~/` | .vimrc |
| `claude/` | `~/.claude/` | Claude Code固有の入力 (agent, hook, settings) |
| `codex/` | `~/.codex/` | Codex固有の入力 (AGENTS.md, SUBAGENTS.md, agent, hook) |
| `common/` | install時にClaude/Codex形式へ変換 | command/rule/skillの共有正本 |
| `bin/` | `~/.local/bin/` | CLIツール (後述) |

### インストーラーの構造

`install.sh` が初期化と起動を行い、`main.sh` が選択された処理の実行順と成否を扱う。
カテゴリ側は配置対象や生成内容を宣言し、検証・退避・適用・解除は共通の操作へ委ねる。

| 操作 | 所有する責務 |
| --- | --- |
| `apply_link_package(package, target, operation, producer, ...)` | 配置仕様の一時ファイル、全specとbackendの検証、target準備、適用と集計 |
| `deploy_runtime_assets(runtime, root, operation)` | default/alternate root、runtime/shared分離、既存manifest名との互換性 |
| `install_generated_file` / `remove_generated_file` | 生成内容の準備、所有判定、dry-run、backup・復元、変更済みファイルの保持 |
| `remove_owned_link` / `install_optional_link` | 相対リンクも含む所有判定、外部リンクの保持、変更の実行方針 |
| `ensure_installer_workspace` / `installer_temp_file` | run専用の一時領域とcleanup。パスを空白区切りのregistryへ格納しない |

各カテゴリのlink producerはstdoutへ配置仕様を出力する。呼び出し側は内部の一時ファイル名や
manifestの組み立て方を扱わず、targetをグローバル変数で切り替えない。
readonlyの所有・パス照会はsubshellへ閉じ、作業変数を呼び出し元へ漏らさない。
Gitconfigとignoreは生成内容の定義を持ち、同じ安全な生成ファイル操作を利用する。

モジュールは `scripts/install/library.sh` で明示的に読み込む。定義の読み込みだけでは実行せず、
CLI引数・選択設定と結果の集計はrunのcontextが保持する。
既存の `scripts/stow-install.sh` は独立したbackendプロセスとして呼び出す。
ShellCheckは `shellcheck -ax install.sh` で読み込み先も含めて検査する。

### CLIツール (bin/)

| コマンド | 説明 |
| --- | --- |
| `ai-init-project` | 現在のGitリポジトリへruntime-neutralな `.ai/` knowledge stateを初期化 |
| `ai-knowledge-keygen` | knowledge export 用の private redaction key を生成 |
| `ai-qcd` | task の model/effort route 候補を選び, 実行結果を記録 |
| `tdd-review-check` | 独立したテスト設計・blind review の段階と全項目の処遇を検証 (Claude CLI / Codex app-server、Codex worker 内は plugin 無効、安全境界未確認時は停止) |
| `qa-nightmare-preflight` | runtime checklist と指定 source の provenance を検証 |
| `ai-knowledge-sync` | `~/prog/*/.ai/` のmanaged knowledgeを専用Git repositoryへ集約・commit・push |
| `ai-knowledge-search` | current projectと集約済み他projectのknowledgeをオンデマンド検索 |
| `claude-init-project` | 現在のGitリポジトリへ `.claude/notes` と `scratch` の雛形を配置 |
| `git-new-feature <name>` | ブランチ作成 (`-f` fix / `-d` docs / `-r` refactor / `-c` chore) |
| `git-cleanup-branch` | マージ済みブランチ削除 (ローカル+リモート) |
| `gh-setup-repo` | GitHubリポジトリ設定 (ブランチ保護、PR後自動削除) |

`tdd-review-check` の実Codex CLI試験は [明示実行のスモーク手順](docs/tdd-codex-smoke.md) を参照。通常のpytest/CIではモデルを呼び出さない。

`ai-init-project` は `.ai/state/`, `.ai/inbox/`, `.ai/knowledge/` と `manifest.toml` を作る。`.ai/` はClaude Code / Codex共通のdurable knowledgeだけを持ち、`.claude/`, `.codex/`, `claude_tmp/`, `codex_tmp/` のruntime stateやscratchとは分離する。既存の `.ai/` に本workflowのmanifestが無い場合は、他toolの領域を奪わないよう初期化を拒否する。

`.ai/` はglobal gitignore対象で、元projectのrepositoryにはcommitしない。cross-project collectorは `~/prog/` 直下の各projectから `.ai/` だけを収集し、`.claude/`, `.codex/`, `claude_tmp/`, `codex_tmp/` を直接exportしない。各runtimeの有用な発見は、必要な要点だけ `.ai/inbox/` へharvestしてから共有する。

Bash/Zsh の `ni` / `nr` / `ns` / `nt` は pnpm を呼ぶ。必要なら各 shell の local 設定で override する。Fish 設定は配布しない。

Bash / Zsh の `ls -l`、`ll`、`lla` は、更新日時を `YYYY-MM-DD HH:mm` で表示し、サイズを読みやすい単位に換算する。一覧には所有者、グループ、ハードリンク数が並ぶ。
eza または GNU ls を使う詳細一覧では、ディレクトリに続いてファイルを名前昇順で表示する。シンボリックリンクはファイル側に並び、`リンク名 -> /絶対パス` の形式で表示する。
Ubuntu on WSL で eza を使うと、既定のディレクトリ色は macOS の見本と同じ青 `#91ACD1` になる。利用者自身の eza テーマや環境変数による色指定が優先される。
端末では一覧の出力が始まるまで300ミリ秒以上かかると、読み込み表示が出る。ファイルやパイプへの出力では詳細一覧だけを出力する。

Shell の locale は既存の `LANG` / `LC_*` を尊重し、`LC_ALL` やカテゴリ別の値を一律に設定しない。`LANG` が未設定の場合だけ、導入済みの `ja_JP.UTF-8`、`C.UTF-8`、`C` の順に選ぶ。日本語表示などを明示したい場合は、利用可能な locale を `locale -a` で確認して `~/.local.sh` に設定する。既に開いている shell に旧設定の `LC_*` が残っている場合は、新しいログインセッションで確認する。

テスト環境の準備、変更に応じた実行範囲、計測方法は [テストの実行と選び方](docs/testing.md) を参照。

### Cross-project knowledge sync

`ai-init-project` で管理された `.ai/` は既定で集約対象になる。特定projectだけprivate knowledge repositoryから除外したい場合は `.ai/manifest.toml` の `export.enabled` を `false` にする。

collectorは既定で `~/prog/` の**直下だけ**を探索する。同期先repositoryも既定の `~/prog/ai-knowledge-private` として同じ階層に置き、自分自身は探索対象から除外する。

```bash
ai-knowledge-sync --dry-run
ai-knowledge-sync
ai-knowledge-search atomic generation --json
```

`AI_PROJECT_ROOT` / `AI_KNOWLEDGE_REPOSITORY` または対応するoptionで既定pathを上書きできる。

日次実行はcollectorとschedulerを分離する。cronを使う場合は次のように登録する。

```cron
17 3 * * * "$HOME/.local/bin/ai-knowledge-sync" >> "$HOME/.local/state/ai-knowledge-sync.log" 2>&1
```

cron環境で`$HOME`展開や認証agentが利用できない環境では、絶対pathとその環境で利用可能なGit認証方式を使う。collectorはdirtyな同期先、secretらしいpath、binary、symlink、既定2MiB超fileを拒否し、全sourceを検証してから同期先を変更する。

Codex workflow は plugin skill (`$feat`, `$fix`, `$deep-review` など) から起動する。旧 `codex-cmd` と個別wrapperは配布しない。

### サブエージェントの persona

Claude Code の `claude/agents/*.md` と Codex の `codex/agents/*.toml` では、共通して「あなたは t_wada 氏です」という persona を用いる。各 agent の担当 role・責務・権限・出力契約を優先し、persona を理由に対象外の実装やテスト実行へ踏み込まない。persona による品質向上は未検証であり、実際の差分・テスト結果・レビューで判断する。

### Claude Code設定 (claude/ + common/)

`install.sh` はtrackedな `claude/` と `common/` だけを読み、Claude用viewを `.generated/ai-assets/claude/` に生成・検証してから `~/.claude/` へリンクする。`global_CLAUDE.md` は `CLAUDE.md` にリネームされる。

| ディレクトリ | 内容 |
| --- | --- |
| `common/commands/` | Claude配置とCodex変換で共有するスラッシュコマンド |
| `common/rules/` | Claude配置とCodex変換で共有するルール |
| `common/skills/` | Claude配置とCodex変換で共有するオンデマンド手順 |
| `claude/hooks/` | Claude固有の自動処理 |
| `claude/vendor/` | 外部スキル (vercel-labs/agent-skills)。`install.sh` が自動cloneし、SessionStart hookで更新 |

共有するcommand/rule/skillは `common/` にだけ追加する。Claude固有の設定、hook、agentは `claude/` に追加する。未追跡ファイルは生成入力に含めない。

#### セッションのチェックポイント

`git commit` / `git push` は Claude の permissions と事前hookで禁止する。利用者が別のターミナルでcommitしても、Claudeのhookは発火しないため、commit後の自動checkpointは提供しない。

文脈を残したい場合は `.claude/progress.md` を更新する。必要なら手動で `.claude/checkpoints/latest.md` に要点を保存できる。`PreCompact` は同じ `latest.md` をバックアップで上書きし、`SessionStart` の `resume` / `compact` 時に先頭40行を読み込む (`startup` / `clear` ではcheckpointを読み込まない)。

更新後に `install.sh` を再実行すると、旧 `commit-checkpoint.sh` の管理リンクは既存のstale-link cleanupで除去される。利用者が作成した通常ファイルや外部へのリンク、既存のcheckpointは削除しない。

### Codex設定 (codex/)

`install.sh` は同じ `common/` 正本をCodex形式へ変換し、rules index/bundle、skill metadata、plugin bundleまで検証した後で `~/.codex/` と `~/.agents/plugins/marketplace.json` に配置する。hook定義は初回生成される `~/.codex/config.toml` のinline TOMLから読み込む。旧 `~/.codex/hooks.json` は新規配置しない。

| ディレクトリ / ファイル | 内容 |
| --- | --- |
| `global_AGENTS.md` | `~/.codex/AGENTS.md` にリネームして配置される Codex 常時指示 |
| `SUBAGENTS.md` | `~/.codex/SUBAGENTS.md` に配置される subagent mechanics |
| `config.toml.template` | 初回生成する `~/.codex/config.toml` の雛形。hook定義を含む |
| `hooks/` | hook 実体スクリプト |
| `skills/` | Codex固有skillの正本だけを置く。共有skillと標準workflowはinstall時生成 |
| `.generated/ai-assets/codex/rules/` | Git管理しない生成view。正本は `common/rules/` と生成script |

Codex設定の使い方は `codex/README.md` を参照。初回起動時に hook レビュー警告が出た場合は、Codex 上で `/hooks` を開いて許可する。

Claude の外部スキルを Codex / ChatGPT でも使う場合は、[外部スキルの対応表と導入方法](docs/external-skills.md)を参照。

### Codex skills の配置

共有skillは `common/skills/` を正本にし、Codex固有skillだけを `codex/skills/` で管理する。Claude/Codex向けview、標準workflow、rules集約、`plugins/dotfile-work-codex*` は `.generated/ai-assets/` に生成し、Git管理しない。

`scripts/ai-assets-manifest.json` はcommand変換、許可するnested resource、Codex固有skill、core/extra分類の正本である。生成/同期/検証scriptは同じmanifestを読み、分類のずれを検出する。rules indexとbundleも共通rendererから生成し、verifierが元ruleとの一致を検査する。

通常は `install.sh` が自動生成する。開発中に生成結果だけを確認する場合は次を実行する。

```bash
python3 scripts/generate-ai-assets.py --repo .
```

生成は一時treeで全pipelineを完走し、成功した場合だけ `.generated/ai-assets` を差し替える。途中で失敗した場合は直前の完全なtreeを保持する。

Codexを選択したinstallでは `~/.codex/plugins/` と `~/.agents/plugins/marketplace.json` も同時に配置する。`/plugins` で `dotfile-work-codex` を有効化し、`dotfile-work-codex-extra` は必要な時だけ有効化する。

## Git設定の配置

Git設定は環境別設定と共通設定を分けて配置する。

| 配置先 | 形式 | 生成元 |
| --- | --- | --- |
| `~/.gitconfig` | 通常ファイル | `config/git/.gitconfig.common` と環境別variant (Linux/WSLでは `.gitconfig.work`、macOSでは `.gitconfig.private`) の結合 |
| `~/.config/git/ignore` | 通常ファイル | `config/git/.gitignore.common` と環境別variantの結合 |
| `~/.config/git/attributes` | シンボリックリンク | `config/git/.gitattributes` |

`~/.gitconfig` とglobal ignoreは生成ファイルなので、正本を変更した後は `./install.sh` を再実行して反映する。
`git config --global` の書込みは生成された `~/.gitconfig` に入り、正本には戻らない。端末固有の値は `~/.gitconfig.local` に置く。

### 共有repositoryのsafe.directory

common設定には `safe.directory` を入れない。Gitは `~/prog` のような親directoryを、その配下のrepositoryまで再帰的にtrustしない。ownershipが異なる共有repositoryだけを `~/.gitconfig.local` で個別に許可する。

```gitconfig
[safe]
    directory = ~/prog/project
```

この例は `~/prog/project` だけを対象にする。`~/prog/*` や `*` を指定してtrust範囲を広げない。

### Credential helperの移行

共通設定はgenericな `store` helperを設定しない。既存のcredential fileは削除、移動、書き換えない。共通設定は `~/.gitconfig.local` をincludeするため、GitHub/Gist以外のremoteで使うhelperはこの未追跡fileでhostごとに明示する。Gitは空の `credential.helper` を同じhostのhelper listのリセットとして扱う。次は `example.com` でmacOS Keychainを使う例である。Linuxなどでは導入済みのOS credential helper名に置き換える。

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

generic `store` を利用していたremoteは、local helperを設定するまで次回の認証時に再認証を求めることがある。設定前に既存credential fileを削除しない。現在のhelperは `git config --show-origin --get-all credential.helper` で確認できる。元の挙動へ戻す必要があれば、共通設定を編集せず `.gitconfig.local` で対象hostのhelper listをresetしてから、利用者が把握する既存fileを明示する。

```gitconfig
[credential "https://example.com"]
    helper =
    helper = store --file ~/.git-credentials
```

`[credential]` のようなhostを指定しないresetはGitHub/Gistの `gh` helperも外す。これを使う場合は、同じlocal fileにGitHub/Gist向けの `!gh auth git-credential` を再定義する。

helper chainと `store` の保存特性は [Git credential documentation](https://git-scm.com/docs/gitcredentials) を参照する。

## プラットフォーム

| 環境 | Git設定 |
| --- | --- |
| macOS | `.gitconfig.private` |
| Linux / WSL | `.gitconfig.work` |

### Claude / Codex の設定ディレクトリ

`CLAUDE_CONFIG_DIR` と `CODEX_HOME` を指定すると、installer、hook、設定参照CLIはそのディレクトリを優先する。未指定または空文字なら `~/.claude` と `~/.codex` を使う。指定値は絶対パスとし、起動時・install時・uninstall時に同じ値を渡す。

実行スクリプトでは入口で一度だけ既定値を補完し、以降は解決済みの変数を参照する。JSON/TOMLの各hook commandは独立したshellで起動するため、起動先を特定する既定値補完をそれぞれに残す。CodexのCLIは未installのsource treeからも実行できるよう、既存のscript隣接ディレクトリ探索を維持する。

```sh
export CLAUDE_CONFIG_DIR="$HOME/.config/claude-work"
export CODEX_HOME="$HOME/.config/codex-work"
./install.sh -n
./install.sh -f
```

既存ディレクトリからの自動移動は行わない。既存の `config.toml` は従来どおり上書きせず、hook commandの変更は手動でmergeする。プロジェクト内の `.claude/`・`.codex/` と、ユーザー共有の `~/.agents/` は別の場所として維持する。

環境変数を展開しないClaudeのsandbox許可パス・CLAUDE.md importと、Codex marketplaceのローカルplugin参照は、生成時に選択ディレクトリへ解決する。Claudeのsandbox書き込み許可先に追加するのは、選択したClaude設定ディレクトリの `plugins/data` だけ。Codex設定ディレクトリは追加しない。設定場所を変えた場合は再installして生成し直す。異なる設定ディレクトリの組み合わせごとに生成物と配置packageを分離し、他のprofileの設定先を上書きしない。

`CLAUDE_PROJECT_DIR` はセッション開始時のプロジェクトを指し、作業中の `cwd` と異なりうるため置換しない。ChatGPTの実行環境にCodex用変数が提供されていない場合は、同等の変数を仮定せず通常の既定値を使う。

一次資料: [Claude環境変数](https://code.claude.com/docs/ja/env-vars)、[Claude import](https://code.claude.com/docs/en/memory#import-additional-files)、[Claude sandbox](https://code.claude.com/docs/en/sandboxing)、[Codex環境変数](https://developers.openai.com/codex/environment-variables) 。
