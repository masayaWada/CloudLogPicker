# Claude Code 開発引き継ぎ

## 現在地

2026-12-07：macOS 上で Phase 0〜6 のうち Windows 実機・実クラウド不要な範囲を実装（131 テスト通過、ruff/mypy strict 通過）。
Windows EXE ビルド・実機/実クラウド検証は未実施。詳細は `docs/implementation_status.md`、判断は `docs/decision_log.md`。

（以下、着手前の記録）要件ヒアリング完了、実装未着手。設計書と承認済み最新ロゴPNGを同梱。リポジトリのownerや既存ファイルは未確認。実クラウド情報・認証情報は提供していない。個人OSSとして汎用設計し、業務での利用を想定する。

## 実装順序（推奨）

| Phase | 作業 | 完了条件 |
|---|---|---|
| 0 | リポジトリ確認、依存/ライセンス、Win11 EXE PoC、認証・CA・CRT検証計画 | 技術選定と配布可否を記録。実環境未検証なら明示 |
| 1 | プロジェクト骨格、ドメイン型、設定、SQLite migrations、i18n、画面骨格 | mockのログイン/ジョブで起動・テーマ切替・永続化テスト |
| 2 | AWS/Azure認証、対象と保存先の発見、手動選択 | adapter単体、全種の設定/パスfixture、権限エラー区別 |
| 3 | 探索、容量・時間推定、警告、FIFO、DL/再開 | byte進捗、容量不足、ETag変化、再起動、失敗再取得のテスト |
| 4 | 原本ZIP、TXT/Parquet/JSONL/Azure JSON抽出、manifest | 全形式の構造維持、境界、ハッシュ、異常時の明示 |
| 5 | UIの統合、履歴、通知/トレイ、単一起動、診断・更新 | GUI操作・障害時の状態遷移、機密情報テスト |
| 6 | CI、EXE配布、README ja/en、NOTICE、SHA-256、実機受入 | 全テスト結果、未検証項目一覧、リリース候補を用意 |

各フェーズで要件IDとテストIDを対応付け、`docs/implementation_status.md` 等に結果を記録。初期PoCでは実行可能な最小構成を優先し、検証済みと未検証を区別する。アプリの公開・リリースはユーザーの指示を受けてから。

## 重要な実装リスク

- AWS新しいlogin資格情報をCRT込みのEXEから読み取れるか、AzureCliCredentialが凍結アプリでCLIを安全に起動できるか。
- AssumeRoleの更新と証明書設定、同一サブスク内で別RGの診断設定、データプレーンの権限。
- 5分配信と集約間隔、Azure追記中のPT1H、過去設定変更、カスタム列の時刻欠損。
- 巨大ログの逐次処理、異schemaの統合、ディスク容量の推定誤差、ZIP64、Windowsのパス長と衝突。
- PySide6配布ライセンスとEXE形態、PyArrow/CRT同梱、通知とSmartScreen。

実クラウドを利用するテストは本人が許可した検証環境で行う。社内ログをfixtureに使用しない。GitHub Publicへのcommitに秘密・実データを含めない。
