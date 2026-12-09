"""Main window: banner + four tabs; closing hides to the tray (syncing continues)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QCloseEvent, QIcon
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from drivesync import APP_NAME, __version__
from drivesync.config import AppConfig
from drivesync.db import StateDB
from drivesync.gui.account import GoogleAccount
from drivesync.gui.activity_tab import ActivityTab
from drivesync.gui.controller import AgentController
from drivesync.gui.files_tab import FilesTab
from drivesync.gui.folders_tab import FoldersTab
from drivesync.gui.settings_tab import SettingsTab


class MainWindow(QMainWindow):
    def __init__(
        self,
        controller: AgentController,
        db: StateDB,
        account: GoogleAccount | None,
        get_config: Callable[[], AppConfig],
        save_config: Callable[[AppConfig], None],
        start_agent: Callable[[], None],
        icon: QIcon,
    ) -> None:
        super().__init__()
        self.controller = controller
        self._start_agent = start_agent
        self.hide_on_close = True
        self.setWindowTitle(f"{APP_NAME} {__version__}")
        self.setWindowIcon(icon)
        self.resize(1000, 640)

        # banner shown when the agent is down or nothing is set up yet
        self.banner = QFrame()
        self.banner.setStyleSheet("QFrame { background: #fff4e5; border-radius: 6px; }")
        self.banner_text = QLabel()
        self.banner_text.setWordWrap(True)
        self.banner_btn = QPushButton("Start background sync")
        self.banner_btn.clicked.connect(self._start_agent)
        b = QHBoxLayout(self.banner)
        b.addWidget(self.banner_text, 1)
        b.addWidget(self.banner_btn)
        self.banner.setVisible(False)

        self.folders = FoldersTab(controller, get_config, save_config)
        self.files = FilesTab(controller, db, get_config)
        self.activity = ActivityTab(db, get_config)
        self.settings = SettingsTab(account, get_config, save_config)
        self.tabs = QTabWidget()
        self.tabs.addTab(self.folders, "Folders")
        self.tabs.addTab(self.files, "Files")
        self.tabs.addTab(self.activity, "Activity")
        self.tabs.addTab(self.settings, "Settings")
        self.tabs.currentChanged.connect(self._tab_changed)

        central = QWidget()
        layout = QVBoxLayout(central)
        layout.addWidget(self.banner)
        layout.addWidget(self.tabs, 1)
        self.setCentralWidget(central)

        self.status_label = QLabel()
        self.statusBar().addWidget(self.status_label, 1)

        self.folders.config_changed.connect(self._config_changed)
        self.settings.saved.connect(self._config_changed)
        controller.availability_changed.connect(self._availability)
        controller.status_changed.connect(self._status)
        controller.error.connect(lambda m: self.statusBar().showMessage(m, 8000))

    def _config_changed(self) -> None:
        self.controller.send("reload")
        self.files.reload_folders()
        self.activity.refresh()

    def _tab_changed(self, index: int) -> None:
        widget = self.tabs.widget(index)
        if widget is self.files:
            self.files.refresh()
        elif widget is self.activity:
            self.activity.refresh()

    def _availability(self, ok: bool) -> None:
        self.banner.setVisible(not ok)
        if not ok:
            self.banner_text.setText(
                "<b>Background sync is not running.</b> Your folders will not be backed up"
                " until it starts."
            )
        self.folders.setEnabled(True)

    def _status(self, status: dict[str, Any]) -> None:
        folders = status.get("folders", [])
        running = sum(1 for f in folders if f["state"] == "running")
        errors = sum(1 for f in folders if f["state"] == "error")
        if status.get("paused"):
            text = "⏸ Paused"
        elif running:
            text = f"🔄 Syncing {running} folder(s)…"
        elif errors:
            text = f"⚠ {errors} folder(s) need attention"
        elif folders:
            text = "✅ All folders up to date"
        else:
            text = "Add a folder to start backing up"
        self.status_label.setText(text)

    def show_and_raise(self) -> None:
        self.show()
        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.hide_on_close:
            event.ignore()
            self.hide()
        else:
            event.accept()
