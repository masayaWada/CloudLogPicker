# CloudLogPicker

**必要なクラウドログを、迷わず、正確に。** — [English README](README.en.md)

![CloudLogPicker logo](assets/cloudlogpicker-logo.png)

CloudLogPicker は、AWS S3・Azure Blob Storage に保存済みの WAF/ネットワークフローログを、正しい対象と期間で
取得する Windows 11 (x64) 向けローカルデスクトップアプリです。ログ分析ツール・収集基盤・Webサービスではありません。

> **状態：初期リリース（0.1.0）。** Windows 11 実機での起動・画面・デモジョブは確認済みですが、実クラウド環境（AWS/Azure）での検証は未実施です。
> 配布物は [Releases](https://github.com/masayaWada/CloudLogPicker/releases) から入手できます。
> 実装済み・テスト済み・未検証の範囲は [docs/implementation_status.md](docs/implementation_status.md) を参照してください。

## 対象ログ

| ID | ログ | 保存先 |
|---|---|---|
| L01 | AWS VPC Flow Logs（テキスト / Parquet） | S3 |
| L02 | AWS WAF ログ（Regional / CloudFront） | S3 |
| L03 | Azure NSG フローログ | Blob Storage |
| L04 | Azure VNet フローログ | Blob Storage |
| L05 | Azure Application Gateway WAF ログ | Blob Storage |
| L06 | Azure Front Door WAF ログ | Blob Storage |

## 主な動作

- **認証**：AWS CLI `aws login` のプロファイルから、12桁の対象アカウントへ STS AssumeRole（共通ロール名は環境設定）。ログインした資格情報がすでに対象アカウントのものなら、AssumeRole せずそのまま使います（アカウント番号は照合）。
  Azure は `az login` と明示的な `AzureCliCredential`。アプリは認証情報・キー・トークン・SAS を保存しません。
- **保存先**：現在のログ出力設定からの自動特定、または手動選択（過去・削除済み設定のパスにも対応）。1ジョブ1保存先。
- **期間**：JST 入力・内部 UTC・`[開始, 終了)`。前後各1保存単位（AWS 5分 / Azure 1時間）を固定で追加探索します。
- **出力**：
  - *原本ZIP*：取得したバイト列を無加工・階層維持で格納（前後バッファ含む）。`manifest.json` を同梱し、ZIP 自体の
    SHA-256 は外部 `.sha256` に記録。
  - *期間抽出統合*：元の形式・構造を維持し期間内レコードのみ抽出（VPC TXT/Parquet、WAF JSON Lines、Azure JSON）。
    解析できないデータは隔離ファイルに残し、黙って捨てません。
  - *Excel（.xlsx）も出力する*（期間抽出統合のみ・任意）：統合出力に加えて表示用の Excel を作成します。
    元の値は残したまま、時刻に日本時間の `*_jst` 列、プロトコル番号に `protocol_name` 列を追加し、見出し固定と
    フィルタを設定。入れ子は `a.b` 列に展開、配列は JSON 文字列で 1 セル。100万行ごとにシートを分割します。
    正本は統合出力ファイルです（セルの文字数上限 32,767 を超えた値は切り詰めて件数を `info` シートと manifest に記録）。
    作成中は作業領域に統合出力の約16倍の一時領域が必要です（事前確認の必要容量に含みます）。
- **事前確認**：件数・総バイト・ボリューム別の必要容量と空き・推定時間を表示。容量不足は取得禁止。
  **1GB以上 または 30分以上** は確認ダイアログで承認が必要。
- **ジョブ**：永続 FIFO、同時実行1件、並列DL数設定（初期5）、バイト基準進捗、バックオフ付き再試行、一時停止/再開、
  失敗ファイルのみ再取得、再起動後の復元。明示キャンセルはジョブ作業領域のみ削除。
- **整合性**：一覧と取得結果の照合、ETag/バージョン条件付き取得、SHA-256、完了前の再探索、詳細 manifest。

**制約**：配信遅延・保存期間・出力フィルター・未記録通信などにより、クラウド側ログの完全性は保証できません。
SHA-256 は取得したバイト列の識別であり、改ざん防止の証跡ではありません。分析・CSV変換・任意フィールド絞り込み・
料金機能・テレメトリ・自動更新はありません。

## 必要な権限（目安）

AWS：`sts:AssumeRole`、`sts:GetCallerIdentity`、`s3:ListAllMyBuckets`、`s3:GetBucketLocation`、`s3:ListBucket`、
`s3:GetObject`（必要に応じ `s3:GetObjectVersion`、`kms:Decrypt`）、`ec2:DescribeFlowLogs`、`ec2:DescribeRegions`、
`wafv2:ListWebACLs`、`wafv2:GetLoggingConfiguration`。
Azure：管理プレーンの参照（Reader 相当）**と** データプレーンの `Storage Blob Data Reader`。
いずれも目安であり、そのまま付与するポリシーではありません。

## 開発

[uv](https://docs.astral.sh/uv/) と Python 3.12 が必要です。

```sh
uv sync
QT_QPA_PLATFORM=offscreen uv run pytest      # 単体・mock結合・オフスクリーンUIテスト
uv run ruff check src tests tools && uv run mypy
uv run python -m cloudlogpicker --demo        # 合成データで GUI を起動（DEMO 表示あり）
uv run python -m cloudlogpicker --self-test   # 依存ライブラリの起動確認（GUIなし）
```

Windows 向けビルド（one-folder、`packaging/` 参照）：`./packaging/build_windows.ps1`

テストは合成データのみを使用します。実クラウドのテストは CI で実行しません。

## プライバシーと診断情報

利用するクラウド API と（任意の）GitHub リリース情報の確認以外に通信しません。診断ログは許可リスト方式でマスキングされ、
診断 ZIP は内容を確認したうえで手動保存します。**公開 Issue に添付する前に内容を再確認してください。**

## ライセンス

MIT（[LICENSE](LICENSE)）。第三者コンポーネントは [THIRD_PARTY_NOTICES](THIRD_PARTY_NOTICES)。
設計資料は [docs/](docs/00_design_package.md)。
