"""The background agent: schedules syncs, scans and version clean-up per folder."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from enum import StrEnum
from typing import Any

from drivesync.agent.ipc import AgentError
from drivesync.agent.notify import Notifier
from drivesync.config import AppConfig, FolderConfig, Mode
from drivesync.db import FileState, RunStatus, StateDB
from drivesync.engine.jobs import CancelToken, JobResult, run_check, run_purge, run_sync
from drivesync.engine.rclone import EventKind, LogEvent, Paths, RunSummary

log = logging.getLogger(__name__)

PURGE_EVERY_S = 24 * 3600
RESCAN_AFTER_CHANGES_S = 10 * 60
KIND_SYNC = "sync"
KIND_SCAN = "scan"


class FolderState(StrEnum):
    IDLE = "idle"
    RUNNING = "running"
    SCANNING = "scanning"
    ERROR = "error"
    PAUSED = "paused"
    DISABLED = "disabled"


@dataclass
class Progress:
    bytes: int = 0
    total_bytes: int = 0
    eta: float | None = None
    files_done: int = 0


@dataclass
class _Live:
    cancel: CancelToken = field(default_factory=CancelToken)
    progress: Progress = field(default_factory=Progress)
    kind: str = KIND_SYNC


def map_scan_state(folder: FolderConfig, raw: str, path: str) -> FileState:
    if ".conflict" in path.rsplit("/", 1)[-1]:
        return FileState.CONFLICT
    if raw == "synced":
        return FileState.SYNCED
    if raw == "error":
        return FileState.ERROR
    if raw == "remote_only":
        keeps_remote = folder.mode is Mode.BACKUP and not folder.mirror_deletions
        return FileState.REMOTE_ONLY if keeps_remote else FileState.PENDING
    return FileState.PENDING  # local_only / differ: will be uploaded on the next run


class Agent:
    def __init__(
        self,
        load_config: Callable[[], AppConfig],
        db: StateDB,
        paths: Paths,
        notifier: Notifier,
        *,
        clock: Callable[[], float] = time.time,
        tick_seconds: float = 5.0,
    ) -> None:
        self._load_config = load_config
        self.db = db
        self.paths = paths
        self.notifier = notifier
        self.clock = clock
        self.tick_seconds = tick_seconds
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._live: dict[str, _Live] = {}
        self._workers: list[threading.Thread] = []
        self._forced: dict[str, bool] = {}  # folder id -> force bisync safety override
        self._scan_requested: set[str] = set()
        self._paused_until: float | None = None
        self._last_error: dict[str, str] = {}
        self.config = load_config()
        self._unsafe: dict[str, str] = {}
        self._check_safety()
        self._slots = threading.BoundedSemaphore(self.config.general.max_parallel)

    def _check_safety(self) -> None:
        """Never run a folder whose Drive target overlaps another (hand-edited configs too)."""
        unsafe = self.config.unsafe_folders()
        for fid, why in unsafe.items():
            if self._unsafe.get(fid) != why:
                log.error("refusing to sync folder %s: %s", fid, why)
                self.db.add_event("error", f"Not syncing: {why}", folder_id=fid)
        self._unsafe = unsafe

    # ---- lifecycle ----------------------------------------------------
    def start(self) -> None:
        self.db.fail_stale_runs()
        self._thread = threading.Thread(target=self._loop, name="scheduler", daemon=True)
        self._thread.start()
        log.info("agent started with %d folder(s)", len(self.config.folders))

    def stop(self, timeout: float = 30) -> None:
        self._stop.set()
        self._wake.set()
        with self._lock:
            for live in self._live.values():
                live.cancel.cancel()
        if self._thread:
            self._thread.join(timeout)
        for w in list(self._workers):
            w.join(timeout)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:
                log.exception("scheduler tick failed")
            self._wake.wait(self.tick_seconds)
            self._wake.clear()

    # ---- scheduling ---------------------------------------------------
    def tick(self) -> None:
        now = self.clock()
        with self._lock:
            if self._paused_until is not None and (
                self._paused_until == 0 or now < self._paused_until
            ):
                return
            self._paused_until = None
            for folder in self.config.folders:
                if folder.id in self._unsafe:
                    self._forced.pop(folder.id, None)
                    continue
                if not folder.enabled or folder.id in self._live:
                    continue
                if folder.id in self._forced or self._sync_due(folder, now):
                    force = self._forced.pop(folder.id, False)
                    self._spawn(folder, KIND_SYNC, force)
                elif folder.id in self._scan_requested or self._scan_due(folder, now):
                    self._scan_requested.discard(folder.id)
                    self._spawn(folder, KIND_SCAN, False)

    def _sync_due(self, folder: FolderConfig, now: float) -> bool:
        last = self.db.last_finished(folder.id, KIND_SYNC)
        return last is None or (last.finished_at or 0) + folder.interval_minutes * 60 <= now

    def _scan_due(self, folder: FolderConfig, now: float) -> bool:
        last = self._meta_float(f"scanned:{folder.id}")
        return last is None or last + self.config.general.scan_interval_minutes * 60 <= now

    def next_run(self, folder: FolderConfig) -> float | None:
        if not folder.enabled:
            return None
        last = self.db.last_finished(folder.id, KIND_SYNC)
        if last is None or last.finished_at is None:
            return self.clock()
        return last.finished_at + folder.interval_minutes * 60

    def _spawn(self, folder: FolderConfig, kind: str, force: bool) -> None:
        live = _Live(kind=kind)
        self._live[folder.id] = live
        target = self._do_sync if kind == KIND_SYNC else self._do_scan
        worker = threading.Thread(
            target=self._guarded,
            args=(target, folder, live, force),
            daemon=True,
            name=f"{kind}-{folder.id}",
        )
        self._workers = [w for w in self._workers if w.is_alive()] + [worker]
        worker.start()

    def _guarded(
        self,
        target: Callable[[FolderConfig, _Live, bool], None],
        folder: FolderConfig,
        live: _Live,
        force: bool,
    ) -> None:
        slots = self._slots
        with slots:
            try:
                if not live.cancel.cancelled:
                    target(folder, live, force)
            except Exception as exc:
                log.exception("%s failed for %s", live.kind, folder.name)
                self._last_error[folder.id] = str(exc)
                self.db.add_event("error", f"{live.kind} crashed: {exc}", folder_id=folder.id)
            finally:
                with self._lock:
                    self._live.pop(folder.id, None)
                self._wake.set()

    # ---- jobs ---------------------------------------------------------
    def _effective(self, folder: FolderConfig) -> FolderConfig:
        ready = self.db.get_meta(f"bisync_ready:{folder.id}") == "1"
        return replace(folder, needs_resync=not ready)

    def _do_sync(self, folder: FolderConfig, live: _Live, force: bool) -> None:
        folder = self._effective(folder)
        general = self.config.general
        run_id = self.db.start_run(folder.id, KIND_SYNC, self.clock())
        self.db.add_event(
            "info", f"Sync started ({folder.mode})", run_id=run_id, folder_id=folder.id
        )

        def on_event(ev: LogEvent, summary: RunSummary) -> None:
            p = live.progress
            p.bytes, p.total_bytes, p.eta = summary.bytes, summary.total_bytes, summary.eta
            p.files_done = len(summary.new) + len(summary.updated) + len(summary.deleted)
            if ev.kind is EventKind.ERROR:
                self.db.add_event(
                    "error", ev.message, run_id=run_id, folder_id=folder.id, path=ev.path
                )

        result = run_sync(
            general, folder, self.paths, on_event=on_event, cancel=live.cancel, force=force
        )
        self._record_sync(folder, run_id, result)

    def _record_sync(self, folder: FolderConfig, run_id: int, result: JobResult) -> None:
        s = result.summary
        for path, size in s.new.items():
            self.db.mark_synced(folder.id, path, size, "new")
            self.db.add_event(
                "info", "Uploaded new file", run_id=run_id, folder_id=folder.id, path=path
            )
        for path, size in s.updated.items():
            self.db.mark_synced(folder.id, path, size, "updated")
            self.db.add_event(
                "info", "Updated changed file", run_id=run_id, folder_id=folder.id, path=path
            )
        for path in s.deleted:
            self.db.forget_file(folder.id, path)
            self.db.add_event("info", "Deleted", run_id=run_id, folder_id=folder.id, path=path)

        changes = len(s.new) + len(s.updated) + len(s.deleted)
        if result.cancelled:
            status = RunStatus.CANCELLED
        elif result.ok:
            status = RunStatus.SUCCESS
        else:
            status = RunStatus.FAILED
        error = None if status is RunStatus.SUCCESS else result.error_text()
        self.db.finish_run(
            run_id,
            status,
            files_new=len(s.new),
            files_updated=len(s.updated),
            files_deleted=len(s.deleted),
            bytes_=s.bytes,
            error=error,
            now=self.clock(),
        )
        self.db.prune_events()

        if status is RunStatus.SUCCESS:
            self._last_error.pop(folder.id, None)
            if folder.mode is Mode.TWO_WAY:
                self.db.set_meta(f"bisync_ready:{folder.id}", "1")
            msg = f"{len(s.new)} new, {len(s.updated)} updated, {len(s.deleted)} deleted"
            self.db.add_event("info", f"Sync finished: {msg}", run_id=run_id, folder_id=folder.id)
            if self.config.general.notify_on_success and changes:
                self.notifier.notify(f"{folder.name} synced", msg)
            if changes and self._scan_older_than(folder, RESCAN_AFTER_CHANGES_S):
                self._scan_requested.add(folder.id)
            self._maybe_purge(folder)
        elif status is RunStatus.FAILED:
            self._last_error[folder.id] = error or "failed"
            self.db.add_event("error", f"Sync failed: {error}", run_id=run_id, folder_id=folder.id)
            if self.config.general.notify_on_failure:
                self.notifier.notify(f"{folder.name}: sync failed", error or "", critical=True)

    def _do_scan(self, folder: FolderConfig, live: _Live, _force: bool) -> None:
        scan = run_check(self.config.general, folder, self.paths, cancel=live.cancel)
        if not scan.ok:
            self.db.add_event(
                "warning", f"File status scan failed: {scan.error}", folder_id=folder.id
            )
            return
        self.db.apply_scan(
            folder.id, [(path, map_scan_state(folder, raw, path)) for raw, path in scan.entries]
        )
        self.db.set_meta(f"scanned:{folder.id}", str(self.clock()))

    def _maybe_purge(self, folder: FolderConfig) -> None:
        if not folder.versions:
            return
        last = self._meta_float(f"purged:{folder.id}")
        if last is not None and last + PURGE_EVERY_S > self.clock():
            return
        result = run_purge(self.config.general, folder, self.paths)
        self.db.set_meta(f"purged:{folder.id}", str(self.clock()))
        if result is not None and not result.ok:
            self.db.add_event(
                "warning",
                f"Old-version clean-up failed: {result.error_text()}",
                folder_id=folder.id,
            )

    def _scan_older_than(self, folder: FolderConfig, seconds: float) -> bool:
        last = self._meta_float(f"scanned:{folder.id}")
        return last is None or last + seconds <= self.clock()

    def _meta_float(self, key: str) -> float | None:
        value = self.db.get_meta(key)
        return float(value) if value else None

    # ---- commands (IPC) -----------------------------------------------
    def dispatch(self, req: dict[str, Any]) -> Any:
        cmd = req["cmd"]
        folder_id = req.get("folder_id")
        if cmd == "ping":
            return "pong"
        if cmd == "status":
            return self.status()
        if cmd == "run_now":
            return self.run_now(folder_id, force=bool(req.get("force", False)))
        if cmd == "scan":
            return self.scan(folder_id)
        if cmd == "cancel":
            return self.cancel(self._require(folder_id))
        if cmd == "pause":
            return self.pause(int(req.get("minutes", 60)))
        if cmd == "resume":
            return self.resume()
        if cmd == "reload":
            return self.reload()
        raise AgentError(f"unknown command: {cmd}")

    @staticmethod
    def _require(folder_id: object) -> str:
        if not isinstance(folder_id, str) or not folder_id:
            raise AgentError("folder_id is required")
        return folder_id

    def _ids(self, folder_id: str | None) -> list[str]:
        ids = [f.id for f in self.config.folders if f.enabled]
        if folder_id is None:
            return ids
        if folder_id not in {f.id for f in self.config.folders}:
            raise AgentError(f"no folder with id {folder_id}")
        if folder_id not in ids:
            raise AgentError("this folder is turned off; turn it on first")
        if folder_id in self._unsafe:
            raise AgentError(f"Not syncing: {self._unsafe[folder_id]}")
        return [folder_id]

    def run_now(self, folder_id: str | None = None, force: bool = False) -> list[str]:
        with self._lock:
            ids = self._ids(folder_id)
            for fid in ids:
                self._forced[fid] = force or self._forced.get(fid, False)
            self._paused_until = None
        self._wake.set()
        return ids

    def scan(self, folder_id: str | None = None) -> list[str]:
        with self._lock:
            ids = self._ids(folder_id)
            self._scan_requested.update(ids)
        self._wake.set()
        return ids

    def cancel(self, folder_id: str) -> bool:
        with self._lock:
            live = self._live.get(folder_id)
            self._forced.pop(folder_id, None)
        if live:
            live.cancel.cancel()
        return live is not None

    def pause(self, minutes: int) -> float:
        with self._lock:
            self._paused_until = 0 if minutes <= 0 else self.clock() + minutes * 60
            return self._paused_until

    def resume(self) -> bool:
        with self._lock:
            self._paused_until = None
        self._wake.set()
        return True

    def reload(self) -> int:
        new = self._load_config()
        with self._lock:
            old = {f.id: f for f in self.config.folders}
            for f in new.folders:
                prev = old.get(f.id)
                if prev and (
                    prev.local_path != f.local_path
                    or prev.remote_path != f.remote_path
                    or prev.mode != f.mode
                ):
                    self.db.set_meta(f"bisync_ready:{f.id}", "0")
                    self._scan_requested.add(f.id)
            new_ids = {f.id for f in new.folders}
            for fid, live in self._live.items():
                if fid not in new_ids:
                    live.cancel.cancel()
            for fid in set(old) - new_ids:
                self.db.delete_folder(fid)
            if new.general.max_parallel != self.config.general.max_parallel:
                self._slots = threading.BoundedSemaphore(new.general.max_parallel)
            self.config = new
            self._check_safety()
        self._wake.set()
        log.info("configuration reloaded: %d folder(s)", len(new.folders))
        return len(new.folders)

    def status(self) -> dict[str, Any]:
        now = self.clock()
        with self._lock:
            paused = self._paused_until is not None and (
                self._paused_until == 0 or now < self._paused_until
            )
            folders = []
            for f in self.config.folders:
                live = self._live.get(f.id)
                last = self.db.last_finished(f.id, KIND_SYNC)
                if not f.enabled:
                    state = FolderState.DISABLED
                elif live:
                    state = FolderState.RUNNING if live.kind == KIND_SYNC else FolderState.SCANNING
                elif paused:
                    state = FolderState.PAUSED
                elif f.id in self._unsafe or f.id in self._last_error:
                    state = FolderState.ERROR
                else:
                    state = FolderState.IDLE
                folders.append(
                    {
                        "id": f.id,
                        "name": f.name,
                        "state": str(state),
                        "next_run": self.next_run(f),
                        "last_run": last.finished_at if last else None,
                        "last_status": str(last.status) if last else None,
                        "last_error": (
                            f"Not syncing: {self._unsafe[f.id]}"
                            if f.id in self._unsafe
                            else self._last_error.get(f.id)
                        ),
                        "progress": asdict(live.progress) if live else None,
                    }
                )
            return {
                "paused": paused,
                "paused_until": self._paused_until,
                "folders": folders,
            }
