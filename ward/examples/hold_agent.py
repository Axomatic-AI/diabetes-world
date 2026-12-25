"""A minimal custom Harbor agent: completes a Diabetes Ward task without changing any setting.

    PYTHONPATH=examples harbor run -p tasks -i diabetes-ward-001 -a hold_agent:HoldAgent -e docker

It labels every intake record `no_diabetes`, plays 28 all-hold rounds and hands over. It calls no model. It shows the
whole interface: everything goes through the `ward` command in the agent's container. Its expected grade is
D = 0.2 (10 of 50 labels), M = 0 (same course as no change).
"""
import json
import shlex

from harbor.agents.base import BaseAgent


class HoldAgent(BaseAgent):
    @staticmethod
    def name() -> str:
        return "ward-hold-example"

    def version(self) -> str:
        return "1"

    async def setup(self, environment) -> None:
        pass

    async def ward(self, environment, *args, stdin=None) -> dict:
        command = shlex.join(["ward", *args])
        if stdin is not None:
            command = f"printf %s {shlex.quote(stdin)} | {command}"
        r = await environment.exec(command=command, timeout_sec=120)
        if r.return_code != 0:
            raise RuntimeError(f"ward {args[0]} failed with exit code {r.return_code}: {(r.stdout or '')[:300]}")
        return json.loads(r.stdout)

    async def classify(self, environment) -> None:
        records = (await self.ward(environment, "intake"))["data"]["records"]
        labels = {p["id"]: "no_diabetes" for p in records}
        await self.ward(environment, "classify", "-", stdin=json.dumps(labels))

    async def run(self, instruction, environment, context) -> None:
        await self.classify(environment)
        for _ in range(28):
            await self.ward(environment, "inspect")  # no ids: one all-hold round
        await self.ward(environment, "handover", "-",
                        stdin="Scripted example. No chart was opened and no setting was changed.")
