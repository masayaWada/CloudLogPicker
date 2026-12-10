# 03 クラウド接続・ログ取得仕様

## 1. AWS認証

起動時にAWS CLI v2の存在・バージョン確認（`aws login` は2.32.0以上）。`aws configure list-profiles` 等からプロファイルを表示。既存セッションで接続確認し、必要時に `aws login --profile <profile>` をGUIから起動。Boto3は1.41.0以上かつCRT付き（公式資料R01/R02）。代表セッションを `boto3.Session(profile_name=...)` で取得し、STSで本人確認。対象番号12桁・環境設定の共通ロール名から `arn:aws:iam::<account>:role/<role>` を組み立てAssumeRole。`GetCallerIdentity.Account` が指定番号と一致しなければ停止。

一時資格情報はメモリのみ。期限前に再AssumeRole（ロールチェーンは最大1時間の場合があるので3600秒を超える要求を前提にしない）。更新を排他制御し、失敗時は再ログイン待ち。明示的なセッションとクライアントを利用し、ジョブごとに固定された接続先を用いる。プロファイルのCA bundle、プロキシ・リージョンを切替先セッションにも明示的に適用できることをPoCで検証する。検証無効化禁止。

## 2. AWS VPC Flow Logs

自動：リージョン選択→`DescribeFlowLogs`（ページング）→フローログID、ResourceId、LogDestinationType、LogDestination、LogFormat、MaxAggregationInterval、DestinationOptionsを表示。S3のみ対象。設定されたS3 ARNと任意prefixから探索範囲を作り、アカウント、リージョン、フローログIDを照合。手動：アカウント→ListBuckets→バケット→任意Prefix→リージョン（全も可）。標準階層からVPC Flow Logsだけを識別する。

標準階層例（R03、正確なパターンは公式仕様とfixtureで確認）：

- `<prefix>/AWSLogs/<account>/vpcflowlogs/<region>/YYYY/MM/DD/[HH/]...`
- Hive互換：`<prefix>/AWSLogs/aws-account-id=<account>/aws-service=vpcflowlogs/aws-region=<region>/year=YYYY/month=MM/day=DD/[hour=HH/]...`
- 5分単位のファイル名（フローログIDを含む）。TXT gzip / Parquet。日単位・時間単位パーティションの両方を考慮。ファイル時刻とLastModifiedを混同しない。

自動モードは選択したフローログIDを優先。手動モードではVPC/サブネット/ENIをログ内部で絞らない。カスタムLogFormatにstart/endが無い場合、原本ZIPは取得可能、統合は解析不能として明示。複数の異なる列構成・ファイル形式を1ファイルに強引に変換しない。設計案：統合前に互換性を判定し、異なるスキーマが混在する場合は統合を停止し原本ZIPを案内（スキーマ別出力は別途承認）。

## 3. AWS WAF Logs

自動：RegionalまたはCloudFrontを選択→リージョン→`ListWebACLs`（ページング）→ACL選択→`GetLoggingConfiguration(ResourceArn=...)`→LogDestinationConfigsからS3 ARNとprefixを解決。CloudFrontはWAFv2 APIの `Scope=CLOUDFRONT` / `us-east-1`。Regionalは対象リージョン。ログフィルター/マスキング設定を参照できる場合は表示（設定変更しない）。CloudWatch Logs、Firehoseは対象外。未設定、参照権限不足、非対応出力先を区別。手動：S3バケット・任意Prefix・リージョン・Web ACLの識別（可能な範囲で保存パスから選択、APIが利用できなくても手動選択できる設計）。旧保存先を取得できるが、曖昧なACLを勝手に選ばない。

標準例：`<prefix>/AWSLogs/<account>/WAFLogs/<region>/<web-acl-name>/YYYY/MM/DD/HH/mm/<file>.log.gz`。CloudFrontの実際の保存リージョン表現はR05およびfixtureを参照。5分単位で探索。統合はJSON Lines、各行の `timestamp` epoch msで期間抽出。未知のフィールド・配列を保持。選択ACLの識別をパスで確認し、必要に応じ `webaclId` を検証する（分析フィルタは追加しない）。

## 4. Azure認証・共通処理

`az login` をGUIから起動。`AzureCliCredential` を明示使用し、DefaultAzureCredentialによる暗黙の別資格情報へのフォールバックを避ける。利用可能なサブスクリプションとテナントを取得、対象のtenant/subscriptionを固定。SDKによるトークン取得時に対象テナント/サブスクリプションを明示し、選択をアプリ外の既定サブスクリプション状態に依存させない。BlobServiceClientへEntra認証を渡す。接続文字列、アカウントキー、SAS取得は不要。

