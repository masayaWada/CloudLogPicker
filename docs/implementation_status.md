# 実装状況・要件/テスト対応表（2026-12-11 更新）

開発環境：macOS（Python 3.12.15）で初期実装、2026-12-10 から Windows 11 Home x64（開発機、Python 3.12.13、uv 0.13.5）でも検証。**実クラウドでの検証は 2026-12-11 に AWS VPC フローログ（L01、S3・テキスト形式）のみ実施（下記）。WAF・Azure は未実施。**
凡例：✅ 実装＋自動テスト（合成データ/mock、macOS上） / 🟡 実装済みだが自動テストが部分的・要実機確認 / ⬜ 未実装 / 🔎 要検証（公式仕様・実データ・実機）

## 実行したコマンドと結果（macOS）

| コマンド | 結果 |
|---|---|
| `QT_QPA_PLATFORM=offscreen uv run pytest` | 131 passed（unit / mock integration / offscreen UI） |
| `uv run ruff check src tests tools` / `ruff format --check` | All checks passed |
| `uv run mypy`（strict） | no issues in 74 files |
| `uv run python -m cloudlogpicker --self-test` | 全依存 ok（venv） |
| GitHub Actions `windows-latest`（run 47757159484） | lint/型OK、pytest 131 passed、PyInstaller one-folder ビルド成功、EXE `--self-test` 全 ok（PySide6/CRT/pyarrow/Azure SDK 同梱確認）、ZIP+SHA-256 生成 |
| `pyinstaller packaging/cloudlogpicker.spec`（macOS） | ビルド成功、ただし macOS の dylib rpath 問題で PySide6/pyarrow の import 失敗（self-test が検知）。macOS は対象外のため未対処 |

## 実行したコマンドと結果（Windows 11 x64 開発機、2026-12-10）

| コマンド | 結果 |
|---|---|
| `QT_QPA_PLATFORM=offscreen uv run pytest` | 136 passed（self-test 回帰テスト 5 件追加後） |
| `ruff check` / `ruff format --check` / `mypy`（strict） | すべて問題なし |
| `./packaging/build_windows.ps1` | one-folder ビルド成功、EXE `--self-test` 全 ok、ZIP（約 107MB）＋ SHA-256 生成 |
| EXE 通常起動（PowerShell で観測） | メインウィンドウ表示（タイトル `CloudLogPicker`、応答あり、作業セット約 123MB）。2 つ目の起動は 15 秒以内に exit 0 で終了し、プロセスは 1 つのまま（F23）。ジョブなしで閉じるとプロセス終了 |
| 修正した不具合 | EXE は windowed のため `&` で終了を待たず、self-test と Compress-Archive が競合していた（CI 成功はタイミング依存）。self-test 中の未捕捉例外でブートローダーのダイアログが出て停止していた。ビルドスクリプトが PyInstaller 等の失敗で止まらなかった。→ `Start-Process`＋120 秒タイムアウト、各 native コマンドの終了コード検査、self-test は例外を出さず exit 1 |
| 画面目視（Windows platform プラグインで `grab()`、デモモード・一時データ） | 全 6 画面 × 日英 × ライト/ダーク（100%）、日本語 150%・英語 125%、デモジョブ完了後のジョブ/履歴。文字欠け・重なりなし。完了時のトレイ通知（Windows 通知）表示を確認 |
| 目視で見つけて修正 | ① ジョブ/履歴の表が固定列幅で期間・ログ種別が省略表示（全文を見る手段なし）→ 内容に合わせ最大 360px、セルにツールチップ。② 履歴の終了日時が UTC の ISO 生文字列 → JST `YYYY/MM/DD HH:MM`（解析不能値はそのまま表示）。③ サイドバー選択項目の白いフォーカス枠 → 除去。④ 表の選択セルごとの紫の縦線（Windows 11 スタイル）→ 選択行を青で塗る。①② は自動テストあり。最終列が伸びない現象はジョブ実行中の再描画でのみ再現し、自動テストでは再現できず画面で確認 |

## 実環境検証（AWS VPC フローログ、2026-12-11、Windows 11 Enterprise x64）

本人が許可した検証環境で、`uv run` 相当の venv（Python 3.12.13）から GUI と同じアプリ層（`LiveDiscoveryService`・`CloudStoreFactory`・`JobRunner`）を検証スクリプトで呼び出した。読み取り系 API のみ使用。識別子は記録しない。EXE・GUI 操作での実環境確認は未実施。

