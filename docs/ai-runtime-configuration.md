# Claude CodeとCodexの設定

## フックの編集先

両方で同じ処理をするフックは `common/hooks/` で編集する。
`install.sh` は `scripts/generate-ai-assets.py` で各環境のフックを生成し、設定先の `hooks/` に1ファイルずつリンクする。
共有ファイルと同名のファイルを `claude/hooks/` や `codex/hooks/` に置くと、生成時にエラーになる。

インストール先のリンクは `.generated/ai-assets-<id>/` を参照する。
`<id>` は `HOME` と両 CLI の設定先から決まり、片方だけをインストールするときは末尾に `-claude` または `-codex` が付く。
別のホームへのインストールや片方の CLI だけの更新で、既存のフックが使う Python は変わらない。
旧版のリンクは対象の CLI を再インストールすると切り替わる。

| 処理 | Claude Code | Codex |
| --- | --- | --- |
| フックの呼び出し | `settings.json` から直接実行 | `config.toml` から主に `hook-dispatcher.sh` を経由 |
| 管理者権限と秘密情報の検査 | 違反時は終了コード2。秘密情報の警告は標準出力 | 同じ検査で終了コード2。警告は標準エラー出力 |
| セッション開始 | DockerとGitの状態は該当時に各1回表示。一次ソースの確認も1回表示 | 同左 |
| 実装依頼 | `rules-inject.sh` で一次ソースの確認を含む必須ルールを表示 | 同左 |
| .envの検査 | Bash、Read、Edit、Write、MultiEdit | 左記に加えてパッチの変更元と移動先 |
| main/masterでのコード変更 | 拒否して作業ブランチに誘導 | 同左 |

Codexでは配置済みの `${CODEX_HOME:-$HOME/.codex}/hooks/hook-dispatcher.sh` を使う。
リポジトリ内の `codex/hooks/` だけでは共有フックが揃わない。
両CLIともBash実行前に `common/hooks/command-guard.sh` で秘密情報、管理者権限、破壊的操作、ビルド、言語イメージ、ローカル実行を順に検査する。
入力を解析できないときや、必須の検査が欠けているとき、実行できないとき、異常終了したときは終了コード2で停止する。
旧 `~/.codex/hooks/primary-source-check.sh` を独自に登録した場合は、再配置前に登録を見直す。

