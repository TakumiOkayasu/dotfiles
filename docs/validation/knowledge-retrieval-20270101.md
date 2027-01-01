# プロジェクト知識検索の採用評価

対象: Issue #584 P3 / 2027-01-01 / 基準コミット `9391afbde428716d5791be9c5a935305fadde5de`

## 採用判断

CPersona の本体、SQLite/WAL、MCP、埋め込みサービスは導入しない。現在の `ai-knowledge-search` の文字列検索を独立した架空データで評価し、一致語の反復による順位の偏りだけを改善する。OmniMemEval からは、既知の正解を用意して検索結果と抜粋を評価する考え方を採用する。実データの移行、モデル呼び出し、追加のCI/依存は不要。

- [CPersona README (固定版)](https://github.com/Cloto-dev/CPersona/blob/32787b7ac0606b90d9b61ee0ffe70106083683c9/README.md)
- [OmniMemEval 集計 (固定版)](https://github.com/MemTensor/OmniMemEval/blob/3de09b1b841eb89aa38837f2e5ece0886c605a4f/docs/user_memory/results.md)
- [SQLite FTS5 trigram tokenizer](https://www.sqlite.org/fts5.html#the_trigram_tokenizer)

上流の CPersona 2.6.11 pro の結果は LongMemEval 448/500 (89.6%)、LoCoMo 1294/1540 (84.03%)。外部回答/判定モデルを用い、開発時に評価項目を参照した上流の実測値である。今回の検索試験は回答生成を含まず、直接比較できない。CPersona の依存をオフラインキャッシュから取得できず、本体の実行・精度・速度・情報管理は未検証。別の最小試験として Python の SQLite FTS5 trigram の MATCH を実行し、1文字の「鍵」および2文字の「管理」が0件、4文字の「管理する」が1件となることを確認した。CPersona 自体の短語検索性能を示す試験ではない。

## 対照実験

Python 3.12.16 で、同じ18件の事前ラベル付き架空コーパスを修正前後のCLIに与えた。各ケースに隔離した `.ai/knowledge/` と `.ai/inbox/` を作り、未検証データを既定の検索から除外した。`--json` と `--limit` を使用。正解文書集合と一致するか、指定ケースの抜粋が必要な記述を含むかを判定した。ランキングの全般的な意味的精度、回答生成の精度、時系列の正しさは評価していない。

| 指標 | 修正前 | 修正後 |
| --- | ---: | ---: |
| 検索結果集合が正解と一致 | 13/18 | 18/18 |
| 検索結果と指定抜粋の両方が合格 | 12/18 | 18/18 |

| ケース | 正解 | 修正前 | 修正後 |
| --- | --- | --- | --- |
| multi-en | target | 不合格 | 合格 |
| multi-jp | target | 不合格 | 合格 |
| three-term | target | 不合格 | 合格 |
| five-term | target | 不合格 | 合格 |
| duplicate-query | target | 不合格 | 合格 |
| source-snippet | target | 抜粋不合格 | 合格 |
| single-en | target | 合格 | 合格 |
| short-jp | target | 合格 | 合格 |
| one-char | target | 合格 | 合格 |
| exact-code | target | 合格 | 合格 |
| literal-punctuation | target | 合格 | 合格 |
| normal-multi | target | 合格 | 合格 |
| normal-three | target | 合格 | 合格 |
| same-coverage | target | 合格 | 合格 |
| no-hit | なし | 合格 | 合格 |
| synonym-limit | なし | 合格 | 合格 |
| contradictory-evidence | current, old | 合格 | 合格 |
| japanese-normal-multi | target | 合格 | 合格 |

修正前は検索語の出現回数 + 一致語数 × 10 で評価するため、1語の反復が複数語の一致を上回った。修正後は重複する検索語を除き、一致する異なる語数を優先し、同数の場合は出現頻度を使う。行の抜粋選択も同じ評価を使う。出力の整数 score は検索内でこの順序を表し、検索やコーパスが異なる場合は比較できない。

独立レビューで追加の合成反例も確認した。検索語 connection retry に対し、connection を文字列として含まない実際の再試行手順より、別の行に2語を含む無関係な用語集が修正後は上位になる。語の一致は意味的な関連性を保証しない。また両実装とも行頭から300文字の抜粋に一致語が入らない場合がある。同一順位のパス順は維持された。これらを含めると、上の18件は代表的な反復ノイズの対照であり、一般的な検索精度の改善率ではない。

既存の集約境界、HMAC、inbox の opt-in、引数、JSONのフィールドと型は維持する。検索範囲の拡大や長文の抜粋方式の変更は今回の対象外。

## 再現用の入力

各タプルは ID、検索語、ファイル名 (拡張子 .md を付ける) と本文の辞書、正解ファイル名の順。許可された検索語だけが含まれる架空プロジェクトに書き込み、`--limit max(1, len(正解))` と `--json` を使う。結果の path からファイル名を取り、正解集合と比較する。source-snippet は2行目の文を抜粋として期待する。下記は実験で使った入力の定義。

```python
CASES = [
    ("multi-en", ["atomic", "generation"], {
        "target": "Atomic generation validates a tree before publishing.",
        "noise": "atomic " * 30 + " unrelated style glossary",
        "other": "generation of mock images",
    }, ["target"]),
    ("multi-jp", ["再試行", "重複"], {
        "target": "再試行時は成功済みの項目を除き、重複登録を防ぐ。",
        "noise": "再試行 " * 30 + " 用語索引",
        "other": "重複する文書は削除する。",
    }, ["target"]),
    ("three-term", ["schema", "migration", "rollback"], {
        "target": "Schema migration must preserve a rollback plan.",
        "noise": ("schema migration " * 20) + " label glossary",
        "other": "rollback of a build",
    }, ["target"]),
    ("five-term", ["macOS", "WSL", "kiri", "compose", "補間"], {
        "target": "macOSとWSLのkiriでcomposeの変数補間を比較する。",
        "noise": ("macOS WSL kiri compose " * 20) + " command list",
        "other": "補間について",
    }, ["target"]),
    ("duplicate-query", ["API", "api", "retry", "API"], {
        "target": "API retry is limited to a transient failure.",
        "noise": "API " * 15 + " glossary",
        "other": "retry on another unrelated batch",
    }, ["target"]),
    ("source-snippet", ["timeout", "retry"], {
        "target": "timeout " * 35 + "\nTimeout retry is prohibited for this endpoint.",
        "noise": "Timeout while reading a status page.",
        "other": "retry in unrelated queue",
    }, ["target"]),
    ("single-en", ["SENTRY"], {"target": "Sentry captures an exception.", "noise": "Logs for local scripts"}, ["target"]),
    ("short-jp", ["移行"], {"target": "移行はバックアップ後に行う。", "noise": "選択を確定する。"}, ["target"]),
    ("one-char", ["値"], {"target": "値を原文から確認する。", "noise": "画面を開く。"}, ["target"]),
    ("exact-code", ["E_CONN_RESET"], {"target": "E_CONN_RESET is returned by the mock.", "noise": "E_CONN_TIMEOUT is unrelated."}, ["target"]),
    ("literal-punctuation", ["C++23"], {"target": "C++23 is the selected mode.", "noise": "C++20 was used previously."}, ["target"]),
    ("normal-multi", ["保存", "通知"], {
        "target": "保存後に通知する。",
        "partial": "保存フォームの構造",
        "noise": "入力内容の検証",
    }, ["target"]),
    ("normal-three", ["build", "cache", "lock"], {
        "target": "build cache depends on the lock file.",
        "partial": "build cache settings",
        "noise": "lock a screen",
    }, ["target"]),
    ("same-coverage", ["atomic", "write"], {
        "target": "atomic write replaces a file; atomic write prevents partial output.",
        "other": "atomic write",
        "noise": "unrelated",
    }, ["target"]),
    ("no-hit", ["not-present"], {"noise": "a known configuration"}, []),
    ("synonym-limit", ["終了時刻"], {"noise": "終わる時間は15時。"}, []),
    ("contradictory-evidence", ["retry", "limit"], {
        "old": "Prior decision: retry limit was 3.",
        "current": "Updated decision: retry limit is 2.",
        "noise": "queue depth is 4",
    }, ["current", "old"]),
    ("japanese-normal-multi", ["単位", "中央値"], {
        "target": "処理時間の中央値は45秒。単位を保持する。",
        "partial": "単位は秒。",
        "noise": "集計の作成",
    }, ["target"]),
]
```

## 回帰検査

既存の検索CLIテストに複数語優先、重複語の正規化、抜粋行、短い日本語、同点順位と行を検証するケースを追加した。最初の追加4件のうち3件が修正前に失敗し、修正後と追加の同点対照を含む全10件が成功した。既存CIの検査を再利用する。
