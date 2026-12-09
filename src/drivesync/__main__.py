"""Command line: ``drivesync`` opens the app; sub-commands run or control the agent."""

from __future__ import annotations

import argparse
import json
import sys

from drivesync import __version__


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="drivesync", description="Google Drive backup & sync")
    parser.add_argument("--version", action="version", version=f"DriveSync {__version__}")
    sub = parser.add_subparsers(dest="command")

    agent = sub.add_parser("agent", help="run the background agent (used by systemd)")
    agent.add_argument("-v", "--verbose", action="store_true")

    ctl = sub.add_parser("ctl", help="send a command to the running agent")
    ctl.add_argument(
        "cmd", choices=["status", "run_now", "scan", "pause", "resume", "reload", "cancel"]
    )
    ctl.add_argument("--folder", dest="folder_id")
    ctl.add_argument("--minutes", type=int, default=60)
    ctl.add_argument("--force", action="store_true")

    sub.add_parser("install-service", help="install and start the agent as a systemd user service")
    sub.add_parser("uninstall-service", help="stop and remove the systemd user service")
    sub.add_parser("gui", help="open the app window (default)")

    args = parser.parse_args(argv)

    if args.command == "agent":
        from drivesync.agent.runner import run_agent

        return run_agent(args.verbose)

    if args.command == "ctl":
        from drivesync.agent.ipc import AgentError, AgentUnavailable, IpcClient
        from drivesync.config import socket_path

        extra: dict[str, object] = {}
        if args.folder_id:
            extra["folder_id"] = args.folder_id
        if args.cmd == "pause":
            extra["minutes"] = args.minutes
        if args.cmd == "run_now" and args.force:
            extra["force"] = True
        try:
            print(json.dumps(IpcClient(socket_path()).call(args.cmd, **extra), indent=2))
        except AgentUnavailable:
            print(
                "The DriveSync agent is not running. Start it with: drivesync install-service",
                file=sys.stderr,
            )
            return 1
        except AgentError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        return 0

    if args.command in ("install-service", "uninstall-service"):
        from drivesync.agent import systemd

        try:
            print(systemd.install() if args.command == "install-service" else systemd.uninstall())
        except RuntimeError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        return 0

    from drivesync.gui.app import run_gui

    return run_gui()


if __name__ == "__main__":
    sys.exit(main())
