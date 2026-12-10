"""Per-OS-user single instance via QLocalServer; second launch asks the first to show itself."""

from __future__ import annotations

import getpass
import hashlib

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket


def server_name() -> str:
    user = getpass.getuser()
    return "CloudLogPicker-" + hashlib.sha256(user.encode("utf-8")).hexdigest()[:16]


class SingleInstance(QObject):
    activate_requested = Signal()

    def __init__(self, name: str | None = None) -> None:
        super().__init__()
        self.name = name or server_name()
        self.server: QLocalServer | None = None

    def try_primary(self) -> bool:
        sock = QLocalSocket(self)
        sock.connectToServer(self.name)
        if sock.waitForConnected(300):
            sock.write(b"activate\n")
            sock.flush()
            sock.waitForBytesWritten(300)
            sock.disconnectFromServer()
            sock.deleteLater()
            return False
        sock.deleteLater()
        QLocalServer.removeServer(self.name)  # stale socket after crash
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        if not self.server.listen(self.name):
            return False
        self.server.newConnection.connect(self._on_conn)
        return True

    def _on_conn(self) -> None:
        assert self.server is not None
        conn = self.server.nextPendingConnection()
        if conn is not None:
            conn.readyRead.connect(self._on_ready)
            conn.disconnected.connect(conn.deleteLater)

    def _on_ready(self) -> None:
        conn = self.sender()
        if isinstance(conn, QLocalSocket):
            conn.readAll()
            self.activate_requested.emit()

    def close(self) -> None:
        if self.server is not None:
            self.server.close()
