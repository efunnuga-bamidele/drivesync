"""Runs rclone as a subprocess and turns its output into structured results."""

from __future__ import annotations

import logging
import subprocess
import threading
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime

from drivesync.config import FolderConfig, GeneralConfig, Mode
from drivesync.engine.rclone import (
    LogEvent,
    Paths,
    RunSummary,
    build_check_command,
    build_purge_commands,
    build_sync_command,
    parse_check_line,
    parse_log_line,
)

log = logging.getLogger(__name__)

EventCallback = Callable[[LogEvent, RunSummary], None]

_RESYNC_HINTS = ("must run --resync", "cannot find prior path", "--resync is required")
_FORCE_HINTS = ("safety abort", "run with --force")


@dataclass
class JobResult:
    exit_code: int
    summary: RunSummary
    cancelled: bool = False
    needs_resync: bool = False
    needs_force: bool = False
    stdout_lines: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and not self.cancelled

    def error_text(self) -> str:
        if self.cancelled:
            return "Cancelled"
        if self.needs_force:
            return (
                "Safety stop: rclone found that most or all files changed at once and paused"
                " to protect your data. Check the folder, then use 'Force next run'."
            )
        if self.summary.errors:
            return self.summary.errors[-1]
        return f"rclone exited with code {self.exit_code}"


class CancelToken:
    def __init__(self) -> None:
        self._event = threading.Event()
        self._proc: subprocess.Popen[str] | None = None
        self._lock = threading.Lock()

    def attach(self, proc: subprocess.Popen[str]) -> None:
        with self._lock:
            self._proc = proc
            if self._event.is_set():
                proc.terminate()

    def cancel(self) -> None:
        with self._lock:
            self._event.set()
            if self._proc and self._proc.poll() is None:
                self._proc.terminate()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()


def run_rclone(
    cmd: list[str],
    on_event: EventCallback | None = None,
    cancel: CancelToken | None = None,
) -> JobResult:
    """rclone writes its JSON log to stderr; ``check --combined -`` writes to stdout."""
    log.debug("running: %s", " ".join(cmd))
    summary = RunSummary()
    stdout_lines: list[str] = []
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
        errors="replace",
    )
    if cancel:
        cancel.attach(proc)

    def drain_stdout() -> None:
        assert proc.stdout is not None
        stdout_lines.extend(proc.stdout)

    reader = threading.Thread(target=drain_stdout, daemon=True)
    reader.start()
    needs_resync = needs_force = False
    plain_tail: list[str] = []  # rclone prints start-up failures as plain text, not JSON
    assert proc.stderr is not None
    for line in proc.stderr:
        ev = parse_log_line(line)
        if ev is None:
            continue
        if not line.lstrip().startswith("{"):
            plain_tail = [*plain_tail[-19:], ev.message]
        lower = ev.message.lower()
        needs_resync = needs_resync or any(h in lower for h in _RESYNC_HINTS)
        needs_force = needs_force or any(h in lower for h in _FORCE_HINTS)
        summary.add(ev)
        if on_event:
            on_event(ev, summary)
    code = proc.wait()
    reader.join(timeout=5)
    if code != 0 and not summary.errors and plain_tail:
        # Keep the first error-looking line (e.g. "Error: unknown flag: --x"), not usage text.
        lines = [t for t in plain_tail if t.strip()]
        picked = next((t for t in lines if "error" in t.lower() or "fatal" in t.lower()), lines[0])
        summary.errors.append(picked)
    return JobResult(
        exit_code=code,
        summary=summary,
        cancelled=bool(cancel and cancel.cancelled),
        needs_resync=needs_resync,
        needs_force=needs_force,
        stdout_lines=stdout_lines,
    )


def run_sync(
    general: GeneralConfig,
    folder: FolderConfig,
    paths: Paths,
    *,
    on_event: EventCallback | None = None,
    cancel: CancelToken | None = None,
    force: bool = False,
    now: datetime | None = None,
) -> JobResult:
    paths.bisync_workdir.mkdir(parents=True, exist_ok=True)
    cmd = build_sync_command(general, folder, paths, now=now, force=force)
    result = run_rclone(cmd, on_event, cancel)
    # Two-way sync keeps its own listings. If they are lost or damaged, rclone asks
    # for one --resync pass, which merges both sides without deleting anything.
    if folder.mode is Mode.TWO_WAY and result.needs_resync and not folder.needs_resync:
        log.warning("bisync listings need rebuilding for %s; running --resync", folder.name)
        retry = replace(folder, needs_resync=True)
        cmd = build_sync_command(general, retry, paths, now=now, force=force)
        result = run_rclone(cmd, on_event, cancel)
    return result


@dataclass
class ScanResult:
    ok: bool
    entries: list[tuple[str, str]]
    error: str | None = None


def run_check(
    general: GeneralConfig,
    folder: FolderConfig,
    paths: Paths,
    cancel: CancelToken | None = None,
) -> ScanResult:
    result = run_rclone(build_check_command(general, folder, paths), cancel=cancel)
    entries = [e for e in (parse_check_line(line) for line in result.stdout_lines) if e]
    # rclone check exits 1 when files differ — that is a normal result, not an error.
    if result.cancelled:
        return ScanResult(False, entries, "Cancelled")
    if result.exit_code not in (0, 1) or (result.exit_code == 1 and not entries):
        return ScanResult(False, entries, result.error_text())
    return ScanResult(True, entries)


def run_purge(general: GeneralConfig, folder: FolderConfig, paths: Paths) -> JobResult | None:
    """Delete versions older than the retention period. Returns the first failure."""
    last: JobResult | None = None
    for cmd in build_purge_commands(general, folder, paths):
        last = run_rclone(cmd)
        if not last.ok and not _missing_dir(last):
            return last
    return last


def _missing_dir(result: JobResult) -> bool:
    return any("directory not found" in e.lower() for e in result.summary.errors)
