"""Google account connection through rclone's own OAuth flow (runs asynchronously)."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, Signal

from drivesync.config import GeneralConfig

_URL_RE = re.compile(r"(http://127\.0\.0\.1:\d+/auth\?state=\S+)")


def connect_args(general: GeneralConfig, rclone_conf: Path) -> list[str]:
    args = ["config", "create", general.remote_name, "drive", "scope=drive"]
    if general.client_id.strip():
        args.append(f"client_id={general.client_id.strip()}")
    if general.client_secret.strip():
        args.append(f"client_secret={general.client_secret.strip()}")
    return [*args, "--config", str(rclone_conf)]


def prepare_rclone_conf(conf: Path) -> None:
    """The file will hold the Google token: private directory, file mode 0600 always."""
    conf.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    conf.touch(mode=0o600, exist_ok=True)
    os.chmod(conf, 0o600)  # an existing file keeps its old mode otherwise


class GoogleAccount(QObject):
    """Wraps ``rclone config create`` (browser sign-in) and ``rclone about``."""

    connected = Signal()
    failed = Signal(str)
    auth_url = Signal(str)
    quota = Signal(dict)
    status = Signal(bool)

    def __init__(self, rclone: str, rclone_conf: Path) -> None:
        super().__init__()
        self.rclone = rclone
        self.conf = rclone_conf
        self._proc: QProcess | None = None
        self._out = ""

    def _start(self, args: list[str], on_done: object) -> None:
        if self._proc and self._proc.state() != QProcess.ProcessState.NotRunning:
            self._proc.kill()
        self._out = ""
        proc = QProcess(self)
        proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        proc.readyReadStandardOutput.connect(self._read)
        proc.finished.connect(on_done)  # type: ignore[arg-type]
        proc.errorOccurred.connect(lambda _e: self.failed.emit(proc.errorString()))
        self._proc = proc
        proc.start(self.rclone, args)

    def _read(self) -> None:
        assert self._proc is not None
        chunk = bytes(self._proc.readAllStandardOutput().data()).decode(errors="replace")
        self._out += chunk
        m = _URL_RE.search(chunk)
        if m:
            self.auth_url.emit(m.group(1))

    # ---- operations -------------------------------------------------------
    def connect_account(self, general: GeneralConfig) -> None:
        prepare_rclone_conf(self.conf)

        def done(code: int, _status: object) -> None:
            if code == 0:
                self.connected.emit()
            else:
                self.failed.emit(
                    self._out.strip().splitlines()[-1]
                    if self._out.strip()
                    else f"rclone exited with code {code}"
                )

        self._start(connect_args(general, self.conf), done)

    def cancel(self) -> None:
        if self._proc and self._proc.state() != QProcess.ProcessState.NotRunning:
            self._proc.kill()

    def disconnect_account(self, remote: str) -> None:
        def done(_code: int, _status: object) -> None:
            self.status.emit(False)

        self._start(["config", "delete", remote, "--config", str(self.conf)], done)

    def check(self, remote: str) -> None:
        """Emits ``status`` and, when connected, ``quota`` with used/total bytes."""

        def done(code: int, _status: object) -> None:
            if code != 0:
                self.status.emit(False)
                return
            self.status.emit(True)
            try:
                text = self._out[self._out.index("{") :]
                self.quota.emit(json.loads(text))
            except ValueError:
                pass

        if not self.conf.exists():
            self.status.emit(False)
            return
        self._start(["about", f"{remote}:", "--json", "--config", str(self.conf)], done)
