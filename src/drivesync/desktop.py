"""Menu integration: installs a ``drivesync.desktop`` entry and icon for the user.

Desktops (and Qt's portal registration) look the app up by its desktop-file name.
An AppImage ships no installed entry, so on first launch we add one that points at the
AppImage's current location, and refresh it if the AppImage is moved.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from importlib import resources
from pathlib import Path

DESKTOP_ID = "drivesync"


def _data_home() -> Path:
    value = os.environ.get("XDG_DATA_HOME")
    return Path(value) if value else Path.home() / ".local" / "share"


def desktop_file_path() -> Path:
    return _data_home() / "applications" / f"{DESKTOP_ID}.desktop"


def icon_path() -> Path:
    return _data_home() / "icons" / "hicolor" / "scalable" / "apps" / f"{DESKTOP_ID}.svg"


def exec_quote(arg: str) -> str:
    """Quote an Exec= argument per the Desktop Entry spec (and escape field codes)."""
    escaped = "".join("\\" + c if c in '"`$\\' else c for c in arg)
    return '"' + escaped.replace("%", "%%") + '"'


def render_desktop_entry(executable: str) -> str:
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=DriveSync\n"
        "GenericName=Google Drive backup\n"
        "Comment=Back up and sync folders with Google Drive\n"
        f"Exec={exec_quote(executable)}\n"
        f"Icon={DESKTOP_ID}\n"
        "Terminal=false\n"
        "Categories=Utility;FileTools;Network;\n"
        "Keywords=google;drive;backup;sync;cloud;\n"
        f"StartupWMClass={DESKTOP_ID}\n"
        "X-DriveSync-Managed=true\n"
    )


def ensure_desktop_entry() -> bool:
    """Install or refresh the menu entry when running as an AppImage.

    Returns True when a desktop entry for DriveSync exists afterwards (ours or one
    installed by a package), so the caller can safely announce the desktop-file name.
    """
    appimage = os.environ.get("APPIMAGE")
    entry = desktop_file_path()
    if appimage:
        try:
            _write_if_changed(entry, render_desktop_entry(appimage))
            _install_icon()
            if shutil.which("update-desktop-database"):
                subprocess.run(
                    ["update-desktop-database", str(entry.parent)],
                    capture_output=True,
                    timeout=15,
                    check=False,
                )
        except OSError:
            return entry.exists()
    return entry.exists() or any(
        (Path(d) / "applications" / f"{DESKTOP_ID}.desktop").exists()
        for d in os.environ.get("XDG_DATA_DIRS", "/usr/local/share:/usr/share").split(":")
        if d
    )


def _write_if_changed(path: Path, content: str) -> None:
    if path.exists() and path.read_text(errors="replace") == content:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".desktop.tmp")
    tmp.write_text(content)
    os.replace(tmp, path)


def _install_icon() -> None:
    target = icon_path()
    source = resources.files("drivesync") / "resources" / "drivesync.svg"
    data = source.read_bytes()
    if target.exists() and target.read_bytes() == data:
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