| 項目 | 結果 |
|---|---|
| CLI 検出 | AWS CLI 2.32.7、最小版数判定 OK |
| `aws login` 資格情報 | boto3（venv、CRT 同梱）で読み取り可（credential method `login`）。凍結 EXE での確認は未実施 |
| 接続先切替 | `aws login` 自体が対象アカウントの対象ロールで、同一ロールへの AssumeRole は AccessDenied → ユーザー決定で `DirectSession`（同一アカウントなら AssumeRole 省略、照合は継続）を追加し接続成功。別アカウントへの AssumeRole の実動作は未確認 |
| 自動特定（F04） | DescribeFlowLogs で 2 件：S3 宛て（plain-text、非 Hive、集約 60 秒、既定 14 項目）は対応、CloudWatch Logs 宛ては `unsupported_destination_type` と表示 |
| 手動選択（F05） | ListBuckets、バケットリージョン取得、プレフィックス配下のリージョン探索（1 件）OK |
| 事前確認（F08–F10） | 25 時間指定：602 オブジェクト・約 2.5MB、容量 OK、警告なし。探索窓は前後 1 単位（5 分）拡張 |
| RAW ZIP（F07/F15） | COMPLETED（約 23 秒）。603 エントリ（+manifest）、CRC OK、各エントリ SHA-256 が manifest と一致、`.sha256` 一致、工程 DISCOVERING→PREFLIGHT→DOWNLOADING→RECONCILING→PROCESSING→VERIFYING→COMPLETED |
| 統合出力（F07） | COMPLETED（約 22 秒）。273,107 → 271,942 レコード、解析エラー 0。アプリを使わない独立スクリプトで RAW ZIP から `start < E and end >= S` を再計算し、行のバイト列が完全一致・期間外 0・ヘッダー一致 |
| 実環境で見つけて修正 | ① 作業領域がキーを階層化し MAX_PATH 超過（`LongPathsEnabled=0` で全件失敗）→ `objects/<id>.obj`。② AssumeRole 拒否が UNKNOWN と表示 → ACCESS_DENIED を保持。いずれも回帰テスト追加（151 passed） |

## 機能要件

