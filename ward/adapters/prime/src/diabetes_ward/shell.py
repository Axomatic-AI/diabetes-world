"""The agent's one tool: a shell inside the workstation container, where the public `ward` command lives."""

from __future__ import annotations

import asyncio

import verifiers.v1 as vf

MAX_OUTPUT = 200_000  # characters returned to the model


class WardState(vf.State):
    container: str = ""


class WardShellConfig(vf.ToolsetConfig):
    agent_user: str = "doctor"
    """Named user of the workstation image."""
    workdir: str = "/workspace"
    command_timeout: float = 600.0


class WardShell(vf.Toolset[WardShellConfig, WardState]):
    TOOL_PREFIX = "ward"

    @vf.tool
    async def shell(self, command: str) -> str:
        """Run a shell command on your ward workstation and return its output. Start with `ward help`."""
        if not self.state.container:
            raise RuntimeError("the ward is not running")
        process = await asyncio.create_subprocess_exec(
            "docker", "exec", "--user", self.config.agent_user, "--workdir", self.config.workdir,
            self.state.container, "bash", "-c", command,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        )
        try:
            output, _ = await asyncio.wait_for(process.communicate(), self.config.command_timeout)
        except TimeoutError:
            process.kill()
            await process.wait()
            return f"command timed out after {self.config.command_timeout:.0f} s"
        text = output.decode(errors="replace")
        if len(text) > MAX_OUTPUT:
            text = text[:MAX_OUTPUT] + "\n[output truncated]"
        return f"{text}\n[exit code {process.returncode}]"


if __name__ == "__main__":  # Verifiers starts the tool server as `python -m diabetes_ward.shell`
    WardShell.run()
