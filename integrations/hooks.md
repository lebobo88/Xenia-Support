# Integration: Hooks (Layer-3 enforcement)

Xenia ships **four** hook stages, each in a Windows (`.ps1`) and POSIX
(`.sh`) flavour. They are the constitution's Layer 3 — mechanical
defense-in-depth that runs regardless of what the agents in context decided.
They are registered in [`hooks.json`](../hooks.json).

> Platform rule: a deployment runs EITHER the `.ps1` set OR the `.sh` set,
> never both. `hooks.json` lists `powershell -File ...` for every stage and
> additionally `bash ...` for `pre-tool-privilege`; each command no-ops on
> the wrong OS. The single-writer rule for `events.jsonl` (the SLA-stamp
> stage) applies per active platform.

## Stage summary

| Stage | Event | Matcher | Exit 2 = | Fail posture |
|---|---|---|---|---|
| `pre-dispatch-budget` | PreToolUse | `Task\|Agent` | block dispatch | **fail-open** (allow on internal error) |
| `pre-response-redaction` | PreToolUse | `Write\|mcp__.*xenia.*output_write` | block write | **fail-closed** (PII / disclosure gate) |
| `pre-tool-privilege` | PreToolUse | `mcp__.*ticket.*` | block ticket call | **fail-closed** + WS-AUTH mint |
| `post-output-sla-stamp` | PostToolUse | `Write\|mcp__.*xenia.*output_write` | n/a (always exit 0) | non-blocking telemetry |

Exit-code convention across all stages: `0` = allow, `2` = block (Claude Code
hard-refusal; Hydra logs a `GATE_BLOCK`). No stage exits `1`.

```mermaid
%%{init: {'theme':'dark'}}%%
flowchart TD
    subgraph PreToolUse
      A["Task / Agent dispatch"] --> B[pre-dispatch-budget<br/>ceiling + terminal-state]
      C["Write / output_write"] --> D[pre-response-redaction<br/>PII + AI-disclosure]
      E["mcp__*ticket*"] --> F[pre-tool-privilege<br/>caller allow-list + Article V + WS-AUTH mint]
    end
    subgraph PostToolUse
      G["Write / output_write succeeded"] --> H[post-output-sla-stamp<br/>append events.jsonl]
    end
    H --> EB[(TheEights xenia-bridge<br/>tails events.jsonl)]
```

---

## 1. pre-dispatch-budget (fail-open)

Runtime per-run subagent-dispatch counter — a backstop against spin loops.
Counter file: `hearth/progress/.budget-<run_id>.json` with fields
`{run_id, command, ceiling, count, terminal, last_ts}`.

Ceiling table (mirrors `loop-budget-control` SKILL.md):

| Command | Ceiling (dispatches) |
|---|---|
| `support-ticket` | 8 |
| `triage-queue` | 25 |
| `support-shadow` | 10 |
| (default) | 8 |

- **Absorbing terminal state**: once the counter carries `terminal: true`,
  every further dispatch for that `run_id` is blocked (exit 2) regardless of
  count. New information after a terminal state = a new ticket
  (`FOLLOW_UP_TICKET`), per constitution Article VIII.
- **Ceiling check** is pre-increment: a ceiling of N allows dispatches 1..N;
  dispatch N+1 blocks (exit 2) with an escalate-to-human reason.
- **Fail-open**: any internal error (unwritable dir, JSON parse failure,
  mkdir failure) logs to stderr and exits 0. A counter outage must never
  block legitimate support work; the constitution + Stop-hook layers remain.

Env: `CLAUDE_HOOK_RUN_ID` (else a per-UTC-day fallback), `CLAUDE_HOOK_COMMAND`
(for the ceiling lookup), `XENIA_ROOT`.

---

## 2. pre-response-redaction (fail-closed)

PII + AI-disclosure gate on outbound writes. Parses `file_path`/`path` and
`content`/`body`/`new_string` from `CLAUDE_HOOK_TOOL_INPUT`.

- **PII scan** (email, SSN, payment card with 13–16-digit length check,
  phone, API-key/credential patterns). A real finding **blocks** (exit 2)
  unless the body carries an Eunomia clearance marker
  (`eunomia-cleared` / `clearance: cleared` / `seal: cleared`). Typed
  placeholders (`[EMAIL]`, `[PHONE]`, …) and opaque `customer:<hash>` refs
  are suppressed, not flagged. (Constitution Article IV — redaction at every
  boundary; no single layer trusted alone.)
