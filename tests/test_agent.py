from __future__ import annotations

import time
from pathlib import Path

import pytest

from drivesync.agent.ipc import AgentError, AgentUnavailable, IpcClient, IpcServer
from drivesync.agent.service import Agent, map_scan_state
from drivesync.agent.systemd import render_unit
from drivesync.config import AppConfig, FolderConfig, GeneralConfig, Mode
from drivesync.db import FileState, RunStatus, StateDB
from drivesync.engine.rclone import Paths


class FakeNotifier:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str, bool]] = []

    def notify(self, title: str, body: str, *, critical: bool = False) -> None:
        self.sent.append((title, body, critical))


class Clock:
    def __init__(self) -> None:
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


def wait_idle(agent: Agent, timeout: float = 30) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if all(f["state"] not in ("running", "scanning") for f in agent.status()["folders"]):
            return
        time.sleep(0.05)
    raise AssertionError("agent did not become idle")


@pytest.fixture
def setup(tmp_path: Path, make_folder, paths: Paths):  # type: ignore[no-untyped-def]
    folder = make_folder(versions=False, interval_minutes=15)
    cfg = AppConfig(general=GeneralConfig(remote_name=""), folders=[folder])
    holder = {"cfg": cfg}
    db = StateDB(tmp_path / "state.db")
    clock = Clock()
    notifier = FakeNotifier()
    agent = Agent(lambda: holder["cfg"], db, paths, notifier, clock=clock, tick_seconds=3600)
    yield agent, folder, db, clock, notifier, holder
    agent.stop()
    db.close()


def test_runs_when_due_then_waits_for_interval(setup) -> None:  # type: ignore[no-untyped-def]
    agent, folder, db, clock, _n, _h = setup
    (Path(folder.local_path) / "a.txt").write_text("hello")
    agent.tick()
    wait_idle(agent)
    runs = db.runs(folder_id=folder.id)
    assert [r.kind for r in runs].count("sync") == 1
    assert runs[0].status in (RunStatus.SUCCESS,) or runs[-1].status is RunStatus.SUCCESS
    files = {f.path: f.state for f in db.files(folder.id)}
    assert files["a.txt"] is FileState.SYNCED

    clock.now += 60  # 1 minute later: not due yet
    agent.tick()
    wait_idle(agent)
    assert [r.kind for r in db.runs(folder_id=folder.id)].count("sync") == 1

    clock.now += 15 * 60  # interval passed
    agent.tick()
    wait_idle(agent)
    assert [r.kind for r in db.runs(folder_id=folder.id)].count("sync") == 2


def test_run_now_pause_resume(setup) -> None:  # type: ignore[no-untyped-def]
    agent, folder, db, _c, _n, _h = setup
    agent.tick()
    wait_idle(agent)
    agent.pause(30)
    assert agent.status()["paused"] is True
    agent.run_now(folder.id)  # an explicit run clears the pause
    assert agent.status()["paused"] is False
    agent.tick()
    wait_idle(agent)
    assert [r.kind for r in db.runs(folder_id=folder.id)].count("sync") == 2


def test_failure_notifies_and_sets_error(setup) -> None:  # type: ignore[no-untyped-def]
    agent, folder, db, _c, notifier, holder = setup
    broken = FolderConfig(local_path="/does/not/exist", remote_path=folder.remote_path,
                          id=folder.id, versions=False)
    holder["cfg"] = AppConfig(general=GeneralConfig(remote_name=""), folders=[broken])
    agent.reload()
    agent.tick()
    wait_idle(agent)
    assert db.runs(folder_id=folder.id)[0].status is RunStatus.FAILED
    assert notifier.sent and notifier.sent[0][2] is True
    assert agent.status()["folders"][0]["state"] == "error"


def test_disabled_folder_cannot_run(setup) -> None:  # type: ignore[no-untyped-def]
    agent, folder, _db, _c, _n, holder = setup
    folder.enabled = False
    holder["cfg"] = AppConfig(general=GeneralConfig(remote_name=""), folders=[folder])
    agent.reload()
    with pytest.raises(AgentError):
        agent.run_now(folder.id)


def test_ipc_roundtrip(tmp_path: Path, setup) -> None:  # type: ignore[no-untyped-def]
    agent, folder, *_ = setup
    sock = tmp_path / "run" / "a.sock"
    server = IpcServer(sock, agent.dispatch)
    server.start()
    try:
        client = IpcClient(sock)
        assert client.call("ping") == "pong"
        status = client.call("status")
        assert status["folders"][0]["id"] == folder.id
        assert client.call("run_now", folder_id=folder.id) == [folder.id]
        with pytest.raises(AgentError):
            client.call("bogus")
        with pytest.raises(AgentError):
            IpcServer(sock, agent.dispatch).start()  # second agent refused
    finally:
        server.stop()
    with pytest.raises(AgentUnavailable):
        IpcClient(sock).call("ping")


def test_scan_state_mapping() -> None:
    backup = FolderConfig(local_path="/x", remote_path="y")
    mirror = FolderConfig(local_path="/x", remote_path="y", mirror_deletions=True)
    two_way = FolderConfig(local_path="/x", remote_path="y", mode=Mode.TWO_WAY)
    assert map_scan_state(backup, "remote_only", "a") is FileState.REMOTE_ONLY
    assert map_scan_state(mirror, "remote_only", "a") is FileState.PENDING
    assert map_scan_state(two_way, "remote_only", "a") is FileState.PENDING
    assert map_scan_state(backup, "local_only", "a") is FileState.PENDING
    assert map_scan_state(two_way, "differ", "d/report.conflict1.docx") is FileState.CONFLICT


def test_unit_file_quotes_paths() -> None:
    unit = render_unit(["/home/d/Apps/Drive Sync.AppImage", "agent"])
    assert "ExecStart='/home/d/Apps/Drive Sync.AppImage' agent" in unit
    assert "WantedBy=default.target" in unit
