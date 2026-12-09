"""Small text helpers for the app window (pure functions, unit-tested)."""

from __future__ import annotations

import time

from drivesync.db import FileState

STATE_LABELS: dict[FileState, tuple[str, str]] = {
    FileState.SYNCED: ("✅", "Synced"),
    FileState.PENDING: ("⏳", "Waiting to sync"),
    FileState.LOCAL_ONLY: ("⬆", "Only on this computer"),
    FileState.REMOTE_ONLY: ("☁", "Only on Drive"),
    FileState.CONFLICT: ("⚠", "Conflict copy"),
    FileState.ERROR: ("❌", "Error"),
}

# Worst first: a folder shows the most important state of anything inside it.
STATE_PRIORITY = [
    FileState.ERROR,
    FileState.CONFLICT,
    FileState.PENDING,
    FileState.LOCAL_ONLY,
    FileState.REMOTE_ONLY,
    FileState.SYNCED,
]

FOLDER_STATE_TEXT = {
    "idle": "Up to date",
    "running": "Syncing…",
    "scanning": "Checking files…",
    "error": "Needs attention",
    "paused": "Paused",
    "disabled": "Turned off",
}


def human_bytes(n: float | None) -> str:
    if n is None:
        return "—"
    value = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(value) < 1024 or unit == "TB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"


def interval_text(minutes: int) -> str:
    if minutes % (24 * 60) == 0:
        days = minutes // (24 * 60)
        return "Every day" if days == 1 else f"Every {days} days"
    if minutes % 60 == 0:
        hours = minutes // 60
        return "Every hour" if hours == 1 else f"Every {hours} hours"
    return "Every minute" if minutes == 1 else f"Every {minutes} min"


def relative_time(ts: float | None, now: float | None = None) -> str:
    if ts is None:
        return "—"
    now = time.time() if now is None else now
    delta = ts - now
    future = delta > 0
    secs = abs(delta)
    if secs < 45:
        return "now" if future else "just now"
    if secs < 3600:
        text = f"{round(secs / 60)} min"
    elif secs < 86400:
        text = f"{round(secs / 3600)} h"
    else:
        text = f"{round(secs / 86400)} d"
    return f"in {text}" if future else f"{text} ago"


def clock_time(ts: float | None) -> str:
    if ts is None:
        return "—"
    return time.strftime("%d %b %H:%M", time.localtime(ts))


def worst_state(states: list[FileState]) -> FileState:
    for s in STATE_PRIORITY:
        if s in states:
            return s
    return FileState.SYNCED


def progress_text(progress: dict[str, object] | None) -> str:
    if not progress:
        return ""
    done = int(progress.get("bytes") or 0)  # type: ignore[call-overload]
    total = int(progress.get("total_bytes") or 0)  # type: ignore[call-overload]
    files = int(progress.get("files_done") or 0)  # type: ignore[call-overload]
    pct = f"{done * 100 // total}%" if total else ""
    parts = [
        p
        for p in (pct, f"{files} file(s)" if files else "", human_bytes(done) if done else "")
        if p
    ]
    return " · ".join(parts)
