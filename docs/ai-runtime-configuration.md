# Claude CodeとCodexの設定

## Claude Code

`install.sh` は tracked な `claude/` と `common/` から Claude 用 view を `.generated/ai-assets/claude/` に生成・検証してから `~/.claude/` へリンクする。`global_CLAUDE.md` は `CLAUDE.md` にリネームされる。外部スキルは共通の一覧から配置する。

| ディレクトリ | 内容 |
| --- | --- |
| `common/commands/` | Claude配置とCodex変換で共有するスラッシュコマンド |
| `common/rules/` | Claude配置とCodex変換で共有するルール |
| `common/skills/` | Claude配置とCodex変換で共有するオンデマンド手順 |
| `common/vendor/` | 両ランタイムに自動配置する外部スキルの取得先・固定版と共通アダプター |
| `claude/hooks/` | Claude固有の自動処理 |
| `~/.claude/vendor/` | Claude 専用の外部スキル (vercel-labs/agent-skills) の取得先。`install.sh` が自動 clone し、SessionStart hook で更新 |

共有するcommand/rule/skillは `common/` にだけ追加する。Claude固有の設定、hook、agentは `claude/` に追加する。未追跡ファイルは生成入力に含めない。

### セッションのチェックポイント

`git commit` / `git push` は Claude の permissions と事前hookで禁止する。利用者が別のターミナルでcommitしても、Claudeのhookは発火しないため、commit後の自動checkpointは提供しない。

文脈を残したい場合は `.claude/progress.md` を更新する。必要なら手動で `.claude/checkpoints/latest.md` に要点を保存できる。`PreCompact` は同じ `latest.md` をバックアップで上書きし、`SessionStart` の `resume` / `compact` 時に先頭40行を読み込む (`startup` / `clear` ではcheckpointを読み込まない)。

## Codex

`install.sh` は同じ `common/` 正本をCodex形式へ変換し、rules index/bundle、skill metadata、plugin bundleまで検証した後で `~/.codex/` と `~/.agents/plugins/marketplace.json` に配置する。hook定義は初回生成される `~/.codex/config.toml` のinline TOMLから読み込む。

| ディレクトリ / ファイル | 内容 |
| --- | --- |
| `global_AGENTS.md` | `~/.codex/AGENTS.md` にリネームして配置される Codex 常時指示 |
| `SUBAGENTS.md` | `~/.codex/SUBAGENTS.md` に配置される subagent mechanics |
| `config.toml.template` | 初回生成する `~/.codex/config.toml` の雛形。hook定義を含む |
| `hooks/` | hook 実体スクリプト |
| `skills/` | Codex固有skillの正本だけを置く。共有skillと標準workflowはinstall時生成 |
| `.generated/ai-assets/codex/rules/` | Git管理しない生成view。正本は `common/rules/` と生成script |

Codex設定の使い方は [Codexの使い方](../codex/README.md)を参照。初回起動時に hook レビュー警告が出た場合は、Codex 上で `/hooks` を開いて許可する。

外部スキルの共通配置、出力前の校正、任意のプラグイン、定期監査案は [外部スキルの配置と監査](external-skills.md) を参照。

### スキルとプラグインの生成

共有skillは `common/skills/` を正本にし、Codex固有skillだけを `codex/skills/` で管理する。Claude/Codex向けview、標準workflow、rules集約、`plugins/dotfile-work-codex*` は `.generated/ai-assets/` に生成し、Git管理しない。

`scripts/ai-assets-manifest.json` はcommand変換、許可するnested resource、Codex固有skill、core/extra分類の正本である。生成/同期/検証scriptは同じmanifestを読み、分類のずれを検出する。rules indexとbundleも共通rendererから生成し、verifierが元ruleとの一致を検査する。

通常は `install.sh` が自動生成する。開発中に生成結果だけを確認する場合は次を実行する。

```bash
python3 scripts/generate-ai-assets.py --repo .
```

生成は一時treeで全pipelineを完走し、成功した場合だけ `.generated/ai-assets` を差し替える。途中で失敗した場合は直前の完全なtreeを保持する。

Codexを選択したinstallでは `~/.codex/plugins/` と `~/.agents/plugins/marketplace.json` も同時に配置する。`/plugins` で `dotfile-work-codex` を有効化し、`dotfile-work-codex-extra` は必要な時だけ有効化する。

