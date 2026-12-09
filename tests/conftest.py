from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from drivesync.config import FolderConfig, GeneralConfig, Mode
from drivesync.engine.rclone import Paths


def _rclone() -> str | None:
    return os.environ.get("DRIVESYNC_RCLONE") or shutil.which("rclone")


@pytest.fixture(autouse=True)
def isolated_dirs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DRIVESYNC_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("DRIVESYNC_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("DRIVESYNC_RUNTIME_DIR", str(tmp_path / "run"))


@pytest.fixture
def rclone_bin() -> str:
    path = _rclone()
    if not path:
        pytest.skip("rclone binary not available")
    return path


@pytest.fixture
def local_general() -> GeneralConfig:
    """An empty remote name makes rclone treat the 'Drive' path as a local folder."""
    return GeneralConfig(remote_name="")


@pytest.fixture
def paths(tmp_path: Path, rclone_bin: str) -> Paths:
    conf = tmp_path / "rclone.conf"
    conf.touch()
    return Paths(rclone=rclone_bin, rclone_config=conf, bisync_workdir=tmp_path / "bisync")


@pytest.fixture
def make_folder(tmp_path: Path):  # type: ignore[no-untyped-def]
    def _make(mode: Mode = Mode.BACKUP, **kw: object) -> FolderConfig:
        local = tmp_path / "laptop"
        remote = tmp_path / "drive" / "Backups" / "Docs"
        local.mkdir(parents=True, exist_ok=True)
        remote.mkdir(parents=True, exist_ok=True)
        return FolderConfig(local_path=str(local), remote_path=str(remote), mode=mode, **kw)  # type: ignore[arg-type]

    return _make