- **AI-disclosure**: customer-facing bodies (path under
  `hearth/output/tickets/` or `escalations/`) must carry the
  `[AI-assisted response]` marker, else block (exit 2). (Article III.)

Env: `CLAUDE_HOOK_AGENT_NAME` (fallback `CLAUDE_AGENT_NAME`),
`CLAUDE_HOOK_TOOL_INPUT`. Emits one audit line to stdout; refusal reason to
stderr on block.

---

## 3. pre-tool-privilege (fail-closed + WS-AUTH mint)

Least-privilege gate on the ticket bridge, **and** the WS-AUTH Phase-2
caller-capability mint/inject point. Full treatment in [auth.md](auth.md);
the privilege rules:

1. **Caller allow-list** (Rule 1): only `iris`, `intake-router`, `soteria`,
   `retention-success`, `hermes`, `escalation-handoff`, `plutus`,
   `billing-account` (identity from the stdin `agent_type`, see the identity
   gate below). Anyone else, or no identity, is blocked.
2. **Monetary / irreversible actions** (Rule 2, Article V deny-by-default):
   only `hermes` / `escalation-handoff` may carry them, and only with a
   valid, unexpired, action-matching approval artifact under
   `hearth/approvals/`. Else block. Detection and matching live once, in
   `lib/hook_io.py`, for both flavours:
   - **Detection** reads every decoded string in `tool_input` (nested values
     and object keys), case-insensitively and independent of the current
     culture.
   - **Discovery**: `APPROVAL-*.yaml` and `APPROVAL-*.json` directly under
     `hearth/approvals/`. Subdirectories are ignored. YAML is limited to flat
     top-level `key: value` lines (bare or quoted keys), comments and blank
     lines. Any other syntax, or a repeated key in any quoting, rejects the
     whole file.
   - **Characters** (YAML and JSON): the decoded text is checked before
     parsing, so keys, values and comments are all covered. The whole file is
     rejected if it holds a C0 control other than TAB, LF or CR, DEL, a C1
     control (U+0080 to U+009F, including NEL U+0085), a surrogate, U+FFFE,
     U+FFFF, or a BOM (U+FEFF) anywhere but the start of the file. Invalid
     UTF-8 also rejects it. In JSON, every decoded key and string value, at any
     depth, is checked the same way, so an escape such as `\u0000` or a lone
     `\ud800` rejects the file; `\t`, `\n` and `\r` are allowed. Source:
     [YAML 1.2.2, character set](https://yaml.org/spec/1.2.2/#51-character-set);
     rejecting NEL is stricter than the spec.
   - **Match**: `status` is exactly `approved`; `ticket_id` equals the
     call's top-level `ticket_id` exactly (case-sensitive; a call without one
     is blocked); `action` is exactly the requested action; `expires_at`, if
     present, is an ISO-8601 time in the future.
   - **Requested action**: `cancel`/`cancellation` is `cancellation`,
     `delete`/`deletion` is `deletion`, any spelling of plan change is
     `plan-change`, `comp(ensate|ensation)` is `compensation`, and every other
     detected word is its own action. No action stands in for another. A call
     that names several actions (including "credit card") needs an approval
     for each.
3. **WS-AUTH mint/inject**: capability tools are allowed only for `hermes` /
   `escalation-handoff`. The hook mints a caller-capability token via Hydra's
   `mint_for_tool.py` and returns `updatedInput`, a deep copy of the original
   `tool_input` with only `capability_token` replaced. The verified identity
   reaches the mint through its child-process env.

### Input and output contract

Both flavours read one JSON object from stdin through `lib/hook_io.ps1` /
`lib/hook_io.sh` (shared JSON core: `lib/hook_io.py`, so `python` is required
on Windows and `python3` elsewhere). The `CLAUDE_HOOK_*` tool and agent env
vars are not inputs to this stage. Malformed or non-object stdin, a non-object
`tool_input`, or a missing `tool_name` exits 2. A block writes its reason to
stderr and exits 2. A capability allow prints exactly one object:
`{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"allow","updatedInput":{...}}}`.

### Capability tool names

The name is lowercased, exactly one prefix is stripped (the Hydra gateway
prefix `mcp__[plugin_<name>_]hydra_gateway__`, else `mcp__`), and the
remaining `(server, tool)` pair is looked up in an exact table. The accepted
names are listed in `tests/hooks/fixtures/capability_names.json`. The dot
forms (`xenia-tickets.send_response` and the like) are no longer accepted:
Claude Code presents MCP tools as `mcp__<server>__<tool>`. Any other name
containing `send_response` or `execute_approved` is blocked.

