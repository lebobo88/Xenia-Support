"""Scoping through run-hook.py: non-Xenia work is untouched, Xenia work is gated."""
import json
import os
import shutil
import subprocess
import sys

import pytest

from conftest import HOOKS, STUB_MINT

LAUNCHER = HOOKS / "run-hook.py"
PII = "reach jane.doe@example.com today"
GATEWAYS = ("mcp__hydra_gateway__", "mcp__plugin_hydra_hydra_gateway__")
HEADS = ["asclepius", "echo", "eunomia", "harmonia", "hermes", "hestia", "iris", "metis",
         "plutus", "soteria", "themis"]


class Session:
    def __init__(self, tmp_path, launcher=LAUNCHER):
        self.launcher = launcher
        self.root = tmp_path / "xenia"
        self.other = tmp_path / "other"
        (self.root / "hearth" / "approvals").mkdir(parents=True)
        self.other.mkdir()
        mint = tmp_path / "hydra" / "mcp_servers" / "xenia_tickets"
        mint.mkdir(parents=True)
        (mint / "mint_for_tool.py").write_text(STUB_MINT, encoding="utf-8")
        self.tmp = tmp_path
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith("CLAUDE_HOOK_")
                    and k not in ("HYDRA_XENIA_ROOT", "XENIA_PYTHON", "HYDRA_OPERATOR_KEY")}
        self.env.update(XENIA_ROOT=self.root.as_posix(), HYDRA_ROOT=(tmp_path / "hydra").as_posix(),
                        STUB_LOG=str(tmp_path / "stub.log"))

    def raw(self, stage, stdin):
        return subprocess.run([sys.executable, str(self.launcher), stage], env=self.env,
                              input=stdin.encode("utf-8"), capture_output=True, timeout=60)

    def run(self, stage, tool=None, tool_input=None, cwd=None, **event):
        data = {"session_id": "s1", "cwd": str(cwd or self.other), **event}
        if tool is not None:
            data.update(tool_name=tool, tool_input=tool_input or {})
        return self.raw(stage, json.dumps(data))

    def files(self):
        return sorted(p.relative_to(self.tmp).as_posix()
                      for p in self.tmp.rglob("*") if p.is_file())


@pytest.fixture
def session(tmp_path):
    return Session(tmp_path)


def untouched(session, before, result):
    """Exit 0, nothing written to either stream or to disk."""
    assert (result.returncode, result.stdout, result.stderr) == (0, b"", b"")
    assert session.files() == before


def counter(session):
    path = session.root / "hearth" / "progress" / ".budget-s1.json"
    return json.loads(path.read_text(encoding="utf-8"))["count"] if path.exists() else 0


# ---------- dispatch budget ----------

@pytest.mark.parametrize("tool_input", [
    {"subagent_type": "engineer"}, {"subagent_type": "general-purpose"},
    {"subagent_type": "hestia"}, {"subagent_type": "other:hestia"},
    {"subagent_type": "xenia:nobody"}, {"subagent_type": 7}, {"prompt": "go"}],
    ids=["engineer", "general", "bare-head-outside-root", "other-plugin", "unknown-head",
         "non-string", "no-type"])
def test_non_xenia_dispatch_is_not_counted(session, tool_input):
    before = session.files()
    for tool in ("Task", "Agent"):
        untouched(session, before,
                  session.run("pre-dispatch-budget", tool, tool_input))


def test_non_xenia_dispatch_passes_an_exhausted_budget(session):
    for _ in range(8):
        assert session.run("pre-dispatch-budget", "Task",
                           {"subagent_type": "xenia:metis"}).returncode == 0
    ninth = session.run("pre-dispatch-budget", "Task", {"subagent_type": "xenia:metis"})
    assert ninth.returncode == 2, ninth.stderr
    untouched(session, session.files(),
              session.run("pre-dispatch-budget", "Task", {"subagent_type": "engineer"}))
    assert counter(session) == 8


def test_bare_head_counts_inside_the_data_root(session):
    for cwd in (session.root, session.root / "hearth"):
        assert session.run("pre-dispatch-budget", "Agent", {"subagent_type": "metis"},
                           cwd=cwd).returncode == 0
    assert counter(session) == 2


# ---------- redaction ----------

@pytest.mark.parametrize("path", [
    "{other}/draft.md", "{other}/hearth/output/tickets/T-1.md", "{root}/hearthx/a.md",
    "{root}/hearth/../notes.md", "notes/draft.md", "hearth/output/tickets/T-1.md"],
    ids=["elsewhere", "foreign-hearth", "lookalike", "traversal-out", "relative",
         "relative-hearth-outside"])
