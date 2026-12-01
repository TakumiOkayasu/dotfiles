# 外部スキルの配置と監査

## Codex と Claude Code に共通配置する

通常の `install.sh` で選択したランタイムに、次のスキルを自動配置する。Claude Code の配置先は `${CLAUDE_CONFIG_DIR:-$HOME/.claude}/skills/`、Codex は `$HOME/.agents/skills/`。

| スキル名 | 配置する内容 |
| --- | --- |
| `yomiyasu` | 上流のスキル本体と日本語校正用の参照文書・スクリプト |
| `textlint-ai-writing` | すべての出力で文章の癖を見直す。信頼済みの textlint と AI Writing プリセットがあれば標準入力からも検査 |
| `ponytail` | 上流の主要スキル。モード切り替えなどのライフサイクルフックはプラグインで提供 |
| `humanizer` | 上流の `SKILL.md` とライセンス |
| `unslop` | Damir Sokolovsky（@heydamir）の上流スキルと同梱リソース。動画生成などの追加機能はプロジェクト側で必要なツールを用意 |
| `i-have-adhd` | 上流のスキル本体と Codex 用メタデータ |
| `security-audit` | Cloudflare の手順を参照した防御目的の静的レビュー。両ランタイムで明示的に呼び出す |

リポジトリの `common/vendor/` に共通アダプターを置き、取得先、対象ディレクトリ、固定コミットは同じ場所の [`manifest.json`](../common/vendor/manifest.json) で管理する。初回または固定コミットの変更時に GitHub から取得し、`~/.local/share/dotfiles/external-skills/` の版別キャッシュを両ランタイムで共有する。外部プラグイン、フック、MCP、npm 依存の導入は各ランタイムや利用プロジェクトで扱う。

- `./install.sh -n` はネットワークに接続せず、選択したランタイムの配置候補を表示する。
- `DOTFILES_EXTERNAL_SKILLS_OFFLINE=1 ./install.sh` はキャッシュと共通アダプターで配置する。固定版を取得できない項目は警告し、既に配置した版を保持する。
- 同名の手動配置がある場合は保持する。既に公式プラグインで同じスキルを有効化している場合は、それぞれのスキル一覧で重複を確認する。
- `./install.sh -u` は選択したランタイムの管理リンクを解除する。キャッシュを残すため、再インストールでも固定版を再利用できる。固定版を戻す場合は manifest を戻して `install.sh` を再実行する。

## 文章を出す前に確認する

進捗、質問、回答、文書、PR、コードコメント、画面の文言は、出力のたびに6件の文章上の基準で校正する。
ユーザー側のスキル呼び出しは不要。
Codex は生成された `AGENTS.md` から、Claude Code はユーザールールから同じ [校正方針](../common/rules/writing-output.md) を読む。
`security-audit` は依頼されたセキュリティレビューで起動する。

信頼済みのローカル textlint があれば、言語を問わず [標準入力の検査](../common/vendor/textlint-ai-writing/SKILL.md) を行い、指摘をその言語の慣習に照らして判断する。
校正は両ランタイムの常時指示で行う。
CLI の実行可否は環境に依存し、個々のストリームを出力前に強制検査する共通フックはない。

## 定期監査の案

共通の入力は manifest、`common/skills/`、`common/commands/`、生成・配置結果。月次の指示面の棚卸しは既存の [`instruction-surface-audit`](../common/skills/instruction-surface-audit/SKILL.md) の `skills` 範囲で始める。

| タイミング（JST） | 確認内容 |
| --- | --- |
| 毎週月曜 09:00 | 外部ソースの固定コミットと更新候補を比較する。対象ファイル、ライセンス、削除・移管・公開停止、スクリプト、依存、通信先、権限、起動条件の変更を確認する。候補 SHA と直接の差分リンクを記録する。 |
| 毎月第1月曜 09:30 | 隔離ホームで Codex と Claude Code の検出名、参照ファイル、名前の衝突、起動条件を確認する。文章は明示指定なしの短い進捗と成果物で校正を確認し、引用・コード・事実が保持されるかを見る。通常の文章出力で `security-audit` が起動しないことも確認する。自作スキルは利用実績と用途の重複から維持・整理・統合・廃止候補を判断する。 |
| 固定版の更新前、ランタイム更新時、重大な上流変更の通知時 | 影響するスキルに絞って同じ確認を行う。権限や通信先が増える場合は内容を確認してから固定版を更新する。 |

監査結果は既存の `audits/skills/` に、対象 SHA、確認した差分、両ランタイムでの結果、未確認箇所、更新・保留・停止の判断と根拠を残す。定期実行を設定する場合、成果物は監査レポートとし、固定版の変更はレビューを経て行う。スケジュールは提案段階。

## 既存プラグインとの対応

