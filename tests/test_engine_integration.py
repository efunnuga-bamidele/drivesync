"""Runs real rclone against a local folder standing in for Google Drive."""

from __future__ import annotations

import os
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from drivesync.config import GeneralConfig, Mode
from drivesync.engine.jobs import run_check, run_purge, run_sync
from drivesync.engine.rclone import Paths

pytestmark = pytest.mark.integration


def write(p: Path, text: str, age_s: float = 0) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    t = time.time() - age_s
    os.utime(p, (t, t))


def test_unchanged_files_are_never_copied_again(
    make_folder, local_general: GeneralConfig, paths: Paths
) -> None:
    f = make_folder()
    local = Path(f.local_path)
    write(local / "a.txt", "one", age_s=60)
    write(local / "sub" / "b.txt", "two", age_s=60)

    first = run_sync(local_general, f, paths)
    assert first.ok, first.error_text()
    assert set(first.summary.new) == {"a.txt", "sub/b.txt"}

    second = run_sync(local_general, f, paths)
    assert second.ok
    assert not second.summary.new and not second.summary.updated  # zero transfers


def test_changed_file_uploaded_and_old_version_kept(
    make_folder, local_general: GeneralConfig, paths: Paths
) -> None:
    f = make_folder(versions=True)
    local, remote = Path(f.local_path), Path(f.remote_path)
    write(local / "a.txt", "v1", age_s=120)
    write(local / "same.txt", "x", age_s=120)
    assert run_sync(local_general, f, paths, now=datetime(2026, 1, 1, tzinfo=UTC)).ok

    write(local / "a.txt", "version two")  # larger and newer
    res = run_sync(local_general, f, paths, now=datetime(2026, 1, 2, tzinfo=UTC))
    assert res.ok
    assert set(res.summary.updated) == {"a.txt"} and not res.summary.new
    assert (remote / "a.txt").read_text() == "version two"
    kept = Path(f"{remote}.versions") / "2026-01-02_000000" / "a.txt"
    assert kept.read_text() == "v1"


def test_backup_keeps_remote_copy_when_mirror_deletions_off(
    make_folder, local_general: GeneralConfig, paths: Paths
) -> None:
    f = make_folder(versions=False)
    local, remote = Path(f.local_path), Path(f.remote_path)
    write(local / "gone.txt", "bye", age_s=60)
    assert run_sync(local_general, f, paths).ok
    (local / "gone.txt").unlink()
    assert run_sync(local_general, f, paths).ok
    assert (remote / "gone.txt").exists()

    mirrored = replace(f, mirror_deletions=True)
    res = run_sync(local_general, mirrored, paths)
    assert res.ok and res.summary.deleted == {"gone.txt"}
    assert not (remote / "gone.txt").exists()


def test_excludes_are_honoured(make_folder, local_general: GeneralConfig, paths: Paths) -> None:
    f = make_folder(excludes=["*.tmp", "cache/**"])
    local, remote = Path(f.local_path), Path(f.remote_path)
    write(local / "keep.txt", "k")
    write(local / "junk.tmp", "j")
    write(local / "cache" / "x.bin", "c")
    assert run_sync(local_general, f, paths).ok
    assert (remote / "keep.txt").exists()
    assert not (remote / "junk.tmp").exists() and not (remote / "cache").exists()


def test_two_way_sync_propagates_both_directions(
    make_folder, local_general: GeneralConfig, paths: Paths
) -> None:
    f = make_folder(mode=Mode.TWO_WAY, versions=False)
    local, remote = Path(f.local_path), Path(f.remote_path)
    write(local / "from_laptop.txt", "L", age_s=60)
    write(remote / "from_drive.txt", "D", age_s=60)
    write(local / "keep.txt", "k", age_s=60)
    first = run_sync(local_general, f, paths)
    assert first.ok, first.error_text()
    assert (remote / "from_laptop.txt").exists() and (local / "from_drive.txt").exists()

    f = replace(f, needs_resync=False)
    write(remote / "from_drive.txt", "edited on drive")
    res = run_sync(local_general, f, paths)
    assert res.ok, res.error_text()
    assert (local / "from_drive.txt").read_text() == "edited on drive"


def test_check_reports_each_state(make_folder, local_general: GeneralConfig, paths: Paths) -> None:
    f = make_folder(versions=False)
    local, remote = Path(f.local_path), Path(f.remote_path)
    write(local / "same.txt", "s")
    assert run_sync(local_general, f, paths).ok
    write(local / "new.txt", "n")
    write(remote / "only_drive.txt", "d")
    write(local / "same.txt", "changed size")
    scan = run_check(local_general, f, paths)
    assert scan.ok, scan.error
    states = dict((p, s) for s, p in scan.entries)
    assert states == {
        "new.txt": "local_only",
        "only_drive.txt": "remote_only",
        "same.txt": "differ",
    }


def test_purge_removes_only_old_versions(
    make_folder, local_general: GeneralConfig, paths: Paths
) -> None:
    f = make_folder(version_retention_days=30)
    versions = Path(f"{f.remote_path}.versions")
    write(versions / "old" / "a.txt", "old", age_s=timedelta(days=40).total_seconds())
    write(versions / "recent" / "b.txt", "new", age_s=timedelta(days=2).total_seconds())
    res = run_purge(local_general, f, paths)
    assert res is not None and res.ok, res and res.error_text()
    assert not (versions / "old").exists()
    assert (versions / "recent" / "b.txt").exists()


def test_purge_without_versions_folder_is_not_an_error(
    make_folder, local_general: GeneralConfig, paths: Paths
) -> None:
    f = make_folder()
    res = run_purge(local_general, f, paths)
    assert res is not None


def test_plain_text_startup_errors_are_reported(make_folder, paths: Paths) -> None:
    from drivesync.engine.jobs import run_rclone

    f = make_folder()
    res = run_rclone([paths.rclone, "copy", f.local_path, f.remote_path, "--bogus-flag"])
    assert not res.ok
    assert "unknown flag" in res.error_text()