`common/hooks/file-protection.py` でファイル名とブランチを判定する。
両CLIとも文書や設定ファイルの編集は許可する。`.env` の保護は拡張子による例外より先に適用する。どちらも検査を起動できないときは終了コード2で停止する。
`.env.example`、`.env.sample`、`.env.template`、`.env.dist` はそのファイルだけを検査から除く。
両環境とも、独立審査が動かないときでもこのフックで `.env` と `.env.*` の読み取り、新規作成、上書きを拒否する。
Claude Codeでは `.env` 本体と `.env.local`、`.env.development`、`.env.production`、`.env.staging`、`.env.test` も権限設定とサンドボックスで保護する。
[Claude Codeの権限ルール](https://code.claude.com/docs/en/permissions#read-and-edit)では、書き込みの拒否に `Edit` を使う。
独立審査も書き込みを別途検査する。テンプレートの例外はファイル保護フックだけに適用する。
Bashはコマンド文字列を調べるため、展開後のパスまでは判定できない。

旧 `env-file-protect.sh` と `main-branch-code-warning.sh` を直接登録している場合は、再配置時に新しい登録へ切り替える。

## セッションの保存と応答の確認

保存と復元には共通のフックを使う。記録は作業ディレクトリの `.claude/` と `.codex/` に分け、別のCLIの記録は読み込まない。

- `PreCompact` で `checkpoints/latest.md` を置き換える。手動で同じファイルに残した内容も上書きする。履歴からは `message.role` が `user` のテキストだけを抽出し、形式が不明なら省く。
- `SessionStart` で `progress.md` の作業状況を表示する。`resume` と `compact` ではチェックポイントの先頭40行も表示する。`clear` では何も復元しない。
- `startup` と `resume` では作業ブランチに対応する `notes/` のメモも読む。例えば `work/topic` なら `notes/work-topic.md` を使う。

`Stop` で応答冒頭の追従表現と、テストの成功を確認できない完了報告を警告する。警告は完了を止めない。標準出力の文字列だけで成功とは判定しない。
最終応答が届かない旧形式のClaude Codeでは履歴を参照する。Claude Codeの失敗ログは専用のイベント形式に依存するため、引き続きClaude Codeだけで記録する。

## ルールの有効化と変更前の検査

両 CLI とも `SessionStart` で基本ルールを有効にし、`UserPromptSubmit` で実装・修正などの依頼に必要なルールを有効にする。
`rules-guard.sh` は変更を伴う操作の前に、現在のルールと有効化時のチェックサムを比較する。
自動圧縮後は直前の記録を使って再検査する。ルールが未有効、基本ルールのみ、または有効化後に変わった場合は、変更を拒否する。読み取りはこの検査の対象外。
登録済みの `rules-inject.sh`、`rules-guard.sh`、`rules-lib.sh` が欠けていれば、フックは終了コード 2 を返す。

| CLI | 設定先 | 作業ディレクトリ内の記録 |
| --- | --- | --- |
| Claude Code | `CLAUDE_CONFIG_DIR` または `~/.claude` | `claude_tmp/.claude_rules_loaded` |
| Codex | `CODEX_HOME` または `~/.codex` | `codex_tmp/.codex_rules_loaded` |

記録は CLI 別に管理する。各ルールに目を通したかどうかは判定しない。
変更が止まった場合は実装・修正内容を明示して依頼し直す。Codex では `$rules-required` も使える。

## コード変更の検査

Claude CodeとCodexの `PostToolUse` と `Stop` で同じ `common/hooks/rules-enforce.py` を実行する。既定では違反時に終了コード2を返し、完了を止める。実行済みの編集は取り消さない。どちらも既存の環境変数 `CODEX_RULES_ENFORCE_MODE=warn` を指定すると警告に留める。

検査対象は変更されたソースと `package.json`。追加行を検査し、関数長については対象ファイル全体を確認する。`.env` 系やシンボリックリンクは対象から外す。診断にはファイル名と行番号、違反した規則を示し、ソース本文は載せない。

`package.json` はJSONとして読み、4種類の依存欄で追加または更新したバージョン指定を比較する。整形や `scripts` の変更だけでは止めない。既存の承認設定が有効でも `latest` と `*` への変更は違反とする。編集中でJSONを解析できない場合、この検査では依存変更を判定できない。

## Claude Code

`install.sh` は tracked な `claude/` と `common/` から Claude 用 view を `.generated/ai-assets-<id>/claude/` に生成・検証してから `~/.claude/` へリンクする。`global_CLAUDE.md` は `CLAUDE.md` にリネームされる。外部スキルは共通の一覧から配置する。

| ディレクトリ | 内容 |
| --- | --- |
| `common/commands/` | Claude配置とCodex変換で共有するスラッシュコマンド |
| `common/rules/` | Claude配置とCodex変換で共有するルール |
| `common/skills/` | Claude配置とCodex変換で共有するオンデマンド手順 |
| `common/vendor/` | 両ランタイムに自動配置する外部スキルの取得先・固定版と共通アダプター |
| `common/hooks/` | Claude CodeとCodexで共有するフック |
| `claude/hooks/` | Claude固有の自動処理 |
| `~/.claude/vendor/` | Claude 専用の外部スキル (vercel-labs/agent-skills) の取得先。`install.sh` が自動 clone し、SessionStart hook で更新 |

共有するコマンド、ルール、スキル、フックは `common/` にだけ追加する。
Claude固有の設定、フック、エージェントは `claude/` に追加する。
未追跡ファイルは生成入力に含めない。

## Codex

`install.sh` は同じ `common/` 正本をCodex形式へ変換し、rules index/bundle、skill metadata、plugin bundleまで検証した後で `~/.codex/` と `~/.agents/plugins/marketplace.json` に配置する。hook定義は初回生成される `~/.codex/config.toml` のinline TOMLから読み込む。

| ディレクトリ / ファイル | 内容 |
| --- | --- |
| `global_AGENTS.md` | `~/.codex/AGENTS.md` にリネームして配置される Codex 常時指示 |
| `SUBAGENTS.md` | `~/.codex/SUBAGENTS.md` に配置される subagent mechanics |
| `config.toml.template` | 初回生成する `~/.codex/config.toml` の雛形。hook定義を含む |
| `codex/hooks/` | Codex固有のフックとイベントごとの呼び出し処理 |
| `skills/` | Codex固有skillの正本だけを置く。共有skillと標準workflowはinstall時生成 |
| `.generated/ai-assets-<id>/codex/rules/` | Git管理しない生成view。正本は `common/rules/` と生成script |

Codex設定の使い方は [Codexの使い方](../codex/README.md)を参照。初回起動時に hook レビュー警告が出た場合は、Codex 上で `/hooks` を開いて許可する。

外部スキルの共通配置、出力前の校正、任意のプラグイン、定期監査案は [外部スキルの配置と監査](external-skills.md) を参照。

### コマンドの禁止と実行承認

[command-policy.json](../common/hooks/command-policy.json) に、コマンド名から始まる引数の並びを登録する。
`install.sh` が両 CLI の常時指示と次の設定を生成する。`claude/settings.json` は生成前のため、直接リンクするとコマンドの禁止と承認要求が抜ける。

| 判断 | 共通定義 | Claude Code | Codex とプラグイン |
| --- | --- | --- | --- |
| 拒否 | `forbidden` | `permissions.deny` | `prefix_rule` の `forbidden` |
| 毎回承認 | `prompt` | `permissions.ask` | `prefix_rule` の `prompt` |

禁止を優先する。`git clean` は強制削除を拒否し、それ以外は毎回承認を求める。
先頭の引数だけでは判定できない強制オプションの組み合わせも、共通フック `destructive-command-block.sh` で検査する。
表にない操作にも既存のフック、サンドボックス、CLI の権限設定が適用される。
承認対象は1件ずつ直接呼び出す。`command-approval.py` は連結、パイプ、リダイレクト、承認できないモードや不明なモードを終了コード2で止める。
単独で実行するときも、配置済みの承認ルールを確認してから各CLIに渡す。フックが許可を返すことはない。
この検査はシェルの字句と配置済みの設定が対象で、任意のプログラム内部の実行やフック入力に含まれない起動時の上書きまでは判定できない。
Codex の `PreToolUse` は `ask` をサポートしないため、承認要求にはネイティブのルールを使う。
ユーザーが承認できないモードや自動審査では、承認対象を実行しない。

`ai-init-project`、`ai-knowledge-keygen`、`ai-qcd` は、引数なし・help・dry-run・routeを含め、AIによる直接実行のたびにユーザー承認を求める。

- Claude Code: `permissions.ask` を使用する。既存のdenyとsandboxは維持する。
- Codex: `command-safety.rules` の `prompt` を使用する。実効設定で `approval_policy = "on-request"` と `approvals_reviewer = "user"` を確認する。既存のconfig.tomlはinstall時に上書きされない。既存のより厳しい管理設定を緩めない。このフックも導入時に選んだ Python で設定を読み取る。自動審査やgranularを含む他の構成では承認対象を停止する。承認したコマンドはsandbox外で実行される場合がある。
- 常時許可は選択しない。承認不可・拒否時は実行しない。各CLIをPATH上の名前で個別に呼ぶ。任意のシェルやPythonからの実行を封じるOS-level制御ではない。
- WindowsではWSL2側にClaude Code/Codexとdotfilesを配置する。Windowsネイティブのinstaller.ps1にはAIツールを追加しない。
- 鍵はWSL2のLinux ext4上に置く。Windowsドライブのマウント先は不可。WSLでの保存先確認には `findmnt` が必要。確認できない場合は鍵を生成・読み込みしない。macOS/WSL2とも鍵の生成先に第三者のアクセスを許すACLがないことを確認する。

再インストールで承認設定が初期値に戻ることはない。自動更新の対象は[配布済みのフックに限る](../codex/README.md#初回と再インストール時の確認)。

適用前に隔離環境でCLI各1回の承認・拒否・再実行と既存禁止ルールを確認する。既存の実設定への反映はユーザーが差分を確認した後に行う。

一次資料: [Claude Code permissions](https://code.claude.com/docs/en/permissions)、[Codex hooks](https://developers.openai.com/codex/hooks)、[Codex rules](https://developers.openai.com/codex/rules)、[Codex config reference](https://developers.openai.com/codex/config-reference)。

### スキルとプラグインの生成

共有skillは `common/skills/` を正本にし、Codex固有skillだけを `codex/skills/` で管理する。Claude/Codex向けview、標準workflow、rules集約、`plugins/dotfile-work-codex*` は Git 管理しない。

`scripts/ai-assets-manifest.json` はcommand変換、許可するnested resource、Codex固有skill、core/extra分類の正本である。生成/同期/検証scriptは同じmanifestを読み、分類のずれを検出する。rules indexとbundleも共通rendererから生成し、verifierが元ruleとの一致を検査する。

通常は `install.sh` が自動生成する。開発中に生成結果だけを確認する場合は次を実行する。

```bash
python3 scripts/generate-ai-assets.py --repo .
```

このコマンドは検査用の `.generated/ai-assets/` に出力する。旧版の配置記録がこの場所を参照している間は、上書きせずに停止する。該当するHOMEで先に再インストールする。
変更を CLI に反映するには `install.sh` を実行する。
どちらの生成処理も検証に成功したときだけ出力先を差し替える。

Codexを選択したinstallでは `~/.codex/plugins/` と `~/.agents/plugins/marketplace.json` も同時に配置する。`/plugins` で `dotfile-work-codex` を有効化し、`dotfile-work-codex-extra` は必要な時だけ有効化する。

## 言語イメージのタグ

Claude CodeとCodexは `common/hooks/language-version-check.sh` で同じ判定を使う。
たとえば `python:3.14-slim` やダイジェスト付きの `python:3.14-slim@sha256:…` は許可する。
対象の言語イメージに `latest`、`slim`、`alpine`、`bookworm`、`bullseye` を単独で指定した場合は拒否する。
コマンド文字列からこれらのタグを検出するため、タグの省略や `node:lts` は検出できず、説明文に含まれる例にも反応することがある。

## TDD の独立審査

`common/hooks/tdd-review.py` を両 CLI に配布する。Claude Code は settings.json、Codex は同期処理を hook-dispatcher.sh、非同期処理を config.toml に登録する。審査には `~/.local/bin/tdd-review-check` と利用する CLI が必要。

両 CLI の Python フックは `hooks/run-python.sh` から起動する。生成時に `hooks/python-runtime` へ記録した実行ファイルの絶対パスと版を照合し、子プロセスの独立審査にも同じ Python を渡す。プロジェクト側の仮想環境やグローバルの Python 更新では切り替わらない。指定版を削除した場合は、[指定版を用意して再インストールする](installation.md#python-の選択)。フック自身は Python をダウンロードしない。

1. `PreToolUse` は編集対象を確認し、初回の編集前の内容を保存する。モデルを待たずに編集できる。
2. 最初の編集後、`PostToolUse` が [設計審査](../common/skills/tdd/references/test-design-review.md) をバックグラウンドで始める。読み取りだけの依頼では呼び出さない。親は届いた反例と期待結果を確認し、必要ならテストや実装を直す。
3. `Stop` は変更前後の Git blob ID を記録し、テストと差分確認の実行記録を確認する。モデルは呼ばない。

両 CLI の非同期実行は独立審査だけに設定する。テスト結果の記録や他の安全確認は同期処理のまま残す。
同じ依頼の審査を重複して起動しないよう、審査用と状態更新用のロックを分ける。モデルや GitHub の応答待ちに編集やテスト記録は止まらない。
依頼を訂正すると古い審査結果を破棄する。再編集で差分が変われば、設計審査の結果を使い、最終審査をやり直す。

設計審査の応答が検証を通り、`unknowns` が空でなければ、両 CLI とも要件が未確定であることを通知する。要件が決まるまで PR は作成できない。
要件の未確定、CLI の障害、不正な応答などで設計審査が終わらないときも、ローカル編集とテストは続けられる。
フックは最初の編集前の内容を保持する。同じ依頼では理由を一度だけ通知し、再編集や読み取りで設計審査を繰り返さない。

審査に失敗すると、フックは失敗した段階と理由を返す。非同期の通知が届く時点や表示方法は CLI によって異なる。
たとえば Claude Code が HTTP 429 を返した場合は利用制限、応答に `structured_output` がない場合はその項目の欠落を伝える。
CLI が標準エラーだけを返した場合は、未対応のオプションや未ログインなど、識別できた原因を定型文で伝える。標準エラーや応答本文は転載しない。原因を特定できない場合は終了コードを表示する。

両 CLI とも、`git diff --binary` の結果を `.claude/notes/<作業名>/` に新しい未追跡の `.patch` として退避するときは、設計審査を起動しない。
この例外は作業ディレクトリからの相対パスに限る。
コマンドの先頭で保存先を直接指定するか、`B=.claude/notes/task && mkdir -p $B && git diff --binary HEAD > $B/worktree.patch` のように指定する。
既存ファイルや追跡中のパス、後続の編集は除外しない。`.codex/notes/<作業名>/` への退避も両 CLI で通常の編集として審査する。

両 CLI とも `Stop` はテストや差分確認の記録漏れを `systemMessage` で通知する。応答の再開は求めない。
`gh pr create` は進行中の設計審査を待ち、未完了なら一度だけ補う。待ち時間を含めて 4100 秒を超えると PR 作成を止める。
再び失敗すると PR 作成を止め、同じ依頼と差分では失敗理由を再表示する。原因を解消して新しい依頼を送ると、次の編集か PR 作成時に設計から審査する。
指摘が残る場合は、修正で差分が変わるまで PR を作成できない。

`git commit` と `git push` はこのフックでも拒否する。
最終審査はステージした内容と照合しない。コミット前に利用者が `git diff --cached` で内容を確認する。

両 CLI とも、利用者が `git push -u origin <ブランチ名>` を実行した後は、従来どおり `gh pr create` を使える。
フックは PR 作成前に次の手順で照合する。照合のためにモデルは呼び出さない。GitHub の応答を待つ間に依頼や審査対象が変わった場合も作成を止める。

1. `--head` を省略すると、現在のブランチを使う。リモートが 1 つで、ローカルの HEAD、同名のリモート追跡ブランチ、GitHub 上の先端が一致することを確認する。複数リモート、別名の追跡先、detached HEAD、`GH_REPO` の指定がある場合は、同じリポジトリの push 済みブランチを `--head` で指定する。
2. 取り込み先は `--base`、`branch.<作成元>.gh-merge-base`、GitHub の既定ブランチの順に決める。両ブランチのコミット ID は `gh api graphql` で一度に取得する。
3. 共通祖先から head までの全変更を、同じセッションと作業ツリーで記録した差分と照合する。空ファイルの追加・削除も含める。未審査の変更、履歴不足、浅いクローン、権限変更などで一致を確認できない場合は止める。

`gh pr create` は単独で実行する。コマンド置換や改行を含む本文には `--body-file` を使う。別リポジトリや fork の指定、`--web` は扱わない。
照合はコマンド実行前の一時点に限る。照合後の push、別端末、別の投稿手段、任意のシェル構文は対象外。

自動設計審査は依頼ごとに1回、要件だけから期待結果と反例を求める。最終審査は PR 作成時に共通祖先から head までの差分を1回渡し、審査後に両ブランチの先端を再確認する。同じ依頼と同じ base/head では結果を再利用する。自動審査の回数に再試行は含めない。手動の設計審査は従来どおり標準10回で、候補の独立導出と統合を行う。

対象は Edit、Write、MultiEdit、apply_patch、Claude Code の NotebookEdit と、出力先が分かる一部のシェル操作 (リダイレクト、tee、sed -i)。任意のスクリプトや MCP 経由の編集、別端末での変更は網羅できない。テスト実行の判定にも対応コマンドの制限がある。

依頼文と対象ファイルの変更前の内容を CLI・セッション・作業ツリー別に `~/.cache/dotfiles/tdd-review/` へ一時保存する。
`Stop` では変更を記録したファイルの本文を破棄し、パスの SHA-256 と変更前後の Git blob ID を残す。依頼文とテスト案は PR 審査まで保持する。PR 審査を通過すると依頼文とテスト案を破棄する。
同じファイルを複数回に分けて編集した場合は、前回の変更後と今回の変更前が一致する場合だけ記録をつなぐ。元の内容に戻したファイルは照合対象から外す。
指摘や失敗が残る間は再審査に必要な依頼を保持する。Claude Code では `SessionEnd` で記録を消す。
`SessionEnd` を登録していない Codex や、強制終了時、別の作業ツリーでセッションを終えた場合はキャッシュが残ることがある。

審査先には依頼文、独立したテスト案、対象ファイルの差分を渡す。秘密情報を含む可能性のあるパスや一部の認証情報は拒否するが、機密を完全には識別できない。秘密値を含む依頼やファイルは扱わない。ファイル単体と審査入力はそれぞれ 256 KiB 以下に収める。作業ツリー外やリンク先は対象から外し、編集を止める。

## 設定ディレクトリを指定する

`CLAUDE_CONFIG_DIR` と `CODEX_HOME` を指定すると、installer、hook、設定参照CLIはそのディレクトリを優先する。未指定または空文字なら `~/.claude` と `~/.codex` を使う。設定先には実ディレクトリの絶対パスを指定し、起動時・install時・uninstall時に同じ値を渡す。

実行スクリプトでは入口で一度だけ既定値を補完し、以降は解決済みの変数を参照する。JSON/TOMLの各hook commandは独立したshellで起動するため、起動先を特定する既定値補完をそれぞれに残す。CodexのCLIは未installのsource treeからも実行できるよう、既存のscript隣接ディレクトリ探索を維持する。

```sh
export CLAUDE_CONFIG_DIR="$HOME/.config/claude-work"
export CODEX_HOME="$HOME/.config/codex-work"
./install.sh -n
./install.sh -f
```

再インストール時は指定版の Python で既存の `config.toml` を検査し、過去の配布版と一致するフックだけを更新する。承認設定や `trusted_hash` は変更しない。未登録、重複、独自変更は通知する。読み取り専用のファイルや属性を保持できない場合は更新を見送る。TOML の構文エラーやリンク先への書き込みが疑われる場合は配置前に停止する。[バックアップと更新後の確認](../codex/README.md#初回と再インストール時の確認)を参照。

プロジェクト内の `.claude/`・`.codex/` と、ユーザー共有の `~/.agents/` は別の場所として維持する。

環境変数を展開しないClaudeのsandbox許可パス・CLAUDE.md importと、Codex marketplaceのローカルplugin参照は、生成時に選択ディレクトリへ解決する。Claudeのsandbox書き込み許可先に追加するのは、選択したClaude設定ディレクトリの `plugins/data` だけ。Codex設定ディレクトリは追加しない。設定場所を変えた場合は再installして生成し直す。異なる設定ディレクトリの組み合わせごとに生成物と配置packageを分離し、他のprofileの設定先を上書きしない。

`CLAUDE_PROJECT_DIR` はセッション開始時のプロジェクトを指し、作業中の `cwd` と異なりうるため置換しない。ChatGPTの実行環境にCodex用変数が提供されていない場合は、同等の変数を仮定せず通常の既定値を使う。

一次資料: [Claude環境変数](https://code.claude.com/docs/ja/env-vars)、[Claude import](https://code.claude.com/docs/en/memory#import-additional-files)、[Claude sandbox](https://code.claude.com/docs/en/sandboxing)、[Codex環境変数](https://developers.openai.com/codex/environment-variables) 。
