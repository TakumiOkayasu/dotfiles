---
name: textlint-ai-writing
description: AI が書く文章を出力のたびに校正する。明示的な依頼を待たず、進捗、質問、回答、文書、画面の文言にも適用する。信頼済みの textlint があれば言語を問わず下書きを標準入力で検査する。
---

# 出力する文章を校正する

1. 言語やファイルの有無を問わず、表示、保存、送信する前に毎回点検する。見た目をそろえるためだけのリスト、過度な強調、コロンの多用、誇張、同じ内容の言い直しを見直す。
2. 信頼済みのローカル環境に導入済みの textlint と `@textlint-ja/textlint-rule-preset-ai-writing` があれば、言語を問わず下書きを検査する。日本語以外では主に書式や強調の指摘を確認し、対象言語の慣習と照合する。対象プリセットは 1.7.2、textlint の最低要件は 15.1.0。CLI を使えない場合も上の点検を行い、機械検査は未実施として扱う。
3. 会話や未保存の草稿は、コマンドの一部に埋め込まず標準入力に渡す。既存ファイルを検査する場合は指定されたファイルだけを渡す。導入済みの信頼できる環境から次のコマンドで草稿を検査できる。

   ```sh
   ./node_modules/.bin/textlint --no-textlintrc --preset @textlint-ja/preset-ai-writing --stdin --stdin-filename draft.md --format json
   ```

4. 検査結果から意味を保てる改善を選ぶ。引用、コード例、固有名詞、数値、事実、確度、書式を保つ。指摘の提示を依頼されたときはルールと理由を添える。点検のために依存を追加したり、自動修正を実行したりしない。

[上流のプリセットと設定](https://github.com/textlint-ja/textlint-rule-preset-ai-writing/blob/ded0e23a581021e1c512db75264f74fab5ad5426/README.md)
