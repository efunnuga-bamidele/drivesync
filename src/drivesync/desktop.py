"""Menu integration: installs a ``drivesync.desktop`` entry and icon for the user.

Desktops (and Qt's portal registration) look the app up by its desktop-file name.
An AppImage ships no installed entry, so on first launch we add one that points at the
AppImage's current location, and refresh it if the AppImage is moved.
"""

from __future__ import annotations

import contextlib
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


def png_icon_path() -> Path:
    return _data_home() / "icons" / "hicolor" / "256x256" / "apps" / f"{DESKTOP_ID}.png"


# Qt on X11 sets WM_CLASS to ("drivesync", "DriveSync"); docks match the class part.
WM_CLASS = "DriveSync"


def exec_quote(arg: str) -> str:
    """Quote an Exec= argument per the Desktop Entry spec (and escape field codes)."""
    escaped = "".join("\\" + c if c in '"`$\\' else c for c in arg)
    return '"' + escaped.replace("%", "%%") + '"'


def render_desktop_entry(executable: str, icon: str = DESKTOP_ID) -> str:
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=DriveSync\n"
        "GenericName=Google Drive backup\n"
        "Comment=Back up and sync folders with Google Drive\n"
        f"Exec={exec_quote(executable)}\n"
        f"Icon={icon}\n"
        "Terminal=false\n"
        "Categories=Utility;FileTools;Network;\n"
        "Keywords=google;drive;backup;sync;cloud;\n"
        f"StartupWMClass={WM_CLASS}\n"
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
            _install_icons()
            # An absolute icon path works in every dock, even before icon caches refresh.
            entry_text = render_desktop_entry(appimage, str(png_icon_path()))
            if _write_if_changed(entry, entry_text):
                _refresh_caches(entry.parent)
        except OSError:
            return entry.exists()
    return entry.exists() or any(
        (Path(d) / "applications" / f"{DESKTOP_ID}.desktop").exists()
        for d in os.environ.get("XDG_DATA_DIRS", "/usr/local/share:/usr/share").split(":")
        if d
    )


def _write_if_changed(path: Path, content: str) -> bool:
    if path.exists() and path.read_text(errors="replace") == content:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".desktop.tmp")
    tmp.write_text(content)
    os.replace(tmp, path)
    return True


def _install_icons() -> None:
    for name, target in (("drivesync.svg", icon_path()), ("drivesync.png", png_icon_path())):
        data = (resources.files("drivesync") / "resources" / name).read_bytes()
        if target.exists() and target.read_bytes() == data:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


def _refresh_caches(applications_dir: Path) -> None:
    """Best effort: tell the desktop about the new entry and icons straight away."""
    hicolor = icon_path().parents[2]
    for cmd in (
        ["update-desktop-database", str(applications_dir)],
        ["gtk-update-icon-cache", "--force", "--ignore-theme-index", str(hicolor)],
        ["kbuildsycoca6"],
        ["kbuildsycoca5"],
    ):
        if shutil.which(cmd[0]):
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                subprocess.run(cmd, capture_output=True, timeout=30, check=False)
