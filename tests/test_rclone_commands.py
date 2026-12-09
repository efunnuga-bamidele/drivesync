from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from drivesync.config import Compare, FolderConfig, GeneralConfig, Mode
from drivesync.engine.rclone import (
    EventKind,
    Paths,
    RunSummary,
    build_check_command,
    build_purge_commands,
    build_sync_command,
    parse_check_line,
    parse_log_line,
    parse_version,
)

NOW = datetime(2026, 12, 9, 17, 0, 0, tzinfo=UTC)
P = Paths(rclone="rclone", rclone_config=Path("/c/rclone.conf"), bisync_workdir=Path("/w"))


def folder(**kw: object) -> FolderConfig:
    base: dict[str, object] = {
        "local_path": "/home/d/Documents",
        "remote_path": "Backups/Docs",
        "id": "abc",
        "excludes": ["*.tmp"],
    }
    base.update(kw)
    return FolderConfig(**base)  # type: ignore[arg-type]


def test_backup_without_deletions_uses_copy_and_versions() -> None:
    cmd = build_sync_command(GeneralConfig(), folder(), P, now=NOW)
    assert cmd[1:4] == ["copy", "/home/d/Documents", "gdrive:Backups/Docs"]
    i = cmd.index("--backup-dir")
    assert cmd[i + 1] == "gdrive:Backups/Docs.versions/2026-12-09_170000"
    assert "--exclude" in cmd and "*.tmp" in cmd
    assert "--drive-skip-gdocs" in cmd
    assert "--checksum" not in cmd


def test_backup_mirror_deletions_uses_sync() -> None:
    cmd = build_sync_command(
        GeneralConfig(), folder(mirror_deletions=True, versions=False), P, now=NOW
    )
    assert cmd[1] == "sync"
    assert "--backup-dir" not in cmd


def test_checksum_and_bwlimit() -> None:
    cmd = build_sync_command(
        GeneralConfig(bwlimit="08:00,1M 18:00,off"), folder(compare=Compare.CHECKSUM), P
    )
    assert "--checksum" in cmd
    assert cmd[cmd.index("--bwlimit") + 1] == "08:00,1M 18:00,off"


def test_two_way_first_run_resyncs() -> None:
    cmd = build_sync_command(GeneralConfig(), folder(mode=Mode.TWO_WAY), P, now=NOW)
    assert cmd[1] == "bisync"
    assert "--resync" in cmd
    assert cmd[cmd.index("--workdir") + 1] == "/w/abc"
    assert cmd[cmd.index("--compare") + 1] == "size,modtime"
    assert cmd[cmd.index("--backup-dir2") + 1].startswith("gdrive:Backups/Docs.versions/")
    later = build_sync_command(
        GeneralConfig(), folder(mode=Mode.TWO_WAY, needs_resync=False), P, force=True
    )
    assert "--resync" not in later and "--force" in later


def test_comments_and_blank_excludes_skipped() -> None:
    cmd = build_sync_command(GeneralConfig(), folder(excludes=["", "# note", "*.iso"]), P)
    assert cmd.count("--exclude") == 1


def test_local_remote_has_no_drive_flags() -> None:
    cmd = build_sync_command(GeneralConfig(remote_name=""), folder(remote_path="/tmp/x"), P)
    assert "/tmp/x" in cmd
    assert "--drive-skip-gdocs" not in cmd


def test_check_and_purge() -> None:
    check = build_check_command(GeneralConfig(), folder(), P)
    assert check[1] == "check" and "--size-only" in check and "--combined" in check
    delete, rmdirs = build_purge_commands(GeneralConfig(), folder(version_retention_days=14), P)
    assert delete[1:5] == ["delete", "gdrive:Backups/Docs.versions", "--min-age", "14d"]
    assert rmdirs[1] == "rmdirs"


def test_parse_version() -> None:
    assert parse_version("rclone v1.69.1\n- os/version") == (1, 69, 1)
    assert parse_version("nope") is None


def _ev(msg: str, obj: str | None = None, level: str = "info", size: int | None = None) -> str:
    import json

    d: dict[str, object] = {"level": level, "msg": msg}
    if obj:
        d["object"] = obj
    if size is not None:
        d["size"] = size
    return json.dumps(d)


def test_summary_counts_versioned_update_as_update() -> None:
    s = RunSummary()
    for line in [
        _ev("Copied (new)", "a.txt", size=3),
        _ev("Moved (server-side)", "b.txt"),
        _ev("Copied (new)", "b.txt", size=5),
        _ev("Copied (replaced existing)", "c.txt", size=1),
        _ev("Moved (server-side)", "d.txt"),
        _ev("Moved into backup dir", "d.txt"),
        _ev("Deleted", "e.txt"),
        _ev("Failed to copy: quota exceeded", "f.txt", level="error"),
    ]:
        ev = parse_log_line(line)
        assert ev is not None
        s.add(ev)
    assert set(s.new) == {"a.txt"}
    assert set(s.updated) == {"b.txt", "c.txt"}
    assert s.deleted == {"d.txt", "e.txt"}
    assert s.errors == ["Failed to copy: quota exceeded"]


def test_stats_and_ansi() -> None:
    ev = parse_log_line('{"level":"warning","msg":"x","stats":{"bytes":5,"totalBytes":10,"eta":3}}')
    assert ev and ev.kind is EventKind.STATS
    s = RunSummary()
    s.add(ev)
    assert (s.bytes, s.total_bytes, s.eta) == (5, 10, 3.0)
    ev2 = parse_log_line('{"level":"info","msg":"\\u001b[32mBisync successful\\u001b[0m"}')
    assert ev2 and ev2.message == "Bisync successful"


def test_check_lines() -> None:
    assert parse_check_line("+ new file.txt\n") == ("local_only", "new file.txt")
    assert parse_check_line("= a/b") == ("synced", "a/b")
    assert parse_check_line("garbage") is None
