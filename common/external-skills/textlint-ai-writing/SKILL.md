---
name: textlint-ai-writing
description: 指定された日本語の Markdown やテキストを、プロジェクトに設定済みの textlint の AI Writing プリセットで校正する。日本語の文章を textlint で検査してほしいと頼まれたときに使う。
---

# textlint で日本語を校正する

1. 対象ファイルを確認し、プロジェクトに導入済みの textlint と `@textlint-ja/textlint-rule-preset-ai-writing` を使う。対応を確認したプリセットは 1.7.2、上流の textlint 最低要件は 15.1.0。
2. プロジェクトの textlint 設定で `"@textlint-ja/preset-ai-writing": true` または同プリセットの個別ルール設定を確認する。未導入または未設定なら、必要な依存と設定を伝えて検査を未実施と記録する。
3. プロジェクトのルートから、導入済みのバイナリで指定ファイルだけを検査する。例として `./node_modules/.bin/textlint --format json -- "docs/guide.md"` を使える。追加インストールや `--fix` は行わない。
4. 指摘にはファイルと行番号、ルール、直すと読みやすくなる理由を添える。引用、コード例、固有名詞、文章の事実関係を保つ。修正を依頼された場合は指摘を確認してから編集し、同じファイルを再検査する。

[上流のプリセットと設定](https://github.com/textlint-ja/textlint-rule-preset-ai-writing/blob/ded0e23a581021e1c512db75264f74fab5ad5426/README.md)
