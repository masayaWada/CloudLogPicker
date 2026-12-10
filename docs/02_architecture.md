# 02 基本設計書

## 1. 技術構成（設計案）

Python 3.12、PySide6、boto3[crt]、azure-identity / azure-mgmt-resource / azure-mgmt-subscription（必要に応じて） / azure-mgmt-network / azure-mgmt-storage / azure-mgmt-monitor / azure-mgmt-cdn / azure-storage-blob、pyarrow（Parquet）、ijson等（大きなJSONの逐次解析）、標準sqlite3、zipfile、gzip、hashlib、logging。パッケージ/ビルド方式は Windows実機・ライセンスのPoCで確定する（PyInstaller第一候補、Nuitka代替）。固定した依存バージョンをロックファイルで管理。Qtのライセンス要件に応じて単体EXEまたは同梱ディレクトリで配布し、単体EXEを無条件に保証しない。

```mermaid
flowchart TD
 U[PySide6 GUI] --> C[Application Controller]
 C --> J[Persistent FIFO Job Manager]
 C --> A[Authentication / Discovery]
 J --> W[QThread Worker + bounded ThreadPoolExecutor]
 W --> P[Cloud provider adapters]
 A --> P
 P --> S[(Amazon S3)]
 P --> B[(Azure Blob Storage)]
 W --> T[Job workspace / stream processing]
 T --> O[ZIP or merged file + manifest]
 J --> D[(SQLite)]
 C --> E[Local settings JSON]
 C --> R[GitHub Release metadata only]
```

GUIスレッドはネットワーク/ディスクI/Oや統合処理を行わない。Qt signalで進捗通知、更新頻度を制限（例 250ms〜1秒）。単一ジョブに有界並列ダウンロード。SDK内部の並列数も抑え、全接続数を制御。SQLite更新は専用ライターまたはトランザクションを持つ接続をスレッド単位で扱う。GUI・クラウド・永続化・処理を分離。

## 2. 推奨リポジトリ構成

```text
CloudLogPicker/
  CLAUDE.md
  pyproject.toml
  README.md（日本語） / README.en.md（英語） / LICENSE / THIRD_PARTY_NOTICES
  src/cloudlogpicker/
    __main__.py
    ui/                  # screens, dialogs, tray, i18n, theme
    application/         # auth controller, job orchestration
    domain/              # immutable job spec, states, error codes
    providers/aws/       # auth, discovery, s3, waf, vpc
    providers/azure/     # auth, discovery, blob, flow, waf
    processors/          # time, txt, parquet, jsonl, azure JSON
    storage/             # sqlite, migration, settings, workspace
    services/            # disk, progress, manifest, update, diagnostics
    resources/           # logo, icon, translations
  tests/{unit,integration,fixtures,ui}/
  packaging/
  .github/workflows/
  docs/
```

抽象インターフェース案：`AuthProvider.connect/refresh`、`LogAdapter.discover_targets/resolve_destinations/list_objects`、`ObjectStore.open_stream/head`、`RecordProcessor.extract/merge`。DTOは秘密情報を持たない。クラウド実装はmockへ差替可能にする。

## 3. ジョブ処理

1. 取得条件検証、固定されたジョブ仕様を保存してFIFOへ登録。
2. 対象を探索（ページング必須）、候補オブジェクトのkey/size/etag/version/last_modifiedをDBへ。総量不明の探索中は不定進捗＋探索件数。
3. 取得前確認：総容量、必要容量、空き容量、推定時間を提示。1GB以上または30分以上は明示承認。容量不足は停止。実行時に再計算。
4. DLはストリーミングで `.part` に書き込み、サイズ・条件付き取得・利用可能なクラウドチェックサムを確認、SHA-256算出、原子的rename。完了済みファイル単位でチェックポイント。
5. 取得終了時に探索を再実施し、新規/更新オブジェクトを取得。設計案：再探索は有限回（初期1回）、さらに変化が続く場合は未確定/一部失敗とし再開を促す。新規分は容量・進捗分母を再計算し必要時再承認。
6. ZIPまたは統合出力を一時名で生成、出力検証、manifest生成、最終名へ移動。全対象取得/検証/出力成功後のみ正常完了。正常完了時はジョブ作業領域を削除。
7. 次ジョブを実行。設計案：停止中・失敗中ジョブは再開操作まで実行枠を解放し、次の待機ジョブに進む（取得中のジョブは常に1件）。

