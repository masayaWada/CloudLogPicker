# 07 決定事項・未確定事項・参考資料

## 1. 会話で確定した方針（追跡用）

| 項目 | 採択結果 |
|---|---|
| 実行形態 | WindowsローカルEXE、Win11 x64のみ |
| ログ種別 | AWS VPC/WAF、Azure NSG/VNet/AppGW WAF/Front Door WAF |
| 認証 | aws login プロファイル、az login |
| AWS切替 | B：代表アカウントからAssumeRole |
| AWS番号 | C：12桁手入力 |
| ロール名 | B：環境設定から共通ロール名変更 |
| Azure範囲 | B：同一サブスク、別RGまで |
| 出力 | C：原本ZIP/統合の選択 |
| 期間 | 前後1回分追加取得、内部時刻で抽出（統合のみ） |
| 原本ZIP | A：無加工・バッファ含む |
| 統合形式 | A：元のデータ構造を維持 |
| Excel 出力（2026-12-11 追加） | 統合の追加出力として選択式・6種対象。時刻 JST 列／プロトコル名列／見出し固定とフィルタ／100万行でシート分割。数値列の型変換はしない |
| 複数要求 | B：FIFO、1ジョブ実行 |
| 容量 | 最初に総量を算出、ローカル格納可否、容量不足通知 |
| 失敗時 | C：成功済み保持、失敗ファイルのみ再取得 |
| 再起動 | C：ジョブとキュー復元 |
| 一時領域 | C：環境設定で指定 |
| 履歴保持 | C：期間変更可、無期限初期値 |
| 条件再利用 | B：履歴復元のみ、期間再入力 |
| manifest | B：詳細JSON |
| ログなし | B：専用ステータス、manifest出力 |
| バッファ | A：前後1回固定、設定変更不可 |
| 期間上限 | なし、容量と想定時間表示、1GB以上/30分以上警告 |
| 並列 | C：設定変更可、初期5の提案採択 |
| 配布更新 | B：新バージョン通知、個人Public GitHub Releases |
| ライセンス | A：MIT |
| 言語 | B：日本語・英語 |
| テーマ | D：ライト・ダーク・OS追従 |
| 通知 | C：Windows通知、トレイ |
| 起動 | A：多重起動禁止 |
| キャンセル | A：取得済み一時ファイル削除 |
| 命名 | C：自動命名初期値、手動変更可 |
| VPC手動範囲 | B：リージョンまで、VPC等の個別フィルタは将来 |
| AWS WAF | C：Web ACL選択・ログ出力設定読取。追加B：手動も対応 |
| VPC保存先 | C：自動・手動 |
| Azure保存先 | C：全種自動・手動 |
| 複数保存先 | A：1か所選択 |
| 料金 | A：料金機能・注意表示なし |
| クラウド | A：標準のみ |
| OS | A：Windows 11 x64 |
| 診断 | C：レベル変更・ローテーション・マスキング・ZIP出力 |
| 製品 | CloudLogPicker、ピンセットで必要ログを取り出すロゴ |

## 2. 設計案・PoC事項（ユーザー未確定の実装詳細）

以下は開発側で提案した値または今回の資料化に伴う具体化。要件を変えず実装時に検証・確定する。

| 項目 | 提案/確認事項 |
|---|---|
| 技術 | Python 3.12/PySide6/Boto3/Azure SDK/PyArrow/SQLite、PyInstaller第一候補 |
| 配布形態 | Qtライセンスと依存DLLの実機検証後に単体EXE/同梱配布決定 |
| 日時境界 | [開始,終了) とVPCの重複判定 |
| UI初期値 | 自動特定モード、出力は原本ZIP、トレイ挙動、通知ON |
| 並列範囲・再試行 | 1〜20、初期リトライ3回、バックオフ+jitter |
| 再探索 | 終了前に有限回実施（初期1回案）、変化継続時は未確定 |
| 容量見積 | 圧縮倍率、安全余裕、初回処理速度は実測で決定 |
| 単位 | 1GB=10^9 bytes、時間30分=1800秒とする案 |
| キュー | 停止/失敗中のジョブは次の待ちジョブに枠を譲る案 |
| 復旧 | バイト途中ではなくファイル単位で再取得、明示再開 |
| 統合 | 異なるschemaの混在は原本ZIPを案内、追加出力方法は別途検討 |
| 手動探索 | 削除済みリソースの過去パス選択、カスタム階層の対応可能範囲 |
| マニフェスト | ZIP自己hashは外部、統合時は衝突しない配置、schema version |
| 診断 | 10MB/5世代、構造化allowlist |
| 対応派生SKU | AppGW各バージョン、Front Door classic/Standard/Premium等の実データ検証 |
| 実環境 | 社内CA/Proxy、権限、SDK CRT、Windows通知・署名・SmartScreen |
| 公開 | GitHub owner名、copyright、コード署名、名称・商標の正式確認は未確定 |
| ロゴ | 承認された最新PNGを同梱。透過原版・正式ベクター・ICOは未作成 |

## 3. 技術参考資料（2026-12-07確認）

会話の決定事項とは区別し、実装の検証に使用する。下記は公式Web資料。仕様・ライブラリは変動し得るため、開発着手時にも再確認する。

| ID | 公式資料 |
|---|---|
| R01 | AWS CLI login: https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-sign-in.html |
| R02 | Boto3 credentials/CRT: https://docs.aws.amazon.com/boto3/latest/guide/credentials.html |
| R03 | VPC Flow Logs S3 path: https://docs.aws.amazon.com/vpc/latest/userguide/flow-logs-s3-path.html |
| R04 | VPC record fields and aggregation/delivery: https://docs.aws.amazon.com/vpc/latest/userguide/flow-log-records.html |
| R05 | AWS WAF S3 logging: https://docs.aws.amazon.com/waf/latest/developerguide/logging-s3.html |
| R06 | GetLoggingConfiguration: https://docs.aws.amazon.com/waf/latest/APIReference/API_GetLoggingConfiguration.html |
| R07 | DescribeFlowLogs: https://docs.aws.amazon.com/AWSEC2/latest/APIReference/API_DescribeFlowLogs.html |
| R08 | NSG flow logs/retirement: https://learn.microsoft.com/en-us/azure/network-watcher/nsg-flow-logs-overview |
| R09 | VNet flow logs format: https://learn.microsoft.com/en-us/azure/network-watcher/vnet-flow-logs-overview |
| R10 | VNet flow logs storage management: https://learn.microsoft.com/en-us/azure/network-watcher/vnet-flow-logs-manage |
| R11 | Azure resource logs storage path: https://learn.microsoft.com/en-us/azure/azure-monitor/platform/resource-logs |
| R12 | Diagnostic settings: https://learn.microsoft.com/en-us/azure/azure-monitor/platform/diagnostic-settings |
| R13 | App Gateway WAF logs: https://learn.microsoft.com/en-us/azure/web-application-firewall/ag/web-application-firewall-logs |
| R14 | Front Door WAF logs: https://learn.microsoft.com/en-us/azure/web-application-firewall/afds/waf-front-door-monitor |
| R15 | AzureCliCredential: https://learn.microsoft.com/python/api/azure-identity/azure.identity.azureclicredential?view=azure-python |
| R16 | Front Door monitoring reference: https://learn.microsoft.com/en-us/azure/frontdoor/monitor-front-door-reference |

追加で開発時に確認する公式資料：Qt/PySide6の配布ライセンス、PyInstaller、GitHub Releases API、AWS STS AssumeRole、S3条件付き取得、Azure BlobのETag条件・RBAC、Windows通知・コード署名。上記未検証の項目は動作保証ではない。
