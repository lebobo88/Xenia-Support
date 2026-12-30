"""Monetary detection and approval matching: one table, both flavours."""
import json

import pytest

from conftest import HOOKS, Hook


def yml(action="refund", ticket="T-1", status="approved", extra=""):
    return "status: %s\nticket_id: %s\naction: %s\n%s" % (status, ticket, action, extra)


def jsn(action="refund", ticket="T-1"):
    return json.dumps({"status": "approved", "ticket_id": ticket, "action": action})


def call(body, ticket="T-1"):
    return {"ticket_id": ticket, "body": body}


APPROVED = {"APPROVAL-1.yaml": yml()}

# Money words that only a decoded-value scan is sure to find.
HIDDEN = {
    "newline": call("x\nrefund"),
    "tab": call("x\trefund"),
    "cr": call("x\rrefund"),
    "nested-object": {"ticket_id": "T-1", "meta": {"a": {"b": "x\nrefund"}}},
    "nested-array": {"ticket_id": "T-1", "items": [["ok", "\trefund"]]},
    "object-key": {"ticket_id": "T-1", "meta": {"refund": 5}},
    "upper": call("REFUND"),
}

# id: (tool_input, approval files, exit code for hermes)
APPROVALS = {
    "none": (call("your refund"), {}, 2),
    "yaml": (call("your refund"), APPROVED, 0),
    "json": (call("your refund"), {"APPROVAL-1.json": jsn()}, 0),
    "quoted-with-comment": (call("your refund"),
                            {"APPROVAL-1.yaml": yml('"refund"  # by jane')}, 0),
    "yaml-in-subdirectory": (call("your refund"), {"old/APPROVAL-1.yaml": yml()}, 2),
    "json-in-subdirectory": (call("your refund"), {"old/APPROVAL-1.json": jsn()}, 2),
    "other-file-name": (call("your refund"), {"NOTE-1.yaml": yml()}, 2),
    "credit-for-refund": (call("your refund"), {"APPROVAL-1.yaml": yml("credit")}, 2),
    "json-credit-for-refund": (call("your refund"), {"APPROVAL-1.json": jsn("credit")}, 2),
    "action-prefix": (call("your refund"), {"APPROVAL-1.yaml": yml("refund-denied")}, 2),
    "action-wrong-case": (call("your refund"), {"APPROVAL-1.yaml": yml("Refund")}, 2),
    "two-actions-one-approval": (call("refund and credit"), APPROVED, 2),
    "two-actions-two-approvals": (call("refund and credit"),
                                  {"APPROVAL-1.yaml": yml(),
                                   "APPROVAL-2.json": jsn("credit")}, 0),
    "cancel-is-cancellation": (call("cancel it"),
                               {"APPROVAL-1.yaml": yml("cancellation")}, 0),
    "delete-is-deletion": (call("delete it"), {"APPROVAL-1.yaml": yml("deletion")}, 0),
    "ticket-case-upper-approval": (call("your refund", "abc"),
                                   {"APPROVAL-1.yaml": yml(ticket="ABC")}, 2),
    "ticket-case-lower-approval": (call("your refund", "ABC"),
                                   {"APPROVAL-1.json": jsn(ticket="abc")}, 2),
    "ticket-exact": (call("your refund", "abc"),
                     {"APPROVAL-1.yaml": yml(ticket="abc")}, 0),
    "ticket-substring": (call("your refund"), {"APPROVAL-1.yaml": yml(ticket="T-10")}, 2),
    "ticket-padded": (call("your refund", " T-1"), APPROVED, 2),
    "ticket-missing": ({"body": "your refund"}, APPROVED, 2),
    "status-denied": (call("your refund"), {"APPROVAL-1.yaml": yml(status="denied")}, 2),
    "duplicate-key": (call("your refund"),
                      {"APPROVAL-1.yaml": yml(extra="action: credit\n")}, 2),
    "expired": (call("your refund"),
                {"APPROVAL-1.yaml": yml(extra="expires_at: 2000-01-01T00:00:00Z\n")}, 2),
    "expiry-unreadable": (call("your refund"),
                          {"APPROVAL-1.yaml": yml(extra="expires_at: tomorrow\n")}, 2),
    "unexpired": (call("your refund"),
                  {"APPROVAL-1.yaml": yml(extra="expires_at: 2999-01-01T00:00:00Z\n")}, 0),
    "double-quoted-key-expired": (call("your refund"),
                                  {"APPROVAL-1.yaml": yml(
                                      extra='"expires_at": 2000-01-01T00:00:00Z\n')}, 2),
    "single-quoted-key-expired": (call("your refund"),
                                  {"APPROVAL-1.yaml": yml(
                                      extra="'expires_at': 2000-01-01T00:00:00Z\n")}, 2),
    "double-quoted-keys-unexpired": (call("your refund"), {"APPROVAL-1.yaml": (
        '"status": approved\n"ticket_id": "T-1"\n"action": refund\n'
        '"expires_at": "2999-01-01T00:00:00Z"\n')}, 0),
    "single-quoted-keys-unexpired": (call("your refund"), {"APPROVAL-1.yaml": (
        "'status': approved\n'ticket_id': 'T-1'\n'action': refund\n"
        "'expires_at': '2999-01-01T00:00:00Z'\n")}, 0),
    "double-quoted-duplicate-status": (call("your refund"),
                                       {"APPROVAL-1.yaml": yml(extra='"status": denied\n')}, 2),
    "single-quoted-duplicate-status": (call("your refund"),
                                       {"APPROVAL-1.yaml": yml(extra="'status': denied\n")}, 2),
    "comments-and-blank-lines": (call("your refund"), {"APPROVAL-1.yaml": yml(
        extra="\n# by jane\n  # indented\nnote:  # none\namount_limit: null\n")}, 0),
}