### 状態遷移（設計案の内部コード）

| 状態 | 意味/遷移 |
|---|---|
| QUEUED | 実行待ち→DISCOVERING |
| DISCOVERING | 対象探索→PREFLIGHT / NO_OBJECTS / FAILED |
| PREFLIGHT | 容量/時間確認→AWAIT_CONFIRM / DOWNLOADING / PAUSED |
| AWAIT_CONFIRM | 警告承認待ち→DOWNLOADING / CANCELED |
| DOWNLOADING | DL→RETRYING / RECONCILING / PAUSED / PARTIAL_FAILED |
| RETRYING | 一時的エラーの再試行→DOWNLOADING / PARTIAL_FAILED |
| RECONCILING | 再探索→DOWNLOADING / PROCESSING / PARTIAL_FAILED |
| PROCESSING | 統合/圧縮→VERIFYING / PARSE_ERROR / PAUSED |
| VERIFYING | 照合/最終出力→COMPLETED / FAILED |
| PAUSED | 一時停止（auth/disk/user/shutdown等の理由コード）、明示再開 |
| PARTIAL_FAILED | 失敗対象を保持、再取得可 |
| FAILED / PARSE_ERROR | 実行/解析失敗、原因を明示、条件が整えば再開 |
| NO_OBJECTS / NO_RECORDS | 対象なし/抽出後0件、manifest出力 |
| CANCELED | 取得済一時データを削除、再開不可 |
| COMPLETED | 出力/検証完了、作業領域削除 |

異常終了した実行中状態は起動時に回復待ちに変換し、認証・ファイル・容量を再確認する。再開は取得済みのSHA-256/サイズを検証し、元のETag等が変化した場合は再取得。`.part` は安全に破棄しファイル単位から再取得（バイト途中再開は要件外）。キャンセル処理は作業スレッド終了確認後に削除。既存の最終出力は消さない。アプリ終了・PC再起動では作業領域を残し、待ちキューを復元。履歴削除は未完了を対象外とする。

## 4. SQLite・設定

設計案：`%LOCALAPPDATA%/CloudLogPicker/` 下に settings.json、cloudlogpicker.db、diagnostics/。設定はatomic write、SQLiteはforeign_keys ON、WAL、schema_versionと移行前バックアップ。DBにクラウドログ本体は格納しない。

| テーブル | 主な列 |
|---|---|
| jobs | job_id UUID PK, spec_json, queue_order, state, reason_code, requested_start/end_utc, workspace, output_dir, created/started/ended_at, bytes_total/done, counts, error_code, app_version |
| objects | job_id FK, source_id, object_key, size_bytes, etag, version_id, last_modified, state, attempts, local_path, sha256, error_code, bytes_done, UNIQUE(job_id,source_id,object_key) |
| attempts | attempt_id, job_id, object_id, stage, attempt_no, time, error_code, safe_message |
| artifacts | artifact_id, job_id, path, kind, size, sha256 |
| performance_samples | provider, log_type, stage, bytes, file_count, elapsed_ms, recorded_at |
| schema_meta | version |

日時はUTC、サイズは整数バイト。履歴に必要なリソース名等はローカルに保存するが診断ZIPには含めない。トークン、アクセスキー、秘密鍵、SASは保存しない。設定値はジョブ登録時スナップショット（認証は実行時取得）。

## 5. 容量判定・進捗・所要時間

取得総容量 S = 選択候補オブジェクトのサイズ合計（バッファ含む）。作業領域 W、最終出力 O、展開等の追加作業領域 T、安全余裕 M を見積もる。設計案：同一ボリュームは `W + O + T + M`、別ボリュームは実際の配置に基づき `W+T+M_work` と `O+M_out` を個別評価。出力の一時生成先も考慮。既存の取得済みデータは現在の空き容量に反映済みなので再開時は未取得/置換分のみ追加見積りする。ディスクの物理ボリュームを識別し、パス文字列だけで判定しない。