Issue [#521](https://github.com/TakumiOkayasu/dotfiles/issues/521) の利用中一覧を対象にする。
`@synced` は配布方法を示し、同名の公開スキルと同じ内容とは限らない。
下表の公開元は marketplace 名と版の一致から特定した候補であり、手元の synced ファイルとの一致は未確認。

### Codex でプラグイン機能を使う

`install.sh` が配置する `dotfile-work-local` marketplace には、公式の Codex 対応を持つ
`yomiyasu`、`ponytail`、`i-have-adhd` と、Codex の Claude 互換loaderで読める
Anthropic 公式の `design`、`data`、`pdf-viewer` を追加した。
hook型の `security-guidance` も公式のportable対応版を選択できる。ただし下記の機能差がある。
取得元と commit は `scripts/sync-codex-plugin.py` を正本とする。
外部プラグインは `AVAILABLE` として一覧に出す。プラグインの取得・有効化は任意で、上の単体スキルの配置とは独立している。

dotfiles の更新を配置した後、Codex の `/plugins` から選ぶか、次を個別に実行する。

```sh
codex plugin add yomiyasu@dotfile-work-local
codex plugin add ponytail@dotfile-work-local
codex plugin add i-have-adhd@dotfile-work-local
codex plugin add design@dotfile-work-local
codex plugin add data@dotfile-work-local
codex plugin add pdf-viewer@dotfile-work-local
codex plugin add security-guidance@dotfile-work-local
```

Ponytail の lifecycle hook は `/hooks` で内容を確認して許可する。
有効化後の新しいセッションで、実際に一覧へ現れた名前を使って起動する。
`i-have-adhd` の上流プラグインを呼び出す場合は、その metadata に従う。文章の校正時は共通ルールに含まれる基準を適用する。

Kuu の4種は `dotfile-work-codex-extra` に Codex 向けの手順を同梱する。
Claude の専用 tool 名は現在の tool contract に従う操作へ置き換え、元の反復と終了条件を維持する。
`fix-ci` は対象差分を確認し、commit / push は明示された許可範囲で行う。
Claude 側へ同名スキルを重複配置しない。
上流の GPL-3.0 ライセンス、出典、変更記録を各スキルに保持する。

## 利用中一覧との対応

| 名前 / 一覧の版 | 公開元 | 対応 |
| --- | --- | --- |
| yomiyasu 3.1.0 | [nanaism/yomiyasu](https://github.com/nanaism/yomiyasu) | 公式配布を marketplace から選択 |
| ponytail 5.3.3 | [DietrichGebert/ponytail](https://github.com/DietrichGebert/ponytail) | 公式 Codex plugin を選択 |
| i-have-adhd 0.4.1 | [ayghri/i-have-adhd](https://github.com/ayghri/i-have-adhd) | 公式 Codex plugin を選択 |
| dig 3.0.1 | [Kuu marketplace](https://github.com/fumiya-kume/claude-code/blob/923a30e9f22bcc3860a5a844845e8ae9b0b1121b/.claude-plugin/marketplace.json) | Codex extra skill |
| fix-ci 1.0.1 | 同上 | Codex extra skill。外部書き込みは許可範囲を確認 |
| decomposition 1.1.1 | 同上 | Codex extra skill |
| deslop 1.0.1 | 同上 | Codex extra skill |
| security-guidance 2.0.17 | [Anthropic 公式 hook](https://github.com/anthropics/claude-plugins-official/tree/f75f5b25ae94f4332be4ff5f18435741d2589bdb/plugins/security-guidance) | portable対応2.0.20を選択可能。検査対象に機能差あり |
| pdf-viewer 0.2.0 | [Anthropic 公式](https://github.com/anthropics/knowledge-work-plugins/tree/02717ef04446b6ef5aa4b8af15bb536d79f42ed0/pdf-viewer) | 公式配布を選択。viewer / MCP の要件あり |
| design 1.2.0 | [Anthropic 公式](https://github.com/anthropics/knowledge-work-plugins/tree/02717ef04446b6ef5aa4b8af15bb536d79f42ed0/design) | 公式配布を選択。7 skillsをloaderで確認 |
| data 1.1.0 | [Anthropic 公式](https://github.com/anthropics/knowledge-work-plugins/tree/02717ef04446b6ef5aa4b8af15bb536d79f42ed0/data) | 公式配布を選択。10 skillsをloaderで確認 |

`design` / `data` の `.mcp.json` には、接続先URLが空の雛形と認証が必要なサービスがある。
必要な接続先を個別に設定する。スキルの検出成功は、各サービスへの接続成功を意味しない。

`pdf-viewer` は `view-pdf` と4つのcommandを持ち、Codexはcommandもskillへ変換して検出する。
表示と注釈には `@modelcontextprotocol/server-pdf` と iframe viewer を扱えるホストが必要。
PDFサーバを起動しないskill単体のコピーでは、この機能は動かない。
上流 `.mcp.json` の `npx` はnpm版を固定していないため、Git commit固定はサーバ版の固定を含まない。
実サーバ導入時には対象版・integrity・lockを確認し、未設定のまま再現可能と扱わない。
この変更ではサーバの起動、PDF表示、注釈、署名操作は検証していない。

`security-guidance` は `SKILL.md` ではなくhook群である。
公式版はCodexからの `PLUGIN_ROOT` を検出してportableなJSONを返す。
隔離環境で2.0.20の導入と、LLM検査を無効にしたsynthetic hook入力を確認した。
ただし上流のパターン検査は `Write` / `Edit` 等の入力を対象とし、Codexの
`apply_patch` 入力では同じ危険パターンを検出しない。
導入成功を全編集経路の検査成功と扱わず、既存のCodex安全hookを維持する。
`Stop` / commit / push時のLLM検査はClaude Code / Agent SDKの認証と実行環境を使い、
設定に応じてAnthropic APIやgatewayも利用する。既定で有効なため、実行前にこの経路を確認する。
`ENABLE_CODE_SECURITY_REVIEW=0` でLLM検査を無効にできる。この検証ではSDK、モデル、APIを呼んでいない。
クラウドで実行されるChatGPT Workのplugin lifecycle hookは対応範囲が異なり、
ローカルCodexへの導入で同じhookがChatGPTでも動くとはしない。

## ChatGPT で使う

Codex CLI のローカル配置は、ChatGPT アカウントへのインストールとは別に管理する。
ChatGPT の plugin 一覧で公開配布を確認できる場合は、その配布元から導入する。
個人スキルとして取り込む場合は、公式配布または本リポジトリの対象スキルフォルダを指定して
ChatGPT Work にインストールを依頼する。`SKILL.md` だけでなく参照文書、script、license も含める。
`~/.claude/plugins` 全体には runtime 設定もあるため、対象のスキルフォルダを選ぶ。

Kuu の port は `codex/skills/{dig,fix-ci,decomposition,deslop}/` を使う。
Ponytail をスキル単体で取り込んだ場合、Codex plugin の自動起動やモード切り替え hook まで
インストールされたことにはならない。
この変更では利用者の ChatGPT アカウントや実端末の plugin を変更していない。

## 無効化中の項目

Issue に併記された disabled 項目は自動で有効化しない。
スキル以外のものは、それぞれのホストが対応する仕組みで導入する。

| 種別 | 一覧の項目 | 確認元 |
| --- | --- | --- |
| Skill | claude-code-setup、frontend-design、skill-creator | [Anthropic 公式](https://github.com/anthropics/claude-plugins-official/tree/main/plugins) |
| Skill / command | claude-md-management | 同上 |
| Skill / agent / hook | claude-security | 同上 |
| Agent | code-simplifier | 同上 |
| Command | commit-commands | 同上 |
| Command / agent | feature-dev、pr-review-toolkit | 同上 |
| MCP | github、playwright | 同上 |
| LSP | gopls-lsp、php-lsp、typescript-lsp | 同上 |
| LSP | intelephense | [boostvolt/claude-code-lsps](https://github.com/boostvolt/claude-code-lsps) |
| Claude から Codex への委譲 | codex@openai-codex | [openai/codex-plugin-cc](https://github.com/openai/codex-plugin-cc) |
| Skill / MCP、Codex 対応あり | cloudflare | [Cloudflare 公式](https://github.com/cloudflare/skills/tree/b052c32bab7dd493513260228a36c88294f343f1) |

## 更新と検証

外部 plugin の更新時は正本の固定 commit を変更し、生成 pipeline と隔離した
`CODEX_HOME` での install を再確認する。上流の `main` や `latest` へ自動追従させない。

確認日は 2026-11-13。スキルを含む公式6件は固定 commit で実 Codex CLI の install と
app-server `skills/list` による検出を確認した。loaderのエラーは0件。
hook型の公式1件も実Codex CLIの導入を確認し、上記の機能差をsynthetic入力で検証した。
これはモデルによる実用動作、MCP接続、hook の許可・発火、利用者の端末への配置確認を含まない。

仕様の根拠:

- [OpenAI: Build skills](https://learn.chatgpt.com/docs/build-skills)
- [OpenAI: Plugins](https://learn.chatgpt.com/docs/plugins)
- [Ponytail: Codex install](https://github.com/DietrichGebert/ponytail/blob/96608e078b2d5ea607c5c3b8b5a54d1c1fba6846/INSTALL.md#codex)
- [yomiyasu: 公式導入](https://github.com/nanaism/yomiyasu/blob/db78b9bc5e868549b517a037df7a4d1c93edac23/README.md)
- [i-have-adhd: Codex manifest](https://github.com/ayghri/i-have-adhd/blob/1ecea1993b7fce257ffbd686c070948b5e07eda6/.codex-plugin/plugin.json)
- [OpenAI: Claude互換marketplaceとgit-subdir](https://learn.chatgpt.com/docs/enterprise/plugin-management#supported-formats)
- [Anthropic: 公式marketplace](https://github.com/anthropics/knowledge-work-plugins/blob/02717ef04446b6ef5aa4b8af15bb536d79f42ed0/.claude-plugin/marketplace.json)
