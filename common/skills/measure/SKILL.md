---
name: measure
description: profiler/APM/負荷試験やCI・テスト実行時間の計測作業を明示的に進める場合に使用する。実行時性能の通常相談は`optimize`へ任せ、計測実務を独立workflowとして必要な時だけ使う。
disable-model-invocation: true
---

# Performance Measurement

実行時性能の改善判断は`optimize`を正本とする。本skillは、実行時性能やCI・テスト実行時間について再現可能なbaselineとbefore/afterを取る計測作業に限定する。

## 使用条件

- userがprofiling、benchmark、load test、APM分析、CI・テスト実行時間の計測を明示的に求めた
- `optimize`で計測対象が確定し、実測作業を独立させる価値がある

実行時性能の最適化対象が未確定なら、先に`optimize`で対象と指標を決める。

## 原則

- 同一条件のbefore/afterを比較する
- 平均だけでなく、対象に応じてdistribution、tail、throughput、memory、CPU、I/O等を見る
- profilerやproject標準toolを優先し、手計装は自動計測で見えない区間に限定する
- 1回の偶然値を結論にしない
- 計測toolや設定自体のoverheadを考慮する
- 効果がない変更を残さない

## 進め方

1. 対象scenarioと改善したいmetricを固定する
2. projectの既存の計測手段 (benchmark/profiler/APM、CI実行履歴等) を確認する
3. baselineを再現可能な条件で取得する
4. hotspotまたは支配要因を特定する
5. 変更後に同じ条件で再計測する
6. 差分、ばらつき、未確認要因を報告する

## CI・テスト実行時間の計測

既存の実行履歴とテストランナーの計測結果を使う。workflow、起動条件、runner、変更の種類が比較可能な実行を選び、期間、実行ID、試行、件数、成功・失敗・取消・欠測を記録する。固定の標本数や新規CIジョブは要求しない。履歴がない場合も、再実行は既存の承認条件に従う。

- 成功した実行の開始要求から必須検査完了までの経過時間をp50/p90等で示し、ジョブの依存関係と完了時刻からクリティカルパスを特定する。
- ジョブ/stepごとに待機、準備、ビルド、検査を分け、並列実行の経過時間、runnerの総稼働時間、請求額を区別する。取得できない時刻、再実行の履歴、計測の近似値は明示し、欠測を0として扱わない。
- 重複する準備、ビルド、検査や再実行の費用を調べる。遅いテストは既存runnerの計測機能でsetupと検査を分け、同じ契約を検証しているか確認する。
- 並列化やキャッシュ追加の前に、クリティカルパス上の不要な処理を候補にする。変更前後を同条件で比較し、既存の保証範囲と完了条件を維持する。検査の省略・移設や追加課金を計測だけで承認済みとみなさない。

## 出力

```text
Scenario:
Metric:
Environment:
Baseline:
Hotspot:
After:
Delta:
Confidence / variance:
Remaining uncertainty:
```

## 禁止事項

- baselineなしの改善率報告
- 1回計測だけで結論を出す
- projectで使われているtoolを確認せず別toolを追加する
- profilerが十分な場面で不要な計装codeを追加する
- 計測結果がないのに改善したと報告する
