# Integration: Hooks (Layer-3 enforcement)

Xenia ships **four** hook stages, each in a Windows (`.ps1`) and POSIX
(`.sh`) flavour. They are the constitution's Layer 3 — mechanical
defense-in-depth that runs regardless of what the agents in context decided.
The `xenia` plugin registers them in [`hooks/hooks.json`](../hooks/hooks.json),
one command per stage.

> Platform rule: a deployment runs EITHER the `.ps1` set OR the `.sh` set,
> never both. Each stage is registered once and the [launcher](#launcher) picks
> one script per platform. The single-writer rule for `events.jsonl` (the
> SLA-stamp stage) applies per active platform.

## Data root

The hooks read and write `hearth/` (dispatch counters, `events.jsonl`,
approvals) under the first of:

1. `HYDRA_XENIA_ROOT`
2. `XENIA_ROOT`
3. the checkout recorded in `xenia-root.txt` by `tools/package_plugin.py`
   (applied by the launcher)
4. the folder that holds the scripts

The privilege stage also looks for Hydra at `HYDRA_ROOT`, else in a `Hydra`
directory beside the data root.

## Scoping

The plugin's hooks are registered in every session, so the
[launcher](#launcher) first decides from the hook input whether the call is
Xenia work. If it is not, the stage exits 0 with no output and no writes, and no
script runs. The scripts themselves apply their checks to whatever they are
given.

| Stage | In scope |
|---|---|
| `pre-dispatch-budget` | `tool_input.subagent_type` is `xenia:<head>`, or a bare head name with `cwd` inside the data root |
| `pre-response-redaction` | the xenia `output_write` tool, or a `Write` whose resolved path is under `<data root>/hearth/` |
| `pre-tool-privilege` | a tool of the `xenia_tickets` / `xenia-tickets` server, after one MCP prefix |
| `post-output-sla-stamp` | the xenia `output_write` tool, or a `Write` under `<data root>/hearth/output/` |
| `subagent-stop-check` | `agent_type` is a Xenia head (naming rule of the budget) |
| `hermes-approval-check` | `agent_type` is Hermes, and the write is in scope as for redaction |
| `session-banner` | `cwd` inside the data root |

Skipping needs positive evidence. Unreadable stdin, a missing `tool_name`, a
`tool_input` that is not an object or a `Write` without a readable path is not
evidence, so the stage runs and keeps its posture.

## Head checks

Plugin subagents ignore `hooks` in agent frontmatter
([Claude Code docs](https://code.claude.com/docs/en/sub-agents.md): "plugin
subagents don't support the `hooks`, `mcpServers`, or `permissionMode`
frontmatter fields"), so those blocks were removed and the checks live in
`.claude/hooks/head_checks.py`.

- **`subagent-stop-check`** (`SubagentStop`, all 11 heads): returns
  `decision: "block"` once with the head's checklist, then allows the next stop
  (`stop_hook_active`). The head reviews its own work; this replaces the former
  model-evaluated prompt hooks and is weaker than an independent evaluator.
- **`hermes-approval-check`** (`PreToolUse` on writes): blocks a write that
  records a monetary action as `executed: true` without a matching approval,
  and an approval artifact marked `approved` with no `issued_by`. It reads
  `key: value` text, so an action described only in prose is not detected.
  Ticket tool calls are covered by `pre-tool-privilege`.
- Eunomia's former write check duplicated `pre-response-redaction`, which the
  plugin already registers.

## Stage summary

| Stage | Event | Matcher | Exit 2 = | Fail posture |
|---|---|---|---|---|
| `pre-dispatch-budget` | PreToolUse | `Task\|Agent` | block dispatch | **fail-open** (allow on internal error) |
| `pre-response-redaction` | PreToolUse | `Write\|mcp__.*xenia.*output_write` | block write | **fail-closed** (PII / disclosure gate) |
| `pre-tool-privilege` | PreToolUse | `mcp__.*xenia[-_]tickets__.*` | block ticket call | **fail-closed** + WS-AUTH mint |
| `post-output-sla-stamp` | PostToolUse | `Write\|mcp__.*xenia.*output_write` | n/a (always exit 0) | non-blocking telemetry |
| `hermes-approval-check` | PreToolUse | `Write\|mcp__.*xenia.*output_write` | block write | **fail-closed** |
| `subagent-stop-check` | SubagentStop | the 11 head names, bare or `xenia:` | n/a (JSON decision) | fail-open |
| `session-banner` | SessionStart | all | n/a | fail-open |

Exit-code convention across all stages: `0` = allow, `2` = block (Claude Code
hard-refusal; Hydra logs a `GATE_BLOCK`). No stage exits `1`.

```mermaid
%%{init: {'theme':'dark'}}%%
flowchart TD
    subgraph PreToolUse
      A["Task / Agent dispatch"] --> B[pre-dispatch-budget<br/>ceiling + terminal-state]
      C["Write / output_write"] --> D[pre-response-redaction<br/>PII + AI-disclosure]
      E["xenia tickets server tool"] --> F[pre-tool-privilege<br/>caller allow-list + Article V + WS-AUTH mint]
    end
    subgraph PostToolUse
      G["Write / output_write succeeded"] --> H[post-output-sla-stamp<br/>append events.jsonl]
    end
    H --> EB[(TheEights xenia-bridge<br/>tails events.jsonl)]
```

---

## Stdin contract and decision output

Every stage reads one JSON object from stdin through `lib/hook_io`
(`tool_name`, `tool_input`, `session_id`, `hook_event_name`, `agent_type`).
No stage takes its input from environment variables. Source:
<https://code.claude.com/docs/en/hooks>.

| Stage | Reads | Unusable stdin | stdout |
|---|---|---|---|
| `pre-dispatch-budget` | `session_id` | exit 0 | nothing |
| `pre-response-redaction` | `tool_input` path and body, `agent_type` | exit 2 | nothing |
| `pre-tool-privilege` | `tool_name`, `tool_input`, `agent_type` | exit 2 | decision JSON on a capability allow, else nothing |
| `post-output-sla-stamp` | `tool_input` path and body, `agent_type` | exit 0, no event | nothing |

A block is exit 2 with the reason on stderr. All audit lines go to stderr.

---

## 1. pre-dispatch-budget (fail-open)

Runtime per-run subagent-dispatch counter — a backstop against spin loops.
Counter file: `hearth/progress/.budget-<run_id>.json` with fields
`{run_id, command, ceiling, count, terminal, last_ts}`.

`run_id` is the stdin `session_id` with every character outside
`[a-zA-Z0-9._-]` replaced by `_` (a per-UTC-day fallback if absent). The count
therefore covers the whole session, not one slash-command run.

The ceiling is **8**, the default. The hook input has no documented `command`
field, so `command` is recorded as `unknown`, and the `triage-queue` (25) and
`support-shadow` (10) ceilings in the `loop-budget-control` skill are not
applied by this hook.

- **Absorbing terminal state**: once the counter carries `terminal: true`,
  every further dispatch for that `run_id` is blocked (exit 2) regardless of
  count. New information after a terminal state = a new ticket
  (`FOLLOW_UP_TICKET`), per constitution Article VIII.
- **Ceiling check** is pre-increment: a ceiling of N allows dispatches 1..N;
  dispatch N+1 blocks (exit 2) with an escalate-to-human reason.
- **Fail-open**: any internal error (unwritable dir, JSON parse failure,
  mkdir failure) logs to stderr and exits 0. A counter outage must never
  block legitimate support work; the constitution + Stop-hook layers remain.

Env: `HYDRA_XENIA_ROOT`, `XENIA_ROOT` (see [Data root](#data-root)).

---

## 2. pre-response-redaction (fail-closed)

PII + AI-disclosure gate on outbound writes. Takes `file_path`, else `path`, and
`content`, else `body`, else `new_string`, from the stdin `tool_input`.

**Fail-closed input**: unparseable or non-object stdin, a missing
`tool_name`, a missing or empty `tool_input`, a path or body that is not a
string or holds a NUL, and any internal error all exit 2. A readable
`tool_input` with no body key is allowed.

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

The audit line (with the stdin `agent_type`, else `unknown`, and the target
path) and the refusal reason go to stderr. Nothing goes to stdout.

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

| Prefix form | server | tool | mint tool name |
|---|---|---|---|
| gateway | `xenia_tickets` | `xenia-tickets_send_response` | `xenia-tickets.send_response` |
| gateway | `xenia_tickets` | `xenia-tickets_execute_approved` | `xenia-tickets.execute_approved` |
| direct | `xenia-tickets` or `xenia_tickets` | `send_response` | `xenia-tickets.send_response` |
| direct | `xenia-tickets` or `xenia_tickets` | `execute_approved` | `xenia-tickets.execute_approved` |

### Plutus (billing)

`plutus` / `billing-account` is on the Rule 1 allow-list, so it may call
non-capability ticket tools (`get`, `recommend`, `comment`). It may not use
capability tools. Rule 2 also applies to it: a `recommend` or `comment` whose
text names a monetary action (for example "eligible for a refund" or "apply a
credit") is blocked, because only `hermes` / `escalation-handoff` may carry one.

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

Env: `HYDRA_XENIA_ROOT`, `XENIA_ROOT`, `HYDRA_ROOT`, `HYDRA_OPERATOR_KEY` (read
by the mint).

Tests: `python -m pytest tests/hooks -q -rs`.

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

Input comes from the stdin JSON: path and body from `tool_input`, `agent` from
the identity gate's `agent_type` (else `unknown`). Unreadable input appends
nothing. The three cost fields (`tokens`, `cost_usd`, `model_tier`) stay in the
schema for consumers, but the hook input provides no such data, so they are
`null`. The former env-var overrides and rate table are removed; consumers of
cost-per-resolution get no value from this stage.

---

## Launcher

`.claude/hooks/run-hook.py <stage>` applies [scoping](#scoping), then runs
exactly one script: for the four script stages, on Windows `<stage>.ps1` through
`pwsh`, else `powershell` (with `-ExecutionPolicy Bypass`, because a refused
script exits 1, which does not block); elsewhere `<stage>.sh` through `bash`,
else `sh`. The head checks run `head_checks.py`. It forwards stdin byte for
byte, relays stdout and stderr, and propagates the exit code. It passes its own
interpreter to the scripts as `XENIA_PYTHON`.

| Failure | `pre-tool-privilege`, `pre-response-redaction`, `hermes-approval-check` | other stages |
|---|---|---|
| missing script or interpreter, script killed, launcher error | exit 2 | exit 0 |

An unknown stage exits 2.

### Registration

Each command in `hooks/hooks.json` is one string that both `sh` and PowerShell
can parse, because Claude Code runs shell-form hooks in PowerShell on Windows
without Git Bash ([hooks docs](https://code.claude.com/docs/en/hooks)). It
takes the first of `python3`, `python`, `py` that passes a Python 3 probe (so
the Windows Store alias is skipped) and runs the launcher once. A fail-closed
stage turns any non-zero exit into 2. With no interpreter, fail-closed stages
exit 2 and the others exit 0. `${CLAUDE_PLUGIN_ROOT}` keeps machine paths out
of the command.

## Anchored matchers (not registered)

`hooks/hooks.json` uses the shorter matchers in the stage summary. These are the
stricter forms. Each block holds one anchored regular expression. `tests/hooks/test_matchers.py`
reads them from here, so keep each marker directly above its block.

The privilege matcher fires for every `xenia_tickets` tool on the accepted
prefixes, and for any name containing a capability keyword, so that the keyword
guard runs:

<!-- privilege-matcher -->
```text
^mcp__(?:plugin_[A-Za-z0-9-]+(?:_[A-Za-z0-9-]+)*_)?hydra_gateway__xenia_tickets__.+$|^mcp__xenia[-_]tickets__.+$|^.*(?:send_response|execute_approved).*$
```

The redaction matcher (also for the SLA stamp):

<!-- redaction-matcher -->
```text
^Write$|^mcp__.*xenia.*output_write$
```

---

## ps1 / sh parity

Both flavours of every stage implement the same checks and exit codes. All read
stdin through `lib/hook_io`, so `python` is required on Windows and `python3`
elsewhere. The POSIX scripts need `bash`, plus `grep`, `sed`, `tr`, `date`,
`mkdir` and `awk`; there is no `jq` dependency. Audit and log lines go to
stderr; only a privilege capability allow writes to stdout.
