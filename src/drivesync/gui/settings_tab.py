"""Settings tab: Google account, sync limits, notifications, startup and updates."""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import replace

from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from drivesync import __version__, updater
from drivesync.agent import systemd
from drivesync.config import AppConfig, GeneralConfig, data_dir
from drivesync.gui.account import GoogleAccount
from drivesync.gui.fmt import human_bytes

CLIENT_ID_HELP = "https://rclone.org/drive/#making-your-own-client-id"


class _UpdateSignals(QObject):
    found = Signal(object)
    none = Signal()
    failed = Signal(str)
    progress = Signal(int, int)
    installed = Signal(str)


class SettingsTab(QWidget):
    saved = Signal()

    def __init__(
        self,
        account: GoogleAccount | None,
        get_config: Callable[[], AppConfig],
        save_config: Callable[[AppConfig], None],
    ) -> None:
        super().__init__()
        self.account = account
        self._get_config = get_config
        self._save_config = save_config
        self._release: updater.Release | None = None

        # --- Google account
        self.account_label = QLabel("Checking…")
        self.quota_label = QLabel()
        self.connect_btn = QPushButton("Connect Google account")
        self.disconnect_btn = QPushButton("Disconnect")
        self.auth_link = QLabel()
        self.auth_link.setOpenExternalLinks(True)
        self.auth_link.setWordWrap(True)
        self.remote_name = QLineEdit()
        self.client_id = QLineEdit()
        self.client_id.setPlaceholderText("optional — recommended for large folders")
        self.client_secret = QLineEdit()
        self.client_secret.setEchoMode(QLineEdit.EchoMode.Password)
        acc_buttons = QHBoxLayout()
        acc_buttons.addWidget(self.connect_btn)
        acc_buttons.addWidget(self.disconnect_btn)
        acc_buttons.addStretch(1)
        acc = QGroupBox("Google account")
        acc_form = QFormLayout(acc)
        acc_form.addRow("Status", self.account_label)
        acc_form.addRow("Storage", self.quota_label)
        acc_form.addRow("", acc_buttons)
        acc_form.addRow("", self.auth_link)
        acc_form.addRow("rclone remote name", self.remote_name)
        acc_form.addRow("Own Google client ID", self.client_id)
        acc_form.addRow("Client secret", self.client_secret)
        help_lbl = QLabel(
            f'<a href="{CLIENT_ID_HELP}">How to make your own client ID (free, '
            "avoids Google speed limits)</a>"
        )
        help_lbl.setOpenExternalLinks(True)
        acc_form.addRow("", help_lbl)

        # --- Sync
        self.bwlimit = QLineEdit()
        self.bwlimit.setPlaceholderText("e.g. 2M   or   08:00,1M 18:00,off   (empty = no limit)")
        self.max_parallel = QSpinBox()
        self.max_parallel.setRange(1, 8)
        self.scan_interval = QSpinBox()
        self.scan_interval.setRange(5, 7 * 24 * 60)
        self.scan_interval.setSuffix(" min")
        self.skip_gdocs = QCheckBox(
            "Skip Google Docs/Sheets/Slides (they can't be downloaded as normal files)"
        )
        sync = QGroupBox("Sync")
        sync_form = QFormLayout(sync)
        sync_form.addRow("Upload speed limit", self.bwlimit)
        sync_form.addRow("Folders synced at once", self.max_parallel)
        sync_form.addRow("Full file check every", self.scan_interval)
        sync_form.addRow("", self.skip_gdocs)

        # --- Notifications & system
        self.notify_fail = QCheckBox("Tell me when a sync fails")
        self.notify_ok = QCheckBox("Tell me when files were synced")
        self.start_login = QCheckBox("Keep syncing in the background, also after restart")
        self.check_updates = QCheckBox("Check for DriveSync updates")
        self.update_btn = QPushButton("Check now")
        self.update_label = QLabel(f"Version {__version__}")
        self.update_progress = QProgressBar()
        self.update_progress.setVisible(False)
        logs_btn = QPushButton("Open log folder")
        logs_btn.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(data_dir())))
        )
        upd_row = QHBoxLayout()
        upd_row.addWidget(self.update_label, 1)
        upd_row.addWidget(self.update_btn)
        system = QGroupBox("Notifications and system")
        sys_layout = QVBoxLayout(system)
        for w in (self.notify_fail, self.notify_ok, self.start_login, self.check_updates):
            sys_layout.addWidget(w)
        sys_layout.addLayout(upd_row)
        sys_layout.addWidget(self.update_progress)
        sys_layout.addWidget(logs_btn, 0, Qt.AlignmentFlag.AlignLeft)

        self.save_btn = QPushButton("Save settings")
        self.save_btn.setDefault(True)
        self.save_btn.clicked.connect(self.save)

        layout = QVBoxLayout(self)
        layout.addWidget(acc)
        layout.addWidget(sync)
        layout.addWidget(system)
        layout.addStretch(1)
        layout.addWidget(self.save_btn, 0, Qt.AlignmentFlag.AlignRight)

        self._upd = _UpdateSignals()
        self._upd.found.connect(self._update_found)
        self._upd.none.connect(
            lambda: self.update_label.setText(
                f"Version {__version__} — you have the latest version."
            )
        )
        self._upd.failed.connect(lambda m: self.update_label.setText(m))
        self._upd.progress.connect(self._update_progress)
        self._upd.installed.connect(self._update_installed)
        self.update_btn.clicked.connect(self.check_for_updates)

        if account:
            self.connect_btn.clicked.connect(self._connect)
            self.disconnect_btn.clicked.connect(self._disconnect)
            account.status.connect(self._account_status)
            account.quota.connect(self._quota)
            account.failed.connect(self._account_failed)
            account.connected.connect(self._account_connected)
            account.auth_url.connect(
                lambda url: self.auth_link.setText(
                    f'If your browser did not open, <a href="{url}">click here to sign in</a>.'
                )
            )
        else:
            self.account_label.setText("rclone not found — install it or use the AppImage.")
            self.connect_btn.setEnabled(False)
            self.disconnect_btn.setEnabled(False)
        self.load()

    # ---- load / save --------------------------------------------------------
    def load(self) -> None:
        g = self._get_config().general
        self.remote_name.setText(g.remote_name)
        self.client_id.setText(g.client_id)
        self.client_secret.setText(g.client_secret)
        self.bwlimit.setText(g.bwlimit)
        self.max_parallel.setValue(g.max_parallel)
        self.scan_interval.setValue(g.scan_interval_minutes)
        self.skip_gdocs.setChecked(g.skip_gdocs)
        self.notify_fail.setChecked(g.notify_on_failure)
        self.notify_ok.setChecked(g.notify_on_success)
        self.start_login.setChecked(g.start_on_login)
        self.check_updates.setChecked(g.check_updates)
        if self.account:
            self.account.check(g.remote_name)

    def current_general(self) -> GeneralConfig:
        g = self._get_config().general
        return replace(
            g,
            remote_name=self.remote_name.text().strip() or "gdrive",
            client_id=self.client_id.text().strip(),
            client_secret=self.client_secret.text().strip(),
            bwlimit=self.bwlimit.text().strip(),
            max_parallel=self.max_parallel.value(),
            scan_interval_minutes=self.scan_interval.value(),
            skip_gdocs=self.skip_gdocs.isChecked(),
            notify_on_failure=self.notify_fail.isChecked(),
            notify_on_success=self.notify_ok.isChecked(),
            start_on_login=self.start_login.isChecked(),
            check_updates=self.check_updates.isChecked(),
        )

    def save(self) -> bool:
        cfg = self._get_config()
        before = cfg.general.start_on_login
        cfg.general = self.current_general()
        errors = cfg.validate()
        if errors:
            QMessageBox.warning(self, "Cannot save", "\n".join(errors))
            return False
        self._save_config(cfg)
        if cfg.general.start_on_login != before and systemd.available():
            try:
                msg = systemd.install() if cfg.general.start_on_login else systemd.uninstall()
                QMessageBox.information(self, "DriveSync", msg)
            except RuntimeError as exc:
                QMessageBox.warning(self, "DriveSync", str(exc))
        self.saved.emit()
        return True

    # ---- account ------------------------------------------------------------
    def _connect(self) -> None:
        if not self.save():
            return
        assert self.account is not None
        self.account_label.setText("Waiting for you to sign in to Google in your browser…")
        self.connect_btn.setEnabled(False)
        self.account.connect_account(self._get_config().general)

    def _disconnect(self) -> None:
        assert self.account is not None
        answer = QMessageBox.question(
            self,
            "Disconnect",
            "Disconnect Google Drive? Syncing stops until you connect again."
            " Your files are not touched.",
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.account.disconnect_account(self._get_config().general.remote_name)

    def _account_status(self, ok: bool) -> None:
        self.account_label.setText("✅ Connected" if ok else "Not connected")
        self.connect_btn.setEnabled(True)
        self.connect_btn.setText("Reconnect" if ok else "Connect Google account")
        self.disconnect_btn.setEnabled(ok)
        if not ok:
            self.quota_label.setText("")

    def _quota(self, q: dict[str, object]) -> None:
        used, total = q.get("used"), q.get("total")
        if isinstance(used, int) and isinstance(total, int) and total:
            self.quota_label.setText(
                f"{human_bytes(used)} of {human_bytes(total)} used ({used * 100 // total}%)"
            )

    def _account_connected(self) -> None:
        self.auth_link.setText("")
        assert self.account is not None
        self.account.check(self._get_config().general.remote_name)

    def _account_failed(self, message: str) -> None:
        self.connect_btn.setEnabled(True)
        self.account_label.setText(f"Could not connect: {message}")

    # ---- updates --------------------------------------------------------------
    def check_for_updates(self, quiet: bool = False) -> None:
        self.update_btn.setEnabled(False)
        self.update_label.setText("Checking for updates…")
        sig = self._upd

        def work() -> None:
            try:
                release = updater.check_latest()
            except updater.UpdateError as exc:
                sig.failed.emit(str(exc) if not quiet else f"Version {__version__}")
                return
            if release:
                sig.found.emit(release)
            else:
                sig.none.emit()

        threading.Thread(target=work, daemon=True).start()

    def _update_found(self, release: updater.Release) -> None:
        self._release = release
        self.update_btn.setEnabled(True)
        if updater.running_appimage() and release.appimage_url:
            self.update_label.setText(f"Version {release.version} is available.")
            self.update_btn.setText(f"Install {release.version}")
            self.update_btn.clicked.disconnect()
            self.update_btn.clicked.connect(self._install_update)
        else:
            self.update_label.setText(
                f'Version {release.version} is available: <a href="{release.page_url}">download</a>'
            )
            self.update_label.setOpenExternalLinks(True)

    def _install_update(self) -> None:
        release = self._release
        if release is None:
            return
        self.update_btn.setEnabled(False)
        self.update_progress.setVisible(True)
        sig = self._upd

        def work() -> None:
            try:
                path = updater.install_update(release, progress=sig.progress.emit)
            except Exception as exc:
                sig.failed.emit(f"Update failed: {exc}")
                return
            sig.installed.emit(str(path))

        threading.Thread(target=work, daemon=True).start()

    def _update_progress(self, done: int, total: int) -> None:
        self.update_progress.setMaximum(max(total, 1))
        self.update_progress.setValue(done)

    def _update_installed(self, _path: str) -> None:
        self.update_progress.setVisible(False)
        self.update_label.setText("Update installed. Restart DriveSync to use it.")
        if systemd.is_installed():
            systemd.install(enable_linger=False)  # restarts the agent on the new build