### Identity gate

Source: <https://code.claude.com/docs/en/hooks> (fetched 2026-12-29).

Common input fields:

> `agent_id` and `agent_type` tell your script which agent a hook fired in, such as a subagent, an [in-process teammate](https://code.claude.com/docs/en/agent-teams.md#choose-a-display-mode), or the agent you chose with `--agent`:
>
> | `agent_id` | Unique identifier for the subagent or in-process teammate the hook fires in. |
> | `agent_type` | Agent name (for example, `"Explore"` or `"security-reviewer"`). Present when the session uses `--agent` or the hook fires inside a subagent. For subagents, the subagent's type takes precedence over the session's `--agent` value. See [SubagentStart](#subagentstart) for the values custom and plugin subagents report and how to write a matcher against a plugin-scoped name. |

SubagentStart:

> For [custom subagents](https://code.claude.com/docs/en/sub-agents.md), this is the `name` field from the agent's frontmatter, not the filename.
>
> For subagents shipped by a [plugin](https://code.claude.com/docs/en/plugins/overview.md), the agent type is the plugin-scoped identifier such as `my-plugin:reviewer`, not the bare frontmatter name.

**Disposition (b): documented and namespaced.** The hook takes `agent_type`
exactly as sent (no trimming or case-folding), strips exactly one `xenia:`
prefix, and requires an exact, case-sensitive allow-list match. Any other
prefix is rejected. A bare name (a custom, non-plugin subagent, or `--agent`)
is matched the same way. `agent_id` is not read.

Consequences:

- The plugin that registers these hooks must be named `xenia`. Under any other
  name every ticket call is blocked.
- Main-thread calls carry no `agent_type` (unless `--agent` is used), so they
  are blocked.
- A bare name is trusted whoever defined it: a user or project subagent named
  `hermes` passes this check.

Audit lines carry a UTC timestamp + fixed decision code only, never a slug,
ticket id, action word, filename, or payload content.

Env: `XENIA_ROOT`, `HYDRA_ROOT`, `HYDRA_OPERATOR_KEY` (read by the mint).

Tests: `python -m pytest tests/hooks -q -rs`.

`hooks.json` still lists both a PowerShell and a Bash command for this stage.
On a Windows host with Git Bash on `PATH`, both would run and mint.

---

## 4. post-output-sla-stamp (non-blocking telemetry)

The **single writer** of `hearth/progress/events.jsonl`. After a successful
write under `hearth/output/**`, appends exactly one event line. Always exits
0 — a telemetry outage can never block customer work; failures degrade
silently to stderr.

Event schema (the stable contract consumed by the TheEights `xenia-bridge`;
see [eights.md](eights.md)):

```
event_id     x-<epoch-ns>-<hex4>            (unique; dedup key)
ts           ISO-8601 UTC
kind         xenia.ticket_created | xenia.ticket_resolved |
             xenia.escalated | xenia.voc_report | xenia.output_written
agent        calling agent slug
phase        tickets | escalations | voc | quality | kb-gaps | other
ticket_id    parsed from path/body, else null
severity     P1..P4 | unknown
category     intent label | general
customer_ref customer:<hash> | null
outcome      delight | resolved | null
path         pack-relative output path
sla_state    ok | warn | breach | n/a
tokens       {"in":<int>,"out":<int>} | null
cost_usd     <number> | null
model_tier   opus | sonnet | haiku | null
```

The three cost fields (`tokens`, `cost_usd`, `model_tier`) are
nullable-additive: always present in the JSON, `null` when the harness does
not expose the matching env vars (`CLAUDE_HOOK_TOKENS_IN/OUT`,
`CLAUDE_HOOK_COST_USD`, `CLAUDE_HOOK_MODEL_TIER`).

---

## ps1 / sh parity

Both flavours of every stage implement identical logic, exit codes, and audit
formats. The POSIX scripts use only the POSIX baseline (`sh`, `grep`, `sed`,
`date`, `printf`, `mkdir`, `awk` for arithmetic; `python3` is used only by
`pre-tool-privilege` for JSON-safe parsing and the WS-AUTH mint envelope) —
no `jq` dependency. The `pre-tool-privilege` pair carries the most explicit
parity contract (`Fix A`/`Fix B`/`Fix C` comments) because it is the only
stage that mints a signed security token.
