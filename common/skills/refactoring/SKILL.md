---
name: refactoring
description: 振る舞いを変えない構造改善を、明示的なrefactoring workflowとして行う場合に使用する。通常の小規模整理はmodel自身で処理し、skillの固定手順を前提にしない。
disable-model-invocation: true
---

# Refactoring

外部から観測できる振る舞いを維持したまま、現在の変更目的に必要な構造だけを改善する。

## 使用条件

- userがrefactoring workflowを明示的に求めた
- 広い構造変更で、守るinvariantとverificationを明文化する価値がある

rename、局所抽出、明白な重複除去などは通常の実装判断として処理してよい。

## 原則

- 変更前に守るbehavior、public contract、data semanticsを特定する
- 既存テスト可能なコード・テストを変更するときは編集前に `tdd` を読み、test-analysis、QA Nightmare、test-coverage-guard を含む手順を適用する。進行中のTDDから呼ばれた場合は同じ分析と検証を共有し、別サイクルを起動しない。
- 既存testがあればbaselineとして使う。testがないことだけを理由にrefactoringを禁止せず、必要ならcharacterization testや静的contract確認で補う
- 現在の目的と無関係なcleanupを混ぜない
- 変更単位は検証可能な大きさにする。固定行数、固定commit数、固定phaseを設けない
- 新しい抽象化は現在の重複・責務・変更理由から必要性を説明できる場合だけ追加する
- 振る舞い、公開API、データモデルの契約を変更する必要が生じたら構造改善を止め、追加の仕様変更は `feat`、不具合修正は `fix` として承認済みの範囲で分離する

## 進め方

1. 適用する規則と承認境界を確認し、scopeと維持するinvariantを定める。破壊的操作、依存変更、DB/API契約変更、commit、push、deploy、特権操作、外部への書き込みにはユーザーの明示承認が必要。より厳しい規則があればそれを優先する
2. 現在の構造で問題になっている具体的なcoupling、duplication、責務混在を特定する。変更前に既存のテスト・検査を実行し、維持する振る舞いとbaselineを確認する。実行できなければ理由と代替検証を示す
3. 最小の構造変更を一つずつ行い、意味のある変更ごとに関連テストを実行する
4. relevant test / typecheck / lint / buildでbehavior維持を確認する。実行しなかった検査と未確認の範囲を報告する
5. 追加変更が同じ目的に必要か再評価し、不要なら止める

## 出力

```text
Scope:
Preserved invariants:
Structural changes:
Verification:
Behavior change: none | separated
Remaining risk:
```

## 禁止事項

- 将来利用だけを理由に抽象化を増やす
- refactoringの名目で仕様やpublic contractを変える
- testの有無だけで機械的に可否を決める
- 変更数やcommit数を成果指標にする
- unrelated cleanupを同じ差分へ混ぜる
