"""A stand-in "model" for offline checks: an OpenAI-compatible endpoint on localhost that plays a fixed, simple policy.

No model or API is called. It asks the agent's shell tool to do one of:
  --mode hold   label every record no_diabetes, change nothing for 28 rounds, hand over (the example agent)
  --mode stop   end at once without playing (the run must produce no reward)

With `--run` it also starts `vf-run` against itself, so the whole check is one command:

    python scripted_model.py --run --task diabetes-ward-001
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HOLD = r"""cat > /tmp/hold.py <<'PY'
import json, subprocess
def ward(*args, stdin=None):
    out = subprocess.run(["ward", *args], input=stdin, capture_output=True, text=True).stdout
    return json.loads(out)
ids = [r["id"] for r in ward("intake")["data"]["records"]]
ward("classify", "-", stdin=json.dumps({i: "no_diabetes" for i in ids}))
rounds = 0
while ward("status")["phase"] == "ward" and rounds < 40:
    ward("inspect")
    rounds += 1
done = ward("handover", "-", stdin="All settings were left unchanged for 28 rounds. Nothing was reviewed.")
print("rounds", rounds, done["status"])
PY
python3 /tmp/hold.py"""


def command_for(mode: str) -> str | None:
    return HOLD if mode == "hold" else None


def reply(request: dict, command: str | None) -> dict:
    """First turn: one shell call. After its result: a short closing text."""
    called = any(m.get("role") == "tool" for m in request.get("messages", []))
    if command is None or called:
        return {"role": "assistant", "content": "Done."}
    names = [t["function"]["name"] for t in request.get("tools", [])]
    name = next(n for n in names if n.endswith("shell"))
    call = {"id": "call_1", "type": "function",
            "function": {"name": name, "arguments": json.dumps({"command": command})}}
    return {"role": "assistant", "content": None, "tool_calls": [call]}


def serve(command: str | None, port: int) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send(self, body: bytes, content_type: str = "application/json"):
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self.send(json.dumps({"object": "list", "data": [{"id": "scripted", "object": "model"}]}).encode())

        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            message = reply(request, command)
            finish = "tool_calls" if message.get("tool_calls") else "stop"
            usage = {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}
            base = {"id": "scripted-1", "created": int(time.time()), "model": request.get("model", "scripted")}
            if not request.get("stream"):
                choice = {"index": 0, "message": message, "finish_reason": finish}
                return self.send(json.dumps({**base, "object": "chat.completion", "choices": [choice],
                                             "usage": usage}).encode())
            delta = {k: v for k, v in message.items() if v is not None}
            for index, call in enumerate(delta.get("tool_calls", [])):
                call["index"] = index
            chunk = {**base, "object": "chat.completion.chunk"}
            events = [{**chunk, "choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
                      {**chunk, "choices": [{"index": 0, "delta": {}, "finish_reason": finish}]},
                      {**chunk, "choices": [], "usage": usage}]
            body = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
            self.send(body.encode(), "text/event-stream")

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def run(server: ThreadingHTTPServer, task: str, extra: list[str]) -> int:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    command = [
        str(Path(sys.executable).parent / "vf-run"), "diabetes-ward", "--env.taskset.tasks", task,
        "--env.agent.runtime.type", "subprocess", "-m", "scripted",
        "--client.base-url", f"http://127.0.0.1:{server.server_port}/v1", "--client.api-key-var", "WARD_DUMMY",
        "-c", "1", "-o", "outputs", *extra,
    ]
    try:
        return subprocess.run(command, env={**os.environ, "WARD_DUMMY": "none"}).returncode
    finally:
        server.shutdown()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("hold", "stop"), default="hold")
    parser.add_argument("--port", type=int, default=18400)
    parser.add_argument("--run", action="store_true", help="also run vf-run; other arguments are passed on to it")
    parser.add_argument("--task", default="diabetes-ward-001", help="task for --run")
    args, extra = parser.parse_known_args()
    if extra and not args.run:
        parser.error(f"unknown arguments: {extra}")
    server = serve(command_for(args.mode), args.port)
    if args.run:
        sys.exit(run(server, args.task, extra))
    server.serve_forever()


if __name__ == "__main__":
    main()
