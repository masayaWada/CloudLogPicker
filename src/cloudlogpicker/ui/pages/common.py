from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QMessageBox, QTableWidget, QTableWidgetItem, QWidget

from cloudlogpicker.domain.errors import CloudLogPickerError, ValidationError
from cloudlogpicker.domain.timeutil import utc_to_jst
from cloudlogpicker.ui.i18n import Translator

# Columns grow to fit their contents up to this width; longer values stay
# readable through the cell tooltip instead of being silently elided.
MAX_COLUMN_WIDTH = 360


def title(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setObjectName("pageTitle")
    lbl.setAccessibleName(text)
    return lbl


def error_text(tr: Translator, err: CloudLogPickerError) -> str:
    return tr.tr(f"error.{err.code.value}") + (f" ({err.safe_message})" if err.safe_message else "")


def show_error(parent: QWidget, tr: Translator, err: CloudLogPickerError) -> None:
    QMessageBox.warning(parent, tr.tr("app.name"), error_text(tr, err))


def format_jst_timestamp(value: str | None) -> str:
    """Show a stored UTC ISO 8601 timestamp as JST; never hide a value we cannot parse."""
    if not value:
        return ""
    try:
        return f"{utc_to_jst(datetime.fromisoformat(value)):%Y/%m/%d %H:%M}"
    except (ValueError, ValidationError):
        return value


def fill_row(table: QTableWidget, row: int, values: Sequence[str], job_id: str) -> None:
    for col, text in enumerate(values):
        item = QTableWidgetItem(text)
        item.setToolTip(text)
        item.setData(Qt.ItemDataRole.UserRole, job_id)
        table.setItem(row, col, item)


def fit_columns(table: QTableWidget) -> None:
    # Leave the last section alone: resizing it would override stretchLastSection.
    for col in range(table.columnCount() - 1):
        table.resizeColumnToContents(col)
        if table.columnWidth(col) > MAX_COLUMN_WIDTH:
            table.setColumnWidth(col, MAX_COLUMN_WIDTH)
