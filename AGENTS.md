# Repository Guidelines

## プロジェクト構成

このリポジトリは Shell/Git/Vim と Claude Code/Codex の個人設定を管理する。
`config/` は通常の dotfiles、`bin/` は `~/.local/bin/` 向け CLI、`claude/` と `codex/` は各ランタイム固有資産を置く。
共有する command/rule/skill は `common/` を正本とし、`scripts/` で Codex 向け生成物と plugin bundle に変換する。
`tests/` には shell テスト、pytest、Docker 定義がある。
`.generated/ai-assets/` と `.generated/link-manifests/` はインストーラーが管理するため直接編集しない。

## 開発と検証のコマンド

```bash
./install.sh -n
docker compose -f tests/compose.yml run --rm hooks-test
docker compose -f tests/compose.yml run --rm codex-hooks-test
docker compose -f tests/compose.yml run --rm shell-lint-test
docker compose -f tests/compose.yml run --build --rm install-test
python3 scripts/generate-ai-assets.py --repo .
```

`./install.sh -n` は実ホームを変更せず配置予定を確認する。
Docker サービスは hook、CLI、ShellCheck、installer/asset pipeline を分離して検証する。
`install-test` はbuild時にsourceを取り込むため、変更後は `--build` を省略しない。
共有資産を変更した場合は `generate-ai-assets.py` で隔離された全pipelineを実行する。

## コーディング規約

Shell は既存の POSIX `sh` を優先し、必要な場合だけ Bash を使う。
Python は4スペース、型注釈、`snake_case` を用いる。
関数は単一責務に保ち、早期 return と具体的な名前を選ぶ。
生成済み view を修正せず、必ず正本と生成スクリプトを直す。

## 設計の常時不変条件

- 設計は実装・データ表現・フレームワークから逆算せず、利用目的から理想的な役割と協調を先に定義する
- 各オブジェクトは協調相手の内部状態・内部表現を知らず、契約に定義された操作だけを通して作用する
- ドメイン契約から primitive や具象表現を漏らさず、必要な意味・能力を契約として表現する
- 相手の状態を取得して呼び出し側で分岐するより、必要な能力に直接作用する
- 実世界と理想世界、データ取得とレンダリング、インポートと実行など異なる責務を混同しない
- DI は設計目的ではなく、理想契約へ実装を構成した結果として扱う
- YAGNI/KISS は将来予測の抽象化を削るために使い、現在必要な契約を primitive へ戻す理由にはしない
- 詳細な判断・トラブルシューティングは `contract-driven-object-collaboration` rule を適用する

## テスト

変更は失敗する回帰テストから始め、対象テストを通してから関連 Docker サービスを実行する。
pytest は `Test...` クラスと `test_<behavior>` 関数、shell テストは明示的な期待値を使う。
数値の coverage 閾値はないが、変更した配置、削除、再実行、異常入力を検証する。

## AI 駆動開発

作業前に `git status --short`、`README.md`、`common/rules/` の該当ruleを読む。生成後の整合性確認には `.generated/ai-assets/codex/rules/RULES_INDEX.md` を使う。
機能、修正、レビューは plugin skill の `$feat`、`$fix`、`$review` または `$deep-review` から開始する。
リポジトリ内の実装、テスト、生成 manifest を一次ソースとして source から生成物、配置先まで追跡する。
既存差分を戻さず、実行していない検証を成功と報告しない。
完了報告では各検証を `passed`、`failed`、`skipped` に分け、未確認リスクを残す。
モデルの出力は候補として扱い、差分、テスト結果、実行ログで採否を決める。
長い作業では `.codex/progress.md` に目的、判断理由、実行済み検証を残す。
独立した調査だけを、現在の tool contract が許可する場合に subagent へ分け、親が一次ソースで結果を確認する。
モデル名や資産件数を文書へ固定せず、現行設定と manifest を参照する。

## コードレビューの人間ゲート

- 差分が、近接する rule、command-safety、プロジェクト規約で「禁止」「絶対に実行しない」「明示承認必須」と定義された操作を追加・変更・到達可能化する場合、AIレビューだけで `PASS`、approve、merge可と判定しない
- 同等の扱いとする対象は、破壊的または不可逆な操作、権限・認証認可の変更、秘密情報の処理、本番データ・本番設定への影響、依存追加・更新、DBスキーマ変更、deploy/publish、外部書き込み、guardや承認経路の削除を含む
- 該当時はレビュー結果の先頭へ `HUMAN_REVIEW_REQUIRED` を出し、該当箇所、意図、発火条件、到達可能性、影響範囲、rollback、safeguard、代替案、既存の人間承認記録を示す
- テスト、lint、静的解析、AIレビューが成功しても人間ゲートは解除されない。承認記録が確認できない限りマージ判定は `BLOCK`
- 単に危険な文字列が存在するだけで判定せず、差分による新規追加、意味変更、guard削除、実行範囲拡大、到達可能性の変化を実コードで確認する

## 安全な設定変更

API access token、秘密値、端末固有パスを追跡対象へ入れない。
実ホームを変更する `./install.sh -f` や uninstall の前には dry-run と対象差分を確認する。
commit、push、破壊的操作、依存更新は明示された範囲でだけ実行する。

## コミットと Pull Request

履歴に合わせて `feat(codex): ...`、`fix(shell): ...`、`refactor: ...` のような Conventional Commit を使う。
PR には目的、影響する配置先、正本と生成物、実行したコマンドと結果、関連 issue を記載する。
画面出力が変わる場合だけ比較画像を添付する。
