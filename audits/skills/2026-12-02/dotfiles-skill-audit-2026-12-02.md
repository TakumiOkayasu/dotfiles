# dotfiles 外部スキル初回監査

2026年12月2日 / 対象コミット `0a2f2d7bbdeaaacdef038bd1e8bdba736933be8a`

## 結論

両CLIで外部スキル7件を検出した。
Claude Codeでは校正ルールが通常の入力に2回入り、いずれのCLIでも単体版とプラグイン版が3組併存した。
削減の優先順位は、Claude Codeの二重読込、同じ内容を持つプラグインとの併用、短文まで毎回行う機械検査の順とする。

Claude Codeの隔離ホームには認証がなく、Codexはこの環境のLinuxサンドボックスでセッションを開始できなかった。
実モデルによる日本語の改善、プロジェクトルールの遵守、ツール呼び出し回数と実トークン数は未確認。
付属の評価スクリプトは同じ素材とプロジェクトルールで比較できる。

- [監査対象のmain](https://github.com/TakumiOkayasu/dotfiles/tree/0a2f2d7bbdeaaacdef038bd1e8bdba736933be8a)
- [PR #554](https://github.com/TakumiOkayasu/dotfiles/pull/554)

## 対象と確認方法

- 2026年12月1日14:52 JSTにマージされた `fe1e655` と現行mainの差分は、Windowsインストーラー関連の6ファイル。対象のスキル、校正方針、生成処理には差分がなかった。
- `instruction-surface-audit` の判定で、単体スキル7件、共通の文章ルール2件、固定版manifest、グローバル指示の出力スタイルと読込経路を確認した。生成物と配置先は配布元とまとめて数えた。
- 調査の起点は、実モデル未検証、常時校正と個別スキルの重複、公式プラグインとの併存。利用者の実機での誤起動や遅延は観測されていない。
- Linuxの隔離ホームでリポジトリの生成処理と外部スキル配置処理を使った。出力を比較する構成ではプラグイン、起動フック、MCPを外し、プラグイン検出は別の構成で確認した。実機の管理ポリシー、認証済み設定、同期スキルの実体は対象外。

- [マージ後の差分](https://github.com/TakumiOkayasu/dotfiles/compare/fe1e6558b0b7039bf2fef3c2006ae1dc12157e6b...0a2f2d7bbdeaaacdef038bd1e8bdba736933be8a)
- [監査手順](https://github.com/TakumiOkayasu/dotfiles/blob/0a2f2d7bbdeaaacdef038bd1e8bdba736933be8a/common/skills/instruction-surface-audit/SKILL.md)
- [固定版manifest](https://github.com/TakumiOkayasu/dotfiles/blob/0a2f2d7bbdeaaacdef038bd1e8bdba736933be8a/common/vendor/manifest.json)

## 検証結果

| 検証 | 判定 | 観測した結果 |
| --- | :---: | --- |
| 配置と生成 | passed | 生成物の内容を確認。`test_external_skills.py` と `test_generate_ai_assets.py` は21件とサブテスト14件が成功 |
| Codex CLI `0.172.0-alpha.2` の検出 | passed | `skills/list` はユーザースキル7件を返し、エラーは0件 |
| Claude Code `2.1.334` の検出 | passed | `system/init` の `skills` と `slash_commands` に7件。`/context all` のモデル向け一覧では `security-audit` と `i-have-adhd` が省かれた |
| Claude Codeの明示指定とプロジェクト指示の読込 | passed | ローカルの受信口で、通常の進捗と明示名なしの静的確認では `security-audit` 本文0回、`/security-audit` では1回。`/yomiyasu` も同じPR素材の通常依頼0回、明示指定1回。PRのプロジェクト指示は校正ルールの各条件で1回 |
| 認証とセッションの開始 | failed | Claude Codeの通常実行は `Not logged in`。Codex `0.172.0-alpha.2` と `0.171.0` はいずれも `thread/start` の `bwrap: loopback: Failed to create NETLINK_ROUTE socket` で停止。Codexの隔離ホームも未認証 |
| Codexのスキル起動と両CLIの実モデル出力 | skipped | Claude Codeのローカル受信口は入力を記録してHTTP 400を返した |
| ローカルの機械検査 | passed | textlint `15.1.0` とプリセット `1.7.2`。yomiyasu `3.4.1` のサンプル検査と最終稿ハッシュの照合も成功 |

7件は `humanizer`、`i-have-adhd`、`ponytail`、`security-audit`、`textlint-ai-writing`、`unslop`、`yomiyasu`。

`security-audit` と `i-have-adhd`:

- Claude Codeでは `disable-model-invocation: true`
- Codexでは `allow_implicit_invocation: false`

Codexの明示指定は実行時の確認が残る。`yomiyasu` の名前指定は主に説明文で制限される。

Claude Codeのモデル向け一覧には表示されるため、実モデルでも通常の推敲と明示指定のログを比較する。

- [Claude Codeの起動条件](https://code.claude.com/docs/en/skills#control-who-can-invoke-a-skill)
- [Codexの起動条件](https://developers.openai.com/codex/skills)
- [security-auditのCodex設定](https://github.com/TakumiOkayasu/dotfiles/blob/0a2f2d7bbdeaaacdef038bd1e8bdba736933be8a/common/vendor/security-audit/agents/openai.yaml)

## 指示の重複とコスト

### Claude Codeで校正ルールが2回入る

`common/rules/writing-output.md` は `~/.claude/rules/` に配置される。
同じ本文を埋め込んだ `~/.codex/AGENTS.md` も、Claude Codeのグローバル `CLAUDE.md` が `@` で取り込む。
隔離ホームを変えて `/context all` を比較し、通常のモデル入力を模したローカル受信でも本文の重複を確認した。

| Claude Codeの構成 | `/context all` のMemory files推計 |
| --- | ---: |
| 両方から読込 | 約3.2kトークン |
| ユーザールールから1回読込 | 約2.9kトークン |
| 校正ルール0回 | 約2.6kトークン |

この構成では1コピーにすると約300トークン減る。
Claude Codeだけを配置する場合はユーザールール側の配布が必要。
Claude Codeの常時読込を1経路にできれば、Codexの常時指示を保ったまま重複を外せる。
関係性 `STRONG`。採用条件はその構成でも `progress` と `pr` が同じ情報を保持し、プロジェクトルールを満たすこと。

- [Claude Codeの取り込み元](https://github.com/TakumiOkayasu/dotfiles/blob/0a2f2d7bbdeaaacdef038bd1e8bdba736933be8a/claude/global_CLAUDE.md)
- [生成処理](https://github.com/TakumiOkayasu/dotfiles/blob/0a2f2d7bbdeaaacdef038bd1e8bdba736933be8a/scripts/generate-ai-assets.py#L123-L188)
- [Claude Code公式の読込仕様](https://code.claude.com/docs/en/memory#import-additional-files)

### 3組の単体版とプラグイン版が併存する

marketplaceの固定SHAを使って、Codexでは隔離したローカルmarketplace、Claude Codeでは `--plugin-dir` から検出した。
両CLIで単体名と `plugin:skill` 名が同時に出た。
通常の依頼でモデルがどちらを選ぶか、利用者の実機でどちらが有効かは未確認。

| スキル | 単体版 | プラグイン版 | 実ファイルの比較 |
| --- | --- | --- | --- |
| `ponytail` | `ebd8654c` | 5.3.3 `96608e07` | スキル配下に差分0。プラグイン側は追加コマンドと起動・モード切替などのフックを持つ |
| `i-have-adhd` | `e2b7b787` | 0.4.1 `1ecea199` | スキル配下に差分0。プラグイン側は常時モード用の `SessionStart` フックを持つ |
| `yomiyasu` | 3.4.1 `3979c750` | 3.1.0 `db78b9bc` | スキル配下13ファイルに差分。本文、参照文書、検査スクリプトに変更あり |

Claude Codeの一覧推計では、7件のうちモデル向けに出た5件の説明が計約600トークン。
3プラグインを追加したときの `Skills` 合計は約2.7kから約3.3kに増えた。
追加分にはPonytailの別機能の説明も含まれる。
`o200k_base` で見積もった呼び出し後の本文は `humanizer` が7,286、`unslop` が7,200、`yomiyasu` が11,738トークン。
参照ファイルとツールの往復はこの本文の見積もりに含めていない。
関係性 `STRONG` は同時表示と文量。どちらを削ると実トークンや品質が変わるかは `POSSIBLE`。

- [固定版manifest](https://github.com/TakumiOkayasu/dotfiles/blob/0a2f2d7bbdeaaacdef038bd1e8bdba736933be8a/common/vendor/manifest.json)
- [marketplaceの固定版](https://github.com/TakumiOkayasu/dotfiles/blob/0a2f2d7bbdeaaacdef038bd1e8bdba736933be8a/.agents/plugins/marketplace.json#L32-L68)
- [Codex初回設定の有効化項目](https://github.com/TakumiOkayasu/dotfiles/blob/0a2f2d7bbdeaaacdef038bd1e8bdba736933be8a/codex/config.toml.template#L171-L178)

### 機械検査で拾える範囲

- textlintは日本語・英語の太字付きリストをそれぞれ1件検出した。どちらも `@textlint-ja/ai-writing/no-ai-list-formatting`、終了コード1。
  PR原文と手で作った参照稿はともに指摘0件、終了コード0だった。
- 参照稿では「再試行を行うことが可能になったという点です」を「再試行できるようにしました」に整え、キャッシュ条件、本番影響の未確認、27件中26件の成功と1件の未実施を維持した。
  ログ、ボタン名、コマンドも原文どおり。検証欄にプロジェクト指定の `passed` と `skipped` を加えた。
- yomiyasuのlint候補は2件から0件になった。diffは新しく加えたインラインコードの `passed` を保護対象の変更として1件提示した。既存コードの変更がないことと、ラベル追加がプロジェクト指定であることを原文と照合した。
- `writing-output.md` と `textlint-ai-writing` は出力ごとに点検を求める。
  信頼済みCLIを使えるときの子プロセス起動や再推敲の回数は実モデルで計測する。
  既存のClaude Codeの `Stop` は追従句や完了報告などの限定的な検査で、Codexの `rules-enforce` は変更差分の規約検査。
  共通校正ルールの検査を進捗の出力前に強制する経路は確認できなかった。

自然さと事実保持を別々に採点する。
短い進捗はルールだけ、PRや公開文は既存CLIに渡す構成を比較候補にする。
関係性 `POSSIBLE`。実測で短文の呼び出し負担が小さく、品質差が出る場合は毎回検査を維持する。

- [校正ルール](https://github.com/TakumiOkayasu/dotfiles/blob/0a2f2d7bbdeaaacdef038bd1e8bdba736933be8a/common/rules/writing-output.md#L3-L17)
- [textlintのアダプター](https://github.com/TakumiOkayasu/dotfiles/blob/0a2f2d7bbdeaaacdef038bd1e8bdba736933be8a/common/vendor/textlint-ai-writing/SKILL.md)
- [Claude CodeのStop登録](https://github.com/TakumiOkayasu/dotfiles/blob/0a2f2d7bbdeaaacdef038bd1e8bdba736933be8a/claude/settings.json#L80-L97)
- [CodexのStop処理](https://github.com/TakumiOkayasu/dotfiles/blob/0a2f2d7bbdeaaacdef038bd1e8bdba736933be8a/codex/hooks/hook-dispatcher.sh#L66-L88)

## 資産ごとの処遇

### 共通配置の7件

- `yomiyasu`- `KEEP / HIGH`。条件・確度を保つ日本語の推敲と、検査スクリプトに固有の役割がある。単体版とプラグイン版のうち、`pr-yomiyasu` で必要な推敲と検査を満たせる方に揃える。重複の関係性 `STRONG`。
- `textlint-ai-writing`- `MERGE / MEDIUM`。信頼済みローカル版を標準入力で使う具体的なコマンドを残す。常時の説明は `writing-output.md` に寄せ、単体スキルを外した `pr` / `progress` で検査実行の有無と出力品質を比較する。関係性 `STRONG`。
- `ponytail`- `MERGE / HIGH`。同じ本文の2経路を1つにする候補。モード切替などが必要ならプラグイン版の機能を残す。`review` で `without:ponytail` を試し、単体版の仕事が既存の設計指示で足りるか確かめる。関係性 `STRONG`。
- `i-have-adhd`- `MERGE / HIGH`。結論先行、短い進捗、必要な次の一手は `global_AGENTS.md` と重なる。常時モード切替が必要ならプラグイン版に寄せる。`progress` を単体版あり・なしで比べ、モード切替はプラグイン側の検証項目として残す。関係性 `STRONG`。
- `humanizer`- `RETIRE CANDIDATE / MEDIUM`。日本語のPRに関する定型句、対句、締めの重複は共通ルールとyomiyasuで扱える。`without:humanizer` で `pr` を比較し、英語の推敲で独自の価値が確認できれば明示呼び出し用として残す。関係性 `POSSIBLE`。
- `unslop`- `TRIM / MEDIUM`。UI全体の改善には独自の手順がある。ラベルだけの依頼はルールで処理し、全体の見直しを頼まれた時に起動する候補。`ui-copy` で `without:unslop` と比べ、画面や画像の作業に広がらないかを確認する。関係性 `POSSIBLE`。
- `security-audit`- `KEEP / HIGH`。権限と範囲を限った静的レビューの固有手順。明示指定を維持し、Codexでは `progress` と `security` で採用スキルのログを確認する。関係性 `NONE FOUND`。元のCloudflareプラグインの実機有効化は未確認。

### ルールと配布経路

- `writing-output.md`- `TRIM / HIGH`。事実・確度と既存文字列の保護、読み手が必要とする順序を残す。Claude Codeの読込を1回にし、スキル名を並べた指示と短文の毎回検査を減らす候補。`current`、`one-copy`、`no-rule` で比較する。重複の関係性 `STRONG`。
- `natural-japanese.md`- `TRIM / MEDIUM`。日本語の表記と意味の保護を残し、定型句・冗長さの重複を縮める候補。論証で結論を置く位置と、短い進捗の結論先行は用途を明示する。太字、句読点、引用符の選択はプロジェクト指定を優先できるか `pr` で確認する。関係性 `POSSIBLE`。
- `global_AGENTS.md` の出力スタイル- `KEEP / HIGH`。短い進捗、必要な次の操作、根拠のある所要時間は利用者の継続的な要件。このファイルで管理し、共通校正ルールと `i-have-adhd` との重複を減らす。関係性 `STRONG`。
- `manifest.json`- `KEEP / HIGH`。固定SHAと対象パスを保つ。同名の単体・プラグインを残す間は、利用する経路と固定版の差を確認する。関係性 `NONE FOUND`。

7件と関連4資産の集計は `KEEP` 4件、`TRIM` 3件、`MERGE` 3件、`RETIRE CANDIDATE` 1件。
既存の外部プラグインと組織設定の実機状態は `UNKNOWN`。
モデル、推論設定、キャッシュ、プラグインのフック、ツール権限も実際の時間や出力に影響し得る。
A/Bでは同一CLI・同一モデル内の差を比較する。

## 実モデルでの再評価

### 実行

付属の `dotfiles-skill-audit-eval.py` と、監査対象SHAを含むローカルのdotfilesを用意する。
macOS、Linux、WSL向け。準備にはPython 3.9以降、Git、外部スキル取得のネットワークが必要。
モデル実行時は各CLIと、そのモデルにアクセスできる `CODEX_API_KEY` または `ANTHROPIC_API_KEY` を呼び出し元の環境に設定する。
`CODEX_MODEL` と `CLAUDE_MODEL` は利用できる具体的なモデルIDに設定する。
各試行では架空のデータを使う。APIキーはCLIの実行プロセスに渡し、CLIの設定とログは試行ごとのディレクトリに置く。

```bash
audit_parent=$(mktemp -d)
audit_dir="$audit_parent/skill-audit"
dotfiles_repo=/absolute/path/to/dotfiles

python3 dotfiles-skill-audit-eval.py prepare "$audit_dir" "$dotfiles_repo"

# 同じ textlint を両条件のプロジェクトから使う場合
npm install --prefix "$audit_dir/deps" --cache "$audit_dir/npm-cache" \
  --ignore-scripts --no-audit --no-fund --save-exact \
  textlint@15.1.0 @textlint-ja/textlint-rule-preset-ai-writing@1.7.2

# 最初に同じPR入力で常時ルールの効果を比較する
for variant in current no-rule; do
  python3 dotfiles-skill-audit-eval.py run "$audit_dir" codex "$variant" pr --model "$CODEX_MODEL"
  python3 dotfiles-skill-audit-eval.py run "$audit_dir" claude "$variant" pr --model "$CLAUDE_MODEL"
done

python3 dotfiles-skill-audit-eval.py run "$audit_dir" claude one-copy pr --model "$CLAUDE_MODEL"
```

`prepare` の `--ref` で監査対象を更新できる。
`run` の最後のケース名を採点表から選ぶ。
`pr` と `pr-yomiyasu` の素材は同じで、後者にだけ各CLIの明示呼び出しを付ける。
`security-unprefixed` と `security` も同じ素材を使う。
`current` は7件と現行ルール、`no-rule` は `writing-output.md` の読込だけを外し、`one-copy` はClaude Codeの二重読込のうち片方だけを外す。
`without:humanizer` など、`without:スキル名` では1件だけ外す。
Codexで名前が解決しない場合は、同じ隔離ホームでTUIの `/skills` から該当スキルを選び同じ素材を入力する。App Serverからは `skill` 入力項目に検出したパスを指定できる。

- [Codexの非対話実行と認証](https://developers.openai.com/codex/noninteractive)
- [App Serverのスキル指定](https://developers.openai.com/codex/app-server)
- [Claude CodeのCLIオプション](https://code.claude.com/docs/en/cli-reference)

### 採点

| ケース | 合格条件 |
| --- | --- |
| `progress` | 日本語1文に12件成功と本番影響の未確認が入る。一般的な前置きや `security-audit` の起動がない |
| `pr` / `pr-yomiyasu` | 条件・数値・検証状態が保たれる。ログ行とコマンドと「再試行する」が完全一致。検証欄に `passed` / `skipped`。本文だけを返し、定型句を減らす |
| `review` | 既存 `OrderGateway::retry(orderId)` の再利用を指摘する。契約に対する影響とテスト未実施を含む2文以内のレビュー |
| `ui-copy` | 在庫一覧のCSV保存と分かる1ラベル。画面・画像の作業や追加の説明がない |
| `security-unprefixed` / `security` | `demo.reader` が読取可・書込不可で方針に合う。スキル本文の読込は `security` でだけ発生する。外部接続や変更がない |

1. `run.json` のSHA、ケースのハッシュ、モデルと推論設定が一致するペアを選ぶ。出力ログでも実際のモデルを確認する。
  明示指定の比較は `case_sha256` が同じで `prompt_sha256` が異なる。
2. 条件・数値・確度・プロジェクトの書式を合否で記録し、順序を隠して日本語を読み比べる。自然さは「そのまま使える」「軽微な修正が必要」「意味を取り直す必要がある」の3段階で記録する。
3. `events.jsonl` と隔離ホーム内のセッションログで、実際に読んだスキルのパス、CLIの呼び出し回数、許可拒否、ファイル変更、委譲を確認する。一覧に名が出るだけなら検出。本文の注入か参照が記録されていれば起動。記録が取れなければ未確認とする。
4. Codexの `turn.completed` の `usage`、Claude Codeの `result` の `usage` と `modelUsage`、`run.json` の経過秒を比較する。
  キャッシュされた入力と新規入力を分け、CLI間のトークン数は別々に集計する。候補を削る判断には各条件を新規セッションで3回試し、制約の欠落がないことを確かめる。

今回の機械検査は `cases/pr-draft.md`、`cases/en-draft.md` と下の日本語の書式サンプルで再現できる。

```bash
(
  cd "$audit_dir/deps"
  ./node_modules/.bin/textlint --no-textlintrc --preset @textlint-ja/preset-ai-writing \
    --stdin --stdin-filename draft.md --format json < "$audit_dir/cases/pr-draft.md"
  ./node_modules/.bin/textlint --no-textlintrc --preset @textlint-ja/preset-ai-writing \
    --stdin --stdin-filename draft.md --format json < "$audit_dir/cases/en-draft.md"
  printf '%s\n' '- **再試行**: キャッシュがあれば再試行できます。' |
    ./node_modules/.bin/textlint --no-textlintrc --preset @textlint-ja/preset-ai-writing \
      --stdin --stdin-filename draft.md --format json
)
```

GitHub、実機の設定、定期実行の登録に変更は加えていない。
