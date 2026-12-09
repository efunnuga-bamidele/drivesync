"""Activity tab: history of sync runs and the detailed log of each."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QLabel,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from drivesync.config import AppConfig
from drivesync.db import RunStatus, StateDB
from drivesync.gui.fmt import clock_time, human_bytes

RUN_COLUMNS = [
    "Started",
    "Folder",
    "Type",
    "Result",
    "New",
    "Updated",
    "Deleted",
    "Data",
    "Took",
    "Problem",
]
EVENT_COLUMNS = ["Time", "Level", "File", "Message"]
RESULT_TEXT = {
    RunStatus.RUNNING: "⏳ Running",
    RunStatus.SUCCESS: "✅ Done",
    RunStatus.FAILED: "❌ Failed",
    RunStatus.CANCELLED: "⏹ Cancelled",
}


def _duration(start: float, end: float | None) -> str:
    if end is None:
        return ""
    secs = int(end - start)
    return f"{secs // 60}m {secs % 60}s" if secs >= 60 else f"{secs}s"


class ActivityTab(QWidget):
    def __init__(self, db: StateDB, get_config: Callable[[], AppConfig]) -> None:
        super().__init__()
        self.db = db
        self._get_config = get_config

        self.runs = QTableWidget(0, len(RUN_COLUMNS))
        self.runs.setHorizontalHeaderLabels(RUN_COLUMNS)
        self.runs.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.runs.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.runs.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.runs.verticalHeader().setVisible(False)
        self.runs.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.runs.horizontalHeader().setStretchLastSection(True)
        self.runs.itemSelectionChanged.connect(self._show_events)

        self.events = QTableWidget(0, len(EVENT_COLUMNS))
        self.events.setHorizontalHeaderLabels(EVENT_COLUMNS)
        self.events.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.events.verticalHeader().setVisible(False)
        self.events.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.events.horizontalHeader().setStretchLastSection(True)
        self.events_title = QLabel("<b>Recent activity</b>")

        lower = QWidget()
        lower_layout = QVBoxLayout(lower)
        lower_layout.setContentsMargins(0, 0, 0, 0)
        lower_layout.addWidget(self.events_title)
        lower_layout.addWidget(self.events)

        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(self.runs)
        split.addWidget(lower)
        split.setSizes([300, 250])

        layout = QVBoxLayout(self)
        layout.addWidget(split)

        self._timer = QTimer(self)
        self._timer.setInterval(3000)
        self._timer.timeout.connect(self._auto_refresh)
        self._timer.start()
        self.refresh()

    def _auto_refresh(self) -> None:
        if self.isVisible():
            self.refresh()

    def refresh(self) -> None:
        names = {f.id: f.name for f in self._get_config().folders}
        selected = self._selected_run()
        runs = self.db.runs(limit=300)
        self.runs.setRowCount(len(runs))
        for row, r in enumerate(runs):
            values = [
                clock_time(r.started_at),
                names.get(r.folder_id, "(removed)"),
                "Sync" if r.kind == "sync" else "Check",
                RESULT_TEXT[r.status],
                str(r.files_new),
                str(r.files_updated),
                str(r.files_deleted),
                human_bytes(r.bytes) if r.bytes else "",
                _duration(r.started_at, r.finished_at),
                r.error or "",
            ]
            for col, text in enumerate(values):
                item = QTableWidgetItem(text)
                if col == 0:
                    item.setData(Qt.ItemDataRole.UserRole, r.id)
                if r.status is RunStatus.FAILED:
                    item.setForeground(QColor("#c0392b"))
                self.runs.setItem(row, col, item)
            if r.id == selected:
                self.runs.selectRow(row)
        if selected is None:
            self._show_events()

    def _selected_run(self) -> int | None:
        rows = self.runs.selectionModel().selectedRows()
        if not rows:
            return None
        item = self.runs.item(rows[0].row(), 0)
        return None if item is None else int(item.data(Qt.ItemDataRole.UserRole))

    def _show_events(self) -> None:
        run_id = self._selected_run()
        events = self.db.events(limit=1000, run_id=run_id)
        self.events_title.setText(
            "<b>Recent activity</b>" if run_id is None else "<b>Details of the selected run</b>"
        )
        self.events.setRowCount(len(events))
        for row, e in enumerate(events):
            for col, text in enumerate([clock_time(e.ts), e.level, e.path or "", e.message]):
                item = QTableWidgetItem(text)
                if e.level == "error":
                    item.setForeground(QColor("#c0392b"))
                self.events.setItem(row, col, item)
