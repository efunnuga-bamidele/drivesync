"""Bridges the window to the agent: polls status and forwards commands."""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from typing import Any, Protocol

from PySide6.QtCore import QObject, QTimer, Signal

from drivesync.agent import systemd
from drivesync.agent.ipc import AgentError, AgentUnavailable, IpcClient

log = logging.getLogger(__name__)


class Client(Protocol):
    def call(self, cmd: str, **args: Any) -> Any: ...


class AgentController(QObject):
    status_changed = Signal(dict)
    availability_changed = Signal(bool)
    error = Signal(str)

    def __init__(self, socket: Path, client: Client | None = None, poll_ms: int = 2000) -> None:
        super().__init__()
        self.client: Client = client or IpcClient(socket, timeout=2)
        self.available: bool | None = None
        self.last_status: dict[str, Any] = {"folders": [], "paused": False}
        self._timer = QTimer(self)
        self._timer.setInterval(poll_ms)
        self._timer.timeout.connect(self.refresh)

    def start(self) -> None:
        self.refresh()
        self._timer.start()

    def refresh(self) -> None:
        try:
            status = self.client.call("status")
        except AgentUnavailable:
            self._set_available(False)
            return
        except AgentError as exc:
            self.error.emit(str(exc))
            return
        self._set_available(True)
        self.last_status = status
        self.status_changed.emit(status)

    def _set_available(self, value: bool) -> None:
        if value != self.available:
            self.available = value
            self.availability_changed.emit(value)

    def send(self, cmd: str, **args: Any) -> Any:
        try:
            result = self.client.call(cmd, **args)
        except AgentUnavailable:
            self._set_available(False)
            self.error.emit("The background agent is not running.")
            return None
        except AgentError as exc:
            self.error.emit(str(exc))
            return None
        QTimer.singleShot(150, self.refresh)
        return result

    def folder_status(self, folder_id: str) -> dict[str, Any] | None:
        for f in self.last_status.get("folders", []):
            if f.get("id") == folder_id:
                return dict(f)
        return None


def ensure_agent_running(install_service: bool) -> str:
    """Start the agent: via systemd when possible, otherwise as a detached process."""
    if systemd.available():
        if systemd.is_installed() and systemd.start():
            return "systemd"
        if install_service:
            try:
                systemd.install()
                return "systemd"
            except RuntimeError as exc:
                log.warning("could not install service: %s", exc)
    subprocess.Popen(
        systemd.agent_command(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        close_fds=True,
    )
    return "process"
