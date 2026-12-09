"""Installs the agent as a systemd *user* service so syncing survives reboots
and continues while the app window is closed."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

UNIT_NAME = "drivesync-agent.service"


def unit_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "systemd" / "user"


def agent_command() -> list[str]:
    """How to start the agent from this installation (AppImage, frozen or pip)."""
    appimage = os.environ.get("APPIMAGE")
    if appimage:
        return [appimage, "agent"]
    if getattr(sys, "frozen", False):
        return [sys.executable, "agent"]
    return [sys.executable, "-m", "drivesync", "agent"]


def systemd_quote(arg: str) -> str:
    """Quote one ExecStart argument the way systemd parses it (not shell quoting):
    backslash and double quote are escaped, and % / $ are doubled so systemd does not
    expand them as specifiers or environment variables."""
    escaped = arg.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
    return '"' + escaped.replace("$", "$$") + '"'


def render_unit(command: list[str]) -> str:
    exec_start = " ".join(systemd_quote(part) for part in command)
    return (
        "[Unit]\n"
        "Description=DriveSync background agent (Google Drive backup and sync)\n"
        "Wants=network-online.target\n"
        "After=network-online.target\n\n"
        "[Service]\n"
        "Type=simple\n"
        f"ExecStart={exec_start}\n"
        "Restart=on-failure\n"
        "RestartSec=15\n"
        "Nice=10\n"
        "IOSchedulingClass=idle\n\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )


def available() -> bool:
    return shutil.which("systemctl") is not None


def _systemctl(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["systemctl", "--user", *args], capture_output=True, text=True, timeout=30, check=False
    )


def install(enable_linger: bool = True) -> str:
    """Write the unit, enable it and start it now. Returns a human summary."""
    if not available():
        raise RuntimeError("systemd is not available on this system.")
    path = unit_dir() / UNIT_NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_unit(agent_command()))
    for args in (("daemon-reload",), ("enable", "--now", UNIT_NAME)):
        res = _systemctl(*args)
        if res.returncode != 0:
            raise RuntimeError(f"systemctl {' '.join(args)} failed: {res.stderr.strip()}")
    _systemctl("restart", UNIT_NAME)  # pick up a changed ExecStart after an update
    note = ""
    if enable_linger and shutil.which("loginctl"):
        user = os.environ.get("USER") or ""
        res = subprocess.run(
            ["loginctl", "enable-linger", user], capture_output=True, text=True, check=False
        )
        note = "" if res.returncode == 0 else " (could not keep it running after logout)"
    return f"Background agent installed and started{note}."


def uninstall() -> str:
    if available():
        _systemctl("disable", "--now", UNIT_NAME)
    path = unit_dir() / UNIT_NAME
    if path.exists():
        path.unlink()
    if available():
        _systemctl("daemon-reload")
    return "Background agent removed."


def is_installed() -> bool:
    return (unit_dir() / UNIT_NAME).exists()


def is_active() -> bool:
    return available() and _systemctl("is-active", UNIT_NAME).stdout.strip() == "active"


def start() -> bool:
    return available() and _systemctl("start", UNIT_NAME).returncode == 0