## TDD の独立審査

`common/hooks/tdd-review.py` を両 CLI の hooks に配布する。Claude Code は settings.json から、Codex は hook-dispatcher.sh から起動する。対象は Python 3 とファイルロックを使える macOS / Linux / WSL で、審査コマンドには Python 3.14 以降が必要。

1. `UserPromptSubmit` は `/fix`、`$fix`、バグ調査・修正、仕様変更、設計変更、TDD と deep-review の併記などを検出して審査 ID を発行する。明示するには「独立審査」、前提の訂正を確実に反映するには「再審査」と書く。
2. `PreToolUse` は対応する編集ツールと一部のシェル操作を検証まで止める。調査は続けられる。審査用の `bundle.json` は作業ツリー外に単独で作る。
3. [独立審査の手順](../common/skills/tdd/references/test-design-review.md) に従って親が run と verify を別々に実行する。`PostToolUse` は現在の CLI と ID に対応する検証結果を確認する。前提の訂正を検出したら前回の結果は使えない。
4. `Stop` は最後の編集以降にテストと `git diff` の両方を確認できないときに一度だけ再確認を求める。最終差分のレビューは親が別途行う。

hook 自体はモデルを呼び出さない。審査コマンドはモデルとエフォートを指定せず、各 CLI の設定を引き継ぐ。独立審査を実行すると標準 3 観点で計 10 回の呼び出しがある。通常の軽微な作業では不要。語句とツールの実行記録で判定するため、誤検出や複雑なシェル構文・外部ツールでの操作の見落としがある。レビュー内容とテストの妥当性は親が確認する。

`~/.local/state/dotfiles/tdd-review/` に CLI、セッション、作業ツリー別の審査 ID と進捗フラグを保存する。プロンプトやソースはこの状態ファイルに保存しない。別途、審査コマンドの出力にはソースが含まれるので共有先に注意する。

## 設定ディレクトリを指定する

`CLAUDE_CONFIG_DIR` と `CODEX_HOME` を指定すると、installer、hook、設定参照CLIはそのディレクトリを優先する。未指定または空文字なら `~/.claude` と `~/.codex` を使う。設定先には実ディレクトリの絶対パスを指定し、起動時・install時・uninstall時に同じ値を渡す。

実行スクリプトでは入口で一度だけ既定値を補完し、以降は解決済みの変数を参照する。JSON/TOMLの各hook commandは独立したshellで起動するため、起動先を特定する既定値補完をそれぞれに残す。CodexのCLIは未installのsource treeからも実行できるよう、既存のscript隣接ディレクトリ探索を維持する。

```sh
export CLAUDE_CONFIG_DIR="$HOME/.config/claude-work"
export CODEX_HOME="$HOME/.config/codex-work"
./install.sh -n
./install.sh -f
```

既存の `config.toml` にhookの変更を反映する場合は、雛形との差分を手動で取り込む。プロジェクト内の `.claude/`・`.codex/` と、ユーザー共有の `~/.agents/` は別の場所として維持する。

環境変数を展開しないClaudeのsandbox許可パス・CLAUDE.md importと、Codex marketplaceのローカルplugin参照は、生成時に選択ディレクトリへ解決する。Claudeのsandbox書き込み許可先に追加するのは、選択したClaude設定ディレクトリの `plugins/data` だけ。Codex設定ディレクトリは追加しない。設定場所を変えた場合は再installして生成し直す。異なる設定ディレクトリの組み合わせごとに生成物と配置packageを分離し、他のprofileの設定先を上書きしない。

`CLAUDE_PROJECT_DIR` はセッション開始時のプロジェクトを指し、作業中の `cwd` と異なりうるため置換しない。ChatGPTの実行環境にCodex用変数が提供されていない場合は、同等の変数を仮定せず通常の既定値を使う。

一次資料: [Claude環境変数](https://code.claude.com/docs/ja/env-vars)、[Claude import](https://code.claude.com/docs/en/memory#import-additional-files)、[Claude sandbox](https://code.claude.com/docs/en/sandboxing)、[Codex環境変数](https://developers.openai.com/codex/environment-variables) 。