| ID | 状況 | 実装 | テスト |
|---|---|---|---|
| F01 起動・認証 | 🟡 | `providers/cli.py`, `providers/aws/auth.py`, `providers/azure/auth.py`, `ui/pages/auth.py` | test_aws_adapter（CLI検出/バージョン/引数検証）。実CLI・ブラウザログインは🔎 |
| F02 AWS切替 | 🟡 | `target_session`：別アカウントは `AssumedRoleSession`（12桁検証、AssumeRole、GetCallerIdentity照合、期限前更新）、同一アカウントは `DirectSession` | Stubber で AssumeRole/期限切れ/不一致/拒否コード、同一アカウント判定。実環境で同一アカウント接続を確認（2026-12-11）。🔎 別アカウント AssumeRole の実動作、CA継承 |
| F03 Azure切替 | 🟡 | `AzureCliCredential(tenant_id, subscription)` 明示、サブスク一覧、対象RG/保存RG分離 | fake で別サブスク拒否。🔎 実CLI・複数テナント |
| F04 自動保存先 | ✅/🔎 | `providers/aws/discovery.py`, `providers/azure/discovery.py` | 非対応出力先・未設定・別サブスク・カテゴリ無効を区別。🔎 実APIレスポンス |
| F05 手動保存先 | ✅/🔎 | `application/browse.py`, `discovery_service.manual_targets_from_store` | 削除済み対象のパス選択。🔎 VNetの実パス |
| F06 取得期間 | ✅ | `domain/timeutil.py` | test_timeutil（JST/UTC、年跨ぎ、前後1単位、[S,E)） |
| F07 出力方式 | ✅ | `processors/*`, `processors/rawzip.py`、任意の Excel 追加出力 `processors/excel.py`（2026-12-11） | test_processors, test_runner, test_excel_export（6種の展開・JST・プロトコル名・シート分割・文字数上限・列数上限・制御文字・数式文字列・キャンセル・容量不足）、test_ui。🔎 Excel の実データ（VPC 以外）・実機の Excel での表示確認 |
| F08 事前確認 | ✅ | `JobRunner.preflight`, `services/capacity.py`, `services/estimate.py`, jobs画面 | test_capacity_progress, test_runner |
| F09 容量判定 | ✅/🔎 | ボリューム別判定（st_dev）、実行中の再チェック、ENOSPC捕捉 | 同一/別ボリューム、開始前停止。🔎 Windowsのボリューム識別・ネットワークドライブ |
| F10 警告 | ✅ | `needs_warning`（≥10^9 B OR ≥1800 s）、承認ダイアログ | 境界値、拒否時キャンセル・取得なし |
| F11 ジョブ管理 | ✅ | `application/manager.py`（永続FIFO、同時1件）、並列上限 | FIFO順・同時1件・並列上限 |
| F12 進捗 | ✅ | `services/progress.py`、工程表示 | 再試行の二重計上なし、総量0は不定表示 |
| F13 再開 | ✅ | 失敗分のみ再取得、取得済みSHA-256検証、起動時回復 | pause/resume、改変検知、クラッシュ回復、認証切れ再開 |
| F14 停止 | ✅ | pause保持、cancelは作業領域のみ削除（マーカー確認） | キャンセル後再開不可、他ファイル保持 |
| F15 整合性 | ✅ | 条件付きDL、サイズ/SHA-256、再探索（有限1回）、manifest | ETag変化・追加・変化継続時に完了扱いしない |
| F16 ゼロ件 | ✅ | NO_OBJECTS / NO_RECORDS / FAILED を区別し manifest 出力 | test_runner |
| F17 出力名 | ✅ | 自動命名、検証、拡張子自動、上書き禁止・連番 | test_naming, test_runner |
| F18 履歴 | ✅ | SQLite、保持期間（0=無期限）、個別/一括削除（未完了・出力は保持） | test_storage, UI |
| F19 条件復元 | ✅ | 履歴→フォーム復元、期間は未入力状態 | test_ui |
| F20 設定 | ✅ | `storage/settings.py`（atomic write、秘密なし）、設定画面 | test_storage, test_ui |
| F21 UI | 🟡 | 左ナビ、日英、ライト/ダーク/OS追従（再起動不要） | test_i18n, test_ui。Windows で日英・テーマ・DPI 125/150% を目視済み。🔎 スクリーンリーダー |
| F22 通知 | 🟡 | QSystemTrayIcon 通知・トレイ格納・ツールチップ進捗 | 完了通知の表示を Windows で確認（Python から起動のため送信元は「Python」表示）。EXE（--demo）を UI Automation で操作し、実行中に閉じる→プロセス継続・ウィンドウ非表示（トレイ格納）→ジョブ完了・出力生成→再起動で既存ウィンドウ復帰→アイドル時に閉じると終了、を確認。🔎 EXE からの通知表示と送信元名（検証時は Python 起動でも通知が出ず、OS 側で通知が抑止されていたため判定不能）、トレイアイコンの表示（Win11 の折りたたみ領域内は UI Automation で見えない） |
| F23 起動制御 | ✅/🔎 | QLocalServer（ユーザー単位名）で多重起動禁止・既存画面復元 | test_ui（macOS）。🔎 Windows 実機 |
| F24 更新 | ✅/🔎 | GitHub Releases メタデータのみ、SemVer、プレリリース既定除外、失敗時起動継続 | test_diagnostics_update。参照先は `masayaWada/CloudLogPicker`（2026-12-10 設定、同日公開・v0.1.0 Release 作成）。版数は SemVer の `0.1.0`（`0.1.0.dev0` は SemVer として解釈できず更新通知が出ないため 0.1.0 で正式化） |
| F25 診断 | ✅ | allowlist 構造化イベント、マスキング、10MB×5、内容確認後 ZIP | test_diagnostics_update |

## テスト計画（docs/06）対応

