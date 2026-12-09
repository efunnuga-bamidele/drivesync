"""Builds rclone command lines and parses rclone's JSON log output.

Everything here is pure (no subprocesses) so it can be unit-tested exactly.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from drivesync.config import Compare, FolderConfig, GeneralConfig, Mode

MIN_RCLONE_VERSION = (1, 66, 0)
VERSIONS_SUFFIX = ".versions"
_VERSION_RE = re.compile(r"rclone v(\d+)\.(\d+)\.(\d+)")
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


class RcloneNotFound(RuntimeError):
    pass


def find_rclone() -> str:
    """Bundled binary first (AppImage), then $DRIVESYNC_RCLONE, then PATH."""
    candidates: list[str] = []
    env = os.environ.get("DRIVESYNC_RCLONE")
    if env:
        candidates.append(env)
    appdir = os.environ.get("APPDIR")
    if appdir:
        candidates.append(str(Path(appdir) / "usr" / "bin" / "rclone"))
    frozen = getattr(sys, "_MEIPASS", None)
    if frozen:
        candidates.append(str(Path(frozen) / "rclone"))
    which = shutil.which("rclone")
    if which:
        candidates.append(which)
    for c in candidates:
        if Path(c).is_file() and os.access(c, os.X_OK):
            return c
    raise RcloneNotFound(
        "rclone was not found. Install it with: sudo -v ; curl https://rclone.org/install.sh"
        " | sudo bash  — or use the DriveSync AppImage, which includes it."
    )


def parse_version(output: str) -> tuple[int, int, int] | None:
    m = _VERSION_RE.search(output)
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def check_version(rclone: str) -> tuple[int, int, int]:
    out = subprocess.run(
        [rclone, "version"], capture_output=True, text=True, timeout=20, check=False
    ).stdout
    version = parse_version(out)
    if version is None:
        raise RcloneNotFound(f"Could not read the rclone version from {rclone}.")
    if version < MIN_RCLONE_VERSION:
        need = ".".join(map(str, MIN_RCLONE_VERSION))
        have = ".".join(map(str, version))
        raise RcloneNotFound(f"rclone {have} is too old; DriveSync needs {need} or newer.")
    return version


# ---- paths -------------------------------------------------------------------


def remote_spec(general: GeneralConfig, path: str) -> str:
    """``gdrive:Backups/Docs``; with an empty remote name the path is used as-is (tests)."""
    clean = path.strip().rstrip("/")
    if general.remote_name:
        return f"{general.remote_name}:{clean.lstrip('/')}"
    return clean


def versions_root(general: GeneralConfig, folder: FolderConfig) -> str:
    return remote_spec(general, folder.remote_path.strip().rstrip("/") + VERSIONS_SUFFIX)


def version_stamp(now: datetime | None = None) -> str:
    return (now or datetime.now(UTC)).strftime("%Y-%m-%d_%H%M%S")


# ---- command builders ----------------------------------------------------------


@dataclass(frozen=True)
class Paths:
    rclone: str
    rclone_config: Path
    bisync_workdir: Path


def _common_flags(general: GeneralConfig, paths: Paths) -> list[str]:
    flags = [
        "--config",
        str(paths.rclone_config),
        "--use-json-log",
        "--log-level",
        "INFO",
        "--stats",
        "2s",
        "--stats-log-level",
        "NOTICE",
        "--fast-list",
    ]
    if general.bwlimit.strip():
        flags += ["--bwlimit", general.bwlimit.strip()]
    if general.remote_name and general.skip_gdocs:
        flags.append("--drive-skip-gdocs")
    return flags


def _exclude_flags(folder: FolderConfig) -> list[str]:
    flags: list[str] = []
    for pattern in folder.excludes:
        pattern = pattern.strip()
        if pattern and not pattern.startswith("#"):
            flags += ["--exclude", pattern]
    return flags


def build_sync_command(
    general: GeneralConfig,
    folder: FolderConfig,
    paths: Paths,
    *,
    now: datetime | None = None,
    force: bool = False,
) -> list[str]:
    """Only new/changed files are transferred: rclone skips files whose size and
    modification time (or checksum, if chosen) already match the other side."""
    local = str(Path(folder.local_path).expanduser())
    remote = remote_spec(general, folder.remote_path)
    stamp = version_stamp(now)
    cmd = [paths.rclone]

    if folder.mode is Mode.TWO_WAY:
        compare = "size,modtime,checksum" if folder.compare is Compare.CHECKSUM else "size,modtime"
        cmd += [
            "bisync",
            local,
            remote,
            "--workdir",
            str(paths.bisync_workdir / folder.id),
            "--compare",
            compare,
            "--resilient",
            "--recover",
            "--max-lock",
            "2m",
            "--conflict-resolve",
            "newer",
            "--create-empty-src-dirs",
        ]
        if folder.needs_resync:
            cmd.append("--resync")
        if folder.versions:
            cmd += ["--backup-dir2", f"{versions_root(general, folder)}/{stamp}"]
        if force:
            cmd.append("--force")
    else:
        verb = "sync" if folder.mirror_deletions else "copy"
        cmd += [verb, local, remote, "--create-empty-src-dirs"]
        if folder.compare is Compare.CHECKSUM:
            cmd.append("--checksum")
        if folder.versions:
            cmd += ["--backup-dir", f"{versions_root(general, folder)}/{stamp}"]
    return cmd + _exclude_flags(folder) + _common_flags(general, paths)


def build_check_command(general: GeneralConfig, folder: FolderConfig, paths: Paths) -> list[str]:
    cmd = [
        paths.rclone,
        "check",
        str(Path(folder.local_path).expanduser()),
        remote_spec(general, folder.remote_path),
        "--combined",
        "-",
    ]
    if folder.compare is not Compare.CHECKSUM:
        cmd.append("--size-only")
    return cmd + _exclude_flags(folder) + _common_flags(general, paths)


def build_purge_commands(
    general: GeneralConfig, folder: FolderConfig, paths: Paths
) -> list[list[str]]:
    root = versions_root(general, folder)
    common = ["--config", str(paths.rclone_config), "--use-json-log", "--log-level", "INFO"]
    return [
        [paths.rclone, "delete", root, "--min-age", f"{folder.version_retention_days}d", *common],
        [paths.rclone, "rmdirs", root, "--leave-root", *common],
    ]


# ---- log parsing ---------------------------------------------------------------


class EventKind(StrEnum):
    COPIED_NEW = "copied_new"
    COPIED_REPLACED = "copied_replaced"
    MOVED_TO_VERSIONS = "moved_to_versions"
    DELETED = "deleted"
    ERROR = "error"
    STATS = "stats"
    INFO = "info"


@dataclass(frozen=True)
class LogEvent:
    kind: EventKind
    message: str
    level: str
    path: str | None = None
    size: int | None = None
    stats: dict[str, object] | None = None


def parse_log_line(line: str) -> LogEvent | None:
    line = line.strip()
    if not line.startswith("{"):
        return LogEvent(EventKind.INFO, _ANSI_RE.sub("", line), "info") if line else None
    try:
        data = json.loads(line)
    except json.JSONDecodeError:
        return LogEvent(EventKind.INFO, line, "info")
    msg = _ANSI_RE.sub("", str(data.get("msg", ""))).strip()
    level = str(data.get("level", "info"))
    obj = data.get("object")
    path = str(obj) if isinstance(obj, str) else None
    size = data.get("size") if isinstance(data.get("size"), int) else None
    if isinstance(data.get("stats"), dict):
        return LogEvent(EventKind.STATS, msg, level, stats=data["stats"])
    if msg.startswith("Copied (new)"):
        return LogEvent(EventKind.COPIED_NEW, msg, level, path, size)
    if msg.startswith("Copied (replaced existing)"):
        return LogEvent(EventKind.COPIED_REPLACED, msg, level, path, size)
    if msg.startswith("Moved (server-side)"):
        return LogEvent(EventKind.MOVED_TO_VERSIONS, msg, level, path)
    if msg.startswith("Moved into backup dir") or msg == "Deleted":
        return LogEvent(EventKind.DELETED, msg, level, path)
    if level in ("error", "critical"):
        return LogEvent(EventKind.ERROR, msg, level, path)
    return LogEvent(EventKind.INFO, msg, level, path)


@dataclass
class RunSummary:
    """Folds a stream of log events into per-file actions and totals."""

    new: dict[str, int | None] = field(default_factory=dict)
    updated: dict[str, int | None] = field(default_factory=dict)
    deleted: set[str] = field(default_factory=set)
    errors: list[str] = field(default_factory=list)
    bytes: int = 0
    total_bytes: int = 0
    eta: float | None = None
    _versioned: set[str] = field(default_factory=set)

    def add(self, ev: LogEvent) -> None:
        if ev.kind is EventKind.STATS and ev.stats:
            self.bytes = int(ev.stats.get("bytes", 0) or 0)  # type: ignore[call-overload]
            self.total_bytes = int(ev.stats.get("totalBytes", 0) or 0)  # type: ignore[call-overload]
            eta = ev.stats.get("eta")
            self.eta = float(eta) if isinstance(eta, int | float) else None
        elif ev.kind is EventKind.MOVED_TO_VERSIONS and ev.path:
            self._versioned.add(ev.path)
        elif ev.kind is EventKind.COPIED_NEW and ev.path:
            # With versions on, rclone moves the old copy away first and then
            # uploads the file as "new" — that is really an update.
            if ev.path in self._versioned:
                self._versioned.discard(ev.path)
                self.updated[ev.path] = ev.size
            else:
                self.new[ev.path] = ev.size
            self.deleted.discard(ev.path)
        elif ev.kind is EventKind.COPIED_REPLACED and ev.path:
            self.updated[ev.path] = ev.size
            self.deleted.discard(ev.path)
        elif ev.kind is EventKind.DELETED and ev.path:
            self._versioned.discard(ev.path)
            self.deleted.add(ev.path)
            self.new.pop(ev.path, None)
            self.updated.pop(ev.path, None)
        elif ev.kind is EventKind.ERROR:
            self.errors.append(ev.message)


# ---- check output ------------------------------------------------------------

CHECK_SYMBOLS = {
    "=": "synced",
    "+": "local_only",
    "-": "remote_only",
    "*": "differ",
    "!": "error",
}


def parse_check_line(line: str) -> tuple[str, str] | None:
    """``rclone check --combined -`` prints ``<symbol> <path>``."""
    if len(line) < 3 or line[1] != " " or line[0] not in CHECK_SYMBOLS:
        return None
    return CHECK_SYMBOLS[line[0]], line[2:].rstrip("\n")
