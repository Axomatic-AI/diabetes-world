"""Diabetes World playground: the local web app over the stored patient library.

One process serves the JSON API and the prebuilt interface. It listens only on the given address and makes no
outbound request. FastAPI and uvicorn come with the `playground` extra of the wheel file.
"""
from __future__ import annotations

import argparse
import errno
import logging
import os
import socket
import sqlite3
import sys
import tempfile
from pathlib import Path
from typing import Optional

DEFAULT_HOST, DEFAULT_PORT = "127.0.0.1", 8000
DATA_DIR_VARIABLE = "DIABETESWORLD_DATA_DIR"
MEMORY = ":memory:"          # as --data-dir: keep nothing, saved cases end with the process


def default_data_dir() -> Path:
    """$DIABETESWORLD_DATA_DIR, else the usual per-user data folder of this system."""
    if os.environ.get(DATA_DIR_VARIABLE):
        return Path(os.environ[DATA_DIR_VARIABLE])
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "DiabetesWorld"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "DiabetesWorld"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "diabetesworld"


def _listen(host: str, port: int) -> socket.socket:
    """Take the port before anything is announced, so a busy one is a sentence and not a socket error."""
    family, kind, proto, _, address = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM,
                                                         flags=socket.AI_PASSIVE)[0]
    if sys.platform == "win32" and port:
        # Windows lets a loopback address be bound beside another program listening on every address
        with socket.socket(family, kind, proto) as probe:
            probe.settimeout(0.5)
            loopback = {socket.AF_INET: "127.0.0.1", socket.AF_INET6: "::1"}[family]
            if probe.connect_ex((loopback if address[0] in ("0.0.0.0", "::") else address[0], port)) == 0:
                raise OSError(errno.EADDRINUSE, "in use")
    sock = socket.socket(family, kind, proto)
    try:
        if sys.platform != "win32":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(address)
    except BaseException:
        sock.close()
        raise
    return sock


def _writable(data: Path) -> None:
    """Raises OSError when saved cases could not be written there."""
    data.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryFile(dir=data):
        pass
    saved = data / "playground.sqlite3"
    if saved.exists():
        with open(saved, "ab"):
            pass


def _fail(message: str) -> int:
    print(message, file=sys.stderr)
    return 2


def run(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, data_dir=None) -> int:
    """Serve until interrupted. Returns a process exit code (2: it could not start)."""
    try:
        import uvicorn

        from diabetesworld.playground.server import create_app
    except ModuleNotFoundError as e:
        if (e.name or "").split(".")[0] not in ("fastapi", "uvicorn", "pydantic", "starlette"):
            raise
        from diabetesworld import __version__
        print("The playground needs extra packages. Install the wheel file with its extra: "
              f'pip install "diabetesworld-{__version__}-py3-none-any.whl[playground]"', file=sys.stderr)
        return 1
    data = Path(data_dir) if data_dir else default_data_dir()
    memory = str(data) == MEMORY
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    try:
        sock = _listen(host, port)
    except OverflowError:
        return _fail(f"Port {port} is not a port number. Choose one from 1 to 65535 with --port.")
    except OSError as e:
        if e.errno == errno.EADDRINUSE or getattr(e, "winerror", None) == 10048:
            return _fail(f"Port {port} is already in use. Choose another with --port.")
        return _fail(f"Cannot listen on {host} port {port}: {e.strerror or e}. Change --host or --port.")
    with sock:
        try:
            if not memory:
                _writable(data)
            app = create_app(data, host=host)
        except (OSError, sqlite3.Error) as e:
            reason = getattr(e, "strerror", None) or e
            return _fail(f"Cannot use the data folder {data}: {reason}. Choose another with --data-dir or "
                         f"{DATA_DIR_VARIABLE} (--data-dir {MEMORY} keeps nothing).")
        shown = "127.0.0.1" if host in ("0.0.0.0", "::") else host
        print(f"Diabetes World playground: http://{f'[{shown}]' if ':' in shown else shown}:{port}  (Ctrl+C to stop)\n"
              + ("Saved cases: not kept. They are lost when the playground stops." if memory
                 else f"Saved cases: {data}"), flush=True)
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, server_header=False, log_level="warning"))
        try:
            server.run(sockets=[sock])
        except KeyboardInterrupt:
            pass
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="diabetesworld playground", description="Run the Diabetes World playground.")
    ap.add_argument("--host", default=DEFAULT_HOST, help="address to listen on (default %(default)s)")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT, help="port (default %(default)s)")
    ap.add_argument("--data-dir", help=f"where saved cases are kept (default: ${DATA_DIR_VARIABLE} or a per-user "
                    f"folder); {MEMORY} keeps nothing")
    a = ap.parse_args(argv)
    return run(a.host, a.port, a.data_dir)
