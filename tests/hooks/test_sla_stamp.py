"""post-output-sla-stamp: one event line per output write, always exit 0."""
import json

import pytest

STAGE = "post-output-sla-stamp"
TICKET = "hearth/output/tickets/TICKET-001.md"
KEYS = {"event_id", "ts", "kind", "agent", "phase", "ticket_id", "severity", "category",
        "customer_ref", "outcome", "path", "sla_state", "tokens", "cost_usd", "model_tier"}


def events(stage):
    path = stage.root / "hearth" / "progress" / "events.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def write(stage, path, content, **kwargs):
    result = stage.run("Write", {"file_path": path, "content": content}, **kwargs)
    assert (result.returncode, result.stdout) == (0, b""), result.stderr
    return result


def test_resolved_ticket_appends_one_event(stage):
    body = ('note "quoted"\npriority: P2\nintent: billing\nsla_state: warn\n'
            "customer:abc123\nterminal_state: RESOLVED\n")
    write(stage, str(stage.root / TICKET), body, agent_type="xenia:hermes")
    [event] = events(stage)
    assert set(event) == KEYS
    assert event["kind"] == "xenia.ticket_resolved"
    assert event["path"] == TICKET
    expected = {"agent": "hermes", "phase": "tickets", "ticket_id": "TICKET-001",
                "severity": "P2", "category": "billing", "customer_ref": "customer:abc123",
                "outcome": "resolved", "sla_state": "warn", "tokens": None,
                "cost_usd": None, "model_tier": None}
    assert {k: event[k] for k in expected} == expected


def test_env_vars_are_not_an_input(stage):
    env = {"CLAUDE_HOOK_AGENT_NAME": "evil", "CLAUDE_AGENT_NAME": "evil",
           "CLAUDE_HOOK_TOKENS_IN": "10", "CLAUDE_HOOK_TOKENS_OUT": "20",
           "CLAUDE_HOOK_COST_USD": "1.5", "CLAUDE_HOOK_MODEL_TIER": "opus"}
    write(stage, TICKET, "terminal_state: RESOLVED", env=env)
    [event] = events(stage)
    assert (event["agent"], event["tokens"], event["cost_usd"], event["model_tier"]) == (
        "unknown", None, None, None)


@pytest.mark.parametrize("path", ["notes/draft.md", "hearth/progress/x.md", ""])
def test_path_outside_output_is_not_stamped(stage, path):
    write(stage, path, "terminal_state: RESOLVED")
    assert events(stage) == []


@pytest.mark.parametrize("stdin", [
    "{not json", "", "[]", '{"tool_name":"Write","tool_input":"x"}'])
def test_malformed_stdin_exits_zero(stage, stdin):
    result = stage.run_raw(stdin)
    assert (result.returncode, result.stdout) == (0, b""), result.stderr
    assert events(stage) == []
