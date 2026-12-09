from __future__ import annotations

import stat
from pathlib import Path

from drivesync.config import AppConfig, Compare, FolderConfig, GeneralConfig, Mode, config_path


def test_roundtrip_keeps_all_fields(tmp_path: Path) -> None:
    folder = FolderConfig(
        local_path=str(tmp_path),
        remote_path="Backups/Docs",
        mode=Mode.TWO_WAY,
        interval_minutes=30,
        compare=Compare.CHECKSUM,
        mirror_deletions=True,
        versions=False,
        version_retention_days=7,
        excludes=["*.iso"],
    )
    cfg = AppConfig(general=GeneralConfig(bwlimit="1M", max_parallel=3), folders=[folder])
    cfg.save()
    loaded = AppConfig.load()
    assert loaded == cfg
    assert loaded.folders[0].mode is Mode.TWO_WAY
    assert stat.S_IMODE(config_path().stat().st_mode) == 0o600


def test_missing_file_gives_defaults() -> None:
    cfg = AppConfig.load()
    assert cfg.folders == []
    assert cfg.general.remote_name == "gdrive"


def test_unknown_keys_are_ignored(tmp_path: Path) -> None:
    cfg = AppConfig.from_dict(
        {"general": {"future_option": 1}, "folders": [{"local_path": "/x", "remote_path": "y",
                                                       "later": True}]}
    )
    assert cfg.folders[0].remote_path == "y"


def test_folder_validation(tmp_path: Path) -> None:
    ok = FolderConfig(local_path=str(tmp_path), remote_path="Backups/Docs")
    assert ok.validate() == []
    bad = FolderConfig(local_path="relative", remote_path="../x", interval_minutes=0)
    errors = bad.validate()
    assert len(errors) == 3


def test_duplicates_rejected(tmp_path: Path) -> None:
    a = FolderConfig(local_path=str(tmp_path), remote_path="A")
    b = FolderConfig(local_path=str(tmp_path), remote_path="A/")
    errors = AppConfig(folders=[a, b]).validate()
    assert any("already in the list" in e for e in errors)
    assert any("another folder already uses" in e for e in errors)
