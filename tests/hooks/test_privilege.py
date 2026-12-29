"""pre-tool-privilege: one table, both flavours, so equal exit codes = parity.

Identity disposition (b): stdin agent_type, optionally prefixed 'xenia:'.
"""
import json
from pathlib import Path

import pytest

from conftest import TOKEN

NAMES = json.loads((Path(__file__).parent / "fixtures" / "capability_names.json")
                   .read_text(encoding="utf-8"))
# Tool names come from the fixture: the first positive is the gateway send form.
SEND = NAMES["positive"][0]["name"]
GW = SEND[:-len("send_response")]


def assert_blocked(hook, result):
    assert result.returncode == 2, result.stderr
    assert result.stdout == b""
    assert hook.mints() == []


def allowed_output(result):
    assert result.returncode == 0, result.stderr
    output = json.loads(result.stdout)["hookSpecificOutput"]
    assert output["hookEventName"] == "PreToolUse"
    assert output["permissionDecision"] == "allow"
    return output["updatedInput"]


@pytest.mark.parametrize("case", NAMES["positive"], ids=lambda c: c["name"])
def test_positive_names_mint_once(hook, case):
    updated = allowed_output(hook.run(case["name"]))
    assert updated == {"ticket_id": "T-1", "capability_token": TOKEN}
    assert hook.mints() == [{
        "argv": ["--tool-name", "xenia-tickets." + case["op"], "--ticket-id", "T-1"],
        "agent": "hermes"}]


@pytest.mark.parametrize("name", NAMES["negative"])
def test_negative_names_block(hook, name):
    assert_blocked(hook, hook.run(name))


@pytest.mark.parametrize("name", NAMES["unrelated"])
def test_unrelated_names_pass_without_mint(hook, name):
    result = hook.run(name, {"note": "hi"})
    assert (result.returncode, result.stdout, hook.mints()) == (0, b"", [])


@pytest.mark.parametrize("agent", [
    "hermes", "xenia:hermes", "escalation-handoff", "xenia:escalation-handoff"])
def test_identity_accepted(hook, agent):
    allowed_output(hook.run(SEND, agent=agent))
    assert hook.mints()[0]["agent"] == agent.replace("xenia:", "")


# No trimming or case-folding: only the exact string is trusted.
@pytest.mark.parametrize("agent", [
    " hermes", "hermes ", "Hermes", "HERMES", "hermes\n", "hermes\u00ad",
    " xenia:hermes", "xenia:hermes ", "Xenia:hermes", "xenia:Hermes", "XENIA:HERMES",
    "xenia: hermes", "xenia:hermes\n", " Xenia:Hermes "])
def test_identity_must_be_exact(hook, agent):
    assert_blocked(hook, hook.run(SEND, agent=agent))


@pytest.mark.parametrize("agent", [
    None, "", "evil:hermes", "xenia:evil", "xenia:xenia:hermes", "hermes:xenia", "her mes",
    "iris", "plutus", "xenia:plutus"])
def test_identity_blocked_for_capability(hook, agent):
    assert_blocked(hook, hook.run(SEND, agent=agent))


def test_inherited_identity_env_is_ignored_and_overwritten(hook):
    allowed_output(hook.run(SEND, env={"CLAUDE_HOOK_AGENT_NAME": "evil"}))
    assert hook.mints()[0]["agent"] == "hermes"


@pytest.mark.parametrize("tool_input", [
    {}, {"nested": {"ticket_id": "T-1"}}, {"ticket_id": "  "}, {"ticket_id": 7},
    {"Ticket_ID": "T-1"}], ids=["missing", "nested", "blank", "number", "wrong-case"])
def test_ticket_id_must_be_a_top_level_string(hook, tool_input):
    assert_blocked(hook, hook.run(SEND, tool_input))


@pytest.mark.parametrize("stdin", [
    "{not json", "[]", "", '[{"tool_name":"x","agent_type":"hermes"}]',
    json.dumps({"tool_name": SEND, "agent_type": "hermes", "tool_input": "T-1"}),
    json.dumps({"agent_type": "hermes", "tool_input": {}}),
], ids=["not-json", "array", "empty", "wrapped-object", "string-input", "no-tool-name"])
def test_malformed_stdin_blocks(hook, stdin):
    assert_blocked(hook, hook.run_raw(stdin))


def test_input_preserved_and_forged_token_replaced(hook):
    tool_input = {
        "ticket_id": "T-1", "body": "Hello \u00e9 \u2615 \"quoted\" \\ back\nline",
        "meta": {"a": 1, "b": [1, {"c": "x"}]}, "number": 2.5, "flag": True,
        "nothing": None, "empty": [], "one": ["only"], "when": "2026-01-02T03:04:05Z",
        "capability_token": "forged"}
    updated = allowed_output(hook.run(SEND, tool_input))
    strip = lambda d: {k: v for k, v in d.items() if k != "capability_token"}
    assert strip(updated) == strip(tool_input)
    assert updated["capability_token"] == TOKEN


@pytest.mark.parametrize("stdin_tool,stdin_agent", [
    (NAMES["negative"][0], "hermes"), (SEND, None)], ids=["negative-tool", "no-identity"])
def test_env_vars_are_not_an_input(hook, stdin_tool, stdin_agent):
    env = {"CLAUDE_HOOK_AGENT_NAME": "hermes",
           "CLAUDE_HOOK_TOOL_NAME": SEND,
           "CLAUDE_HOOK_TOOL_INPUT": '{"ticket_id":"T-1"}'}
    assert_blocked(hook, hook.run(stdin_tool, agent=stdin_agent, env=env))


@pytest.mark.parametrize("agent", ["plutus", "billing-account", "xenia:plutus"])
@pytest.mark.parametrize("tool,tool_input,code", [
    (GW + "get", {"ticket_id": "T-1"}, 0),
    (GW + "recommend", {"ticket_id": "T-1", "note": "explain invoice line"}, 0),
    (GW + "recommend", {"ticket_id": "T-1", "note": "eligible for a refund"}, 2),
    (GW + "recommend", {"ticket_id": "T-1", "note": "apply a credit"}, 2),
    (SEND, {"ticket_id": "T-1"}, 2),
    (GW + "execute_approved", {"ticket_id": "T-1"}, 2),
], ids=["get", "recommend", "refund", "credit", "send", "execute"])
def test_billing_agents(hook, agent, tool, tool_input, code):
    result = hook.run(tool, tool_input, agent=agent)
    assert (result.returncode, result.stdout, hook.mints()) == (code, b"", [])


def test_unlisted_agent_blocked_on_read(hook):
    assert_blocked(hook, hook.run(GW + "get", agent="themis"))


@pytest.mark.parametrize("approved,code", [(False, 2), (True, 0)], ids=["none", "approved"])
def test_monetary_approval_for_hermes(hook, approved, code):
    if approved:
        (hook.xenia / "hearth" / "approvals" / "APPROVAL-1.yaml").write_text(
            "status: approved\nticket_id: T-1\naction: refund\n", encoding="utf-8")
    result = hook.run(SEND, {"ticket_id": "T-1", "body": "your refund"})
    assert result.returncode == code, result.stderr
    assert len(hook.mints()) == (1 if approved else 0)
