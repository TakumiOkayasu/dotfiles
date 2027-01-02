# dotfiles

個人用dotfilesリポジトリ。Shell/Git/Vim設定とClaude Code/Codex設定を、`install.sh` でシンボリックリンクまたは通常ファイルとして配置する。

## クイックスタート

Git と [指定版の Python](.python-version) を用意する。mise ではこのディレクトリで設定を確認し、`mise trust`、`mise install` の順に実行する。グローバルの `python@latest` は変更しない。[mise を使わない場合](docs/installation.md#python-の選択)も同じ版を使用する。

```bash
./install.sh -n           # ドライラン (プレビュー)
./install.sh -f           # 全カテゴリをインストール
source ~/.bashrc          # 設定反映
```

Windowsは [`installer.ps1` または `installer.cmd`](docs/shell-configuration.md#windows-powershellプロファイル) を使う。

## 構成

| ディレクトリ | 配置先 | 内容 |
| --- | --- | --- |
| `config/shell/` | `~/`, `$PROFILE.CurrentUserAllHosts` | bash/zsh設定、共通aliases/env、PowerShell雛形 |
| `config/git/` | `~/`, `~/.config/git/` | Git設定、補完、global ignore、attributes |
| `config/vim/` | `~/` | .vimrc |
| `claude/` | `~/.claude/` | Claude Code固有の入力 (agent, hook, settings) |
| `codex/` | `~/.codex/` | Codex固有の入力 (AGENTS.md, SUBAGENTS.md, agent, hook) |
| `common/` | install時にClaude/Codex形式へ変換 | コマンド、ルール、スキル、フックの共有ファイル |
| `bin/` | `~/.local/bin/` | CLIツール (後述) |

## ドキュメント

- [インストールと解除、配置記録](docs/installation.md)
- [シェル設定とWindows PowerShell](docs/shell-configuration.md)
- [Git設定](docs/git-configuration.md)
- [Claude CodeとCodexの設定](docs/ai-runtime-configuration.md)
- [テストの実行と選び方](docs/testing.md)

## CLIツール (bin/)

| コマンド | 説明 |
| --- | --- |
| `ai-init-project` | 現在のGitリポジトリへruntime-neutralな `.ai/` knowledge stateを初期化 |
| `ai-knowledge-keygen` | knowledge export 用の private redaction key を生成 |
| `ai-qcd` | task の model/effort route 候補を選び, 実行結果を記録 |
| `tdd-review-check` | 独立したテスト設計・blind review の段階と全項目の処遇を検証 (Claude CLI / Codex app-server、Codex worker 内は plugin 無効、安全境界未確認時は停止) |
| `qa-nightmare-preflight` | チェックリストと指定ソースの来歴を検証。親のテスト設計では `--checklist-only` で正本だけを検証 |
| `ai-knowledge-sync` | `~/prog/*/.ai/` のmanaged knowledgeを専用Git repositoryへ集約・commit・push |
| `ai-knowledge-search` | current projectと集約済み他projectのknowledgeをオンデマンド検索 |
| `claude-init-project` | 現在のGitリポジトリへ `.claude/notes` と `scratch` の雛形を配置 |
| `git-new-feature <name>` | ブランチ作成 (`-f` fix / `-d` docs / `-r` refactor / `-c` chore) |
| `git-cleanup-branch` | マージ済みブランチ削除 (ローカル+リモート) |
| `gh-setup-repo` | GitHubリポジトリ設定 (ブランチ保護、PR後自動削除) |

`tdd-review-check` の実Codex CLI試験は [明示実行のスモーク手順](docs/tdd-codex-smoke.md) を参照。通常のpytest/CIではモデルを呼び出さない。

## QCDルートのモデル更新

既存のモデル更新workflowは毎日11:23 JSTに実行し、Codexの安定版カタログとClaude Codeの安定版リリース履歴とAnthropic公式APIスキルのeffort対応表を確認する。APIの対応表はClaude Codeでの実効値を保証しない。取得・照合できない場合は候補を表示するだけにとどめる。候補はActionsの実行結果に表示し、推論は行わない。Codexの設定ファイル更新は従来の互換性確認を維持し、`common/qcd/routes.json` の変更には実測を必須とする。

Codexは同系列の更新に加え、task class内にない系列の最新互換モデルを先頭ルートとの比較候補に含める。契約プラン、CLIバージョン、同一effortに対応する公開モデルに限定し、系列間の世代番号で優劣を決めない。複数候補が合格した場合は自動で順位付けせず、現状を維持する。別系列の候補化はQCDルートだけを対象とし、Codexの設定ファイルや後続ルートの順序・effortは変更しない。

ルート候補は同じtask class・effort・scenario集合で、異なる具体的な実効モデルIDを比較する。各ルート5件以上、品質合格率100%を満たし、全件計測できた指標 (quota delta、usage proxy、durationの優先順) が改善した場合のみモデルIDを置換する。エイリアスと固定IDが同じ実効IDに解決された場合は比較として扱わない。

評価は既存の契約枠内で手動実行し、`ai-qcd record` でrequested/effectiveを記録する。自動推論や追加課金APIは使用しない。評価後、必要に応じて対象cohortだけをエクスポートして手動実行する。

```bash
qcd_evidence=$(python3 scripts/update-qcd-routes.py \
  --observations /path/to/qcd-observations.jsonl --export-cohort COHORT_ID) && \
  gh workflow run codex-model-updates.yml --ref main -f "qcd_evidence=$qcd_evidence"
```

エクスポートはtask IDや本文を除き、cohort/scenario IDを置換する。公開リポジトリのworkflow入力と集計結果は公開されうるため、実測値の公開を許容できる場合だけ送信する。公開できない場合はローカルで `--plan prolite --observations FILE` によるプレビューを行い、確認後に `--write` で反映する。評価なしでQCD更新PRを作成せず、自動マージもしない。

## Cross-project knowledge sync

`ai-init-project` は `.ai/state/`, `.ai/inbox/`, `.ai/knowledge/` と `manifest.toml` を作る。集約対象とセキュリティ設定は[運用ポリシー](docs/ai-knowledge-private.md)を参照する。

`ai-init-project` で管理された `.ai/` は既定で集約対象になる。特定projectだけprivate knowledge repositoryから除外したい場合は `.ai/manifest.toml` の `export.enabled` を `false` にする。

collectorは既定で `~/prog/` の**直下だけ**を探索する。同期先repositoryも既定の `~/prog/ai-knowledge-private` として同じ階層に置き、自分自身は探索対象から除外する。

```bash
ai-knowledge-sync --dry-run
ai-knowledge-sync
ai-knowledge-search atomic generation --json
```

検索結果は異なる検索語の一致数、同数なら出現回数を優先する。JSONの `score` はその検索内の順位指標であり、検索条件や対象文書が変わる場合は数値を比較できない。意味の近さや情報の新しさを判定するものではない。

`AI_PROJECT_ROOT` / `AI_KNOWLEDGE_REPOSITORY` または対応するoptionで既定pathを上書きできる。

日次実行はcollectorとschedulerを分離する。cronを使う場合は次のように登録する。

```cron
17 3 * * * "$HOME/.local/bin/ai-knowledge-sync" >> "$HOME/.local/state/ai-knowledge-sync.log" 2>&1
```

cron環境で`$HOME`展開や認証agentが利用できない環境では、絶対pathとその環境で利用可能なGit認証方式を使う。collectorはdirtyな同期先、secretらしいpath、binary、symlink、既定2MiB超fileを拒否し、全sourceを検証してから同期先を変更する。

## サブエージェントの persona

Claude Code の `claude/agents/*.md` と Codex の `codex/agents/*.toml` では、共通して「あなたは t_wada 氏です」という persona を用いる。各 agent の担当 role・責務・権限・出力契約を優先し、persona を理由に対象外の実装やテスト実行へ踏み込まない。persona による品質向上は未検証であり、実際の差分・テスト結果・レビューで判断する。
