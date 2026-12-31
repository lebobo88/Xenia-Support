#!/usr/bin/env python3
"""Per-head checks, formerly `hooks:` in agent frontmatter.

Plugin subagents ignore that field, so the checks are registered in
hooks/hooks.json and run through run-hook.py, which has already decided that
the event belongs to a Xenia head.

  subagent-stop-check    SubagentStop. Sends the head's checklist back once
                         (decision "block"); the next stop, which carries
                         stop_hook_active, is allowed. This is a self-review by
                         the head, not an independent evaluation.
  hermes-approval-check  PreToolUse on Hermes's writes. Deny by default: a
                         monetary action recorded as executed needs a matching
                         approval, and an approved artifact needs a named human.

argv: <stage> <data root>. Hook JSON on stdin. Exit 0 = allow, 2 = block.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import hook_io  # noqa: E402

STOP_CHECKS = {
    "asclepius": "the diagnosis artifact names the symptom, the evidence (telemetry/log refs), "
                 "the hypothesis, the verification performed or honestly skipped, and a "
                 "customer-facing draft or escalation referral; a confirmed defect without an "
                 "existing fix has a PRD fragment.",
    "eunomia": "a clearance artifact was emitted for the artifact under review: token_sig field "
               "(verified|degraded|n/a), PII scan result, disclosure marker on customer-facing "
               "bodies, right-to-human escape hatch, and injection findings triaged (including "
               "any token signature mismatch).",
    "harmonia": "the de-escalated draft acknowledges the customer's actual situation in specific "
                "terms, contains no manipulation (false urgency, guilt framing, fabricated "
                "scarcity, or steering away from a justified escalation, refund or "
                "cancellation), and keeps the escape hatch and disclosure markers.",
    "hermes": "any escalation produced a context-rich packet (history digest, attempted actions "
              "with executed-vs-not flags, relevant KB passages, portable-context token, "
              "trigger named) and ended in a terminal state.",
    "hestia": "(1) a Themis quality verdict exists for every customer-facing artifact, (2) "
              "Eunomia clearance was the final gate before each write, (3) the run ended in "
              "exactly one terminal state (RESOLVED, ESCALATED_TO_HUMAN, FOLLOW_UP_TICKET, "
              "NO_ANSWER_SAFE_FALLBACK), and (4) a DecisionRecord was assembled with SLA "
              "timing stamped.",
    "iris": "a classification block (intent, language, sentiment, priority P1-P4, route) and a "
            "portable-context token were emitted; any explicit human request, regulatory flag "
            "or monetary action was routed to escalation-handoff; the token carries a sig "
            "envelope (a signed sig.value, or sig.degraded=true).",
    "metis": "every factual claim in the answer cites a retrievable source; if retrieval failed "
             "or sources conflicted, the draft is a NO_ANSWER_SAFE_FALLBACK with a KB gap note.",
    "plutus": "every billing figure cites a specific policy source (KB article, pricing doc or "
              "contract term); every monetary action (refund, credit, plan change, "
              "cancellation) is recommend-only via xenia-tickets_recommend with a policy_basis "
              "field; there is no execution language or promise ('we will refund', 'I have "
              "applied', 'your credit is approved'); any proration shows its full derivation "
              "(days_remaining / days_in_period x amount).",
    "soteria": "any retention offer is recommend-only (no promise of execution), cites its "
               "policy basis and passes the no-manipulation test (no false urgency, no guilt, "
               "honest terms, a graceful path to cancellation).",
    "themis": "a verdict artifact was emitted for the artifact under review: rubric ids with "
              "dimension scores, pass/fail per rubric and, on fail, an actionable critique.",
    "echo": "the VoC brief holds only aggregates and opaque refs (no raw names, emails or account "
            "ids), each theme has a ticket count and a redacted representative quote, and the "
            "brief names its timeframe and coverage.",
}

_ENTRY_START = re.compile(r"\n(?=[ \t]*-[ \t]|\S|[ \t]*\n)")
_EXECUTED = re.compile(r"""executed["']?[ \t]*:[ \t]*(?:true|yes)\b""", re.IGNORECASE)


def _field(body, name):
    match = re.search(r"""^[ \t]*["']?%s["']?[ \t]*:[ \t]*["']?([^"'\n#,}]*)""" % name,
                      body, re.MULTILINE)
    return match.group(1).strip() if match else ""


def stop_check(event):
    name = event.get("agent_type")
    head = name.split(":", 1)[-1] if isinstance(name, str) else ""
    if head in STOP_CHECKS and event.get("stop_hook_active") is False:
        reason = ("Before you finish, verify that %s Fix anything missing, then give your "
                  "complete final report again." % STOP_CHECKS[head])
        print(json.dumps({"decision": "block", "reason": reason}))
    return 0


def _deny(reason):
    sys.stderr.write("hermes-approval-check: BLOCKED: deny-by-default: %s\n" % reason)
    return 2


def approval_check(event, root):
    tool_input = event.get("tool_input")
    if not isinstance(tool_input, dict):
        return _deny("unreadable tool_input")
    path = str(tool_input.get("file_path", tool_input.get("path", ""))).replace("\\", "/")
    body = next((tool_input[k] for k in ("content", "body", "new_string") if k in tool_input), "")
    if not isinstance(body, str):
        return _deny("unreadable body")
    body = body.replace("\r\n", "\n")

    if re.search(r"hearth/approvals/APPROVAL-", path, re.IGNORECASE) \
            and _field(body, "status") == "approved" \
            and _field(body, "issued_by") in ("", "null", "~"):
        return _deny("an approved artifact needs issued_by, a named human")

    acted = [entry for entry in _ENTRY_START.split(body)
             if _EXECUTED.search(entry) and hook_io._requested_actions(entry)]
    if acted:
        claim = {"ticket_id": _field(body, "ticket_id"), "action": "\n".join(acted)}
        try:
            hook_io.approve(json.dumps(claim).encode("utf-8"),
                            os.path.join(root, "hearth", "approvals"))
        except Exception:  # no ticket_id, no directory or no match
            return _deny("an executed monetary action has no valid human approval artifact")
    return 0


def main(argv):
    stage, root = argv
    try:
        event = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
        if not isinstance(event, dict):
            raise ValueError("not an object")
    except (ValueError, RecursionError):
        # Each stage keeps its run-hook.py posture: the approval check is
        # fail-closed, the checklist fail-open.
        if stage == "hermes-approval-check":
            return _deny("unreadable hook input")
        return 0
    return stop_check(event) if stage == "subagent-stop-check" else approval_check(event, root)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
