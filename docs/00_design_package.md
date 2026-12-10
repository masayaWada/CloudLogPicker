# CloudLogPicker — 設計・開発引き継ぎパッケージ

**Pick the logs you need.** / 必要なクラウドログを、迷わず、正確に。

- 作成日：2026-12-07 JST
- 対象：v1.0.0 初期リリースの設計ベースライン（実装前）
- 正式名称：CloudLogPicker / EXE：CloudLogPicker.exe / Python package：cloudlogpicker
- 個人開発、Public GitHub、MIT License、Windows 11 x64

![CloudLogPicker logo](../assets/cloudlogpicker-logo.png)

## 読む順番

| ファイル | 内容 |
|---|---|
| [01_requirements.md](01_requirements.md) | 要件定義・確定範囲 |
| [02_architecture.md](02_architecture.md) | 基本設計・技術・ジョブ・永続化・容量・出力 |
| [03_cloud_adapters.md](03_cloud_adapters.md) | AWS/Azure API・保存階層・期間抽出仕様 |
| [04_ui_design.md](04_ui_design.md) | 画面一覧・遷移・操作・文言 |
| [05_security_nonfunctional.md](05_security_nonfunctional.md) | セキュリティ・非機能・配布 |
| [06_test_plan.md](06_test_plan.md) | テスト・受入基準 |
| [07_decisions_and_references.md](07_decisions_and_references.md) | 決定事項、未確定、公式資料 |
| [CLAUDE.md](../CLAUDE.md) | Claude Code向け常設指示 |
| [handoff.md](../claude/handoff.md) | 開発引き継ぎ・実装順序 |
| [start_prompt.md](../claude/start_prompt.md) | 開発着手用プロンプト |
| [assets/README.md](../assets/README.md) | ロゴ素材・ブランド仕様 |

## 利用方法

ZIPを展開し、新規GitHubリポジトリのルートに配置する。Claude Codeをそのルートで起動し、`claude/start_prompt.md` の内容を入力する。`CLAUDE.md` はルートに置く。現時点では設計資料であり、EXE、アプリケーションの実装、実環境テスト結果は含まない。

文書内の **確定** は会話での採択内容、**設計案** は未承認の実装詳細・推奨値、**要検証** は実環境・公式仕様との照合が必要な事項を表す。確定事項に反する変更は行わない。ログの完全性はクラウド側の配信・保存状況に依存し、前後1単位の探索と再照合によっても完全な無欠損は保証できない。
