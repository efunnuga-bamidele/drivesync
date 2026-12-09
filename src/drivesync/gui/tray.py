"""System tray icon: status at a glance plus quick actions."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from drivesync import APP_NAME
from drivesync.gui.controller import AgentController

STATE_COLOURS = {
    "ok": "#27ae60",
    "syncing": "#2d7ff9",
    "error": "#e74c3c",
    "paused": "#95a5a6",
    "offline": "#e67e22",
}


def badge_icon(base: QIcon, colour: str | None) -> QIcon:
    pix = base.pixmap(64, 64)
    if colour is None:
        return QIcon(pix)
    out = QPixmap(pix)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor(colour))
    p.setPen(QColor("white"))
    p.drawEllipse(38, 38, 24, 24)
    p.end()
    return QIcon(out)


def overall_state(status: dict[str, Any], available: bool) -> str:
    if not available:
        return "offline"
    if status.get("paused"):
        return "paused"
    states = [f["state"] for f in status.get("folders", [])]
    if "running" in states:
        return "syncing"
    if "error" in states:
        return "error"
    return "ok"


class Tray(QSystemTrayIcon):
    def __init__(
        self,
        controller: AgentController,
        base_icon: QIcon,
        open_window: Callable[[], None],
        quit_app: Callable[[], None],
    ) -> None:
        super().__init__(base_icon)
        self.controller = controller
        self._base = base_icon
        self._icons = {k: badge_icon(base_icon, c) for k, c in STATE_COLOURS.items()}
        self.setToolTip(APP_NAME)

        menu = QMenu()
        self.status_action = QAction("Starting…", menu)
        self.status_action.setEnabled(False)
        menu.addAction(self.status_action)
        menu.addSeparator()
        sync_all = QAction("Sync all now", menu)
        sync_all.triggered.connect(lambda: controller.send("run_now"))
        self.pause_action = QAction("Pause for 1 hour", menu)
        self.pause_action.triggered.connect(self._toggle_pause)
        open_action = QAction(f"Open {APP_NAME}", menu)
        open_action.triggered.connect(open_window)
        quit_action = QAction("Close window (sync keeps running)", menu)
        quit_action.triggered.connect(quit_app)
        for a in (sync_all, self.pause_action, open_action):
            menu.addAction(a)
        menu.addSeparator()
        menu.addAction(quit_action)
        self.setContextMenu(menu)
        self._menu = menu
        self.activated.connect(
            lambda reason: (
                open_window() if reason == QSystemTrayIcon.ActivationReason.Trigger else None
            )
        )
        controller.status_changed.connect(self._update)
        controller.availability_changed.connect(lambda _ok: self._update(controller.last_status))

    def _toggle_pause(self) -> None:
        if self.controller.last_status.get("paused"):
            self.controller.send("resume")
        else:
            self.controller.send("pause", minutes=60)

    def _update(self, status: dict[str, Any]) -> None:
        state = overall_state(status, bool(self.controller.available))
        self.setIcon(self._icons[state])
        text = {
            "ok": "All folders up to date",
            "syncing": "Syncing…",
            "error": "Some folders need attention",
            "paused": "Paused",
            "offline": "Background sync is not running",
        }[state]
        self.status_action.setText(text)
        self.setToolTip(f"{APP_NAME} — {text}")
        self.pause_action.setText("Resume syncing" if status.get("paused") else "Pause for 1 hour")
