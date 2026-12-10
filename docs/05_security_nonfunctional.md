# 05 セキュリティ・非機能・配布設計

## 1. 権限設計

原則クラウドに対する読み取り専用。既存ログの作成、設定変更、削除、復号鍵設定変更は行わない。

| AWS操作 | IAM action例 |
|---|---|
| 代表→対象 | sts:AssumeRole（対象roleに限定）、信頼ポリシー |
| 接続確認 | sts:GetCallerIdentity |
| バケット選択/リージョン | s3:ListAllMyBuckets、s3:GetBucketLocation |
| Prefix・一覧 | s3:ListBucket（対象prefixに限定可能） |
| 取得 | s3:GetObject、バージョン指定時s3:GetObjectVersion |
| SSE-KMS | kms:Decrypt（必要な鍵のみ、key policyも確認） |
| VPC自動特定 | ec2:DescribeFlowLogs（リージョン候補取得は必要に応じec2:DescribeRegions） |
| WAF自動特定 | wafv2:ListWebACLs、wafv2:GetLoggingConfiguration |

Azureは管理プレーンの参照（Reader相当または必要resource read actions）とデータプレーン `Storage Blob Data Reader` 相当を別途必要とする。リソース一覧、Network Watcher flow logs、diagnostic settings、storage accounts の read を対象範囲に付与。管理プレーンReaderだけではBlobを読めない。条件付きアクセス、ネットワーク制限、KMS、S3 bucket policy、クロスアカウント保存先の制限を明示。上記は必要権限の目安であり、そのまま全権限を付与するポリシーではない。実際の最小権限はPoCで確定。

## 2. 認証・通信

既存CLIセッション再利用。アプリが独自に秘密鍵・トークン・SASを保存しない（CLI自身の標準キャッシュは別管理）。SDKセッションはメモリ上。shellインジェクション防止のため引数配列、Windows CLI起動の安全な実装、実行ファイルの信頼できるパス、プロファイル名の妥当性検証を行う。CLI出力全文を診断へ記録しない。TLS検証を無効化しない。AWS CA Bundle、Azure SDK/CLIの社内CA、HTTPSプロキシをPoCで確認。プライベートエンドポイントへの到達性は利用PC側に依存。

## 3. ローカルデータ保護

設定・SQLite・一時ログはユーザープロファイルまたはユーザー指定先に保存。ユーザー権限で実行、管理者権限不要を目標。ログ本体に個人情報、IP、認証ヘッダ等が含まれ得る。保存先ACL/BitLocker等は利用環境で管理し、アプリは独自暗号化を初期必須とはしない（設計案）。通常のファイル削除は安全消去を保証しない。ジョブ専用フォルダ以外を削除しない。パストラバーサル、Windows予約名、ZIP内の危険なentry、symlink/reparse point、名前衝突を防止。ZIP64に対応し大容量ファイルを扱う。クラウド由来のパスは無条件にローカルパスへ連結しない。

## 4. 診断・外部送信

ログレベル DEBUG/INFO/WARNING/ERROR/CRITICAL、初期INFO、推奨10MB/5世代ローテーション。診断ログはallowlistベースの構造化イベントを優先。SDK HTTP body、CLI生出力、例外全文はそのまま記録しない。DEBUGでもキー/トークン、アカウント/サブスクID、リソース/バケット名、内部URL/IP/パス/社内ネットワーク、取得ログ内容を出力しない。stack traceやファイルパスの情報もマスキング。診断ZIPはアプリ版、OS/依存版、エラーコード、匿名化したイベント等を対象とし、SQLite・設定・取得manifest・原本は含めない。内容確認してから手動出力。自動送信なし。

GitHub更新確認のみ公開リリースメタデータを取得する。アプリから認証情報・取得履歴・ログ・設定をGitHubへ送らない。ユーザーのクラウドへのアクセスに必要な通信は通常の処理として実行。更新チェック失敗で本体起動を阻害しない。診断情報を公開Issueへ貼る際の確認をREADMEに記載する。

## 5. 信頼性・性能

- 1ジョブずつ、内部並列数設定、bounded queue、streaming、ページング。GUI応答を維持。
- ファイル単位チェックポイント。タイムアウト、指数バックオフ+jitter、429/5xx/一時的接続失敗のリトライ。恒久的403等は無制限リトライせず原因表示。期限切れは再認証待ち。
- オブジェクトのバージョン/ETagを照合、ローカルSHA-256とサイズ確認。manifestを利用した追跡は可能だが、改ざん防止・署名済み監査証跡ではない。
- ディスク容量不足・破損・異常終了を扱う。最終成果物は一時名から確定、キャンセル時は未確定成果物のみ削除。DB移行失敗はバックアップから回復可能にする。
- 定量性能・対応最大ファイル件数は実機PoCで測定し、初期リリースの受入値を決める。期間の固定上限は設定しない。

## 6. GitHub公開・更新・ライセンス

Publicリポジトリ CloudLogPicker、MIT License（著作権者名と年は本人が確定）。GitHub ActionsでWindows x64のlint/typecheck/unit/integration(mock)/build/smokeを実施。タグ `vX.Y.Z` でReleaseを作成。EXEまたは必要な同梱物、SHA-256、リリースノート、ライセンス/第三者NOTICEを公開。署名の有無を明示し、Windows SmartScreenの検証が必要（署名方式は未確定）。バージョン情報をEXE/アプリで統一。GitHub REST APIのlatest releaseを起動時と手動で確認し、SemVerで比較。非同期、タイムアウト、失敗時通常起動。プレリリースは既定で除外する設計案。更新リンクを表示し手動更新、強制更新・自動実行なし。

PySide6のLGPL/GPL/商用等の条件と使用モジュールを確認。MITの自作コードライセンスと依存ライブラリのライセンスは別。単一EXEでLGPLの要件を満たせない場合は配布形態を変更し、必要な情報・再リンク/置換等の要件を満たす。実際の配布条件は確認してから確定する。依存リストとSBOMの生成を推奨。CIの権限最小化、Actionsの固定、secret scanning、依存監査を行う。

一般公開前に実データ/会社名・アカウント情報・社内設定を除外。テストは合成データのみ。利用者のCLIプロファイル・ロール名はコードに埋め込まない。`.gitignore` に作業領域、設定、DB、診断ログ、認証データ、取得ファイル、ビルド出力を設定。会社での利用・個人開発成果物の公開は勤務先のソフトウェア利用規定、知財規定等の確認が前提。
