"""The "Diabetes World" HUD environment: the control process, served by `hud serve` in `main`.

The agent's shell is a separate container (`agent`), reached over ssh through the control
channel. This process holds no hidden truth and computes no score: it selects the task in
the hospital, hands over the shared instruction and asks the verifier for the grade.
"""

from __future__ import annotations

import asyncio
import json
import os
import urllib.request
from pathlib import Path
from typing import Literal

import asyncssh

from hud import Environment, Grade
from hud.capabilities.base import Capability

HOSPITAL = os.environ.get("HOSPITAL_BRIDGE", "http://ward-admin:8090")
VERIFIER = os.environ.get("VERIFIER_BRIDGE", "http://verifier:8090")
AGENT_URL = os.environ.get("AGENT_SSH", "ssh://agent:22")
KEYS = Path(os.environ.get("AGENT_KEYS", "/keys"))
INSTRUCTION = Path(os.environ.get("WARD_INSTRUCTION", "/opt/hud/instruction.md"))

env = Environment("diabetes-world", version="0.1.0rc2")


@env.initialize
async def publish_shell() -> None:
    """Hand the workstation a fresh public key and publish its shell."""
    key = asyncssh.generate_private_key("ssh-ed25519")
    (KEYS / "client.pub").write_bytes(key.export_public_key())
    host = KEYS / "host.pub"
    async with asyncio.timeout(120):
        while not host.is_file() or not host.read_text().strip():
            await asyncio.sleep(1)
    env.add_capability(
        Capability.ssh(
            name="shell",
            url=AGENT_URL,
            user="doctor",
            host_pubkey=" ".join(host.read_text().split()[:2]),
            client_key=key.export_private_key().decode(),
            shell="bash",
            cwd="/workspace",
        )
    )


def _call(url: str, body: dict | None = None, timeout: float = 660) -> dict:
    data = None if body is None else json.dumps(body).encode()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(urllib.request.Request(url, data=data), timeout=timeout) as response:
        return json.loads(response.read() or b"{}")


async def _wait_ward(seconds: float = 180) -> None:
    async with asyncio.timeout(seconds):
        while not (await asyncio.to_thread(_call, f"{HOSPITAL}/ready", {}))["ready"]:
            await asyncio.sleep(1)


@env.template(id="ward", description="Diabetes Ward: intake of 50, then 14 days of ward care for 20")
async def ward(task_id: Literal["001", "002", "003"]):
    """Synthetic patients, research use, not medical advice."""
    await asyncio.to_thread(_call, f"{HOSPITAL}/select", {"task": task_id})
    await _wait_ward()
    yield INSTRUCTION.read_text(encoding="utf-8")
    # The hospital's evidence, not the agent's answer text, is what gets graded.
    await asyncio.to_thread(_call, f"{HOSPITAL}/finalize", {})
    result = await asyncio.to_thread(_call, f"{VERIFIER}/grade", {"task": task_id})
    if result.get("reward") is None:
        # "No reward" is a result of its own (contract section 8): an error state, never a score of 0.
        summary = result.get("summary", {})
        yield Grade(reward=0.0, is_error=True, content=f"no reward: {summary.get('status', 'UNGRADED')}: {summary.get('invalid_reason')}", info=summary)
    else:
        yield Grade(reward=float(result["reward"]), info=result.get("summary", {}))
