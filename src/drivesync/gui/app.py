"""Starts the app window, makes sure the agent runs, and wires up the tray."""

from __future__ import annotations

import logging
import sys
from importlib import resources

from PySide6.QtCore import QTimer
from PySide6.QtGui import QIcon
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon

from drivesync import APP_NAME, __version__, updater
from drivesync.config import AppConfig, db_path, rclone_config_path, socket_path
from drivesync.db import StateDB
from drivesync.desktop import DESKTOP_ID, ensure_desktop_entry
from drivesync.engine.rclone import RcloneNotFound, find_rclone
from drivesync.gui.account import GoogleAccount
from drivesync.gui.controller import AgentController, ensure_agent_running
from drivesync.gui.main_window import MainWindow
from drivesync.gui.tray import Tray

log = logging.getLogger(__name__)
INSTANCE_KEY = "drivesync-gui"


def app_icon() -> QIcon:
    themed = QIcon.fromTheme("drivesync")
    if not themed.isNull():
        return themed
    path = resources.files("drivesync") / "resources" / "drivesync.svg"
    return QIcon(str(path))


class ConfigStore:
    """The window's view of config.toml (re-read before every change)."""

    def get(self) -> AppConfig:
        return AppConfig.load()

    def save(self, cfg: AppConfig) -> None:
        cfg.save()


def _already_running() -> bool:
    sock = QLocalSocket()
    sock.connectToServer(INSTANCE_KEY)
    if sock.waitForConnected(300):
        sock.write(b"show")
        sock.flush()
        sock.waitForBytesWritten(300)
        return True
    return False


def run_gui() -> int:
    logging.basicConfig(level=logging.INFO)
    # Must happen before QApplication exists: Qt registers the app with the desktop
    # portal at start-up using this name, and the portal needs a matching menu entry.
    if ensure_desktop_entry():
        QApplication.setDesktopFileName(DESKTOP_ID)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    app.setQuitOnLastWindowClosed(False)

    if _already_running():
        return 0
    QLocalServer.removeServer(INSTANCE_KEY)
    instance = QLocalServer()
    instance.listen(INSTANCE_KEY)

    icon = app_icon()
    app.setWindowIcon(icon)
    store = ConfigStore()
    db = StateDB(db_path())

    try:
        account: GoogleAccount | None = GoogleAccount(find_rclone(), rclone_config_path())
    except RcloneNotFound as exc:
        account = None
        QMessageBox.warning(None, APP_NAME, str(exc))

    controller = AgentController(socket_path())

    def start_agent() -> None:
        how = ensure_agent_running(store.get().general.start_on_login)
        log.info("agent started via %s", how)
        QTimer.singleShot(1500, controller.refresh)

    window = MainWindow(controller, db, account, store.get, store.save, start_agent, icon)

    def _show_from_second_launch() -> None:
        instance.nextPendingConnection()
        window.show_and_raise()

    instance.newConnection.connect(_show_from_second_launch)

    def quit_app() -> None:
        window.hide_on_close = False
        window.close()
        app.quit()

    tray: Tray | None = None
    if QSystemTrayIcon.isSystemTrayAvailable():
        tray = Tray(controller, icon, window.show_and_raise, quit_app)
        tray.show()
    else:
        window.hide_on_close = False  # no tray: closing the window quits the app

    controller.start()
    if not controller.available:
        start_agent()
    window.show_and_raise()

    if store.get().general.check_updates and updater.running_appimage():
        QTimer.singleShot(5000, lambda: window.settings.check_for_updates(quiet=True))

    code = app.exec()
    db.close()
    del tray
    return int(code)