# Lines outside the flat subset reject the whole, otherwise valid, file.
APPROVALS.update({
    name: (call("your refund"), {"APPROVAL-1.yaml": yml(extra=line + "\n")}, 2)
    for name, line in {
        "sequence-line": "- item",
        "flow-map": "key: {a: 1}",
        "anchor": "key: &a value",
        "tag": "key: !!str value",
        "block-scalar": "key: |",
        "indented-line": "  expires_at: 2000-01-01T00:00:00Z",
        "multi-line-value": "note: first\n  second",
        "space-before-colon": "expires_at : 2000-01-01T00:00:00Z",
        "escaped-key": '"expires\\x5fat": 2000-01-01T00:00:00Z',
        "unclosed-quote": 'note: "open',
    }.items()
})


# A forbidden character anywhere rejects an otherwise valid file.
APPROVALS.update({
    "chars-" + name: (call("your refund"), {"APPROVAL-1.yaml": yml(extra=line + "\n")}, 2)
    for name, line in {
        "nul-quoted": 'note: "a\x00b"',
        "nul-plain": "note: a\x00b",
        "nul-comment": "# a\x00b",
        "c1": "note: a\x80b",
        "nel": "# a\x85b",
        "del": "note: a\x7fb",
        "bom-mid-file": "note: a\ufeffb",
        "noncharacter": "note: a\uffffb",
    }.items()
})
APPROVALS.update({
    "chars-json-" + name: (call("your refund"), {"APPROVAL-1.json": jsn()[:-1] + tail}, 2)
    for name, tail in {
        "del": ', "note": "a\x7fb"}',
        "c1": ', "note": "a\x80b"}',
        "bom-mid-file": ', "note": "a\ufeffb"}',
    }.items()
})
# JSON escapes are plain ASCII in the file and only turn forbidden once decoded.
APPROVALS.update({
    "chars-json-escaped-" + name: (call("your refund"),
                                   {"APPROVAL-1.json": jsn()[:-1] + tail}, code)
    for name, tail, code in (
        ("nul", r', "note": "a\u0000b"}', 2),
        ("c1", r', "note": "a\u0085b"}', 2),
        ("lone-surrogate", r', "note": "a\ud800b"}', 2),
        ("bom", r', "note": "a\ufeffb"}', 2),
        ("nul-in-key", r', "meta": [{"a\u0000b": 1}]}', 2),
        ("tab", r', "note": "a\tb\nc\rd"}', 0),
    )
})
APPROVALS.update({
    "chars-invalid-utf8": (call("your refund"),
                           {"APPROVAL-1.yaml": yml().encode() + b"# a\xffb\n"}, 2),
    "chars-leading-bom": (call("your refund"), {"APPROVAL-1.yaml": "\ufeff" + yml()}, 0),
    "chars-json-leading-bom": (call("your refund"), {"APPROVAL-1.json": "\ufeff" + jsn()}, 0),
    "chars-tab-in-value": (call("your refund"),
                           {"APPROVAL-1.yaml": yml(extra="note: a\tb\n")}, 0),
})


def approve(hook, files):
    for name, content in files.items():
        path = hook.xenia / "hearth" / "approvals" / name
        path.parent.mkdir(exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")


def expect(hook, tool_input, code, agent="hermes"):
    result = hook.run("mcp__xenia-tickets__recommend", tool_input, agent=agent)
    assert (result.returncode, result.stdout, hook.mints()) == (code, b"", []), result.stderr


@pytest.mark.parametrize("name", HIDDEN)
def test_hidden_money_word_blocks_non_carrier(hook, name):
    approve(hook, APPROVED)
    expect(hook, HIDDEN[name], 2, agent="plutus")


@pytest.mark.parametrize("name", HIDDEN)
def test_hidden_money_word_allowed_with_approval(hook, name):
    approve(hook, APPROVED)
    expect(hook, HIDDEN[name], 0)


@pytest.mark.parametrize("name", HIDDEN)
def test_hidden_money_word_needs_approval(hook, name):
    expect(hook, HIDDEN[name], 2)


@pytest.mark.parametrize("name", APPROVALS)
def test_approval_matching(hook, name):
    tool_input, files, code = APPROVALS[name]
    approve(hook, files)
    expect(hook, tool_input, code)


@pytest.mark.parametrize("flavour", ["ps1"])
def test_uppercase_credit_detected_under_turkish_culture(flavour, tmp_path):
    hook = Hook(flavour, tmp_path)
    script = str(HOOKS / "pre-tool-privilege.ps1").replace("'", "''")
    # The probe exits 9 unless the culture really changes -match.
    hook.command = hook.command[:-2] + ["-Command", (
        "[Threading.Thread]::CurrentThread.CurrentCulture = 'tr-TR'; "
        "if ('CREDIT' -match 'credit') { exit 9 }; "
        "& '%s'; exit $LASTEXITCODE") % script]
    expect(hook, call("CREDIT"), 2, agent="plutus")
    approve(hook, {"APPROVAL-1.yaml": yml("credit")})
    expect(hook, call("CREDIT"), 0)
