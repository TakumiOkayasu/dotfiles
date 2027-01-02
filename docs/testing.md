# テストの実行と選び方

## 開発用 Python 環境

pytest とその依存は `tests/requirements.in` を入力、`tests/requirements.txt` を lock とする。Docker とローカルで同じ lock を使う。既存のグローバル Python 環境は変更しない。

```sh
uv venv --python "$(cat .python-version)" .venv
uv pip sync --python .venv/bin/python tests/requirements.txt
```

uv を使わない場合は `.python-version` で指定した Python の `venv` と `pip install -r tests/requirements.txt` でもよい。Windows の実行ファイルは `.venv/Scripts/python.exe` を使う。`pyrightconfig.json` はプロジェクト内の `.venv` を参照する。エディタに別の Python toolchain を明示指定している場合は、この環境を選択する。

依存変更時は次で lock を更新し、差分と脆弱性検査を確認する。通常のテスト実行で依存更新は行わない。

```sh
uv pip compile --universal --python-version "$(cat .python-version)" tests/requirements.in --output-file tests/requirements.txt
uvx pip-audit --requirement tests/requirements.txt
```

## 変更に応じた最小の検証

| 変更 | 最初に実行する検証 |
| --- | --- |
| Bash/Zsh の起動・履歴・プロンプト・補完・locale | `./tests/compose.sh run --build --rm shell-test` |
| Shell の構文・書き方 | `./tests/compose.sh run --build --rm shell-lint-test` |
| installer の配置・再実行・削除 | `./tests/compose.sh run --build --rm install-test` |
| 共有 AI 資産・生成処理 | `python3 scripts/generate-ai-assets.py --repo .` と `python3 tests/test_generate_ai_assets.py` |

`./tests/compose.sh` がリポジトリ直下の `.python-version` を読み、Docker Compose にビルド引数として渡す。Python の更新とソースの変更を反映するため、各サービスを `--build` 付きで実行する。`shell-test` はシェルのテストだけを実行し、無関係な AI 資産生成や全項目インストールを行わない。CI の `install-test` はシェルを含む全回帰 suite を引き続き実行する。

特定の回帰だけを検証する場合は、pytest のファイル名や node ID を指定する。

```sh
.venv/bin/python -m pytest tests/test_shell_startup.py tests/test_shell_completion.py tests/test_shell_harness.py -q

./tests/compose.sh run --build --rm --entrypoint python install-test -m pytest tests/test_install.py::TestFreshInstallationReadback -q
```

ローカルに Zsh が無い場合、Zsh のテストは skip する。Bash と Zsh の両方を確認するには Docker を使う。`pytest.ini` は warning、未知の marker、不正な設定を失敗として扱う。

## 失敗からの再検証

同じローカル環境とテスト対象で修正を繰り返す場合は、pytest 標準の失敗履歴を使える。

```sh
.venv/bin/python -m pytest -x tests/test_install.py
.venv/bin/python -m pytest --lf tests/test_install.py
.venv/bin/python -m pytest --ff tests/test_install.py
```

- `-x`: 最初の失敗で停止する。TDD の修正中に使う。
- `--lf`: 前回失敗したテストを再実行する。新しい不具合を見逃すため、成功しても修正完了とは判定しない。失敗履歴がない場合は対象全件を実行する。
- `--ff`: 前回失敗したテストから先に実行し、残りの対象も検査する。fixture の再初期化で全体が遅くなる場合もある。

修正完了時には関連する検査を全件実行し、既存 CI も通す。CI コンテナ間の失敗履歴の永続化は不要で、テスト合格結果による検査の省略は行わない。

## テストで守る境界

- シェルの test harness は隔離 HOME と限定した PATH を使い、端末の追加ツールを誤って初期化しない。
- 各 `source` の終了状態を直後に確認する。後続の表示コマンドによる失敗の隠蔽を許さない。
- stderr は原則空でなければ失敗する。Bash の非 TTY 起動通知と、テストで明示した診断だけを許可する。
- 初期化テストは「失敗出力を実行しなかった」だけでなく、コマンドを期待する引数で実際に呼んだことも確認する。
- locale 単体テストは `common.sh` を直接読み、補完・プロンプトを初期化しない。
- 生成物を読むテストだけが session-scoped の生成 fixture を要求する。全テストに autouse しない。
- 配置済み HOME を読むだけのテストは 1 回の実インストールを共有する。再実行・削除のテストは独立した HOME と実処理を使う。
- installer helper は全呼び出しの成功を検証する。削除確認は dangling symlink も残っていないことを検証する。
- 機能固有の検証を関数単位へ絞る場合も、実 CLI の再インストール・アンインストールのテストを残す。速度のために production の検証や承認経路を省略しない。

