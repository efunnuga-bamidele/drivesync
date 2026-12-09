"""Window smoke tests (offscreen): build every tab against a fake agent and real data."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6.QtWidgets")

from PySide6.QtGui import QIcon

from drivesync.config import AppConfig, FolderConfig, Mode
from drivesync.db import FileState, RunStatus, StateDB
from drivesync.gui import fmt
from drivesync.gui.controller import AgentController
from drivesync.gui.files_tab import STATE_ROLE, build_model
from drivesync.gui.folder_dialog import FolderDialog
from drivesync.gui.main_window import MainWindow
from drivesync.gui.tray import overall_state


class FakeClient:
    def __init__(self, folder_id: str) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.folder_id = folder_id

    def call(self, cmd: str, **args: Any) -> Any:
        self.calls.append((cmd, args))
        if cmd == "status":
            return {
                "paused": False,
                "folders": [
                    {
                        "id": self.folder_id,
                        "name": "Docs",
                        "state": "running",
                        "next_run": None,
                        "last_run": None,
                        "last_status": None,
                        "last_error": None,
                        "progress": {"bytes": 50, "total_bytes": 100, "eta": 1, "files_done": 2},
                    }
                ],
            }
        return [self.folder_id]


@pytest.fixture
def store(tmp_path: Path):  # type: ignore[no-untyped-def]
    docs = tmp_path / "Documents"
    docs.mkdir()
    cfg = AppConfig(
        folders=[FolderConfig(local_path=str(docs), remote_path="Backups/Documents", id="f1")]
    )
    cfg.save()

    class Store:
        def get(self) -> AppConfig:
            return AppConfig.load()

        def save(self, c: AppConfig) -> None:
            c.save()

    return Store()


def test_main_window_builds_and_shows_data(qtbot, tmp_path: Path, store) -> None:  # type: ignore[no-untyped-def]
    db = StateDB(tmp_path / "state.db")
    run = db.start_run("f1", "sync")
    db.finish_run(run, RunStatus.SUCCESS, files_new=2, bytes_=10)
    db.mark_synced("f1", "report.docx", 10, "new")
    db.apply_scan("f1", [("report.docx", FileState.SYNCED), ("sub/new.txt", FileState.PENDING)])

    client = FakeClient("f1")
    controller = AgentController(Path("/nonexistent"), client=client)  # type: ignore[arg-type]
    window = MainWindow(controller, db, None, store.get, store.save, lambda: None, QIcon())
    qtbot.addWidget(window)
    controller.start()

    assert window.folders.table.rowCount() == 1
    assert "Syncing" in window.folders.table.item(0, 4).text()
    assert "50%" in window.folders.table.item(0, 4).text()
    window.files.refresh()
    assert "2 files" in window.files.summary.text()
    assert window.activity.runs.rowCount() == 1
    assert "Syncing" in window.status_label.text()

    window.folders.table.selectRow(0)
    window.folders.sync_btn.click()
    assert ("run_now", {"folder_id": "f1", "force": False}) in client.calls
    window.hide_on_close = False
    db.close()


def test_folder_dialog_validation_and_result(qtbot, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    dlg = FolderDialog(taken_remotes={"Backups/Taken"})
    qtbot.addWidget(dlg)
    dlg.local.setText(str(tmp_path))
    assert dlg.remote.text() == f"Backups/{tmp_path.name}"  # suggested automatically
    dlg.remote.setText("Backups/Taken")
    dlg._accept()
    assert "already syncs" in dlg.errors.text()
    dlg.remote.setText("Backups/Mine")
    dlg.mode.setCurrentIndex(dlg.mode.findData(Mode.TWO_WAY))
    dlg.frequency.setCurrentIndex(dlg.frequency.findData(0))
    dlg.custom_minutes.setValue(45)
    folder = dlg.result_folder()
    assert folder.mode is Mode.TWO_WAY and folder.interval_minutes == 45
    # switching back to backup restores the user's own deletion choice
    dlg.mode.setCurrentIndex(dlg.mode.findData(Mode.BACKUP))
    assert dlg.result_folder().mirror_deletions is False


def test_tree_rolls_up_worst_state(qtbot) -> None:  # type: ignore[no-untyped-def]
    from drivesync.db import FileRow

    rows = [
        FileRow("f", "a/b/ok.txt", FileState.SYNCED, 1, None, None),
        FileRow("f", "a/b/bad.txt", FileState.ERROR, 1, None, None),
        FileRow("f", "top.txt", FileState.PENDING, 1, None, None),
    ]
    model = build_model(rows)
    root = model.invisibleRootItem()
    a = next(root.child(r, 0) for r in range(root.rowCount()) if "a" in root.child(r, 0).text())
    a_status = root.child(a.row(), 1)
    assert a_status.data(STATE_ROLE) == FileState.ERROR.value
    filtered = build_model(rows, state_filter=FileState.PENDING)
    assert filtered.invisibleRootItem().rowCount() == 1


def test_format_helpers() -> None:
    assert fmt.human_bytes(512) == "512 B"
    assert fmt.human_bytes(1536) == "1.5 KB"
    assert fmt.interval_text(15) == "Every 15 min"
    assert fmt.interval_text(60) == "Every hour"
    assert fmt.interval_text(2880) == "Every 2 days"
    assert fmt.relative_time(1000 + 600, now=1000) == "in 10 min"
    assert fmt.relative_time(1000 - 7200, now=1000) == "2 h ago"
    assert overall_state({"folders": [{"state": "error"}]}, True) == "error"
    assert overall_state({"folders": []}, False) == "offline"
