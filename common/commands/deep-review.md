# Deep Review

高リスクまたは広範囲の差分を、実コードの証拠に基づいてレビューする。

`$ARGUMENTS`にbranch、commit、diff、path等の対象を指定する。省略時は現在の差分を使う。

## 原則

- 親レビューを必須の基線とし、subagentは専門性または独立性に実益がある観点だけ追加する
- subagent数、model、thinking budget、review roundを固定しない
- subagentを使えなくても、親が対象を十分に読めるならレビューを継続する
- セキュリティ、正しさ、データ整合性、性能、保守性、テスト、運用影響をリスクに応じて選ぶ
- 推測、一般論、差分外の既存問題をfindingへ混ぜない
- 判断に影響する既存問題と検証の限界は `review-reporting.md` に従い、findingとは別に伝える
- 修正案はactionableにする。安全で正確なcode snippetを示せない場合は、変更すべき契約・条件・検証方法を示す
- linter/formatterで決定できるstyleは人間レビューの主要findingにしない
- `Single Source of Truth (SSOT)` を基本とし、以下の原則を徹底する
  - 同じ意味の設定値は1か所だけで定義する
  - 利用側は参照・代入・注入で取得する
  - 外部サービスへの設定が複数必要でも、入力は1回にする
  - 初期設定と設定変更の両方で整合性を検証する
  - 意味の異なる値を、偶然同じだからという理由で共通化しない

## 手順

### 1. 対象と意図を確認する

- diff、変更ファイル、周辺契約、テスト、近接ruleを読む
- 変更の目的、非目標、外部影響、rollback可能性を整理する
- generated viewではなく正本まで追跡する
- 独立した最終レビューでは hook が要件・独立審査のテスト案・実際の差分を新しい担当に渡す。親は指摘を実装とテスト結果に照らして判断する。実行できなかった範囲と親の確認結果を分けて報告する
- ユーザーが前提を訂正したら、元の分岐を残す必要性から見直す。影響を受けた期待値とテストを更新し、最終差分を再度確認する

### 2. Risk mapを作る

最低限、該当するものを選ぶ。

- correctness / boundary / state transition / concurrency
- auth / authorization / secrets / injection / unsafe execution
- data loss / irreversible mutation / migration / external write
- public API / compatibility / dependency
- performance / resource lifecycle
- architecture / responsibility / unnecessary abstraction
- tests / observability / rollback

変更に関わるコメントとAPIドキュメントを、実装、呼び出し側、テストと照合する。引数の制約、戻り値、例外、副作用、処理の理由が今も正しいかを確かめる。
食い違いがあれば、根拠と呼び出し側への影響を示す。たとえば、失敗時に戻り値を確認するだけでは例外を処理できない。仕様と実装のどちらが正しいか不明なら確認する。実害のない表記の好みは指摘に含めない。

独立した専門調査で検出力が上がる時だけ、該当観点をsubagentへ分ける。

### 3. Findingを検証する

各findingに次を含める。

```text
severity
file:line
evidence
trigger / reachable path
impact
smallest safe correction
verification
```

反証できない推測はfindingにしない。

### 4. 人間レビューゲート

次の差分は、AIだけで`PASS`、approve、merge可と判定しない。

- project ruleまたはcommand-safetyで禁止される操作
- 明示承認が必要な操作
- 破壊的・不可逆な操作
- privilege、auth、authorization、secret、本番data/configへの影響
- dependency、DB schema、deploy、publish、external write
- guard、approval、rollback経路の削除または弱体化

該当時は先頭に`HUMAN_REVIEW_REQUIRED`を出し、次を必ず記載する。

```text
file:line
意図
発火条件
到達可能性
blast radius
rollback
safeguard
より安全な代替
確認できた人間承認記録
```

危険な文字列の存在だけでは発動せず、差分による意味、到達可能性、実行範囲、guardの変化を確認する。テスト、lint、静的解析、AIレビューが成功しても、人間承認記録がなければ`Merge recommendation: BLOCK`とする。

## 判定

- `BLOCK`: Critical finding、または未承認のhuman review gate
- `WARN`: merge前に判断・修正すべきWarningがある
- `PASS`: mergeを阻害するfindingがなく、人間ゲートも不要または承認済み

Warning件数だけで機械的に判定しない。

## 出力

```text
## 判定: BLOCK | WARN | PASS
Human review: required | not required | approved

### Findings
[severity] file:line
- Evidence:
- Impact:
- Correction:
- Verification:

### Checks performed
### Checks not performed
### 判断に影響する既存問題と検証の限界 (該当時)
```
