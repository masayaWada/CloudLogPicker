"""UI01 log retrieval form."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from PySide6.QtCore import QDateTime, Qt, Signal
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDateTimeEdit,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from cloudlogpicker.application.discovery_service import Context, ManualTarget
from cloudlogpicker.domain.errors import CloudLogPickerError, ValidationError
from cloudlogpicker.domain.models import (
    DestinationMode,
    DiscoveredDestination,
    JobSpec,
    LogType,
    OutputMode,
    Provider,
    WafScope,
    validate_account_id,
)
from cloudlogpicker.domain.timeutil import period_from_jst, utc_to_jst
from cloudlogpicker.services.naming import auto_basename, validate_basename
from cloudlogpicker.services.workspace import workspace_root_for
from cloudlogpicker.ui.controller import AppController
from cloudlogpicker.ui.pages.common import error_text, title
from cloudlogpicker.ui.tasks import TaskRunner

COMMON_REGIONS = [
    "ap-northeast-1",
    "ap-northeast-3",
    "us-east-1",
    "us-east-2",
    "us-west-2",
    "eu-west-1",
    "eu-central-1",
    "ap-southeast-1",
    "ap-southeast-2",
]


class RetrievePage(QWidget):
    submitted = Signal(str)

    def __init__(self, ctl: AppController, tasks: TaskRunner) -> None:
        super().__init__()
        self.ctl = ctl
        self.tasks = tasks
        t = ctl.i18n.tr
        self._candidate: tuple[Any, Any] | None = None  # (Destination, SourceSelector)
        self._target_label = ""

        outer = QVBoxLayout(self)
        outer.addWidget(title(t("nav.retrieve")))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        scroll.setWidget(body)
        outer.addWidget(scroll)
        lay = QVBoxLayout(body)

        # --- cloud and log type
        top = QFormLayout()
        self.provider = QComboBox()
        self.provider.addItem("AWS", Provider.AWS)
        self.provider.addItem("Azure", Provider.AZURE)
        self.provider.setAccessibleName(t("field.cloud"))
        self.log_type = QComboBox()
        self.log_type.setAccessibleName(t("field.log_type"))
        top.addRow(t("field.cloud"), self.provider)
        top.addRow(t("field.log_type"), self.log_type)
        self.mode_auto = QRadioButton(t("mode.auto"))
        self.mode_manual = QRadioButton(t("mode.manual"))
        self.mode_auto.setChecked(True)
        mg = QButtonGroup(self)
        mg.addButton(self.mode_auto)
        mg.addButton(self.mode_manual)
        mrow = QHBoxLayout()
        mrow.addWidget(self.mode_auto)
        mrow.addWidget(self.mode_manual)
        mrow.addStretch()
        top.addRow(t("field.destination_mode"), mrow)
        lay.addLayout(top)

        # --- AWS
        self.aws_box = QGroupBox(t("group.aws"))
        af = QFormLayout(self.aws_box)
        self.aws_profile = QComboBox()
        self.aws_profile.setEditable(True)
        self.aws_account = QLineEdit()
        self.aws_account.setPlaceholderText("123456789012")
        self.aws_account.setMaxLength(12)
        from PySide6.QtCore import QRegularExpression

        self.aws_account.setValidator(QRegularExpressionValidator(QRegularExpression(r"\d{0,12}")))
        self.aws_region = QComboBox()
        self.aws_region.setEditable(True)
        self.aws_region.addItems(COMMON_REGIONS)
        self.waf_scope = QComboBox()
        self.waf_scope.addItem(t("waf.regional"), WafScope.REGIONAL)
        self.waf_scope.addItem(t("waf.cloudfront"), WafScope.CLOUDFRONT)
        self.aws_check_btn = QPushButton(t("action.check_connection"))
        self.aws_status = QLabel("")
        row = QHBoxLayout()
        row.addWidget(self.aws_check_btn)
        row.addWidget(self.aws_status, 1)
        af.addRow(t("field.aws_profile"), self.aws_profile)
        af.addRow(t("field.aws_account"), self.aws_account)
        af.addRow(t("field.region"), self.aws_region)
        self.waf_scope_label = QLabel(t("field.waf_scope"))
        af.addRow(self.waf_scope_label, self.waf_scope)
        af.addRow("", row)
        lay.addWidget(self.aws_box)

        # --- Azure
        self.az_box = QGroupBox(t("group.azure"))
        zf = QFormLayout(self.az_box)
        self.az_tenant = QLineEdit()
        self.az_tenant.setPlaceholderText(t("hint.optional"))
        self.az_sub = QComboBox()
        self.az_sub_btn = QPushButton(t("action.load"))
        srow = QHBoxLayout()
        srow.addWidget(self.az_sub, 1)
        srow.addWidget(self.az_sub_btn)
        self.az_target_rg = QLineEdit()
        self.az_target_rg.setPlaceholderText(t("hint.optional"))
        self.az_storage_rg = QLineEdit()
        self.az_storage_rg.setPlaceholderText(t("hint.optional"))
        zf.addRow(t("field.tenant"), self.az_tenant)
        zf.addRow(t("field.subscription"), srow)
        zf.addRow(t("field.target_rg"), self.az_target_rg)
        zf.addRow(t("field.storage_rg"), self.az_storage_rg)
        lay.addWidget(self.az_box)

        # --- destination
        self.dest_box = QGroupBox(t("group.destination"))
        dl = QVBoxLayout(self.dest_box)
        self.manual_row = QWidget()
        mr = QFormLayout(self.manual_row)
        mr.setContentsMargins(0, 0, 0, 0)
        self.container = QComboBox()
        self.container.setEditable(True)
        self.container_btn = QPushButton(t("action.load"))
        crow = QHBoxLayout()
        crow.addWidget(self.container, 1)
        crow.addWidget(self.container_btn)
        self.prefix = QLineEdit()
        self.prefix.setPlaceholderText(t("hint.optional"))
        mr.addRow(t("field.container"), crow)
        self.prefix_label = QLabel(t("field.prefix"))
        mr.addRow(self.prefix_label, self.prefix)
        dl.addWidget(self.manual_row)
        self.search_btn = QPushButton(t("action.search_destinations"))
        dl.addWidget(self.search_btn)
        self.candidates = QListWidget()
        self.candidates.setAccessibleName(t("group.destination"))
        self.candidates.setMinimumHeight(110)
        dl.addWidget(self.candidates)
        self.dest_label = QLabel(t("dest.none"))
        self.dest_label.setWordWrap(True)
        self.dest_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        dl.addWidget(self.dest_label)
        lay.addWidget(self.dest_box)

        # --- period
        pbox = QGroupBox(t("group.period"))
        pf = QFormLayout(pbox)
        now = QDateTime.currentDateTime()
        self.start = QDateTimeEdit(now.addSecs(-3600))
        self.end = QDateTimeEdit(now)
        self._unset = QDateTime.fromString("2000-01-01T00:00", "yyyy-MM-ddTHH:mm")
        for w in (self.start, self.end):
            w.setDisplayFormat("yyyy/MM/dd HH:mm")
            w.setCalendarPopup(True)
            w.setMinimumDateTime(self._unset)
            w.setSpecialValueText(t("hint.period_required"))  # shown while the value is "not entered"
        pf.addRow(t("field.start_jst"), self.start)
        pf.addRow(t("field.end_jst"), self.end)
        note = QLabel(t("period.note"))
        note.setWordWrap(True)
        pf.addRow(note)
        lay.addWidget(pbox)

        # --- output
        obox = QGroupBox(t("group.output"))
        of = QFormLayout(obox)
        self.out_zip = QRadioButton(t("output.raw_zip"))
        self.out_merged = QRadioButton(t("output.merged"))
        self.out_zip.setChecked(True)
        og = QButtonGroup(self)
        og.addButton(self.out_zip)
        og.addButton(self.out_merged)
        orow = QHBoxLayout()
        orow.addWidget(self.out_zip)
        orow.addWidget(self.out_merged)
        orow.addStretch()
        of.addRow(t("field.output_mode"), orow)
        self.out_excel = QCheckBox(t("output.excel"))
        self.out_excel.setToolTip(t("output.excel_note"))
        self.out_excel.setEnabled(False)  # merged output only
        of.addRow("", self.out_excel)
        self.output_note = QLabel(t("output.raw_zip_note"))
        self.output_note.setWordWrap(True)
        of.addRow(self.output_note)
        self.out_dir = QLineEdit(ctl.settings.default_output_dir)
        self.out_browse = QPushButton(t("action.browse"))
        drow = QHBoxLayout()
        drow.addWidget(self.out_dir, 1)
        drow.addWidget(self.out_browse)
        of.addRow(t("field.output_dir"), drow)
        self.basename = QLineEdit()
        self.basename.setPlaceholderText(t("hint.auto_name"))
        of.addRow(t("field.file_name"), self.basename)
        lay.addWidget(obox)

        self.message = QLabel("")
        self.message.setObjectName("warning")
        self.message.setWordWrap(True)
        lay.addWidget(self.message)
        self.submit_btn = QPushButton(t("action.submit"))
        self.submit_btn.setObjectName("primary")
        lay.addWidget(self.submit_btn, alignment=Qt.AlignmentFlag.AlignRight)
        lay.addStretch()

        # signals
        self.provider.currentIndexChanged.connect(self._provider_changed)
        self.log_type.currentIndexChanged.connect(self._reset_downstream)
        self.mode_auto.toggled.connect(self._reset_downstream)
        self.aws_account.textChanged.connect(self._reset_downstream)
        self.aws_region.currentTextChanged.connect(self._reset_downstream)
        self.waf_scope.currentIndexChanged.connect(self._reset_downstream)
        self.az_sub.currentIndexChanged.connect(self._reset_downstream)
        self.container.currentTextChanged.connect(self._reset_candidates)
        self.prefix.textChanged.connect(self._reset_candidates)
        self.out_zip.toggled.connect(self._output_changed)
        self.aws_check_btn.clicked.connect(self._check_aws)
        self.az_sub_btn.clicked.connect(self._load_subs)
        self.container_btn.clicked.connect(self._load_containers)
        self.search_btn.clicked.connect(self._search)
        self.candidates.currentItemChanged.connect(self._candidate_selected)
        self.out_browse.clicked.connect(self._browse)
        self.submit_btn.clicked.connect(self._submit)

        self._provider_changed()
        self._load_profiles()

    # ------------------------------------------------------------------ helpers
    def t(self, key: str, **kw: Any) -> str:
        return self.ctl.i18n.tr(key, **kw)

    def _provider(self) -> Provider:
        return Provider(self.provider.currentData())

    def _log_type(self) -> LogType:
        return LogType(self.log_type.currentData())

    def _ctx(self) -> Context:
        return Context(
            log_type=self._log_type(),
            aws_profile=self.aws_profile.currentText().strip(),
            aws_account_id=self.aws_account.text().strip(),
            aws_role_name=self.ctl.settings.aws_role_name,
            region=self.aws_region.currentText().strip(),
            waf_scope=WafScope(self.waf_scope.currentData()),
            azure_tenant_id=self.az_tenant.text().strip()
            or str(self.az_sub.currentData(Qt.ItemDataRole.UserRole + 1) or ""),
            azure_subscription_id=str(self.az_sub.currentData() or ""),
            azure_resource_group=(self.az_storage_rg if self.mode_manual.isChecked() else self.az_target_rg)
            .text()
            .strip(),
        )

    def _provider_changed(self) -> None:
        prov = self._provider()
        self.log_type.blockSignals(True)
        self.log_type.clear()
        for lt in LogType:
            if lt.provider is prov:
                self.log_type.addItem(self.t(f"logtype.{lt.value}"), lt)
        self.log_type.blockSignals(False)
        self.aws_box.setVisible(prov is Provider.AWS)
        self.az_box.setVisible(prov is Provider.AZURE)
        self._reset_downstream()

    def _reset_downstream(self, *_: Any) -> None:
        """Changing cloud/type/target clears downstream choices; late async results are dropped."""
        lt = self._log_type() if self.log_type.count() else None
        is_waf = lt is LogType.AWS_WAF
        self.waf_scope.setVisible(is_waf)
        self.waf_scope_label.setVisible(is_waf)
        self.manual_row.setVisible(self.mode_manual.isChecked())
        self.prefix.setVisible(self._provider() is Provider.AWS)
        self.prefix_label.setVisible(self._provider() is Provider.AWS)
        self.container.clear()
        for ch in ("containers",):
            self.tasks.invalidate(ch)
        self._reset_candidates()

    def _reset_candidates(self, *_: Any) -> None:
        self.tasks.invalidate("search")
        self.candidates.clear()
        self._candidate = None
        self._target_label = ""
        self.dest_label.setText(self.t("dest.none"))

    def _output_changed(self) -> None:
        merged = not self.out_zip.isChecked()
        self.out_excel.setEnabled(merged)
        if not merged:
            self.out_excel.setChecked(False)
        note = "output.merged_note" if merged else "output.raw_zip_note"
        self.output_note.setText(self.t(note) + ("\n" + self.t("output.excel_note") if merged else ""))

    def _err(self, err: CloudLogPickerError) -> None:
        self.message.setText(error_text(self.ctl.i18n, err))

    def _load_profiles(self) -> None:
        def ok(profiles: list[str]) -> None:
            cur = self.ctl.settings.aws_profile
            self.aws_profile.clear()
            self.aws_profile.addItems(profiles)
            if cur:
                self.aws_profile.setCurrentText(cur)

        self.tasks.run("profiles", self.ctl.discovery.aws_profiles, ok, lambda e: None)

    def _check_aws(self) -> None:
        try:
            validate_account_id(self.aws_account.text())
        except ValidationError as e:
            self._err(e)
            return
        if not self.ctl.settings.aws_role_name and not self.ctl.discovery.demo:
            self.message.setText(self.t("msg.role_not_set"))
            return
        ctx = self._ctx()
        self.aws_status.setText(self.t("status.checking"))
        self.tasks.run(
            "aws_check",
            lambda: self.ctl.discovery.check_aws(ctx),
            lambda acct: self.aws_status.setText(self.t("status.connected", account=acct)),
            lambda e: (self.aws_status.setText(self.t("status.failed")), self._err(e)),
        )

    def _load_subs(self) -> None:
        tenant = self.az_tenant.text().strip()

        def ok(subs: list[tuple[str, str, str]]) -> None:
            self.az_sub.clear()
            for sid, name, tid in subs:
                self.az_sub.addItem(f"{name} ({sid})", sid)
                # remember the subscription's tenant so the credential is pinned to it
                self.az_sub.setItemData(self.az_sub.count() - 1, tid, Qt.ItemDataRole.UserRole + 1)

        self.tasks.run("subs", lambda: self.ctl.discovery.azure_subscriptions(tenant), ok, self._err)

    def _load_containers(self) -> None:
        ctx = self._ctx()
        self.tasks.run(
            "containers",
            lambda: self.ctl.discovery.manual_containers(ctx),
            lambda items: (self.container.clear(), self.container.addItems(items)),
            self._err,
        )

    def _search(self) -> None:
        self.message.setText("")
        ctx = self._ctx()
        if self._provider() is Provider.AWS:
            try:
                validate_account_id(ctx.aws_account_id)
            except ValidationError as e:
                self._err(e)
                return
        elif not ctx.azure_subscription_id:
            self.message.setText(self.t("msg.select_subscription"))
            return
        self.candidates.clear()
        self.candidates.addItem(self.t("status.searching"))
        if self.mode_auto.isChecked():
            self.tasks.run("search", lambda: self.ctl.discovery.auto_candidates(ctx), self._show_auto, self._search_err)
        else:
            container = self.container.currentText().strip()
            if not container:
                self.candidates.clear()
                self.message.setText(self.t("msg.select_container"))
                return
            prefix = self.prefix.text().strip()
            self.tasks.run(
                "search",
                lambda: self.ctl.discovery.manual_targets(ctx, container, prefix),
                self._show_manual,
                self._search_err,
            )

    def _search_err(self, e: CloudLogPickerError) -> None:
        # Show the error where the results would be, so a failed search never looks like "no results".
        self.candidates.clear()
        it = QListWidgetItem(error_text(self.ctl.i18n, e))
        it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsSelectable)
        self.candidates.addItem(it)
        self._err(e)

    def _show_auto(self, items: list[DiscoveredDestination]) -> None:
        self.candidates.clear()
        if not items:
            self.candidates.addItem(self.t("dest.no_candidates"))
        for d in items:
            text = d.label + (
                "" if d.supported else f"  — {self.t('dest.unsupported')}: {self.t('reason.' + d.reason)}"
            )
            if d.destination is not None:
                text += f"\n    {d.destination.display()}"
            it = QListWidgetItem(text)
            it.setData(Qt.ItemDataRole.UserRole, (d.destination, d.selector) if d.supported else None)
            it.setData(Qt.ItemDataRole.UserRole + 1, d.label.split(" ")[0])
            if not d.supported:
                it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsSelectable)
            self.candidates.addItem(it)

    def _show_manual(self, items: list[ManualTarget]) -> None:
        self.candidates.clear()
        if not items:
            self.candidates.addItem(self.t("dest.no_candidates"))
        for m in items:
            it = QListWidgetItem(m.label)
            it.setData(Qt.ItemDataRole.UserRole, (m.destination, m.selector))
            it.setData(Qt.ItemDataRole.UserRole + 1, m.label.split("  (")[0].split(" / ")[-1])
            self.candidates.addItem(it)

    def _candidate_selected(self, cur: QListWidgetItem | None, _prev: Any = None) -> None:
        data = cur.data(Qt.ItemDataRole.UserRole) if cur else None
        self._candidate = data
        self._target_label = str(cur.data(Qt.ItemDataRole.UserRole + 1) or "") if cur else ""
        self.dest_label.setText(data[0].display() if data else self.t("dest.none"))

    def _browse(self) -> None:
        d = QFileDialog.getExistingDirectory(self, self.t("field.output_dir"), self.out_dir.text())
        if d:
            self.out_dir.setText(d)

    # ------------------------------------------------------------------ restore from history
    def restore(self, spec: JobSpec) -> None:
        """F19: restore conditions; period is cleared (must be re-entered)."""
        self.provider.setCurrentIndex(0 if spec.provider is Provider.AWS else 1)
        idx = self.log_type.findData(spec.log_type)
        self.log_type.setCurrentIndex(max(0, idx))
        (self.mode_auto if spec.mode is DestinationMode.AUTO else self.mode_manual).setChecked(True)
        if spec.provider is Provider.AWS:
            self.aws_profile.setCurrentText(spec.aws_profile or "")
            self.aws_account.setText(spec.selector.aws_account_id or "")
            if spec.selector.regions:
                self.aws_region.setCurrentText(spec.selector.regions[0])
        else:
            self.az_tenant.setText(spec.azure_tenant_id or "")
            if spec.azure_subscription_id:
                self.az_sub.clear()
                self.az_sub.addItem(spec.azure_subscription_id, spec.azure_subscription_id)
        (self.out_zip if spec.output_mode is OutputMode.RAW_ZIP else self.out_merged).setChecked(True)
        self.out_excel.setChecked(spec.output_mode is OutputMode.MERGED and spec.excel_output)
        self.out_dir.setText(spec.output_dir)
        self._reset_candidates()
        it = QListWidgetItem(self.t("dest.restored", dest=spec.destination.display()))
        it.setData(Qt.ItemDataRole.UserRole, (spec.destination, spec.selector))
        it.setData(Qt.ItemDataRole.UserRole + 1, spec.target_label)
        self.candidates.addItem(it)
        self.candidates.setCurrentItem(it)
        self.basename.clear()
        self.start.setDateTime(self._unset)  # period must be re-entered (F19)
        self.end.setDateTime(self._unset)
        self.message.setText(self.t("msg.restored_reenter_period"))

    # ------------------------------------------------------------------ submit
    def build_spec(self) -> JobSpec:
        if self._candidate is None:
            raise ValidationError(self.t("msg.select_destination"))
        dest, sel = self._candidate
        s_qt, e_qt = self.start.dateTime(), self.end.dateTime()
        if not s_qt.isValid() or not e_qt.isValid() or self._unset in (s_qt, e_qt):
            raise ValidationError(self.t("msg.enter_period"))
        start = datetime.fromisoformat(s_qt.toString("yyyy-MM-ddTHH:mm"))
        end = datetime.fromisoformat(e_qt.toString("yyyy-MM-ddTHH:mm"))
        if end <= start:
            raise ValidationError(self.t("msg.end_after_start"))
        period = period_from_jst(start, end)
        out_dir = self.out_dir.text().strip()
        if not out_dir or not Path(out_dir).is_absolute():
            raise ValidationError(self.t("msg.output_dir_required"))
        st = self.ctl.settings
        prov = self._provider()
        if prov is Provider.AWS:
            validate_account_id(self.aws_account.text())
            if not st.aws_role_name and not self.ctl.discovery.demo:
                raise ValidationError(self.t("msg.role_not_set"))
        ctx = self._ctx()
        spec = JobSpec(
            log_type=self._log_type(),
            mode=DestinationMode.AUTO if self.mode_auto.isChecked() else DestinationMode.MANUAL,
            output_mode=OutputMode.RAW_ZIP if self.out_zip.isChecked() else OutputMode.MERGED,
            period=period,
            destination=dest,
            selector=sel,
            output_dir=out_dir,
            output_basename="pending",
            workspace_root="",
            parallelism=st.parallelism,
            max_retries=st.max_retries,
            aws_profile=ctx.aws_profile or None if prov is Provider.AWS else None,
            aws_role_name=(st.aws_role_name or "DemoRole") if prov is Provider.AWS else None,
            azure_tenant_id=ctx.azure_tenant_id or None,
            azure_subscription_id=ctx.azure_subscription_id or None,
            target_label=self._target_label,
            excel_output=self.out_excel.isEnabled() and self.out_excel.isChecked(),
        )
        base = self.basename.text().strip() or auto_basename(spec)
        validate_basename(base)
        from dataclasses import replace

        return replace(spec, output_basename=base, workspace_root=str(workspace_root_for(out_dir, st.workspace_dir)))

    def _submit(self) -> None:
        self.message.setText("")
        try:
            spec = self.build_spec()
        except CloudLogPickerError as e:
            self._err(e)
            return
        jid = self.ctl.manager.submit(spec)
        self.message.setText(self.t("msg.queued"))
        self.submitted.emit(jid)

    def default_period(self) -> None:
        now = datetime.now()
        self.start.setDateTime(QDateTime(now - timedelta(hours=1)))
        self.end.setDateTime(QDateTime(now))


__all__ = ["RetrievePage", "utc_to_jst"]
