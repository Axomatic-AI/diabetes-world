"""The separate judge step with the real rewardkit and a stand-in for the model on 127.0.0.1. No network, no model, no key.
It shows that the parts fit together. It says nothing about a live judge, which is unverified in this release.

    docker build -f images/verifier.Dockerfile --target judge -t ward-judge .
    docker run --rm --network none -v "$PWD/verifier/tests:/t:ro" ward-judge python -B /t/test_judge_step.py
"""
import json
import re
import subprocess
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

import test_verifier as base


class StandIn(BaseHTTPRequestHandler):
    """Answers as the model gateway of a user would: top level where the rule allows it without evidence, else 0."""
    rules, keys = {}, set()

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        self.keys.add(self.headers.get("x-api-key"))
        system = body["system"] if isinstance(body["system"], str) else "".join(x["text"] for x in body["system"])
        out = {n: {"score": self.rules[n], "reasoning": "FIXTURE: a stand-in answer."}
               for n in re.findall(r"^- '([A-Za-z0-9_-]+)':", system, re.M) if n != "guard"}
        out["guard"] = {"score": "no", "reasoning": "FIXTURE guard"}
        raw = json.dumps({"id": "msg_fixture", "type": "message", "role": "assistant", "model": body["model"],
                          "content": [{"type": "text", "text": json.dumps(out)}], "stop_reason": "end_turn",
                          "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}}).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class JudgeStep(unittest.TestCase):
    def test_from_the_record_to_the_score(self):
        v = base.Verifier()
        v.setUp()
        self.addCleanup(v.doCleanups)
        v.store(base.REFERENCE)
        v.refused("judge_pending", status="JUDGE_PENDING", mode="ai_sme", sme_packet_only=True)
        sme = v.out / "sme"
        record = json.loads((sme / "record" / "record.json").read_text())
        StandIn.rules = {c["name"]: 0 if c["rule"].endswith("if_credit") else c["max"] for c in record["criteria"]}
        step = lambda *a: subprocess.run([sys.executable, "-B", "-m", "sme_v2.run", *a], capture_output=True, text=True)

        self.assertEqual(step("judge", "--out", str(sme), "--base-url", "http://127.0.0.1:9").returncode, 1)     # no gateway
        step("score", "--out", str(sme))
        v.refused("ai_sme_refused: the AI SME result is not valid (judge_unresolved)", mode="ai_sme", sme_result=sme / "record")

        server = HTTPServer(("127.0.0.1", 0), StandIn)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        p = step("judge", "--out", str(sme), "--base-url", f"http://127.0.0.1:{server.server_address[1]}")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(step("score", "--out", str(sme)).returncode, 0)
        self.assertEqual(StandIn.keys, {"bridge-no-key"})                 # the placeholder of the frozen worker, no real key
        d = v.grade(mode="ai_sme", sme_result=sme / "record")
        self.assertEqual(d["status"], "AI_SME_GRADED")
        self.assertTrue(0 < d["S"] < 1)
        self.assertAlmostEqual(d["score"], 20 * d["D"] + 50 * d["M"] + 30 * d["S"], 9)


if __name__ == "__main__":
    unittest.main()