def test_non_xenia_write_is_not_scanned(session, path):
    path = path.format(root=session.root.as_posix(), other=session.other.as_posix())
    before = session.files()
    untouched(session, before, session.run("pre-response-redaction", "Write",
                                           {"file_path": path, "content": PII}))


@pytest.mark.parametrize("path,cwd", [
    ("{root}/hearth/output/tickets/T-1.md", "other"),
    ("{root}/hearth/notes.md", "other"),
    ("hearth/output/voc/a.md", "root"),
    ("{other}/../xenia/hearth/a.md", "other"),
    ("{root}/HEARTH/a.md", "other")],
    ids=["absolute", "any-hearth", "relative-inside", "traversal-in", "case"])
def test_xenia_write_is_scanned(session, path, cwd):
    path = path.format(root=session.root.as_posix(), other=session.other.as_posix())
    result = session.run("pre-response-redaction", "Write", {"file_path": path, "content": PII},
                         cwd=getattr(session, cwd))
    assert result.returncode == 2, result.stderr
    assert b"BLOCK_PII_EMAIL" in result.stderr


@pytest.mark.parametrize("prefix", GATEWAYS + ("mcp__",))
def test_output_write_tool_is_scanned_anywhere(session, prefix):
    result = session.run("pre-response-redaction", prefix + "xenia__xenia_output_write",
                         {"path": "a.md", "body": PII})
    assert result.returncode == 2, result.stderr


def test_write_without_a_path_is_still_scanned(session):
    assert session.run("pre-response-redaction", "Write", {"content": PII}).returncode == 2


@pytest.mark.parametrize("stage,code", [
    ("pre-tool-privilege", 2), ("pre-response-redaction", 2),
    ("pre-dispatch-budget", 0), ("post-output-sla-stamp", 0)])
@pytest.mark.parametrize("stdin", ["{not json", "[]", '{"cwd": "x"}'],
                         ids=["not-json", "array", "no-tool"])
def test_unreadable_input_keeps_the_stage_posture(session, stage, code, stdin):
    assert session.raw(stage, stdin).returncode == code
    assert counter(session) == 0


@pytest.mark.parametrize("stage,code", [
    ("hermes-approval-check", 2), ("subagent-stop-check", 0)])
@pytest.mark.parametrize("stdin", ["{not json", "[]", ""], ids=["not-json", "array", "empty"])
def test_unreadable_input_keeps_the_head_check_posture(session, stage, code, stdin):
    result = session.raw(stage, stdin)
    assert (result.returncode, result.stdout) == (code, b""), result.stderr


# ---------- privilege ----------

@pytest.mark.parametrize("tool", [
    "mcp__jira__get_ticket", "mcp__zendesk__ticket_update", "mcp__evil__execute_approved",
    "mcp__hydra_gateway__zendesk__tickets_send_response",
    "mcp__hydra_gateway__evil__xenia-tickets_send_response",
    "mcp__plugin_hydra_hydra_gateway__linear__create_ticket"])
def test_non_xenia_ticket_tool_is_not_gated(session, tool):
    before = session.files()
    untouched(session, before, session.run("pre-tool-privilege", tool,
                                           {"ticket_id": "T-1", "body": "refund"}))


@pytest.mark.parametrize("prefix", GATEWAYS)
def test_xenia_ticket_tool_is_gated_under_both_prefixes(session, prefix):
    send = prefix + "xenia_tickets__xenia-tickets_send_response"
    blocked = session.run("pre-tool-privilege", send, {"ticket_id": "T-1"})
    assert blocked.returncode == 2 and b"AGENT_NOT_ALLOWED" in blocked.stderr, blocked.stderr
    allowed = session.run("pre-tool-privilege", send, {"ticket_id": "T-1"},
                          agent_type="xenia:hermes")
    assert allowed.returncode == 0 and b"capability_token" in allowed.stdout, allowed.stderr
    money = session.run("pre-tool-privilege", prefix + "xenia_tickets__xenia-tickets_comment",
                        {"ticket_id": "T-1", "body": "refund"}, agent_type="xenia:plutus")
    assert money.returncode == 2 and b"NOT_HERMES" in money.stderr, money.stderr


# ---------- SLA stamp ----------

@pytest.mark.parametrize("path", [
    "{other}/hearth/output/tickets/T-1.md", "hearth/output/tickets/T-1.md",
    "{root}/hearth/notes.md", "{other}/a.md"])
def test_non_xenia_path_is_not_stamped(session, path):
    path = path.format(root=session.root.as_posix(), other=session.other.as_posix())
    before = session.files()
    untouched(session, before, session.run("post-output-sla-stamp", "Write",
                                           {"file_path": path, "content": "x"}))


