"""Entry point for ``drivesync agent`` (what the systemd service runs)."""

from __future__ import annotations

import logging
import signal
import threading
from logging.handlers import RotatingFileHandler
from types import FrameType

from drivesync import __version__
from drivesync.agent.ipc import AgentError, IpcServer
from drivesync.agent.notify import DesktopNotifier
from drivesync.agent.service import Agent
from drivesync.config import AppConfig, data_dir, db_path, rclone_config_path, socket_path
from drivesync.db import StateDB
from drivesync.engine.rclone import Paths, check_version, find_rclone

log = logging.getLogger("drivesync.agent")


def setup_logging(verbose: bool = False) -> None:
    data_dir().mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(data_dir() / "agent.log", maxBytes=2_000_000, backupCount=3)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    handler.setFormatter(fmt)
    stream = logging.StreamHandler()
    stream.setFormatter(fmt)
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    root.addHandler(handler)
    root.addHandler(stream)


def run_agent(verbose: bool = False) -> int:
    setup_logging(verbose)
    log.info("DriveSync agent %s starting", __version__)
    try:
        rclone = find_rclone()
        version = check_version(rclone)
    except Exception as exc:
        log.error("%s", exc)
        DesktopNotifier().notify("DriveSync cannot start", str(exc), critical=True)
        return 2
    log.info("using rclone %s at %s", ".".join(map(str, version)), rclone)

    paths = Paths(
        rclone=rclone,
        rclone_config=rclone_config_path(),
        bisync_workdir=data_dir() / "bisync",
    )
    db = StateDB(db_path())
    agent = Agent(AppConfig.load, db, paths, DesktopNotifier())
    server = IpcServer(socket_path(), agent.dispatch)
    try:
        server.start()
    except AgentError as exc:
        log.error("%s", exc)
        return 1

    done = threading.Event()

    def _stop(signum: int, _frame: FrameType | None) -> None:
        log.info("signal %d received, stopping", signum)
        done.set()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGHUP, lambda *_: agent.reload())

    agent.start()
    done.wait()
    server.stop()
    agent.stop()
    db.close()
    log.info("agent stopped")
    return 0
