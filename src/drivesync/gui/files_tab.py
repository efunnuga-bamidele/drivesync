"""Files tab: a tree of every file in a synced folder with its sync status."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QSortFilterProxyModel, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTreeView,
    QVBoxLayout,
    QWidget,
)

from drivesync.config import AppConfig
from drivesync.db import FileRow, FileState, StateDB
from drivesync.gui.controller import AgentController
from drivesync.gui.fmt import STATE_LABELS, clock_time, human_bytes, worst_state

STATE_ROLE = Qt.ItemDataRole.UserRole + 1


def build_model(
    rows: list[FileRow], text_filter: str = "", state_filter: FileState | None = None
) -> QStandardItemModel:
    """Build a folder tree; each folder shows the most important state inside it."""
    model = QStandardItemModel()
    model.setHorizontalHeaderLabels(["Name", "Status", "Size", "Last synced"])
    dirs: dict[str, tuple[QStandardItem, list[FileState]]] = {}
    needle = text_filter.lower().strip()

    def dir_item(path: str) -> QStandardItem:
        if path in dirs:
            return dirs[path][0]
        parent_path, _, name = path.rpartition("/")
        parent = dir_item(parent_path) if parent_path else model.invisibleRootItem()
        item = QStandardItem(f"📁 {name}")
        item.setData(path, Qt.ItemDataRole.UserRole)
        parent.appendRow([item, QStandardItem(""), QStandardItem(""), QStandardItem("")])
        dirs[path] = (item, [])
        return item

    for row in rows:
        if needle and needle not in row.path.lower():
            continue
        if state_filter is not None and row.state is not state_filter:
            continue
        parent_path, _, name = row.path.rpartition("/")
        parent = dir_item(parent_path) if parent_path else model.invisibleRootItem()
        icon, label = STATE_LABELS[row.state]
        name_item = QStandardItem(name)
        name_item.setData(row.path, Qt.ItemDataRole.UserRole)
        status_item = QStandardItem(f"{icon} {label}")
        status_item.setData(row.state.value, STATE_ROLE)
        parent.appendRow(
            [
                name_item,
                status_item,
                QStandardItem(human_bytes(row.size) if row.size is not None else ""),
                QStandardItem(clock_time(row.last_synced_at)),
            ]
        )
        # roll the state up to every ancestor folder
        p = parent_path
        while p:
            dirs[p][1].append(row.state)
            p = p.rpartition("/")[0]

    for item, states in dirs.values():
        state = worst_state(states)
        icon, label = STATE_LABELS[state]
        parent = item.parent() or model.invisibleRootItem()
        status = parent.child(item.row(), 1)
        if status is not None:
            status.setText(f"{icon} {label}" if state is not FileState.SYNCED else f"{icon}")
            status.setData(state.value, STATE_ROLE)
            status.setToolTip(f"{len(states)} file(s) — {label}")
    return model


class FilesTab(QWidget):
    def __init__(
        self, controller: AgentController, db: StateDB, get_config: Callable[[], AppConfig]
    ) -> None:
        super().__init__()
        self.controller = controller
        self.db = db
        self._get_config = get_config

        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(250)
        self._debounce.timeout.connect(self.refresh)
        self.folder = QComboBox()
        self.folder.currentIndexChanged.connect(self.refresh)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search files…")
        self.search.textChanged.connect(lambda _t: self._debounce.start())
        self.state = QComboBox()
        self.state.addItem("All files", None)
        for st, (icon, label) in STATE_LABELS.items():
            if st is not FileState.LOCAL_ONLY:
                self.state.addItem(f"{icon} {label}", st)
        self.state.currentIndexChanged.connect(self.refresh)

        self.scan_btn = QPushButton("Check now")
        self.scan_btn.setToolTip("Compare every file with Google Drive (no files are copied).")
        self.scan_btn.clicked.connect(self._scan)
        self.open_btn = QPushButton("Open folder")
        self.open_btn.clicked.connect(self._open)

        self.summary = QLabel()
        self.tree = QTreeView()
        self.tree.setUniformRowHeights(True)
        self.tree.setSortingEnabled(True)
        self.proxy = QSortFilterProxyModel(self)
        self.tree.setModel(self.proxy)

        top = QHBoxLayout()
        top.addWidget(QLabel("Folder"))
        top.addWidget(self.folder, 1)
        top.addWidget(self.state)
        top.addWidget(self.search, 1)
        top.addWidget(self.scan_btn)
        top.addWidget(self.open_btn)

        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.summary)
        layout.addWidget(self.tree, 1)

        self._auto = QTimer(self)
        self._auto.setInterval(10_000)
        self._auto.timeout.connect(self._auto_refresh)
        self._auto.start()
        self.reload_folders()

    def reload_folders(self) -> None:
        current = self.folder.currentData()
        self.folder.blockSignals(True)
        self.folder.clear()
        for f in self._get_config().folders:
            self.folder.addItem(f"{f.name}  →  {f.remote_path}", f.id)
        idx = self.folder.findData(current)
        self.folder.setCurrentIndex(max(idx, 0))
        self.folder.blockSignals(False)
        self.refresh()

    def _auto_refresh(self) -> None:
        if self.isVisible():
            self.refresh()

    def refresh(self) -> None:
        fid = self.folder.currentData()
        enabled = fid is not None
        self.scan_btn.setEnabled(enabled)
        self.open_btn.setEnabled(enabled)
        if not enabled:
            self.proxy.setSourceModel(QStandardItemModel())
            self.summary.setText("Add a folder to see its files here.")
            return
        rows = self.db.files(fid)
        expanded = self._expanded_paths()
        wanted = self.state.currentData()
        model = build_model(rows, self.search.text(), FileState(wanted) if wanted else None)
        self.proxy.setSourceModel(model)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col in (1, 2, 3):
            self.tree.header().setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        self._restore_expanded(expanded)
        counts = Counter(r.state for r in rows)
        if not rows:
            self.summary.setText(
                "No file information yet — click <b>Check now</b> or wait for the first sync."
            )
            return
        parts = [
            f"{STATE_LABELS[s][0]} {counts[s]} {STATE_LABELS[s][1].lower()}"
            for s in STATE_LABELS
            if counts.get(s)
        ]
        self.summary.setText(f"<b>{len(rows)} files</b> — " + " · ".join(parts))

    def _expanded_paths(self) -> set[str]:
        paths: set[str] = set()
        model = self.proxy
        stack = [model.index(r, 0) for r in range(model.rowCount())]
        while stack:
            idx = stack.pop()
            if self.tree.isExpanded(idx):
                paths.add(str(idx.data(Qt.ItemDataRole.UserRole)))
                stack.extend(model.index(r, 0, idx) for r in range(model.rowCount(idx)))
        return paths

    def _restore_expanded(self, paths: set[str]) -> None:
        if not paths:
            return
        model = self.proxy
        stack = [model.index(r, 0) for r in range(model.rowCount())]
        while stack:
            idx = stack.pop()
            if str(idx.data(Qt.ItemDataRole.UserRole)) in paths:
                self.tree.setExpanded(idx, True)
                stack.extend(model.index(r, 0, idx) for r in range(model.rowCount(idx)))

    def _scan(self) -> None:
        fid = self.folder.currentData()
        if fid and self.controller.send("scan", folder_id=fid) is not None:
            self.summary.setText("Checking files against Google Drive…")

    def _open(self) -> None:
        fid = self.folder.currentData()
        try:
            folder = self._get_config().folder(fid)
        except KeyError:
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(folder.local_path))))
