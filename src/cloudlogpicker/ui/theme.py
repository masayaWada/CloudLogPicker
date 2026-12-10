"""Light / dark / follow-OS theme, applied without restart."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication

BLUE = "#0099F0"
TEAL = "#00A99F"
NAVY = "#123D59"


def apply_theme(app: QGuiApplication, theme: str) -> None:
    hints = app.styleHints()
    scheme = {"light": Qt.ColorScheme.Light, "dark": Qt.ColorScheme.Dark}.get(theme, Qt.ColorScheme.Unknown)
    if hasattr(hints, "setColorScheme"):
        hints.setColorScheme(scheme)  # Unknown = follow OS
    dark = hints.colorScheme() == Qt.ColorScheme.Dark
    side_bg = "#0E2233" if dark else NAVY
    app.setStyleSheet(  # type: ignore[attr-defined]
        f"""
        QListWidget#sidebar {{ background: {side_bg}; color: #FFFFFF; border: none; font-size: 14px; outline: 0; }}
        QListWidget#sidebar::item {{ padding: 10px 14px; border: none; }}
        QListWidget#sidebar::item:selected {{ background: {BLUE}; color: #FFFFFF; border: none; }}
        QTableView {{ outline: 0; }}
        QTableView::item {{ padding: 0 6px; border: none; }}
        QTableView::item:selected {{ background: {BLUE}; color: #FFFFFF; border: none; }}
        QLabel#demoBanner {{ background: #B00020; color: #FFFFFF; padding: 4px; font-weight: bold; }}
        QLabel#pageTitle {{ font-size: 20px; font-weight: 600; }}
        QLabel#warning {{ color: #C62828; }}
        QPushButton#primary {{ background: {TEAL}; color: #FFFFFF; padding: 6px 14px; border-radius: 4px; }}
        QPushButton#primary:disabled {{ background: #9E9E9E; }}
        """
    )