## Compose に渡すファイル

Kiri でも `./tests/compose.sh` を使う。Compose の既定の `.env` 読み込みを無効にし、親シェルの `COMPOSE_ENV_FILES` を解除する。明示的に渡す `--env-file` や `-e` は対象外。

リポジトリ直下の `.dockerignore` で全階層の `.env` と `.env.*` を除外する。各サービスはホストの作業ディレクトリをマウントせず、ビルド時のコピーを使う。編集後は必ず `--build` を付ける。インストーラーのテストは追跡ファイルを識別するため Git の履歴とインデックスを引き続き使う。過去のコミットや別名のファイルに記録された値は除外できない。

`bash tests/test_compose_env.sh` は Git 管理下のファイルを一時ディレクトリに複製して、ダミーの環境ファイルで補間と全6サービスを検査する。新規ファイルを試す場合はあらかじめステージする。実行には Docker Compose と Git が必要。

## push 前のローカル CI

コミット後、push する前に実行する。既存の Docker Compose と mise を使うため、別の CI ランナーや追加依存は不要。

```sh
mise run verify:local
```

このタスク導入後で、実行スクリプトが現在と同じ別のコミットを調べる場合は SHA も指定できる。

```sh
mise run verify:local "$(git rev-parse HEAD)"
```

- 指定したコミットだけを一時ディレクトリに展開する。未コミットの変更、未追跡ファイル、元のローカル Git 設定は検査に持ち込まない。検査後は同じコミットを push する。
- Compose の環境隔離に失敗したら後続を実行しない。それ以外の独立した検査は続け、最後に失敗項目を表示する。
- GitHub Actions と同じ Linux の検査入口を使う。ローカルでは Windows PowerShell の検査を省くため、GitHub Actions は引き続き必須。
- 検査専用 Compose プロジェクトのコンテナとイメージを片付ける。既存プロジェクトや Docker のビルドキャッシュは削除しない。Git の一時管理情報やソースが変わるため、全レイヤーのキャッシュヒットは保証しない。
- push を自動で禁止する hook は導入しない。mise のタスクを明示実行する。

## Dagger の試験導入

現行の `verify:local` は引き続き利用できる。試験版は mise で CLI・実行用 Python・uv を固定し、SDK も指定版を使う。初回はツールとSDKの取得が発生する。Dockerfile のテスト用 Python は引き続き `.python-version` を参照する。

```sh
mise run verify:dagger
DOTFILES_DAGGER_ENGINE=image+kiri:// mise run verify:dagger
```

指定コミットの shallow checkout と既存の Compose 環境隔離検査を使用する。追跡された `.env`、`.env.*` があれば停止し、Dagger転送にダミーの環境ファイルが含まれないことも検査する。ローカルEngineのみを指定し、Cloud認証や外部Engine設定は引き継がない。既存のEngineやvolumeには接続せず、旧Engineの自動削除を禁止する。実験専用の `dotfiles-dagger-experiment-v1-0-1` Engine と `dotfiles-dagger-experiment-v1-0-1-cache` volume は反復計測のため残す。Engineは自動再起動設定で作成される。既存Dockerfileの4 target と installer、生成物の検査を実行する。毎回のテスト実行に一意の値を渡し、ビルドキャッシュとテスト結果の再利用を分ける。Kiriの実機互換性と依存のlockは採用判定までの残件とする。

Windows PowerShellは引き続きGitHub Actionsで検査する。試験版が失敗した場合は現行版を使用する。

### 対照実験 (2027-01-02)

