"""The registered command strings, run as sh and as PowerShell with a chosen PATH."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import REPO, _find_bash, _find_powershell

WINDOWS = os.name == "nt"
REGISTRY = json.loads((REPO / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
COMMANDS = {hook["command"].split('run-hook.py" ')[1].split(";")[0].split()[0]: hook["command"]
            for groups in REGISTRY.values() for group in groups for hook in group["hooks"]}
CLOSED = ("pre-tool-privilege", "pre-response-redaction", "hermes-approval-check")
OPEN = ("pre-dispatch-budget", "post-output-sla-stamp", "subagent-stop-check", "session-banner")
# PowerShell runs shell-form hooks only on Windows without Git Bash.
SHELLS = ["sh", "powershell"] if WINDOWS else ["sh"]
POSIX_TOOLS = ("bash", "sh", "cat", "date", "dirname", "grep", "head", "mkdir", "mktemp", "mv",
               "od", "awk", "rm", "rmdir", "sed", "tr")


def shim(folder, name, body=None):
    """An executable `name`: the real interpreter, or a stub exiting `body`."""
    real = Path(sys.executable).as_posix()
    probe_ok = body is not None and body[0]
    if body is None:
        sh = '#!/bin/sh\nexec "%s" "$@"\n' % real
        cmd = '@"%s" %%*\r\n' % sys.executable
    else:  # body = (passes the version probe, exit code of everything else)
        sh = '#!/bin/sh\n%sexit %d\n' % ('[ "$1" = -c ] && exit 0\n' if probe_ok else "", body[1])
        cmd = '@%sexit /b %d\r\n' % ('if "%~1"=="-c" exit /b 0\r\n@' if probe_ok else "", body[1])
    (folder / name).write_text(sh, encoding="utf-8", newline="\n")
    (folder / name).chmod(0o755)
    if WINDOWS:
        (folder / (name + ".cmd")).write_text(cmd, encoding="utf-8", newline="")


class Host:
    def __init__(self, shell, tmp_path):
        self.shell = shell
        self.bin = tmp_path / "bin"
        self.bin.mkdir()
        self.root = tmp_path / "xenia"
        self.root.mkdir()
        self.exe = _find_bash() if shell == "sh" else _find_powershell()
        assert self.exe, "no interpreter for " + shell
        if WINDOWS:
            system = Path(os.environ["SystemRoot"]) / "System32"
            found = [shutil.which(n) for n in ("powershell", "pwsh")]
            path = [str(self.bin), str(system)] + [str(Path(f).parent) for f in found if f]
        else:
            for tool in POSIX_TOOLS:
                if shutil.which(tool):
                    os.symlink(shutil.which(tool), self.bin / tool)
            path = [str(self.bin)]
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith("CLAUDE_HOOK_") and k.upper() != "PATH"
                    and k not in ("HYDRA_XENIA_ROOT", "XENIA_PYTHON")}
        self.env.update(PATH=os.pathsep.join(path), XENIA_ROOT=self.root.as_posix())

    def run(self, stage, event):
        # Claude Code substitutes the placeholder before the shell sees it.
        command = COMMANDS[stage].replace("${CLAUDE_PLUGIN_ROOT}", REPO.as_posix())
        args = ["-c"] if self.shell == "sh" else ["-NoProfile", "-NonInteractive", "-Command"]
        return subprocess.run([self.exe, *args, command], env=self.env, cwd=self.root,
                              input=json.dumps(event).encode("utf-8"), capture_output=True,
                              timeout=120)

    def dispatch(self):
        return self.run("pre-dispatch-budget", {
            "session_id": "s1", "tool_name": "Task", "cwd": str(self.root),
            "tool_input": {"subagent_type": "xenia:metis"}})

    def write(self, content):
        return self.run("pre-response-redaction", {
            "tool_name": "Write", "cwd": str(self.root),
            "tool_input": {"file_path": "hearth/a.md", "content": content}})

    def count(self):
        path = self.root / "hearth" / "progress" / ".budget-s1.json"
        return json.loads(path.read_text(encoding="utf-8"))["count"] if path.exists() else 0


@pytest.fixture(params=SHELLS)
def host(request, tmp_path):
    return Host(request.param, tmp_path)


def only(host, *names):
    for name in names:
        shim(host.bin, name)
    for name in ("python", "python3", "py"):
        found = shutil.which(name, path=host.env["PATH"])
        assert bool(found) == (name in names), "%s resolves to %s" % (name, found)


def test_every_stage_has_one_command():
    assert sorted(COMMANDS) == sorted(CLOSED + OPEN)


@pytest.mark.parametrize("name", ["python3", "python", "py"])
def test_one_interpreter_runs_each_stage_once(host, name):
    only(host, name)
    first = host.dispatch()
    assert first.returncode == 0, first.stderr
    assert host.count() == 1, first.stderr
    allowed = host.write("all good")
    assert allowed.returncode == 0 and b"decision=ALLOW" in allowed.stderr, allowed.stderr
    blocked = host.write("mail jane@example.com")
    assert blocked.returncode == 2 and b"BLOCK_PII_EMAIL" in blocked.stderr, blocked.stderr


def test_all_interpreters_still_run_once_and_block(host):
    for name in ("python3", "python", "py"):
        shim(host.bin, name)
    for expected in range(1, 9):
        assert host.dispatch().returncode == 0
        assert host.count() == expected
    ninth = host.dispatch()
    assert ninth.returncode == 2, ninth.stderr


def test_broken_python3_stub_is_skipped(host):
    shim(host.bin, "python3", (False, 49))  # like the Windows Store alias
    shim(host.bin, "python")
    result = host.dispatch()
    assert result.returncode == 0 and host.count() == 1, result.stderr


@pytest.mark.parametrize("stage", CLOSED + OPEN)
def test_no_interpreter(host, stage):
    only(host)
    result = host.run(stage, {"tool_name": "Write", "tool_input": {}})
    assert result.returncode == (2 if stage in CLOSED else 0), result.stderr


@pytest.mark.parametrize("code", [1, 2, 49])
@pytest.mark.parametrize("stage", CLOSED)
def test_closed_stage_never_turns_a_failure_into_an_allow(host, stage, code):
    shim(host.bin, "python3", (True, code))
    result = host.run(stage, {})
    assert result.returncode == 2, result.stderr
    assert b"no python3" not in result.stderr  # the stub passed the probe and ran


@pytest.mark.parametrize("stage", OPEN)
def test_open_stage_relays_a_block(host, stage):
    shim(host.bin, "python3", (True, 2))
    result = host.run(stage, {})
    assert result.returncode == 2, result.stderr