原本ZIPは既圧縮オブジェクトを原則再圧縮せず格納し、ヘッダ等の余裕を取る。統合出力の展開倍率は不明なため、ログ種別別の保守的推定・実測更新と逐次処理を組み合わせる（初期倍率・余裕はPoCで決定）。必要容量が不明な場合は不確実性を表示し、実行中の再チェックを必須にする。空き容量を割り込む前に書き込み停止、OSのENOSPCも捕捉。ファイル数上限・期間上限を設けず、ページング/DBでメモリを抑える。

DL進捗 = 検証済ファイルのバイト数＋現在転送中の有効バイト数 / 最新の取得予定総バイト数。再試行や更新で二重加算しない。分母の変動、失敗、ゼロ件を明示。DL完了100%とジョブ完了を分離し、統合/圧縮/検証工程を別に表示。

推定時間 = 取得量/実効速度 + ファイル数×オーバーヘッド + 展開/抽出/出力/検証時間。過去の実測をクラウド・ログ種別・工程別に蓄積。初回推定値は設計案として低信頼表示、実行中は残り時間を更新。警告閾値は1GB以上または1800秒以上（設計案：GB=10^9 bytesで統一）。閾値と比較するのはバッファ込みの取得総量。キュー待ち時間と処理時間は区別。

## 6. 出力・マニフェスト

自動命名例 `AWS_VPCFlow_123456789012_20261201T000000_20261202T000000_JST.zip`。Azureは対象名等を含む。ユーザーによるベース名変更可。拡張子は自動、Windows予約名/禁止文字/末尾ドットや空白/長さ検証。同名は連番、競合時も上書き禁止。作業領域初期値は出力先配下 `.cloudlogpicker-work/<job_id>`、設定で別のディスクを選べる。

原本ZIP：元オブジェクトパスを保持、安全な相対パスに変換が必要なら可逆マッピングをmanifestへ記録。`manifest.json`を同梱。原本SHA-256の確認は展開後のオブジェクトバイト列に対して行う。ZIP自身のSHA-256は自己参照になるため、外部 `.sha256` または外部検証情報に記載（設計案）。統合ファイル：ログと同じ出力先にジョブ固有のディレクトリまたは一意のmanifest名を用いて競合回避。`manifest.json`を基本とする。出力ファイルhash/sizeをmanifestへ。詳細manifestは英語キー、UTF-8、schema_version付き。解析エラー時の隔離ファイルは通常出力と区別する。

```json
{
  "schema_version": 1,
  "job_id": "00000000-0000-4000-8000-000000000001",
  "app_version": "1.0.0",
  "status": "COMPLETED",
  "request": {"provider":"aws", "log_type":"vpc_flow", "mode":"auto", "output_mode":"merged", "account_id":"123456789012", "source":"s3://example-log-bucket/AWSLogs/"},
  "period": {"timezone":"Asia/Tokyo", "start_jst":"2026-12-01T10:00:00+09:00", "end_jst":"2026-12-01T11:00:00+09:00", "start_utc":"2026-12-01T01:00:00Z", "end_utc":"2026-12-01T02:00:00Z", "search_start_utc":"2026-12-01T00:55:00Z", "search_end_utc":"2026-12-01T02:05:00Z"},
  "execution": {"started_at":"2026-12-02T00:00:00Z", "ended_at":"2026-12-02T00:00:30Z"},
  "summary": {"expected_objects":1,"succeeded":1,"failed":0,"pending":0,"source_bytes":1024,"records_before":10,"records_after":8,"parse_errors":0},
  "objects": [{"key":"example.log.gz","size":1024,"etag":"example","version_id":null,"last_modified":"2026-12-01T02:00:00Z","sha256":"<64 hex characters>","status":"succeeded","attempts":1}],
  "outputs": [{"name":"example.txt","size":800,"sha256":"<64 hex characters>"}],
  "errors": [], "warnings": []
}
```

上は構造例で架空値。実装では大規模manifestも逐次書き込みし、JSON schemaを用意。原本ZIPではrecords_before/afterはnullまたは省略。対象なしの場合も探索範囲と結果を記録。SHA-256は改ざん防止やクラウド側の完全性そのものを証明しない。
