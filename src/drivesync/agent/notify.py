"""Desktop notifications via the freedesktop notification service."""

from __future__ import annotations

import logging
import shutil
import subprocess
from typing import Protocol

log = logging.getLogger(__name__)


class Notifier(Protocol):
    def notify(self, title: str, body: str, *, critical: bool = False) -> None: ...


class DesktopNotifier:
    """Uses ``notify-send`` (libnotify) and falls back to ``gdbus``; never raises."""

    def __init__(self, app_name: str = "DriveSync", icon: str = "drivesync") -> None:
        self.app_name = app_name
        self.icon = icon

    def notify(self, title: str, body: str, *, critical: bool = False) -> None:
        try:
            if shutil.which("notify-send"):
                subprocess.run(
                    [
                        "notify-send",
                        "--app-name",
                        self.app_name,
                        "--icon",
                        self.icon,
                        "--urgency",
                        "critical" if critical else "normal",
                        title,
                        body,
                    ],
                    check=False,
                    timeout=10,
                    capture_output=True,
                )
            elif shutil.which("gdbus"):
                subprocess.run(
                    [
                        "gdbus",
                        "call",
                        "--session",
                        "--dest",
                        "org.freedesktop.Notifications",
                        "--object-path",
                        "/org/freedesktop/Notifications",
                        "--method",
                        "org.freedesktop.Notifications.Notify",
                        self.app_name,
                        "0",
                        self.icon,
                        title,
                        body,
                        "[]",
                        "{}",
                        "-1",
                    ],
                    check=False,
                    timeout=10,
                    capture_output=True,
                )
            else:
                log.warning("no notification tool found: %s — %s", title, body)
        except (OSError, subprocess.SubprocessError) as exc:
            log.warning("notification failed (%s): %s — %s", exc, title, body)
