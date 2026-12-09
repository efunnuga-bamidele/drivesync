"""Regression tests for the security review findings."""

from __future__ import annotations

import os
import socket
import stat
from pathlib import Path

import pytest

from drivesync.agent.ipc import MAX_LINE, AgentError, IpcClient, IpcServer
from drivesync.agent.service import Agent
from drivesync.agent.systemd import render_unit, systemd_quote
from drivesync.config import AppConfig, FolderConfig, GeneralConfig, config_path
from drivesync.db import StateDB
from drivesync.engine.rclone import Paths


def folder(tmp_path: Path, remote: str, fid: str) -> FolderConfig:
    local = tmp_path / fid
    local.mkdir(exist_ok=True)
    return FolderConfig(local_path=str(local), remote_path=remote, id=fid)


# --- finding 1: secret never written to a world-readable file --------------------------
def test_config_tmp_file_is_private_even_if_stale(tmp_path: Path) -> None:
    path = config_path()
    path.parent.mkdir(parents=True)
    stale = path.with_suffix(".toml.tmp")
    stale.write_text("old")
    os.chmod(stale, 0o644)
    AppConfig(general=GeneralConfig(client_secret="s3cret")).save()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert not stale.exists()


# --- finding 3: overlapping or root-like Drive targets are refused -------------------
@pytest.mark.parametrize(
    "remotes",
    [
        ["Docs", "Docs.versions"],
        ["Docs", "Docs/Sub"],
        ["Docs/", "Docs"],
        ["Backups/Docs", "Backups/Docs.versions/2026"],
    ],
)
def test_overlapping_remotes_are_unsafe(tmp_path: Path, remotes: list[str]) -> None:
    cfg = AppConfig(folders=[folder(tmp_path, r, f"f{i}") for i, r in enumerate(remotes)])
    assert cfg.unsafe_folders()
    assert any("overlaps" in e for e in cfg.validate())


def test_siblings_with_shared_prefix_are_fine(tmp_path: Path) -> None:
    cfg = AppConfig(
        folders=[
            folder(tmp_path, "Docs", "a"),
            folder(tmp_path, "Docs2", "b"),
            folder(tmp_path, "Pictures", "c"),
        ]
    )
    assert cfg.unsafe_folders() == {}


@pytest.mark.parametrize("remote", [".", "./", "Backups/./Docs", "a/../b"])
def test_dot_components_rejected(tmp_path: Path, remote: str) -> None:
    f = folder(tmp_path, remote, "x")
    assert any("'.'" in e for e in f.validate())
    assert AppConfig(folders=[f]).unsafe_folders()


def test_local_mode_requires_absolute_target(tmp_path: Path) -> None:
    cfg = AppConfig(general=GeneralConfig(remote_name=""), folders=[folder(tmp_path, "rel", "x")])
    assert "x" in cfg.unsafe_folders()


def test_agent_never_runs_unsafe_hand_edited_folder(tmp_path: Path, paths: Paths) -> None:
    drive = tmp_path / "drive"
    a = folder(tmp_path, str(drive / "Docs"), "a")
    b = folder(tmp_path, str(drive / "Docs" / "Sub"), "b")
    cfg = AppConfig(general=GeneralConfig(remote_name=""), folders=[a, b])
    db = StateDB(tmp_path / "s.db")
    agent = Agent(
        lambda: cfg, db, paths, notifier=type("N", (), {"notify": lambda *a, **k: None})()
    )
    agent.tick()
    assert db.runs() == []  # nothing ran
    states = {f["id"]: f for f in agent.status()["folders"]}
    assert states["a"]["state"] == "error" and "overlaps" in states["a"]["last_error"]
    with pytest.raises(AgentError, match="Not syncing"):
        agent.run_now("a")
    db.close()


# --- finding 2: only one agent, even with a stale socket ------------------------------
def test_second_agent_refused_with_stale_socket(tmp_path: Path) -> None:
    sock = tmp_path / "run" / "a.sock"
    first = IpcServer(sock, lambda req: "pong")
    first.start()
    try:
        first._server.server_close()  # simulate a hung agent: socket file present, not serving
        with pytest.raises(AgentError, match="already running"):
            IpcServer(sock, lambda req: "pong").start()
    finally:
        first._release_lock()
    # once the first agent is gone, a new one takes over the stale socket cleanly
    second = IpcServer(sock, lambda req: "pong")
    second.start()
    try:
        assert IpcClient(sock).call("ping") == "pong"
    finally:
        second.stop()


# --- finding 8: bounded request size --------------------------------------------------
def test_oversized_request_rejected(tmp_path: Path) -> None:
    sock = tmp_path / "run" / "b.sock"
    server = IpcServer(sock, lambda req: "ok")
    server.start()
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(5)
            s.connect(str(sock))
            s.sendall(b"x" * (MAX_LINE + 10))
            reply = s.recv(4096)
        assert b"too large" in reply
    finally:
        server.stop()


# --- finding 4: systemd quoting ------------------------------------------------------
def test_systemd_quoting_escapes_specifiers_and_variables() -> None:
    assert systemd_quote("/home/d/100% $HOME/a b.AppImage") == '"/home/d/100%% $$HOME/a b.AppImage"'
    assert systemd_quote('say "hi"\\') == '"say \\"hi\\"\\\\"'
    unit = render_unit(["/opt/Drive Sync.AppImage", "agent"])
    assert 'ExecStart="/opt/Drive Sync.AppImage" "agent"' in unit


# --- finding 7: token file is always 0600 ----------------------------------------------
def test_rclone_conf_permissions_tightened(tmp_path: Path) -> None:
    pytest.importorskip("PySide6.QtCore")
    from drivesync.gui.account import prepare_rclone_conf

    conf = tmp_path / "cfg" / "rclone.conf"
    conf.parent.mkdir()
    conf.write_text("[gdrive]\ntoken = x\n")
    os.chmod(conf, 0o644)
    prepare_rclone_conf(conf)
    assert stat.S_IMODE(conf.stat().st_mode) == 0o600
