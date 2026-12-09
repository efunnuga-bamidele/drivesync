"""Add / edit one synced folder."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from drivesync.config import (
    MAX_INTERVAL_MINUTES,
    MIN_INTERVAL_MINUTES,
    Compare,
    FolderConfig,
    Mode,
)

FREQUENCY_PRESETS = [
    ("Every 5 minutes", 5),
    ("Every 15 minutes", 15),
    ("Every 30 minutes", 30),
    ("Every hour", 60),
    ("Every 6 hours", 360),
    ("Every day", 1440),
    ("Custom…", 0),
]

MODE_HELP = {
    Mode.BACKUP: "Laptop → Drive. Only new or changed files are uploaded.",
    Mode.TWO_WAY: "Laptop ↔ Drive. Changes on either side are copied to the other.",
}


class FolderDialog(QDialog):
    def __init__(
        self,
        parent: QWidget | None = None,
        folder: FolderConfig | None = None,
        taken_remotes: set[str] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Edit folder" if folder else "Add folder")
        self.setMinimumWidth(520)
        self._original = folder
        self._taken = taken_remotes or set()
        self._remote_touched = folder is not None
        self._saved_mirror: bool | None = None

        self.local = QLineEdit()
        self.local.setPlaceholderText("/home/you/Documents")
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse)
        local_row = QHBoxLayout()
        local_row.addWidget(self.local, 1)
        local_row.addWidget(browse)

        self.remote = QLineEdit()
        self.remote.setPlaceholderText("Backups/Documents")
        self.remote.textEdited.connect(lambda _t: setattr(self, "_remote_touched", True))
        self.local.textChanged.connect(self._suggest_remote)

        self.mode = QComboBox()
        self.mode.addItem("One-way backup (laptop → Drive)", Mode.BACKUP)
        self.mode.addItem("Two-way sync (laptop ↔ Drive)", Mode.TWO_WAY)
        self.mode_help = QLabel()
        self.mode_help.setWordWrap(True)
        self.mode.currentIndexChanged.connect(self._mode_changed)

        self.frequency = QComboBox()
        for label, minutes in FREQUENCY_PRESETS:
            self.frequency.addItem(label, minutes)
        self.custom_minutes = QSpinBox()
        self.custom_minutes.setRange(MIN_INTERVAL_MINUTES, MAX_INTERVAL_MINUTES)
        self.custom_minutes.setSuffix(" min")
        self.frequency.currentIndexChanged.connect(self._frequency_changed)
        freq_row = QHBoxLayout()
        freq_row.addWidget(self.frequency, 1)
        freq_row.addWidget(self.custom_minutes)

        self.compare = QComboBox()
        self.compare.addItem("Size and modified time (fast)", Compare.SIZE_MODTIME)
        self.compare.addItem("Checksum (exact, slower)", Compare.CHECKSUM)

        self.mirror_deletions = QCheckBox("Delete from Drive when I delete on this computer")
        self.versions = QCheckBox("Keep the previous copy when a file is changed or deleted")
        self.retention = QSpinBox()
        self.retention.setRange(1, 3650)
        self.retention.setSuffix(" days")
        self.versions.toggled.connect(self.retention.setEnabled)
        versions_row = QHBoxLayout()
        versions_row.addWidget(self.versions, 1)
        versions_row.addWidget(QLabel("for"))
        versions_row.addWidget(self.retention)

        self.excludes = QPlainTextEdit()
        self.excludes.setPlaceholderText("One pattern per line, e.g. *.iso or Videos/**")
        self.excludes.setFixedHeight(90)
        self.enabled = QCheckBox("Sync this folder")

        form = QFormLayout()
        form.addRow("Folder on this computer", local_row)
        form.addRow("Folder on Google Drive", self.remote)
        form.addRow("Mode", self.mode)
        form.addRow("", self.mode_help)
        form.addRow("How often", freq_row)
        form.addRow("Detect changes by", self.compare)

        safety = QGroupBox("Safety")
        safety_form = QVBoxLayout(safety)
        safety_form.addWidget(self.mirror_deletions)
        safety_form.addLayout(versions_row)

        skip = QGroupBox("Skip these files")
        QVBoxLayout(skip).addWidget(self.excludes)

        self.errors = QLabel()
        self.errors.setStyleSheet("color: #c0392b;")
        self.errors.setWordWrap(True)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(safety)
        layout.addWidget(skip)
        layout.addWidget(self.enabled)
        layout.addWidget(self.errors)
        layout.addWidget(buttons)

        self._load(folder or FolderConfig(local_path="", remote_path=""))

    # ---- state <-> widgets ----------------------------------------------
    def _load(self, f: FolderConfig) -> None:
        self.local.setText(f.local_path)
        self.remote.setText(f.remote_path)
        self.mode.setCurrentIndex(self.mode.findData(f.mode))
        idx = self.frequency.findData(f.interval_minutes)
        self.frequency.setCurrentIndex(idx if idx >= 0 else self.frequency.count() - 1)
        self.custom_minutes.setValue(f.interval_minutes)
        self.compare.setCurrentIndex(self.compare.findData(f.compare))
        self.mirror_deletions.setChecked(f.mirror_deletions)
        self.versions.setChecked(f.versions)
        self.retention.setValue(f.version_retention_days)
        self.retention.setEnabled(f.versions)
        self.excludes.setPlainText("\n".join(f.excludes))
        self.enabled.setChecked(f.enabled)
        self._mode_changed()
        self._frequency_changed()

    def result_folder(self) -> FolderConfig:
        minutes = self.frequency.currentData() or self.custom_minutes.value()
        base = self._original or FolderConfig(local_path="", remote_path="")
        return replace(
            base,
            local_path=str(Path(self.local.text().strip()).expanduser())
            if self.local.text().strip()
            else "",
            remote_path=self.remote.text().strip().strip("/"),
            mode=Mode(self.mode.currentData()),
            interval_minutes=int(minutes),
            compare=Compare(self.compare.currentData()),
            mirror_deletions=self.mirror_deletions.isChecked(),
            versions=self.versions.isChecked(),
            version_retention_days=self.retention.value(),
            excludes=[
                line.strip() for line in self.excludes.toPlainText().splitlines() if line.strip()
            ],
            enabled=self.enabled.isChecked(),
        )

    # ---- behaviour ------------------------------------------------------
    def _browse(self) -> None:
        start = self.local.text() or str(Path.home())
        chosen = QFileDialog.getExistingDirectory(self, "Choose a folder to sync", start)
        if chosen:
            self.local.setText(chosen)

    def _suggest_remote(self, text: str) -> None:
        if not self._remote_touched and text.strip():
            self.remote.setText(f"Backups/{Path(text.strip()).name}")

    def _mode_changed(self) -> None:
        mode = Mode(self.mode.currentData())
        self.mode_help.setText(MODE_HELP[mode])
        self.mirror_deletions.setEnabled(mode is Mode.BACKUP)
        if mode is Mode.TWO_WAY:
            if self._saved_mirror is None:
                self._saved_mirror = self.mirror_deletions.isChecked()
            self.mirror_deletions.setChecked(True)
            self.mirror_deletions.setToolTip("Two-way sync always mirrors deletions.")
        else:
            if self._saved_mirror is not None:
                self.mirror_deletions.setChecked(self._saved_mirror)
                self._saved_mirror = None
            self.mirror_deletions.setToolTip("")

    def _frequency_changed(self) -> None:
        self.custom_minutes.setVisible(self.frequency.currentData() == 0)

    def _accept(self) -> None:
        folder = self.result_folder()
        errors = folder.validate()
        remote = folder.remote_path.strip("/")
        original = self._original.remote_path.strip("/") if self._original else None
        if remote and remote in self._taken and remote != original:
            errors.append("Another folder already syncs to that Drive folder.")
        if errors:
            self.errors.setText("\n".join(errors))
            return
        self.accept()
