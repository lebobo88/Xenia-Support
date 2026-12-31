"""run-hook.py: one native script per call, faithful relay, posture on failure."""
import json
import os
import shutil
import subprocess
import sys

import pytest

from conftest import HOOKS, Hook

NAMES = json.loads((HOOKS.parents[1] / "tests" / "hooks" / "fixtures" / "capability_names.json")
                   .read_text(encoding="utf-8"))
LAUNCHER = HOOKS / "run-hook.py"
NATIVE = "ps1" if os.name == "nt" else "sh"
POSTURE = {"pre-tool-privilege": 2, "pre-response-redaction": 2,
           "pre-dispatch-budget": 0, "post-output-sla-stamp": 0}


def launch(launcher, stage, stdin=b"{}", **kwargs):
    return subprocess.run([sys.executable, str(launcher), stage], input=stdin,
                          capture_output=True, timeout=60, **kwargs)


def test_matches_native_script_and_mints_once(tmp_path):
    hook = Hook(NATIVE, tmp_path)
    stdin = json.dumps({"session_id": "s1", "tool_name": NAMES["positive"][0]["name"],
                        "agent_type": "hermes", "tool_input": {"ticket_id": "T-1"}})
    launched = launch(LAUNCHER, "pre-tool-privilege", stdin.encode("utf-8"), env=hook.env)
    assert len(hook.mints()) == 1, launched.stderr
    direct = hook.run_raw(stdin)
    assert launched.returncode == 0, launched.stderr
    assert (launched.returncode, launched.stdout) == (direct.returncode, direct.stdout)


@pytest.mark.parametrize("stage", ["no-such-stage", "../run-hook", ""])
def test_unknown_stage_blocks(stage):
    assert launch(LAUNCHER, stage).returncode == 2


@pytest.mark.parametrize("stage,code", POSTURE.items())
def test_missing_interpreter(tmp_path, stage, code):
    result = launch(LAUNCHER, stage, env={**os.environ, "PATH": str(tmp_path)}, cwd=tmp_path)
    assert (result.returncode, result.stdout) == (code, b""), result.stderr
    assert b"no script or interpreter" in result.stderr


@pytest.mark.parametrize("stage,code", POSTURE.items())
def test_missing_script(tmp_path, stage, code):
    result = launch(shutil.copy(LAUNCHER, tmp_path), stage)
    assert result.returncode == code, result.stderr


def test_relays_bytes_and_exit_code(tmp_path):
    launcher = shutil.copy(LAUNCHER, tmp_path)
    stubs = {
        "ps1": "[Console]::OpenStandardInput().CopyTo([Console]::OpenStandardOutput())\n"
               "[Console]::Error.Write('seen')\nexit 7\n",
        "sh": "cat\nprintf seen >&2\nexit 7\n"}
    (tmp_path / ("pre-dispatch-budget." + NATIVE)).write_bytes(stubs[NATIVE].encode("ascii"))
    payload = b'\xef\xbb\xbf{"a":"\xc3\xa9"}\r\n\n\x00\xff'
    result = launch(launcher, "pre-dispatch-budget", payload)
    assert (result.returncode, result.stdout, result.stderr) == (7, payload, b"seen")