| ID | 状況 | 備考 |
|---|---|---|
| T01–T03 | 🟡 | mock のみ。実CLI/実認証は Windows 実機で要実施 |
| T04 | ✅ | 別サブスク拒否（fake） |
| T05–T06 | 🟡 | 6種の発見ロジックを fake/Stubber で検証。実環境は AWS VPC（自動・手動）のみ確認済み（2026-12-11） |
| T07–T10 | ✅/🔎 | 合成 fixture。NSG v1/v2・VNet の実データ、AppGW/Front Door 派生SKU、Azure の JSON 形式（records か JSON Lines）は🔎 |
| T11–T25 | ✅ | 合成データ・mock |
| T26 | ✅ | キー欠損なし・言語/テーマ切替・表の全文表示（ツールチップ/列幅）・JST 表記を自動テスト。文字欠け・DPI は Windows で目視済み |
| T27 | 🟡 | 単一起動・トレイ格納と復帰は EXE で確認。完了通知の表示は Python 起動で確認済み、EXE からの通知表示は未確認 |
| T28 | ✅ | fetch を差し替えて新旧/同一/プレリリース/オフライン/不正URL |
| T29 | ✅ | DEBUG を含むマスキング・ZIP 内容 |
| T30 | 🟡 | CI（Windows Server）と Win11 x64 開発機でビルド・self-test 成功、開発機で GUI 起動と単一起動を確認。Python 未導入のクリーンな Win11 での起動、CLI 検出、画面の目視（DPI・文字欠け）は未確認 |
| T31 | 🟡 | ストリーミング・ページング・ZIP64 実装。数万 object・大容量の計測は未実施 |
| T32 | ✅ | 移行前バックアップ、失敗時ロールバック、新しいDBの拒否 |

## 未検証・未確定事項（validation tasks）

| ID | 内容 |
|---|---|
| V-WIN-EXE | EXE からの通知表示・送信元名、トレイアイコンの表示、クリーン環境での起動、SmartScreen・署名（CI ビルド、依存同梱、開発機での GUI 起動・単一起動・画面目視は確認済み） |
| V-PKG-LGPL | PySide6(LGPLv3) 配布条件の最終確認（one-folder で DLL 差替可能な形を設計案として採用） |
| V-AWS-REFRESH | botocore `_credentials` に DeferredRefreshableCredentials を設定する方式の実動作（private 属性利用） |
| V-AWS-LOGIN | `aws login` 資格情報を凍結アプリ内 boto3+CRT が読めるか、CA bundle/Proxy の継承 |
| V-AWS-CF-REGION | CloudFront WAF ログの S3 パス中のリージョン表記（R05 に記載なし。リージョンフォルダを探索して対応） |
| V-AWS-PARQUET-EXT | VPC Parquet のファイル拡張子（R03 は `.log.gz` 例のみ。内容の magic で判定して対応） |
| V-AZ-CLI | 凍結アプリからの `az`(.cmd) 起動、AzureCliCredential のタイムアウト、最小 CLI バージョン（2.60.0 は設計案） |
| V-AZ-VNET-PATH | VNet フローログの Blob パス（`flowLogResourceID=/...` の正確な階層）。手動モードは実パス探索で対応 |
| V-AZ-VNET-TS | VNet flowTuples の時刻単位（R09 の例から ms と推定） |
| V-AZ-JSON-FORMAT | リソースログ PT1H.json が `{"records":[...]}` か JSON Lines か（両方を自動判別して形式維持） |
| V-AZ-FD-CATEGORY | Front Door の WAF カテゴリ名・コンテナ名の実表記、classic と Standard/Premium |
| V-CAPACITY | 統合出力の展開倍率・安全余裕・初期速度の実測（現在は保守的な設計案値） |
| V-PERF | 数万オブジェクト・大容量・長時間の性能・メモリ |
| ICON | ICO/透過ロゴ未作成（承認ロゴは変更していない） |

## 次の作業

1. ~~Windows でのビルド・self-test・GUI 起動・`uv run pytest`~~（2026-12-10 完了。上記参照）
2. ~~画面の目視確認（日英・テーマ・DPI 125/150%）~~（2026-12-10 完了）。トレイ格納・復帰も EXE で確認済み。残り：EXE からの通知表示と送信元名（OS の通知が有効な状態で）、スクリーンリーダー。
3. 本人が許可した検証環境で `aws login` / `az login` → 6種の自動特定・手動選択・取得（T01–T10）。AWS VPC（テキスト形式）は 2026-12-11 に完了。残り：GUI/EXE での同手順、VPC Parquet・Hive、WAF、Azure 4 種、別アカウントへの AssumeRole。
4. 実測値で容量倍率・速度初期値を更新、V-* の結果を decision_log に記録。
