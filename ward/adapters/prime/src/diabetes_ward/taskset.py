"""The Verifiers environment: three Diabetes Ward tasks, one tool, the release verifier."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path

import verifiers.v1 as vf
from verifiers.v1.harnesses.null import NullHarness, NullHarnessConfig

from diabetes_ward.shell import WardShell, WardShellConfig, WardState
from diabetes_ward.stack import Trial, images

HARNESS_IDS = {None, "null", "diabetes-ward", "diabetes_ward"}
METRICS = ("score", "max_score", "D", "M", "S")  # S is null, so absent, in deterministic grading


DATA = Path(__file__).parent / "data"  # public task descriptions only


class WardTaskData(vf.TaskData):
    instance: str
    """Name of the stored instance inside the images; differs from the public name for task 003."""
    reviews: int
    changes: int


class WardTaskConfig(vf.TaskConfig):
    shell: WardShellConfig = WardShellConfig()
    image_prefix: str = ""
    """Put before the image names, for example `registry.example/team/`. Empty = local images."""
    image_tag: str = "1.0.0rc1"
    project_prefix: str = "diabetes-ward"
    """Start of every container, network and temporary image name."""


class WardConfig(vf.TasksetConfig):
    tasks: list[str] | None = None
    """Subset of task names (None = all)."""
    task: WardTaskConfig = WardTaskConfig()


class WardTask(vf.Task[WardTaskData, WardState, WardTaskConfig]):
    trial: Trial | None = None

    @classmethod
    def toolsets(cls, config: WardTaskConfig):
        return super().toolsets(config) + [WardShell(config.shell)]

    async def setup(self, trace, runtime) -> None:
        # The harness must not be able to run code on the evaluator: the hidden truth is there.
        harness = getattr(trace.agent.config.harness, "id", None) if trace.agent.config else None
        if harness not in HARNESS_IDS:
            raise vf.TaskError(f"Diabetes Ward runs only with its own tool-only harness, not {harness!r}")
        self.trial = Trial(self.data.instance, self.config.project_prefix,
                           images(self.config.image_prefix, self.config.image_tag))
        try:
            trace.state.container = await asyncio.to_thread(self.trial.start)
        except BaseException:
            await asyncio.to_thread(self.trial.close)
            raise

    async def finalize(self, trace, runtime) -> None:
        if self.trial is not None:
            trace.state.container = ""
            await asyncio.to_thread(self.trial.collect)

    @vf.reward
    async def reward(self, trace) -> float:
        if self.trial is None or self.trial.evidence is None:
            raise vf.TaskError("no evidence was collected, so there is no grade")
        try:
            reward, score, details = await asyncio.to_thread(self.trial.grade)
        finally:
            await asyncio.to_thread(self.trial.close)
        # Aggregates only: details.json holds evaluator values that do not belong in a trace.
        score = score or {}
        trace.info["ward"] = {
            **{key: details.get(key) for key in ("status", "grading_mode", "invalid_reason", "attempt", "authentication")},
            **{key: score.get(key) for key in ("score_kind", "score", "max_score")},
        }
        trace.record_metrics({k: float(score[k]) for k in METRICS if isinstance(score.get(k), (int, float))})
        if reward is None:
            # "No reward" is a result of its own; it is never recorded as 0.
            raise vf.TaskError(f"no reward: {details.get('status')}: {details.get('invalid_reason')}")
        return float(reward["reward"])


class WardTaskset(vf.Taskset[WardTask, WardConfig]):
    def load(self) -> Iterator[WardTask]:
        tasks = json.loads((DATA / "tasks.json").read_text(encoding="utf-8"))["tasks"]
        if unknown := set(self.config.tasks or []) - {t["name"] for t in tasks}:
            raise ValueError(f"unknown Diabetes Ward tasks: {sorted(unknown)}")
        prompt = (DATA / "instruction.md").read_text(encoding="utf-8").strip()
        chosen = [t for t in tasks if self.config.tasks is None or t["name"] in self.config.tasks]
        for idx, task in enumerate(chosen):
            yield WardTask(
                WardTaskData(
                    idx=idx,
                    name=task["name"],
                    instance=task["instance"],
                    description=f"Synthetic ward: {task['reviews']} reviews and {task['changes']} changes per round",
                    prompt=prompt,
                    reviews=task["reviews"],
                    changes=task["changes"],
                ),
                self.config.task,
            )


class WardHarness(NullHarness):
    """The built-in tool-only chat loop, exported so that it is this taskset's default instead of `bash`."""


WardHarnessConfig = NullHarnessConfig