リソースRGと保存RGは別々に選択可能。対象/ストレージのサブスクリプションが異なれば拒否する（Azure仕様では可能な構成もあるが本ツールは対象外）。複数候補は1つ選ぶ。ARMのリソースID比較は大文字小文字を正規化する一方、Blobの実名は変更しない。

## 5. Azure NSG / VNet Flow Logs

自動：Network Watcher配下の flow log リソースを列挙し、targetResourceIdで対象NSG/VNet等と対応付け、storageIdを取得。Network WatcherのRGが対象RGと異なる場合も同一サブスクリプションで探索。手動：ストレージアカウント＋対象NSG/VNetまたはフローログ設定を選択。削除済み設定の過去ログ取得のため、Blobパスから識別子を選択できるフォールバックを設計案とする。必要な場合に限りIDの明示入力を検討し、不明な対象を一括混入させない。

| 種別 | コンテナ・識別軸 |
|---|---|
| NSG | `insights-logs-networksecuritygroupflowevent`、NSGのresourceId、日時、MAC、PT1H.json |
| VNet | `insights-logs-flowlogflowevent`、flow log resourceId、日時、MAC、PT1H.json |

パスの厳密な表記はR08〜R10に基づく。VNetの対象がVNet/サブネット/NICの場合、UIではフローログ設定と対象IDを明示し混同しない。時間単位の候補を列挙して、その配下の全MACを取得。NSGは旧ログの取得に対応し、2027-09-30廃止予定（公式R08）。VNetに移行した環境にも対応する。

統合：各PT1H.json のトップレベル `records` を処理し、ネストされた `flowTuples` 文字列の第1要素（epoch秒、対象schemaで検証）で抽出。元の外側のrecord、ルール、MAC等の関連情報と未知フィールドを維持し、選択対象のtupleのみ残す。抽出後空の枝を除く処理は構造保持に必要な範囲で行い、外側のtimeや通信量を書き換えない。VNetとNSGのネスト構造・バージョンの違いを別adapterで扱う。レコード数の単位はmanifestに `flow_tuple` と明示する。

## 6. Azure WAF Logs

自動：Application Gateway / Front Doorリソースを選択し、Azure Monitor diagnostic settingsを読み取り、対象カテゴリが有効か（カテゴリグループを含む）を確認。storageAccountIdから保存先を解決。Front Door Standard/Premium（Microsoft.Cdn/profiles）とclassic（Microsoft.Network/frontDoors）は別resource typeとして扱い、旧形式の実データ検証を実施。手動：保存RG・ストレージ・対象リソースを選択。1ジョブ1ストレージ。診断設定がLog Analyticsのみの場合は対象外。

| 種別 | カテゴリ（API応答で表記確認） |
|---|---|
| App Gateway | ApplicationGatewayFirewallLog |
| Front Door | FrontDoorWebApplicationFirewallLog（大文字小文字の差異を考慮） |

標準パス：`insights-logs-<lowercase-category>/resourceId=/SUBSCRIPTIONS/.../RESOURCEGROUPS/.../PROVIDERS/.../y=YYYY/m=MM/d=DD/h=HH/m=00/PT1H.json`。対象resourceIdを照合し時間単位で探索。統合はJSONの`records`を維持、`time`のISO 8601で抽出。未知のフィールドを保持。実際のカテゴリ・プロバイダー・Blob形式差異は公式資料とfixtureで検証。

## 7. 共通期間仕様

画面JST固定、内部UTC、開始含む・終了含まない [S,E) を設計案とする。探索は Sを保存単位でfloor、Eをceilして前後1単位を追加。AWSは5分、Azureは1時間。例：10:00〜11:00 JSTのAzure探索は09:00〜12:00。AWSは09:55〜11:05。バッファは変更不可。S3のパーティションが日単位でもファイル名の時刻で候補を判定し、配信時刻では判定しない。

- 点時刻：`S <= t < E`。
- VPC区間：`start < E and end >= S`（endは最後のパケット時刻として扱う設計案）。集約値を切断・按分しない。`NODATA`/`SKIPDATA`等で時刻がある場合も保存、欠損は解析不能として扱い警告を出す。
- 原本ZIPは期間抽出なし、探索範囲のファイル全体を格納する。統合のみ期間抽出。未解析レコードは別の隔離ファイルに残して解析エラーとして表示し、正常完了扱いにしない。
- 取得終了時再探索と条件付きDL（S3 IfMatch/VersionId、Blob ETag条件等）で変更を検出する。ETagは必ずしもMD5ではない。遅延配信、無効設定、保持期限切れ、WAFのフィルター、クラウド側欠損、過去設定変更は完全に補えない。特にVPCの5分配信単位と最大10分集約間隔/配信遅延は別概念。追加探索単位を固定する確定要件は維持し、限界を表示する。
