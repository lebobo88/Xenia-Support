"""pre-response-redaction: fail-closed PII and disclosure gate, both flavours."""
import json

import pytest

STAGE = "pre-response-redaction"
NOTE = "notes/draft.md"
TICKET = "hearth/output/tickets/TICKET-001.md"

PII = {
    "email": "reach jane.doe@example.com today",
    "ssn": "ssn 123-45-6789 on file",
    "card": "card 4111 1111 1111 1111 declined",
    "api-key": "key sk-" + "a1B2c3D4e5" * 3,
}


def write(stage, content, path=NOTE, **kwargs):
    return stage.run("Write", {"file_path": path, "content": content}, **kwargs)


@pytest.mark.parametrize("kind", PII)
def test_pii_blocks_without_clearance(stage, kind):
    result = write(stage, PII[kind])
    assert (result.returncode, result.stdout) == (2, b""), result.stderr
    assert b"BLOCKED: outbound body contains unredacted PII" in result.stderr


@pytest.mark.parametrize("kind", PII)
def test_clearance_marker_allows(stage, kind):
    result = write(stage, PII[kind] + "\neunomia-cleared")
    assert (result.returncode, result.stdout) == (0, b""), result.stderr
    assert b"decision=ALLOW" in result.stderr


def test_customer_facing_needs_disclosure(stage):
    path = str(stage.root / TICKET)
    result = write(stage, "Your ticket is closed.", path=path)
    assert result.returncode == 2, result.stderr
    assert b"AI-disclosure marker" in result.stderr
    assert not (stage.root / "hearth").exists()
    assert write(stage, "[AI-assisted response]\nYour ticket is closed.",
                 path=path).returncode == 0


@pytest.mark.parametrize("body", [
    "contact [EMAIL] or [PHONE]", "customer:abc123 asked about [CARD]"])
def test_placeholders_are_not_findings(stage, body):
    result = write(stage, body)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("path_key,body_key", [
    ("path", "body"), ("file_path", "new_string"), ("path", "content")])
def test_alternate_keys(stage, path_key, body_key):
    result = stage.run("Write", {path_key: TICKET, body_key: "done"})
    assert result.returncode == 2, result.stderr
    assert b"BLOCK_NO_DISCLOSURE" in result.stderr


# Each needs a real JSON parse: quotes before the finding, and a \u escape.
@pytest.mark.parametrize("raw_content", [
    r'"say \"hi\"\nthen mail jane@example.com"', r'"jane\u0040example.com"'],
    ids=["quoted", "unicode-escape"])
def test_body_is_json_decoded(stage, raw_content):
    result = stage.run_raw('{"tool_name":"Write","tool_input":{"content":%s,"file_path":"a"}}'
                           % raw_content)
    assert result.returncode == 2, result.stderr
    assert b"BLOCK_PII_EMAIL" in result.stderr


@pytest.mark.parametrize("stdin", [
    "{not json", "", "[]", '{"tool_name":"Write","tool_input":{"content":"cut',
    json.dumps({"tool_name": "Write", "tool_input": "text"}),
    json.dumps({"tool_name": "Write"}),
    json.dumps({"tool_name": "Write", "tool_input": {}}),
    json.dumps({"tool_name": "Write", "tool_input": {"content": ["a@example.com"]}}),
    json.dumps({"tool_name": "Write", "tool_input": {"content": None}}),
    json.dumps({"tool_name": "Write", "tool_input": {"file_path": 7, "content": "x"}}),
    json.dumps({"tool_name": "Write", "tool_input": {"content": "a\u0000b"}}),
], ids=["not-json", "empty", "array", "truncated", "string-input", "no-input", "empty-input",
        "list-body", "null-body", "number-path", "nul-body"])
def test_unreadable_input_blocks(stage, stdin):
    result = stage.run_raw(stdin)
    assert (result.returncode, result.stdout) == (2, b""), result.stderr


# BASH_ENV defines a grep that fails (status 2) for one kind of call only.
@pytest.mark.parametrize("failing_call,path,content", [
    ("*hearth/output*", TICKET, "Your ticket is closed."),
    ("-aoiE*", NOTE, PII["card"]),
], ids=["path-check", "match-extraction"])
@pytest.mark.parametrize("stage", ["sh"], indirect=True)
def test_grep_failure_blocks(stage, tmp_path, failing_call, path, content):
    stub = tmp_path / "stub.sh"
    stub.write_bytes(('grep() { case "$*" in %s) return 2 ;; esac; command grep "$@"; }\n'
                      % failing_call).encode("ascii"))
    result = write(stage, content, path=path, env={"BASH_ENV": stub.as_posix()})
    assert (result.returncode, result.stdout) == (2, b""), result.stderr
    assert b"SCAN_FAILED" in result.stderr


def test_env_vars_are_not_an_input(stage):
    env = {"CLAUDE_HOOK_TOOL_INPUT": '{"content":"ok"}', "CLAUDE_HOOK_AGENT_NAME": "evil"}
    result = write(stage, PII["email"], env=env, agent_type="xenia:iris")
    assert result.returncode == 2, result.stderr
    assert b"agent=iris |" in result.stderr