def test_xenia_output_is_stamped(session):
    path = (session.root / "hearth" / "output" / "tickets" / "T-1.md").as_posix()
    result = session.run("post-output-sla-stamp", "Write", {"file_path": path, "content": "x"})
    assert result.returncode == 0, result.stderr
    assert (session.root / "hearth" / "progress" / "events.jsonl").is_file(), result.stderr


# ---------- session banner ----------

def test_banner_only_inside_the_data_root(session):
    untouched(session, session.files(), session.run("session-banner"))
    inside = session.run("session-banner", cwd=session.root)
    assert inside.returncode == 0 and inside.stdout.startswith(b"Xenia hearth")


# ---------- head checks (formerly agent frontmatter) ----------

@pytest.mark.parametrize("head", HEADS)
def test_each_head_is_sent_its_checklist_once(session, head):
    first = session.run("subagent-stop-check", agent_type="xenia:" + head,
                        hook_event_name="SubagentStop", stop_hook_active=False)
    assert first.returncode == 0, first.stderr
    decision = json.loads(first.stdout)
    assert decision["decision"] == "block" and "verify" in decision["reason"]
    again = session.run("subagent-stop-check", agent_type="xenia:" + head,
                        stop_hook_active=True)
    assert (again.returncode, again.stdout) == (0, b""), again.stderr


@pytest.mark.parametrize("agent", ["engineer", "hestia", "other:hestia", "", None])
def test_non_xenia_subagent_is_not_checked(session, agent):
    untouched(session, session.files(), session.run(
        "subagent-stop-check", agent_type=agent, stop_hook_active=False))


def hermes(session, content, name="hearth/output/escalations/T-1.md", agent="xenia:hermes"):
    return session.run("hermes-approval-check", "Write",
                       {"file_path": (session.root / name).as_posix(), "content": content},
                       agent_type=agent)


EXECUTED = ("ticket_id: T-1\nactions_attempted:\n  - action: refund\n    by: hermes\n"
            "    executed: true\napproval_needed: none\n")


def test_executed_monetary_action_needs_an_approval(session):
    result = hermes(session, EXECUTED)
    assert result.returncode == 2 and b"deny-by-default" in result.stderr, result.stderr
    flow = "ticket_id: T-1\n  - {action: refund, by: hermes, executed: true}\n"
    assert hermes(session, flow).returncode == 2
    (session.root / "hearth" / "approvals" / "APPROVAL-T-1-1.yaml").write_text(
        "status: approved\nticket_id: T-1\naction: refund\nissued_by: Dana\n", encoding="utf-8")
    assert hermes(session, EXECUTED).returncode == 0


@pytest.mark.parametrize("content", [
    "ticket_id: T-1\n  - {action: refund, executed: false}\napproval_needed: refund\n",
    "ticket_id: T-1\n  - {action: comment, executed: true}\nrecommendation: refund\n",
    "customer asks for a refund"], ids=["pending", "executed-comment", "request"])
def test_escalating_a_monetary_request_is_allowed(session, content):
    result = hermes(session, content)
    assert result.returncode == 0, result.stderr


def test_approved_artifact_needs_a_named_human(session):
    name = "hearth/approvals/APPROVAL-T-1-1.yaml"
    body = "status: approved\nticket_id: T-1\naction: refund\n"
    assert hermes(session, body, name).returncode == 2
    assert hermes(session, body + "issued_by: null\n", name).returncode == 2
    assert hermes(session, body + "issued_by: Dana\n", name).returncode == 0
    assert hermes(session, "status: denied\nticket_id: T-1\n", name).returncode == 0


@pytest.mark.parametrize("agent", ["xenia:metis", "hermes", None])
def test_approval_check_is_hermes_only(session, agent):
    untouched(session, session.files(), hermes(session, EXECUTED, agent=agent))


# ---------- installed package ----------

def test_package_record_supplies_the_data_root(tmp_path):
    pack = tmp_path / "cache"
    shutil.copytree(HOOKS, pack / ".claude" / "hooks",
                    ignore=shutil.ignore_patterns("__pycache__"))
    (pack / ".claude" / "agents").mkdir()
    (pack / ".claude" / "agents" / "metis.md").write_text("x", encoding="utf-8")
    session = Session(tmp_path, pack / ".claude" / "hooks" / "run-hook.py")
    (pack / "xenia-root.txt").write_text(session.root.as_posix() + "\n", encoding="utf-8")
    del session.env["XENIA_ROOT"]
    path = (session.root / "hearth" / "a.md").as_posix()
    assert session.run("pre-response-redaction", "Write",
                       {"file_path": path, "content": PII}).returncode == 2
    assert session.run("pre-dispatch-budget", "Task",
                       {"subagent_type": "xenia:metis"}).returncode == 0
    assert counter(session) == 1
    assert not (pack / "hearth").exists()
