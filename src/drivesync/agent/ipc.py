"""Local control channel between the app window and the agent.

Protocol: one JSON object per line over a Unix socket (mode 0600).
Request  ``{"cmd": "status"}``  →  response ``{"ok": true, "data": {...}}``
or ``{"ok": false, "error": "..."}``.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import socket
import socketserver
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

Handler = Callable[[dict[str, Any]], Any]
MAX_LINE = 1 << 20


class AgentUnavailable(ConnectionError):
    """The agent is not running (or not reachable)."""


class AgentError(RuntimeError):
    """The agent understood the request but refused or failed it."""


class _RequestHandler(socketserver.StreamRequestHandler):
    server: _Server

    def handle(self) -> None:
        for raw in self.rfile:
            if len(raw) > MAX_LINE:
                self._send({"ok": False, "error": "request too large"})
                return
            try:
                req = json.loads(raw)
                if not isinstance(req, dict) or not isinstance(req.get("cmd"), str):
                    raise ValueError("expected an object with a 'cmd' string")
                data = self.server.dispatch(req)
                self._send({"ok": True, "data": data})
            except (ValueError, KeyError, AgentError) as exc:
                self._send({"ok": False, "error": str(exc)})
            except Exception as exc:  # report, keep serving
                log.exception("IPC handler failed")
                self._send({"ok": False, "error": f"internal error: {exc}"})

    def _send(self, obj: dict[str, Any]) -> None:
        self.wfile.write(json.dumps(obj).encode() + b"\n")
        self.wfile.flush()


class _Server(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True

    def __init__(self, path: str, dispatch: Handler) -> None:
        self.dispatch = dispatch
        super().__init__(path, _RequestHandler)


class IpcServer:
    def __init__(self, path: Path, dispatch: Handler) -> None:
        self.path = path
        self._dispatch = dispatch
        self._server: _Server | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            if _alive(self.path):
                raise AgentError(f"Another DriveSync agent is already running ({self.path}).")
            self.path.unlink()
        old_umask = os.umask(0o177)
        try:
            self._server = _Server(str(self.path), self._dispatch)
        finally:
            os.umask(old_umask)
        self._thread = threading.Thread(
            target=self._server.serve_forever, name="ipc", daemon=True
        )
        self._thread.start()
        log.info("listening on %s", self.path)

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()
        with contextlib.suppress(FileNotFoundError):
            self.path.unlink()


def _alive(path: Path) -> bool:
    try:
        IpcClient(path, timeout=1).call("ping")
        return True
    except (AgentUnavailable, AgentError):
        return False


class IpcClient:
    def __init__(self, path: Path, timeout: float = 3.0) -> None:
        self.path = path
        self.timeout = timeout

    def call(self, cmd: str, **args: Any) -> Any:
        payload = json.dumps({"cmd": cmd, **args}).encode() + b"\n"
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(self.timeout)
                s.connect(str(self.path))
                s.sendall(payload)
                buf = b""
                while not buf.endswith(b"\n"):
                    chunk = s.recv(65536)
                    if not chunk:
                        break
                    buf += chunk
        except (FileNotFoundError, ConnectionRefusedError, TimeoutError, OSError) as exc:
            raise AgentUnavailable(str(exc)) from exc
        if not buf:
            raise AgentUnavailable("empty reply from agent")
        reply = json.loads(buf)
        if not reply.get("ok"):
            raise AgentError(reply.get("error", "unknown error"))
        return reply.get("data")
