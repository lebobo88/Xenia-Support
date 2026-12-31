"""Data root: HYDRA_XENIA_ROOT, then XENIA_ROOT, then the scripts' own checkout.

Every test runs a copy of the hooks under tmp_path, so the script-relative
fallback never reaches the real hearth/.
"""
import json
import os
import shutil
import subprocess

import pytest

from conftest import HOOKS, _command

ROOTS = {"HYDRA_XENIA_ROOT": "hydra-var", "XENIA_ROOT": "xenia-var"}
CASES = [(("HYDRA_XENIA_ROOT", "XENIA_ROOT"), "hydra-var"),
         (("XENIA_ROOT",), "xenia-var"),
         ((), "install")]


def run_copy(tmp_path, flavour, stage, variables, event):
    hooks = tmp_path / "install" / ".claude" / "hooks"
    shutil.copytree(HOOKS, hooks, ignore=shutil.ignore_patterns("__pycache__"))
    command = _command(flavour, stage)
    command[-1] = (hooks / (stage + "." + flavour)).as_posix()
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("CLAUDE_HOOK_") and k not in ROOTS}
    env.update({name: (tmp_path / ROOTS[name]).as_posix() for name in variables})
    return subprocess.run(command, input=json.dumps(event).encode("utf-8"),
                          capture_output=True, env=env, timeout=60)


def written(tmp_path, pattern):
    return [path.relative_to(tmp_path).parts[0] for path in tmp_path.rglob(pattern)]


@pytest.mark.parametrize("flavour", ["ps1", "sh"])
@pytest.mark.parametrize("variables,expected", CASES)
def test_budget_counter_root(tmp_path, flavour, variables, expected):
    result = run_copy(tmp_path, flavour, "pre-dispatch-budget", variables,
                      {"session_id": "s1", "tool_name": "Task", "tool_input": {}})
    assert result.returncode == 0, result.stderr
    assert written(tmp_path, ".budget-s1.json") == [expected], result.stderr


@pytest.mark.parametrize("flavour", ["ps1", "sh"])
@pytest.mark.parametrize("variables,expected", CASES)
def test_events_root(tmp_path, flavour, variables, expected):
    result = run_copy(tmp_path, flavour, "post-output-sla-stamp", variables,
                      {"session_id": "s1", "tool_name": "Write",
                       "tool_input": {"file_path": "hearth/output/tickets/T-1.md",
                                      "content": "x"}})
    assert result.returncode == 0, result.stderr
    assert written(tmp_path, "events.jsonl") == [expected], result.stderr


@pytest.mark.parametrize("flavour", ["ps1", "sh"])
@pytest.mark.parametrize("variables,expected", CASES)
def test_approvals_root(tmp_path, flavour, variables, expected):
    approvals = tmp_path / expected / "hearth" / "approvals"
    approvals.mkdir(parents=True)
    (approvals / "APPROVAL-T-1-1.yaml").write_text(
        "status: approved\nticket_id: T-1\naction: refund\n", encoding="utf-8")
    result = run_copy(tmp_path, flavour, "pre-tool-privilege", variables,
                      {"session_id": "s1", "agent_type": "hermes",
                       "tool_name": "mcp__xenia_tickets__comment",
                       "tool_input": {"ticket_id": "T-1", "body": "refund"}})
    assert result.returncode == 0, result.stderr
    assert b"ALLOW_APPROVED" in result.stderr, result.stderr
