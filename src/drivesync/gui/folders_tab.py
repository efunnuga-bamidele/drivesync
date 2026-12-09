"""Folders tab: the list of synced folders and their live state."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from drivesync.config import AppConfig, FolderConfig, Mode
from drivesync.gui.controller import AgentController
from drivesync.gui.fmt import FOLDER_STATE_TEXT, interval_text, progress_text, relative_time
from drivesync.gui.folder_dialog import FolderDialog

COLUMNS = ["Folder", "Google Drive", "Mode", "Frequency", "Status", "Last sync", "Next sync"]


class FoldersTab(QWidget):
    config_changed = Signal()

    def __init__(
        self,
        controller: AgentController,
        get_config: Callable[[], AppConfig],
        save_config: Callable[[AppConfig], None],
    ) -> None:
        super().__init__()
        self.controller = controller
        self._get_config = get_config
        self._save_config = save_config

        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.table.doubleClicked.connect(lambda _i: self.edit_folder())
        self.table.itemSelectionChanged.connect(self._update_buttons)

        self.empty = QLabel(
            "No folders yet. Click <b>Add folder</b> to choose what to back up to Google Drive."
        )
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.add_btn = QPushButton("Add folder")
        self.edit_btn = QPushButton("Edit")
        self.remove_btn = QPushButton("Remove")
        self.toggle_btn = QPushButton("Turn off")
        self.sync_btn = QPushButton("Sync now")
        self.force_btn = QPushButton("Force next run")
        self.force_btn.setToolTip(
            "Use only after a safety stop, once you have checked that the changes are expected."
        )
        self.sync_all_btn = QPushButton("Sync all now")
        self.add_btn.clicked.connect(self.add_folder)
        self.edit_btn.clicked.connect(self.edit_folder)
        self.remove_btn.clicked.connect(self.remove_folder)
        self.toggle_btn.clicked.connect(self.toggle_folder)
        self.sync_btn.clicked.connect(lambda: self._run(force=False))
        self.force_btn.clicked.connect(lambda: self._run(force=True))
        self.sync_all_btn.clicked.connect(lambda: self.controller.send("run_now"))

        buttons = QHBoxLayout()
        for b in (self.add_btn, self.edit_btn, self.remove_btn, self.toggle_btn):
            buttons.addWidget(b)
        buttons.addStretch(1)
        for b in (self.force_btn, self.sync_btn, self.sync_all_btn):
            buttons.addWidget(b)

        layout = QVBoxLayout(self)
        layout.addWidget(self.empty)
        layout.addWidget(self.table, 1)
        layout.addLayout(buttons)

        controller.status_changed.connect(self._apply_status)
        self.reload()

    # ---- data -------------------------------------------------------------
    def selected_id(self) -> str | None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return None
        item = self.table.item(rows[0].row(), 0)
        return None if item is None else str(item.data(Qt.ItemDataRole.UserRole))

    def reload(self) -> None:
        cfg = self._get_config()
        keep = self.selected_id()
        self.table.setRowCount(len(cfg.folders))
        for row, f in enumerate(cfg.folders):
            mode = "Backup" if f.mode is Mode.BACKUP else "Two-way"
            values = [
                f.name,
                f.remote_path,
                mode,
                interval_text(f.interval_minutes),
                "Turned off" if not f.enabled else "…",
                "—",
                "—",
            ]
            for col, text in enumerate(values):
                item = QTableWidgetItem(text)
                if col == 0:
                    item.setData(Qt.ItemDataRole.UserRole, f.id)
                    item.setToolTip(f.local_path)
                self.table.setItem(row, col, item)
            if f.id == keep:
                self.table.selectRow(row)
        self.empty.setVisible(not cfg.folders)
        self.table.setVisible(bool(cfg.folders))
        self._apply_status(self.controller.last_status)
        self._update_buttons()

    def _apply_status(self, status: dict[str, Any]) -> None:
        by_id = {f["id"]: f for f in status.get("folders", [])}
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is None:
                continue
            st = by_id.get(str(item.data(Qt.ItemDataRole.UserRole)))
            if not st:
                continue
            text = FOLDER_STATE_TEXT.get(st["state"], st["state"])
            prog = progress_text(st.get("progress"))
            if prog:
                text = f"{text} {prog}"
            if st.get("last_error") and st["state"] == "error":
                text = f"⚠ {text}: {st['last_error']}"
            cell = QTableWidgetItem(text)
            cell.setToolTip(st.get("last_error") or "")
            self.table.setItem(row, 4, cell)
            self.table.setItem(row, 5, QTableWidgetItem(relative_time(st.get("last_run"))))
            nxt = st.get("next_run") if st["state"] not in ("disabled", "paused") else None
            self.table.setItem(row, 6, QTableWidgetItem(relative_time(nxt)))
        self._update_buttons()

    def _update_buttons(self) -> None:
        fid = self.selected_id()
        has = fid is not None
        for b in (self.edit_btn, self.remove_btn, self.toggle_btn, self.sync_btn):
            b.setEnabled(has)
        self.sync_all_btn.setEnabled(self.table.rowCount() > 0)
        st = self.controller.folder_status(fid) if fid else None
        error = (st or {}).get("last_error") or ""
        self.force_btn.setVisible("Safety stop" in error)
        if has:
            folder = self._folder(fid)
            self.toggle_btn.setText("Turn off" if folder and folder.enabled else "Turn on")

    def _folder(self, fid: str | None) -> FolderConfig | None:
        if fid is None:
            return None
        try:
            return self._get_config().folder(fid)
        except KeyError:
            return None

    def _commit(self, cfg: AppConfig) -> bool:
        errors = cfg.validate()
        if errors:
            QMessageBox.warning(self, "Cannot save", "\n".join(errors))
            return False
        self._save_config(cfg)
        self.reload()
        self.config_changed.emit()
        return True

    # ---- actions ------------------------------------------------------------
    def add_folder(self) -> None:
        cfg = self._get_config()
        dlg = FolderDialog(self, taken_remotes={f.remote_path.strip("/") for f in cfg.folders})
        if dlg.exec():
            cfg.folders.append(dlg.result_folder())
            self._commit(cfg)

    def edit_folder(self) -> None:
        fid = self.selected_id()
        cfg = self._get_config()
        folder = self._folder(fid)
        if folder is None:
            return
        taken = {f.remote_path.strip("/") for f in cfg.folders if f.id != fid}
        dlg = FolderDialog(self, folder, taken_remotes=taken)
        if dlg.exec():
            cfg.folders = [dlg.result_folder() if f.id == fid else f for f in cfg.folders]
            self._commit(cfg)

    def remove_folder(self) -> None:
        folder = self._folder(self.selected_id())
        if folder is None:
            return
        answer = QMessageBox.question(
            self,
            "Remove folder",
            f"Stop syncing <b>{folder.name}</b>?<br><br>Nothing is deleted — your files stay on"
            " this computer and on Google Drive.",
        )
        if answer == QMessageBox.StandardButton.Yes:
            cfg = self._get_config()
            cfg.folders = [f for f in cfg.folders if f.id != folder.id]
            self._commit(cfg)

    def toggle_folder(self) -> None:
        fid = self.selected_id()
        cfg = self._get_config()
        for f in cfg.folders:
            if f.id == fid:
                f.enabled = not f.enabled
        self._commit(cfg)

    def _run(self, force: bool) -> None:
        fid = self.selected_id()
        if fid:
            self.controller.send("run_now", folder_id=fid, force=force)
