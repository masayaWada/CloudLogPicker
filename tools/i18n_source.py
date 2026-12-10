"""Source of truth for UI strings (ja, en). Run to regenerate resources/i18n/*.json."""

from __future__ import annotations

import json
from pathlib import Path

S: dict[str, tuple[str, str]] = {
    "app.name": ("CloudLogPicker", "CloudLogPicker"),
    "nav.label": ("ナビゲーション", "Navigation"),
    "nav.retrieve": ("ログ取得", "Retrieve logs"),
    "nav.jobs": ("ジョブ", "Jobs"),
    "nav.history": ("取得履歴", "History"),
    "nav.auth": ("認証設定", "Authentication"),
    "nav.settings": ("環境設定", "Settings"),
    "nav.about": ("バージョン情報", "About"),
    "demo.banner": (
        "デモモード：合成データのみ。クラウドには接続しません",
        "DEMO MODE: synthetic data only. No cloud connection.",
    ),
    "demo.auth_disabled": ("デモモードでは認証操作は無効です。", "Authentication is disabled in demo mode."),
    "field.cloud": ("クラウド", "Cloud"),
    "field.log_type": ("ログ種別", "Log type"),
    "field.destination_mode": ("保存先", "Destination"),
    "mode.auto": ("自動特定", "Automatic"),
    "mode.manual": ("手動選択", "Manual"),
    "group.aws": ("AWS 接続", "AWS connection"),
    "group.azure": ("Azure 接続", "Azure connection"),
    "group.destination": ("保存先・対象", "Destination and target"),
    "group.period": ("取得期間（JST）", "Period (JST)"),
    "group.output": ("出力", "Output"),
    "field.aws_profile": ("AWSプロファイル", "AWS profile"),
    "field.aws_account": ("対象アカウント（12桁）", "Target account (12 digits)"),
    "field.region": ("リージョン", "Region"),
    "field.waf_scope": ("WAFスコープ", "WAF scope"),
    "waf.regional": ("Regional", "Regional"),
    "waf.cloudfront": ("CloudFront", "CloudFront"),
    "field.tenant": ("テナントID", "Tenant ID"),
    "field.subscription": ("サブスクリプション", "Subscription"),
    "field.target_rg": ("対象リソースのRG", "Target resource group"),
    "field.storage_rg": ("保存先ストレージのRG", "Storage resource group"),
    "field.container": ("バケット / ストレージアカウント", "Bucket / storage account"),
    "field.prefix": ("Prefix", "Prefix"),
    "field.start_jst": ("開始（JST、含む）", "Start (JST, inclusive)"),
    "field.end_jst": ("終了（JST、含まない）", "End (JST, exclusive)"),
    "field.output_mode": ("出力方式", "Output mode"),
    "field.output_dir": ("保存先フォルダ", "Output folder"),
    "field.file_name": ("ファイル名", "File name"),
    "hint.optional": ("任意", "Optional"),
    "hint.period_required": ("（未入力）", "(not entered)"),
    "hint.auto_name": (
        "空欄で自動生成（拡張子は自動）",
        "Leave empty to auto-generate (extension added automatically)",
    ),
    "hint.role_name": ("例: 各アカウント共通の読み取りロール名", "e.g. common read-only role name in each account"),
    "hint.workspace_default": (
        "空欄: 出力先配下 .cloudlogpicker-work",
        "Empty: .cloudlogpicker-work under the output folder",
    ),
    "action.check_connection": ("接続確認", "Check connection"),
    "action.load": ("読み込み", "Load"),
    "action.search_destinations": ("保存先・対象を検索", "Find destinations / targets"),
    "action.browse": ("参照…", "Browse…"),
    "action.submit": ("取得対象を確認・キューに登録", "Check targets and add to queue"),
    "action.pause": ("一時停止", "Pause"),
    "action.resume": ("再開", "Resume"),
    "action.retry_failed": ("失敗分を再取得", "Retry failed files"),
    "action.cancel": ("キャンセル", "Cancel"),
    "action.open_folder": ("出力フォルダを開く", "Open output folder"),
    "action.restore": ("条件を復元", "Restore conditions"),
    "action.delete_selected": ("選択を削除", "Delete selected"),
    "action.delete_all": ("すべて削除", "Delete all"),
    "action.detect_cli": ("CLIを確認", "Detect CLI"),
    "action.login": ("ログイン", "Sign in"),
    "action.save": ("保存", "Save"),
    "action.check_updates": ("更新を確認", "Check for updates"),
    "action.open_release": ("リリースページを開く", "Open release page"),
    "period.note": (
        "前後各1保存単位（AWS 5分 / Azure 1時間）を固定で追加探索します。原本ZIPには追加分と期間外レコードが含まれます。配信遅延・保存期間・出力設定によりクラウド側ログの完全性は保証できません。",
        "One storage unit (AWS 5 min / Azure 1 h) is always searched before and after the period. RAW ZIP includes those files and out-of-period records. Completeness of cloud-side logs cannot be guaranteed (delivery delay, retention, output settings).",
    ),
    "output.raw_zip": ("原本ZIP", "RAW ZIP"),
    "output.merged": ("期間抽出統合", "Merged (period extracted)"),
    "output.raw_zip_note": (
        "取得したオブジェクトを無加工・階層維持で格納します（前後バッファを含む）。",
        "Objects are stored byte-for-byte with their hierarchy (including the buffer units).",
    ),
    "output.merged_note": (
        "元の形式・構造を維持し、期間内のレコードのみ抽出します。解析できないデータは別ファイルに隔離し、正常完了扱いにしません。",
        "Keeps the original format and structure and extracts records in the period. Unparseable data is quarantined to a separate file and the job is not marked completed.",
    ),
    "dest.none": ("保存先が未選択です", "No destination selected"),
    "dest.no_candidates": (
        "候補が見つかりません（権限・設定・パスを確認してください）",
        "No candidates found (check permissions, settings and paths)",
    ),
    "dest.unsupported": ("対象外", "Not supported"),
    "dest.restored": ("履歴から復元: {dest}", "Restored from history: {dest}"),
    "reason.unsupported_destination_type": (
        "S3/Blob以外の出力先（CloudWatch Logs、Firehose、Log Analytics等）",
        "Destination is not S3/Blob (CloudWatch Logs, Firehose, Log Analytics, ...)",
    ),
    "reason.unparseable_destination": ("出力先を解析できません", "Destination could not be parsed"),
    "reason.logging_not_configured": ("ログ出力が未設定", "Logging is not configured"),
    "reason.no_storage": ("ストレージ未設定", "No storage configured"),
    "reason.storage_in_other_subscription": (
        "別サブスクリプションのストレージ（対象外）",
        "Storage in another subscription (out of scope)",
    ),
    "reason.category_not_enabled": ("WAFログカテゴリが無効", "WAF log category not enabled"),
    "reason.no_diagnostic_settings": ("診断設定なし", "No diagnostic settings"),
    "reason.": ("", ""),
    "reason.pause.user": ("ユーザーによる一時停止", "Paused by user"),
    "reason.pause.auth": (
        "認証の期限切れ・未ログイン。再ログイン後に再開してください",
        "Authentication expired or missing. Sign in again and resume.",
    ),
    "reason.pause.disk": (
        "ディスク容量不足。容量を確保してから再開してください",
        "Insufficient disk space. Free space and resume.",
    ),
    "reason.pause.shutdown": ("アプリ終了により一時停止", "Paused because the app exited"),
    "reason.pause.recovered": (
        "前回の異常終了から回復しました。内容を確認して再開してください",
        "Recovered after an unexpected exit. Review and resume.",
    ),
    "status.checking": ("確認中…", "Checking…"),
    "status.searching": ("検索中…", "Searching…"),
    "status.connected": ("接続済み（アカウント {account}）", "Connected (account {account})"),
    "status.failed": ("失敗", "Failed"),
    "msg.role_not_set": ("環境設定でAWS共通ロール名を設定してください", "Set the common AWS role name in Settings"),
    "msg.select_subscription": ("サブスクリプションを選択してください", "Select a subscription"),
    "msg.select_container": ("バケット/ストレージアカウントを選択してください", "Select a bucket / storage account"),
    "msg.select_destination": ("保存先を1つ選択してください", "Select one destination"),
    "msg.enter_period": ("期間を入力してください", "Enter the period"),
    "msg.end_after_start": ("終了は開始より後にしてください", "End must be after start"),
    "msg.output_dir_required": (
        "保存先フォルダ（絶対パス）を指定してください",
        "Specify an output folder (absolute path)",
    ),
    "msg.queued": ("キューに登録しました", "Added to the queue"),
    "msg.restored_reenter_period": (
        "条件を復元しました。期間を再入力してください",
        "Conditions restored. Please enter the period again.",
    ),
    "msg.saved": ("保存しました", "Saved"),
    "col.order": ("順序", "Order"),
    "col.state": ("状態", "State"),
    "col.log_type": ("ログ種別", "Log type"),
    "col.target": ("対象", "Target"),
    "col.period": ("期間", "Period"),
    "col.progress": ("進捗", "Progress"),
    "col.finished": ("終了日時(UTC)", "Finished (UTC)"),
    "col.objects": ("件数", "Objects"),
    "col.size": ("サイズ", "Size"),
    "label.state": ("状態", "State"),
    "label.cli": ("CLI", "CLI"),
    "progress.detail": (
        "取得 {done} / {total}　ファイル {files}/{files_total}（失敗 {failed}）　速度 {speed}　経過 {elapsed}　残り {remaining}",
        "Downloaded {done} / {total}   files {files}/{files_total} (failed {failed})   speed {speed}   elapsed {elapsed}   remaining {remaining}",
    ),
    "progress.stored": (
        "取得 {done} / {total}　ファイル {files}/{files_total}（失敗 {failed}）",
        "Downloaded {done} / {total}   files {files}/{files_total} (failed {failed})",
    ),
    "preflight.summary": (
        "対象 {count} 件、取得総量 {size}、推定処理時間 {duration}",
        "{count} objects, download size {size}, estimated time {duration}",
    ),
    "preflight.volume": ("{path}: 必要 {required} / 空き {free}", "{path}: required {required} / free {free}"),
    "preflight.shortfall": (
        "容量不足 {size}。期間または保存先を変更してください",
        "Short by {size}. Change the period or the destination.",
    ),
    "preflight.uncertain": (
        "統合出力のサイズは推定です（不確実性あり、実行中も再確認します）",
        "Merged output size is an estimate (uncertain; re-checked while running)",
    ),
    "preflight.low_confidence": (
        "推定時間は実測が少ないため低精度です",
        "Estimated time has low confidence (few measurements)",
    ),
    "confirm.long_running": (
        "ログの取得に時間がかかる可能性があります。取得総量：{size}、想定処理時間：{duration}。続行しますか？",
        "This log retrieval may take a long time. Estimated download size: {size}. Estimated processing time: {duration}. Continue?",
    ),
    "confirm.cancel": (
        "キャンセルすると取得済みの一時ファイルを削除し、再開できません。既存の出力ファイルは削除しません。キャンセルしますか？",
        "Canceling deletes the downloaded temporary files and cannot be resumed. Existing output files are not deleted. Cancel this job?",
    ),
    "confirm.delete_history": (
        "選択した履歴を削除しますか？（未完了ジョブと出力ファイルは削除されません）",
        "Delete the selected history? (Unfinished jobs and output files are kept.)",
    ),
    "confirm.quit_running": (
        "実行中のジョブがあります。保存・一時停止して終了しますか？",
        "A job is running. Save, pause it and quit?",
    ),
    "auth.aws_note": (
        "AWS CLI v2.32.0以上の `aws login` を利用します。認証情報はアプリに保存しません。",
        "Uses `aws login` of AWS CLI v2.32.0 or later. Credentials are not stored by this app.",
    ),
    "auth.azure_note": (
        "Azure CLI の `az login` を利用します。キーやSASは使用・保存しません。",
        "Uses Azure CLI `az login`. No keys or SAS are used or stored.",
    ),
    "auth.cli_ok": ("検出済み（v{version}）", "Detected (v{version})"),
    "auth.login_started": ("ブラウザでログインを完了してください…", "Complete the sign-in in your browser…"),
    "auth.login_done": ("ログインが完了しました", "Sign-in completed"),
    "auth.login_failed": ("ログインに失敗しました", "Sign-in failed"),
    "settings.role": ("AWS共通ロール名", "AWS common role name"),
    "settings.profile": ("既定のAWSプロファイル", "Default AWS profile"),
    "settings.workspace": ("作業領域", "Work area"),
    "settings.output_dir": ("既定の保存先フォルダ", "Default output folder"),
    "settings.parallelism": ("並列ダウンロード数", "Parallel downloads"),
    "settings.retries": ("リトライ回数", "Retries"),
    "settings.retention": ("履歴保持日数", "History retention (days)"),
    "settings.unlimited": ("無期限", "Unlimited"),
    "settings.margin": ("容量の安全余裕", "Disk safety margin"),
    "settings.language": ("言語", "Language"),
    "settings.theme": ("テーマ", "Theme"),
    "settings.notifications": ("通知", "Notifications"),
    "settings.tray": ("実行中は閉じるでトレイに格納", "Minimize to tray on close while running"),
    "settings.diag_level": ("診断ログレベル", "Diagnostic log level"),
    "settings.update_check": ("起動時に更新を確認", "Check for updates on start"),
    "settings.note_no_buffer": (
        "取得バッファ（前後1単位）と期間上限は変更できません。設定変更は実行中・待機中のジョブには反映されません。",
        "The search buffer (one unit) and period limits are not configurable. Changes do not apply to queued or running jobs.",
    ),
    "lang.system": ("OSに従う", "Follow OS"),
    "lang.ja": ("日本語", "Japanese"),
    "lang.en": ("English", "English"),
    "theme.system": ("OSに従う", "Follow OS"),
    "theme.light": ("ライト", "Light"),
    "theme.dark": ("ダーク", "Dark"),
    "diag.title": ("診断情報", "Diagnostics"),
    "diag.note": (
        "以下の内容のみをZIPに保存します（自動送信はしません）。公開Issueに添付する前に内容を確認してください。",
        "Only the content below is saved to the ZIP (nothing is sent). Review it before attaching to a public issue.",
    ),
    "about.tagline": (
        "必要なクラウドログを、迷わず、正確に。 / Pick the logs you need.",
        "Pick the logs you need. / 必要なクラウドログを、迷わず、正確に。",
    ),
    "about.version": ("バージョン {version}", "Version {version}"),
    "about.update_unknown": ("更新は未確認です", "Update status unknown"),
    "about.update_update": (
        "新しいバージョン {version} が公開されています（手動で更新してください）",
        "Version {version} is available (manual update)",
    ),
    "about.update_latest": ("最新版です", "You are up to date"),
    "about.update_disabled": (
        "更新確認は無効です（公開リポジトリ未設定）",
        "Update check disabled (repository not configured)",
    ),
    "about.update_error": ("更新を確認できませんでした（オフライン等）", "Could not check for updates (offline, etc.)"),
    "about.license": (
        "MIT License。第三者ライブラリのライセンスは THIRD_PARTY_NOTICES を参照してください。SHA-256はクラウドログの完全性や改ざん防止を証明しません。",
        "MIT License. See THIRD_PARTY_NOTICES for third-party licenses. SHA-256 values do not prove completeness or tamper-resistance of cloud logs.",
    ),
    "tray.show": ("表示", "Show"),
    "tray.quit": ("終了", "Quit"),
    "tray.still_running": ("ジョブを継続中です（トレイに格納しました）", "The job keeps running (minimized to tray)"),
    "notify.COMPLETED": ("取得が完了しました", "Retrieval completed"),
    "notify.PARTIAL_FAILED": ("一部のファイルの取得に失敗しました", "Some files failed"),
    "notify.FAILED": ("取得に失敗しました", "Retrieval failed"),
    "notify.PARSE_ERROR": ("解析できないデータがあります", "Some data could not be parsed"),
    "notify.NO_OBJECTS": ("対象ログがありません", "No log objects found"),
    "notify.NO_RECORDS": ("期間内のログはありません", "No records in the period"),
    "notify.PAUSED": ("ジョブが一時停止しました", "Job paused"),
    "state.desc.NO_OBJECTS": (
        "探索範囲に対象ログファイルがありませんでした（manifestを出力済み）",
        "No log files in the search range (manifest written)",
    ),
    "state.desc.NO_RECORDS": (
        "ログファイルはありましたが期間内のレコードはありません（manifestを出力済み）",
        "Log files exist but no records in the period (manifest written)",
    ),
}

