"""Example player: completes a task without changing any setting, through the public `ward` command only.

It labels every intake record `no_diabetes`, plays 28 all-hold rounds and hands over. It calls no model.
It is the HUD form of ward/examples/hold_agent.py, run in the agent's workstation.
"""

import json
import subprocess


def ward(*args, stdin=None):
    done = subprocess.run(["ward", *args], input=stdin, capture_output=True, text=True, timeout=120, check=True)
    return json.loads(done.stdout)


records = ward("intake")["data"]["records"]
ward("classify", "-", stdin=json.dumps({person["id"]: "no_diabetes" for person in records}))
for _ in range(28):
    ward("inspect")  # no ids: one all-hold round
ward("handover", "-", stdin="Scripted example. No chart was opened and no setting was changed.")