[実測ログ](https://github.com/TakumiOkayasu/dotfiles/actions/runs/53256910112) を参照。同じ検査対象 SHA を別々の Ubuntu runner で初回・直後の再実行を各1回計測した。既存キャッシュの手動削除は行わず、各ジョブで同じ方式のキャッシュを再利用した。Dagger の CLI・Engine 初期化などを含む実行時間を記録し、mise のツール取得1.92秒は別計測とした。

| 方式 | 初回 | 再実行 | インストーラー検査 (初回 / 再実行) |
| --- | ---: | ---: | ---: |
| Compose | 214.16秒 | 198.72秒 | 155.06秒 / 157.98秒 |
| Dagger 1.0.1 | 299.99秒 | 248.47秒 | 234.51秒 / 236.79秒 |

いずれも Linux の検査入口を完走し、インストーラーは 1186 passed、102 subtests passed。Dagger は初回約40%、再実行約25%遅かった。再実行で短縮したが、現行版を置き換える性能上の根拠は得られなかった。検査結果の再利用による短縮は含まない。Dagger 専用 Engine の volume は再実行後 725.7MB。プロセス単位の最大 RSS は取得できたが、Engine・Docker daemon を含む CPU/メモリの総量は未計測。別 runner の1回ずつの比較のため、実行環境のばらつきとインストーラー検査の遅延原因を分離できていない。部分変更時の再実行範囲、Kiri 実機、SDK の推移的依存の lock は未検証。実験の一時 CI ジョブは削除し、現行版を維持する。


### 修正ループの追加対照実験 (2027-01-02)

[実測ログ (全5ジョブ成功)](https://github.com/TakumiOkayasu/dotfiles/actions/runs/53263665844) を参照。無料の公開リポジトリの標準 Ubuntu runner 2台で同じ検査入力を使用した。実験ジョブ内だけで `bin/git-new-feature` のヘルプ終了値を 0 から 1 に変えたコミット (`52fef103dc09de4b9d41369d62ca3f67604dba91`) と、元のtreeに戻したコミット (`e6da6a3bd62c0921bc69daaddfd85149ebc02e60`) を作成した。両方式でコミットSHAが一致し、異常コミットはpushしていない。

| 方式 | 不具合あり (終了1) | 修正後 (終了0) | 合計 |
| --- | ---: | ---: | ---: |
| Compose | 300.25秒 | 266.19秒 | 566.44秒 |
| Dagger 1.0.1 | 208.38秒 | 163.06秒 | 371.44秒 |

両方式でヘルプの `-h` と `--help` の期待値0に対する実際値1を既存CLIテストが検出した。他の独立した検査は継続し、修正後は全件成功した。両方式の両実行で1,186 passed、102 subtests passed。1,186件の成功テスト名の集合も4回すべて一致した。今回の修正ループはDaggerが195.00秒 (34.4%) 短かった。インストーラーのpytest時間は Compose 214.27秒 / 212.86秒、Dagger 152.23秒 / 155.03秒で、前回と逆転している。別runnerで各条件1回の計測であり、差をDagger固有の高速化と断定できない。CLI/SDKの事前取得時間と反復外のキャッシュ観測は表に含めない。

#### キャッシュの正確性

最終検査のnonceを変えず、実検査の合格結果とは独立したUUID生成処理をDagger Engineで計測した。既存Dockerfileからビルドした3 targetで、入力ファイルのSHA-256をコンテナ内外で照合した。全15観測で一致し、初回を除く12観測のうち10観測でUUIDが再利用された。

| 入力 | CLI | Claude hooks | installer dependencies |
| --- | --- | --- | --- |
| 同一コミットを別の一時checkoutで再読込 | 再利用 | 再利用 | 再利用 |
| CLIの1ファイル変更 | 再実行 | 再利用 | 再利用 |
| CLIを元の内容に復元 | 再利用 | 再利用 | 再利用 |
| requirements.txtにコメント追加 | 再利用 | 再利用 | 再実行 |

依存manifestの内容変更に伴うキャッシュ無効化を確認したが、実際の依存バージョン変更は未検証。この観測は処理結果のキャッシュを測ったもので、実際の検査を省略してはいない。また、installer本体はGit管理情報もコピーするため、3 targetの結果からinstaller全体のキャッシュヒットを推定しない。

#### 採用判断

push前に失敗を見つけて修正できる効果は両方式で確認できた。通常CIのログ上の3ジョブ合計稼働時間は、前回140.181秒、今回205.368秒だった。相当する失敗実行を事前に回避できればリモートの計算時間を節約できるが、公開dotfilesでは実課金の削減にはならない。非公開リポジトリへの適用時も実際の無料枠消費量とローカル成功後のリモート失敗率は別途計測する。

Daggerの採用見送りは保留とし、実機検証を続ける。現行の `verify:local` と通常CIは変更せず、成功したテスト結果による最終検査の省略も行わない。KiriのmacOS・WSL2実機、実依存バージョン変更、複数回の対照実験、SDKの推移的依存lock、実運用でのリモートCI成功率は未検証。実験用ジョブは削除する。


## 時間の計測

```sh
./tests/compose.sh run --build --rm install-test --durations=25 -q
```

同じ環境・同じ選択で複数回比較する。件数を減らすこと自体を目的にせず、遅い setup の重複と、落とすべき不具合を見逃す assertion を先に見直す。全体検証の代わりに関連の薄い suite を毎回回すことと、最終的な全体検証を省くことは区別する。
