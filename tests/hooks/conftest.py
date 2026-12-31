"""Subprocess harness for the hooks: real stdin JSON, stub mint."""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
HOOKS = REPO / ".claude" / "hooks"
TOKEN = {"token": "stub", "sig": {"value": "v", "degraded": False}}

STUB_MINT = '''import json, os, sys
with open(os.environ["STUB_LOG"], "a", encoding="utf-8") as fh:
    fh.write(json.dumps({"argv": sys.argv[1:], "agent": os.environ.get("CLAUDE_HOOK_AGENT_NAME")}) + "\\n")
print(json.dumps(%r))
''' % (TOKEN,)


def _find_bash():
    if os.name != "nt":
        return shutil.which("bash")
    # Git Bash, not the WSL launcher in System32.
    git = shutil.which("git")
    for parent in Path(git).parents if git else []:
        candidate = parent / "bin" / "bash.exe"
        if candidate.is_file():
            return str(candidate)
    return None


def _find_powershell():
    # XENIA_TEST_POWERSHELL selects an interpreter; hooks.json uses `powershell`.
    names = [os.environ.get("XENIA_TEST_POWERSHELL")]
    names += ["powershell", "pwsh"] if os.name == "nt" else ["pwsh", "powershell"]
    return next((shutil.which(n) for n in names if n and shutil.which(n)), None)


def _command(flavour, stage="pre-tool-privilege"):
    native = "ps1" if os.name == "nt" else "sh"
    exe = _find_powershell() if flavour == "ps1" else _find_bash()
    if not exe:
        reason = "no interpreter found for the .%s hooks" % flavour
        if flavour == native:
            pytest.fail(reason + " (native flavour must not skip)")
        pytest.skip(reason)
    script = (HOOKS / (stage + "." + flavour)).as_posix()
    if flavour == "ps1":
        return [exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script]
    return [exe, script]


class Hook:
    def __init__(self, flavour, tmp_path):
        self.command = _command(flavour)
        self.xenia = tmp_path / "xenia"
        (self.xenia / "hearth" / "approvals").mkdir(parents=True)
        mint_dir = tmp_path / "hydra" / "mcp_servers" / "xenia_tickets"
        mint_dir.mkdir(parents=True)
        (mint_dir / "mint_for_tool.py").write_text(STUB_MINT, encoding="utf-8")
        self.log = tmp_path / "stub.log"
        # HYDRA_XENIA_ROOT outranks XENIA_ROOT: an operator's value would aim the
        # hooks at the real hearth/.
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith("CLAUDE_HOOK_")
                    and k not in ("HYDRA_OPERATOR_KEY", "HYDRA_XENIA_ROOT")}
        self.env.update(XENIA_ROOT=self.xenia.as_posix(),
                        HYDRA_ROOT=(tmp_path / "hydra").as_posix(),
                        STUB_LOG=str(self.log))

    def run_raw(self, stdin, env=None):
        return subprocess.run(self.command, input=stdin.encode("utf-8"), capture_output=True,
                              env={**self.env, **(env or {})}, timeout=60)

    def run(self, tool, tool_input=None, agent="hermes", env=None):
        event = {"session_id": "s1", "hook_event_name": "PreToolUse", "tool_name": tool,
                 "tool_input": {"ticket_id": "T-1"} if tool_input is None else tool_input}
        if agent is not None:
            event["agent_type"] = agent
        return self.run_raw(json.dumps(event), env)

    def mints(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]


@pytest.fixture(params=["ps1", "sh"])
def hook(request, tmp_path):
    return Hook(request.param, tmp_path)


class Stage:
    """One non-privilege hook with XENIA_ROOT in tmp_path."""

    def __init__(self, stage, flavour, tmp_path):
        self.command = _command(flavour, stage)
        self.root = tmp_path / "xenia"
        self.root.mkdir()
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith("CLAUDE_HOOK_") and k != "HYDRA_XENIA_ROOT"}
        self.env["XENIA_ROOT"] = self.root.as_posix()

    def run_raw(self, stdin, env=None):
        return subprocess.run(self.command, input=stdin.encode("utf-8"), capture_output=True,
                              env={**self.env, **(env or {})}, timeout=60)

    def run(self, tool, tool_input, env=None, **event):
        return self.run_raw(json.dumps({
            "session_id": "s1", "hook_event_name": "PreToolUse", "tool_name": tool,
            "tool_input": tool_input, **event}), env)


@pytest.fixture(params=["ps1", "sh"])
def stage(request, tmp_path):
    """The hook named by the test module's STAGE constant."""
    return Stage(request.module.STAGE, request.param, tmp_path)
