from __future__ import annotations

from pathlib import Path

import pytest

from drivesync import desktop


@pytest.fixture(autouse=True)
def data_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    monkeypatch.setenv("XDG_DATA_DIRS", str(tmp_path / "system"))
    return tmp_path


def test_exec_quoting() -> None:
    assert desktop.exec_quote('/a b/100% "x" $y.AppImage') == '"/a b/100%% \\"x\\" \\$y.AppImage"'


def test_appimage_installs_entry_and_icon(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPIMAGE", "/home/d/Applications/DriveSync.AppImage")
    assert desktop.ensure_desktop_entry() is True
    text = desktop.desktop_file_path().read_text()
    assert 'Exec="/home/d/Applications/DriveSync.AppImage"' in text
    assert f"Icon={desktop.png_icon_path()}" in text
    assert "StartupWMClass=DriveSync" in text
    assert desktop.icon_path().read_bytes().startswith(b"<svg")
    assert desktop.png_icon_path().read_bytes().startswith(b"\x89PNG")


def test_moved_appimage_updates_entry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APPIMAGE", "/old/DriveSync.AppImage")
    desktop.ensure_desktop_entry()
    monkeypatch.setenv("APPIMAGE", "/new/DriveSync.AppImage")
    desktop.ensure_desktop_entry()
    assert '"/new/DriveSync.AppImage"' in desktop.desktop_file_path().read_text()


def test_not_appimage_and_no_entry_means_no_desktop_name(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("APPIMAGE", raising=False)
    assert desktop.ensure_desktop_entry() is False


def test_system_package_entry_is_recognised(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("APPIMAGE", raising=False)
    entry = tmp_path / "system" / "applications" / "drivesync.desktop"
    entry.parent.mkdir(parents=True)
    entry.write_text("[Desktop Entry]\n")
    assert desktop.ensure_desktop_entry() is True
