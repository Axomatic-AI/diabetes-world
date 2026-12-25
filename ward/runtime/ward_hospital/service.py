"""The hospital's HTTP JSON service, and a trusted finalize that only this machine can reach.

    ward-hospital serve
    ward-hospital finalize --cause agent_timeout

Settings: WARD_TASK_ID names one of the tasks in WARD_TASKS_DIR (or WARD_TASK_DIR is one task folder). Optional:
WARD_EVIDENCE_DIR, WARD_TRIAL_ID, WARD_HOST, WARD_PORT, WARD_ADMIN_PORT.

``WardService.handle`` is the whole public surface and works without sockets.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import threading
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from ward_common import LIMITS, TERMINAL_CAUSES, seal

from .evidence import SNAPSHOT
from .session import WardSession
from .task import Task

_GET = {"/v1/status": "status", "/v1/intake": "intake", "/v1/ward": "ward", "/v1/receipts": "receipts"}
_POST = {"/v1/classify": "classify", "/v1/inspect": "inspect", "/v1/act": "act", "/v1/note": "note",
         "/v1/flag": "flag", "/v1/handover": "handover"}


class WardService:
    def __init__(self, session: WardSession):
        self.session = session

    def handle(self, method: str, path: str, body: "bytes | None" = None) -> tuple:
        path = path.split("?", 1)[0]
        try:
            if method == "GET" and path == "/healthz":
                status, doc = 200, {"ok": True}
            elif method == "GET" and path in _GET:
                status, doc = getattr(self.session, _GET[path])()
            elif method == "POST" and path in _POST:
                if body is not None and len(body) > LIMITS["request_bytes"]:
                    status, doc = self.session.reject(_POST[path], "too_large", {"omitted_bytes": len(body)})
                else:
                    status, doc = self.session.post(_POST[path], body or b"")
            else:
                status, doc = self.session.reject("unknown", "bad_request", None)
                status = 404
        except Exception as e:                          # nothing about the failure leaves the hospital
            print(f"ward: internal error {type(e).__name__}", file=sys.stderr, flush=True)
            s = self.session
            with s.lock:
                doc = s.receipt(path.rsplit("/", 1)[-1], None, s.revision, error="engine_error")
            status = 500
        return status, json.loads(json.dumps(doc, allow_nan=False))


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 60

    def log_message(self, *args):
        pass

    def _send(self, status: int, doc: dict) -> None:
        data = json.dumps(doc, allow_nan=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)

    def _body(self) -> "bytes | None":
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if n < 0 or self.headers.get("Transfer-Encoding"):
            self.close_connection = True
            return b""                                  # refused downstream as a malformed request
        if n > LIMITS["request_bytes"]:
            left = min(n, 8 * LIMITS["request_bytes"])  # drain so the client can read the refusal
            while left > 0:
                got = self.rfile.read(min(left, 65536))
                if not got:
                    break
                left -= len(got)
            self.close_connection = True
            return b"x" * (LIMITS["request_bytes"] + 1)
        return self.rfile.read(n)

    def do_GET(self):
        self._send(*self.server.app.handle("GET", self.path))

    def do_POST(self):
        self._send(*self.server.app.handle("POST", self.path, self._body()))


class _Admin(_Handler):
    """Bound to 127.0.0.1 inside the hospital: the agent's machine cannot reach it."""

    def do_GET(self):
        self._send(404, {"ok": False})

    def do_POST(self):
        try:
            cause = json.loads(self._body())["cause"]
            if self.path != "/admin/finalize" or cause not in TERMINAL_CAUSES:
                raise ValueError
            self._send(200, self.server.app.session.finalize(cause))
        except Exception as e:
            self._send(400, {"ok": False, "error": type(e).__name__})


def make_server(app: WardService, host: str, port: int, handler=_Handler) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    server.app = app
    return server


def task_folder() -> str:
    """The one task this hospital plays. There is no default: a wrong or missing name ends the program at once."""
    if os.environ.get("WARD_TASK_DIR"):
        return os.environ["WARD_TASK_DIR"]
    root, name = Path(os.environ.get("WARD_TASKS_DIR", "/var/lib/ward/tasks")), os.environ.get("WARD_TASK_ID")
    known = sorted(p.parent.name for p in root.glob("*/task.json"))
    if name not in known:
        raise SystemExit(f"ward: WARD_TASK_ID must be one of {known}, got {name!r}")
    return str(root / name)


def open_session(task_dir: str, evidence_dir: str, trial_id: "str | None" = None) -> WardSession:
    """A new episode in an empty folder (without a trial id it gets a random one), or the same episode after a restart.
    A given trial id must be the one of the episode found; nothing is written before that is known. The trial secret is made
    or supplied when the episode begins; after a restart the same one must still be there."""
    task, snapshot = Task(task_dir), Path(evidence_dir) / SNAPSHOT
    if not snapshot.exists():
        return WardSession(task, evidence_dir, trial_id or uuid.uuid4().hex, seal.trial_secret(new=True))
    found = json.loads(snapshot.read_bytes())["trial_id"]
    if trial_id and trial_id != found:
        raise ValueError(f"the evidence folder holds trial {found!r}, not {trial_id!r}: every trial needs its own folder")
    return WardSession.restore(task, evidence_dir, seal.trial_secret())


def serve(args) -> None:
    try:
        session = open_session(task_folder(), os.environ.get("WARD_EVIDENCE_DIR", "/var/lib/ward/evidence"),
                               os.environ.get("WARD_TRIAL_ID"))
    except ValueError as e:
        raise SystemExit(f"ward: {e}") from None
    app = WardService(session)
    admin = make_server(app, "127.0.0.1", args.admin_port, _Admin)
    public = make_server(app, args.host, args.port)

    def stop(cause):
        session.finalize(cause)

    def on_term(*_):
        def run():
            try:
                stop("infrastructure")
            finally:
                public.shutdown()
        threading.Thread(target=run).start()

    signal.signal(signal.SIGTERM, on_term)
    signal.signal(signal.SIGINT, on_term)
    if hasattr(signal, "SIGUSR1"):
        signal.signal(signal.SIGUSR1, lambda *_: threading.Thread(target=stop, args=("agent_timeout",)).start())
    threading.Thread(target=admin.serve_forever, daemon=True).start()
    print(f"ward: ready on {args.host}:{args.port}", flush=True)
    public.serve_forever()


def main(argv=None) -> int:
    env = os.environ.get
    ap = argparse.ArgumentParser(prog="ward-hospital")
    ap.add_argument("command", choices=("serve", "finalize"))
    ap.add_argument("--host", default=env("WARD_HOST", "0.0.0.0"))
    ap.add_argument("--port", type=int, default=int(env("WARD_PORT", "8080")))
    ap.add_argument("--admin-port", type=int, default=int(env("WARD_ADMIN_PORT", "8081")))
    ap.add_argument("--cause", choices=TERMINAL_CAUSES, default="closed_early")
    args = ap.parse_args(argv)
    if args.command == "serve":
        serve(args)
        return 0
    req = urllib.request.Request(f"http://127.0.0.1:{args.admin_port}/admin/finalize",
                                 data=json.dumps({"cause": args.cause}).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=300) as r:
        print(r.read().decode())
    return 0


if __name__ == "__main__":
    sys.exit(main())