STATES = {
    "QUEUED": ("待機中", "Queued"),
    "DISCOVERING": ("探索", "Discovering"),
    "PREFLIGHT": ("容量確認", "Preflight"),
    "AWAIT_CONFIRM": ("承認待ち", "Awaiting confirmation"),
    "DOWNLOADING": ("取得", "Downloading"),
    "RETRYING": ("再試行", "Retrying"),
    "RECONCILING": ("再照合", "Reconciling"),
    "PROCESSING": ("統合/圧縮", "Processing"),
    "VERIFYING": ("検証", "Verifying"),
    "PAUSED": ("一時停止", "Paused"),
    "PARTIAL_FAILED": ("一部失敗", "Partially failed"),
    "FAILED": ("失敗", "Failed"),
    "PARSE_ERROR": ("解析エラー", "Parse error"),
    "NO_OBJECTS": ("対象ログなし", "No objects"),
    "NO_RECORDS": ("期間内ログなし", "No records"),
    "CANCELED": ("キャンセル", "Canceled"),
    "COMPLETED": ("完了", "Completed"),
}
LOGTYPES = {
    "aws_vpc_flow": ("AWS VPC Flow Logs", "AWS VPC Flow Logs"),
    "aws_waf": ("AWS WAF Logs", "AWS WAF Logs"),
    "azure_nsg_flow": ("Azure NSG Flow Logs", "Azure NSG Flow Logs"),
    "azure_vnet_flow": ("Azure VNet Flow Logs", "Azure VNet Flow Logs"),
    "azure_appgw_waf": ("Azure Application Gateway WAF", "Azure Application Gateway WAF"),
    "azure_frontdoor_waf": ("Azure Front Door WAF", "Azure Front Door WAF"),
}
ERRORS = {
    "UNKNOWN": ("不明なエラー", "Unknown error"),
    "CLI_NOT_FOUND": ("CLIが見つかりません", "CLI not found"),
    "CLI_TOO_OLD": ("CLIのバージョンが古すぎます", "CLI version is too old"),
    "AUTH_REQUIRED": ("ログインが必要です", "Sign-in required"),
    "AUTH_EXPIRED": ("認証の期限が切れました", "Authentication expired"),
    "ACCOUNT_MISMATCH": (
        "切替先アカウントが指定番号と一致しません",
        "Assumed account does not match the requested account",
    ),
    "ACCESS_DENIED": ("権限がありません", "Access denied"),
    "NOT_FOUND": ("見つかりません", "Not found"),
    "THROTTLED": ("要求が制限されました（再試行）", "Throttled (retrying)"),
    "TRANSIENT": ("一時的なエラー", "Temporary error"),
    "INVALID_INPUT": ("入力内容が正しくありません", "Invalid input"),
    "UNSUPPORTED_DESTINATION": ("非対応の出力先です", "Unsupported destination"),
    "SUBSCRIPTION_MISMATCH": ("別サブスクリプションは対象外です", "Other subscriptions are out of scope"),
    "DISK_FULL": ("ディスク容量が不足しました", "Disk is full"),
    "INSUFFICIENT_CAPACITY": ("必要なディスク容量が不足しています", "Insufficient disk capacity"),
    "SOURCE_CHANGED": ("取得中に元ファイルが更新されました", "Source changed during retrieval"),
    "SIZE_MISMATCH": ("サイズが一致しません", "Size mismatch"),
    "CHECKSUM_MISMATCH": ("ハッシュが一致しません", "Checksum mismatch"),
    "PARSE_ERROR": ("解析できないデータがあります（隔離ファイルを確認）", "Unparseable data (see quarantine file)"),
    "SCHEMA_MISMATCH": (
        "形式・列構成の異なるファイルが混在しているため統合できません。原本ZIPを利用してください",
        "Files with different formats/columns are mixed; merging is not possible. Use RAW ZIP.",
    ),
    "MISSING_TIME_FIELD": (
        "時刻列がないため統合できません。原本ZIPを利用してください",
        "Time fields are missing; merging is not possible. Use RAW ZIP.",
    ),
    "UNSAFE_PATH": ("安全でないパスです", "Unsafe path"),
    "OUTPUT_EXISTS": ("出力ファイルが既に存在します", "Output already exists"),
    "CANCELED": ("キャンセルされました", "Canceled"),
    "SOURCE_STILL_CHANGING": (
        "再照合後も元ログの追加・更新が続いています。再開してください（完全性は未確定）",
        "Source logs kept changing after reconciliation. Resume later (completeness not confirmed).",
    ),
    "LOCAL_INVALID": (
        "取得済みファイルが変更されていたため再取得します",
        "Downloaded file changed locally; re-fetching",
    ),
}


def build() -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {"ja": {}, "en": {}}
    items = dict(S)
    items.update({f"state.{k}": v for k, v in STATES.items()})
    items.update({f"logtype.{k}": v for k, v in LOGTYPES.items()})
    items.update({f"error.{k}": v for k, v in ERRORS.items()})
    for k, (ja, en) in items.items():
        out["ja"][k] = ja
        out["en"][k] = en
    return out


if __name__ == "__main__":
    target = Path(__file__).resolve().parents[1] / "src" / "cloudlogpicker" / "resources" / "i18n"
    for lang, data in build().items():
        (target / f"{lang}.json").write_text(
            json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8"
        )
    print("ok")
