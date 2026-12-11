# 実装判断ログ（Decision log）

確定要件（docs/01, 07）を変更していない。以下は設計案の具体化・実装上の選択。

| 日付 | 判断 | 理由・出典 |
|---|---|---|
| 2026-12-07 | Python 3.12 + PySide6-Essentials 6.12 + uv（`uv.lock` で固定） | docs/02 の設計案。Essentials で WebEngine 等の不要モジュールを除外し配布サイズとライセンス面を縮小 |
| 2026-12-07 | `azure-mgmt-monitor>=6,<7` に固定 | 7.0.0 で `diagnostic_settings` 操作が存在しないことを実際に import して確認。WAF の診断設定参照に必要 |
| 2026-12-07 | `azure-mgmt-resource-subscriptions` を追加 | azure-mgmt-resource 26 では SubscriptionClient が分離（import で確認） |
| 2026-12-07 | パス形式（VPC/WAF/NSG/リソースログ） | R03, R05, R08, R11 を 2026-12-07 に確認。VPC ファイル名 `<acct>_vpcflowlogs_<region>_<flid>_YYYYMMDDTHHmmZ_<hash>`、WAF `AWSLogs/<acct>/WAFLogs/<Region>/<acl>/YYYY/MM/dd/HH/mm/`、Azure `.../y=/m=/d=/h=/m=00/[macAddress=]/PT1H.json` |
| 2026-12-07 | 期間内判定はファイル名時刻（AWS）/パス時刻（Azure）で探索単位を判定し LastModified は使わない | docs/03 §2, §7 |
| 2026-12-07 | VNet tuple は ms、NSG tuple は秒として検証（桁で単位不一致を検出し隔離） | R09 例 `1663146003599`（13桁）、R08 例 `1487282421`（10桁）からの推定。V-AZ-VNET-TS |
| 2026-12-07 | Azure JSON は records オブジェクト/JSON Lines を自動判別し入力形式のまま出力。混在は統合停止 | R11 の記述が両義的（"JSON object with records" と 1行1イベントの例）。V-AZ-JSON-FORMAT |
| 2026-12-07 | WAF JSONL・VPC TXT・JSON Lines は採用行を元のバイト列のまま出力。records 形式は ijson で Decimal を保持し数値表記を変えずに再直列化 | 「値を変換しない」要件。records 形式では空白・改行のみ変わる（値・キー順は保持）。重複キーは保持できない（既知制約） |
| 2026-12-07 | 抽出後に空になった NSG rule/MAC・VNet flow/flowGroup は除去、レコード自体も除去 | docs/03 §5「抽出後空の枝を除く処理は構造保持に必要な範囲」 |
| 2026-12-07 | VPC 時刻が `-` 等で解析不能な行（NODATA/SKIPDATA 含む）は隔離ファイルへ、ジョブは PARSE_ERROR | 「解析できないデータを黙って捨てない」「正常完了扱いにしない」 |
| 2026-12-07 | 再探索は 1 回（`MAX_RECONCILE_ROUNDS=1`）。超えて変化が続けば PARTIAL_FAILED(SOURCE_STILL_CHANGING) | docs/07 設計案（初期1回） |
| 2026-12-07 | 取得中の ETag 変化は失敗扱いせず CHANGED とし再探索で再取得。未取得が残れば出力しない | F15、無言の欠落防止 |
| 2026-12-07 | 停止/失敗/承認待ちジョブは実行枠を解放、再開はキュー末尾へ。承認後はキュー位置を維持 | docs/07 キュー設計案 |
| 2026-12-07 | 容量：同一ボリュームは W+O+T+M、別ボリュームは個別。ボリュームは `st_dev` で識別。統合の展開倍率は保守的値（AWS gzip 12倍、Azure 1.2倍）で「不確実」表示 | docs/02 §5。V-CAPACITY |
| 2026-12-07 | 推定時間の初期値 10 MB/s・30 MB/s 処理、実測サンプル（performance_samples）で更新、低信頼表示 | docs/02 §5 |
| 2026-12-07 | RAW ZIP：既圧縮（.gz/.parquet）は STORED、その他 DEFLATED、ZIP64 強制。Windows 禁止文字・予約名を含む key は %XX エンコードし manifest に対応表を記録 | docs/02 §6, docs/05 §3 |
| 2026-12-07 | 出力は一時名→`os.link`(POSIX)/`os.rename`(Windows) で上書きせず確定 | 上書き禁止要件 |
| 2026-12-07 | AssumeRole は botocore `DeferredRefreshableCredentials` を Session に設定（DurationSeconds=3600） | Context7 で botocore の RefreshableCredentials 仕様を確認。private 属性利用のため V-AWS-REFRESH |
| 2026-12-07 | CLI 実行は絶対パスの PATH エントリのみ探索、引数は許可文字のみ（az.cmd のバッチ引数注入対策）、shell 不使用 | docs/05 §2 |
| 2026-12-07 | 単一起動は QLocalServer（ユーザー名ハッシュ＋UserAccessOption） | F23 |
| 2026-12-07 | 配布は PyInstaller one-folder（単一EXEにしない） | Qt LGPL の DLL 差替要件を満たしやすい形を優先。V-PKG-LGPL |
| 2026-12-07 | 更新確認は `GITHUB_REPO=None`（無効）を既定。owner 確定後に設定 | owner 未確定（docs/07） |
| 2026-12-07 | `--demo` モードは合成データの MemoryObjectStore を使い、画面上部に常時 DEMO 表示。DB も別ファイル | 「無印の mock 成功を本番に出さない」 |
| 2026-12-07 | GitHub Actions は commit SHA で固定（checkout v7.0.1、setup-uv v10.4.2、upload-artifact v7.0.2） | docs/05 §6 Actions 固定。`gh api` で SHA を取得 |
| 2026-12-10 | ビルドスクリプトは self-test を `Start-Process`＋`WaitForExit(120000)` で待ち、各 native コマンドの終了コードを検査。self-test は例外を外に出さず JSON＋exit 1 | windowed EXE は `&` で待たれず、未捕捉例外ではブートローダーのダイアログで停止する（Win11 開発機で再現） |
| 2026-12-10 | 一覧表は列幅を内容に合わせ（最大 360px、最終列は伸縮）、全セルに全文ツールチップ。履歴の終了日時は JST 表示 | 期間・ログ種別が省略され全文を確認できなかった。他画面の JST 表記と統一（Windows 目視で発見） |
| 2026-12-10 | サイドバーと表の選択表示をスタイルシートで統一（フォーカス枠・Windows 11 の選択インジケーターを無効化） | 文字が枠に接する・セルごとに縦線が出る見た目の不整合 |
| 2026-12-10 | 著作権者名は "Wada Masaya"、更新確認の参照先は `masayaWada/CloudLogPicker` | ユーザー決定（著作権者名）。参照先は git リモートと一致。リポジトリは現在非公開のため、公開・Release 作成までは確認失敗の表示になる（起動は継続） |
| 2026-12-11 | 決定 B の拡張：`aws login` の資格情報の GetCallerIdentity が対象アカウントと一致する場合は AssumeRole せずにそのセッションを使う（`DirectSession`、アカウント照合は継続。ロール名の設定は従来どおり必須） | ユーザー決定（2026-12-11）。実環境で `aws login` 自体が対象アカウントの対象ロールになる構成があり、同一ロールへの AssumeRole は信頼ポリシーで拒否された（AccessDenied）。資格情報は CLI プロファイルのみ（botocore が更新）で、独自保存しない |
| 2026-12-11 | 作業領域のオブジェクト保存先を `objects/<object_id>.obj`（キー非依存の固定長）に変更 | キーをそのまま階層化していたため Windows MAX_PATH(260) を超え `FileNotFoundError`（`LongPathsEnabled=0` の Win11 Enterprise で再現）。ZIP エントリ名・manifest はキー、形式判定は内容で行うため出力は不変。信頼できないキーがローカルパスに入らなくなる |
| 2026-12-11 | `map_aws_error` は既に変換済みの `CloudLogPickerError` をそのまま返す | AssumeRole 拒否（ACCESS_DENIED）が後続 API 呼び出し経由で再変換され UNKNOWN になっていた（実環境で発見） |
| 2026-12-11 | ログイン用 CLI（`aws login`/`az login`）は stdin/stdout/stderr を切り離し `CREATE_NO_WINDOW` で起動 | コンソールのない GUI（pythonw・windowed EXE）では継承した標準ハンドルが無効で、`aws` は出力時に終了コード 120 で終了しログイン失敗と表示された（実機で再現）。ブラウザは CLI 自身が開く。制約：ブラウザが開かない環境ではログイン URL を画面に出せない |
| 2026-12-11 | GUI の AWS ログインは既存ログインセッションの上書き確認に常に `y` を答える（stdin に `y` を書いて閉じる） | ユーザー決定（2026-12-11）。`aws login` はブラウザ認証後に「既存セッションを上書きするか (y/n)」を尋ね、stdin が無いと EOF で終了コード 255 になった。別アカウントのセッションは取得時の GetCallerIdentity 照合で検出 |
| 2026-12-11 | 期間抽出統合に任意の Excel（.xlsx）追加出力（6種）。統合出力を読み直して作る別ファイルで、統合出力は不変・正本 | ユーザー決定（2026-12-11、承認済み要件 §4/§5 の例外として明記）。整形は時刻 `*_jst` 列（Excel 日時、JST）、`protocol_name` 列、見出し固定＋オートフィルタのみ。数値列の型変換は選ばれなかったため元の文字列のまま（Parquet は元の型） |
| 2026-12-11 | XlsxWriter（BSD-2-Clause）を `constant_memory` で使用、テスト読取用に openpyxl（MIT）を dev 依存に追加 | 書込み専用でストリーミング可能。`write_string` で数式解釈を防止。実測 27 万行 VPC：xlsx 0.78 倍、一時領域ピーク 15.8 倍、約 5,700 行/秒 → 容量見積もりに一時 16 倍（作業領域）・xlsx 1.0 倍（出力先）、時間見積もりに 0.6MB/s を追加。Context7 は接続不可のため、インストール済みソースで API を確認 |
| 2026-12-11 | フロー tuple の列名・順序は Microsoft Learn（R08 NSG v1/v2、R09 VNet v2/v5）に従う。NSG の T/U と IANA 番号をプロトコル名に変換、不明は空欄 | 2026-12-11 に公式ページで確認。VNet の時刻単位は既存の V-AZ-VNET-TS（ms 推定）を踏襲 |
| 2026-12-11 | 新工程 `EXPORTING`（PROCESSING→EXPORTING→VERIFYING）。Excel 作成失敗時は統合出力を残し COMPLETED＋`EXCEL_EXPORT_FAILED` を表示・manifest に記録。キャンセル・容量不足は従来どおり停止 | 工程別の進捗表示要件、失敗を見える形で残す方針。ZIP64 は Excel 互換性未確認のため既定で無効（1 シート 100 万行で VPC は 4GB 未満の見込み、超過時は失敗として表示） |
| 2026-12-11 | ログイン用 CLI の stdin は NUL ではなく即時クローズのパイプにする。`az login` は子プロセスのみ環境変数 `AZURE_CORE_LOGIN_EXPERIENCE_V2=off` でサブスクリプション選択を無効化（ユーザーの az 設定は変更しない） | 実機で再現：Windows の NUL は `isatty()` が真になり、az 2.64 がサインイン成功後に「Select a subscription and tenant」を表示して EOFError（終了コード 1）→ GUI はログイン失敗と表示。サブスクリプションはアプリ側で明示選択するため CLI の選択は不要 |
| 2026-12-11 | 作業領域の削除は読み取り専用属性を外して 1 回だけ再試行（属性変更はジョブ作業領域の内側のみ）。失敗は `WORKSPACE_DELETE_FAILED` として表示。待機中ジョブのキャンセルは失敗時に状態を変えず再試行可能、実行中のキャンセル・完了後の後片付けは結果を変えず残置を記録。GUI のジョブ操作で想定外の例外は UNKNOWN として表示 | 実機で再現：OneDrive 配下の作業領域フォルダに読み取り専用属性が付き `shutil.rmtree` が PermissionError、GUI はドメイン例外以外を捕捉せず、pythonw では何も表示されずキャンセルが効かなかった（黙った失敗の禁止） |
| 2026-12-11 | `AzureCliCredential` にはテナントとサブスクリプションの一方だけを渡す（テナント指定を優先。サブスクリプションは各管理クライアントに渡す）。検索エラーは候補一覧にも表示 | 実機で再現：az 2.64 は `get-access-token` に `--tenant` と `--subscription` の同時指定を拒否し、GUI（サブスクリプションのテナントを固定）からの Azure 操作がすべて AUTH_REQUIRED になった。エラーはページ下部にのみ表示され、候補一覧が空のため「該当なし」に見えた |
