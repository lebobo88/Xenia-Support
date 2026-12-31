#!/usr/bin/env bash
# =============================================================================
# post-output-sla-stamp.sh - PostToolUse hook for Xenia (telemetry single-writer)
#
# MIRRORS: .claude/hooks/post-output-sla-stamp.ps1  (POSIX equivalent)
# PLATFORM NOTE: A deployment runs EITHER the .ps1 (Windows) OR the .sh set
#   (POSIX/Linux/macOS), never both.  The single-writer rule applies per
#   platform: whichever script is active for the deployment is the ONLY writer
#   of hearth/progress/events.jsonl.  Never run both simultaneously.
#
# CONTRACT
#   Triggered after any successful Write / xenia output_write tool call that
#   targets hearth/output/**. Appends ONE event line to
#   hearth/progress/events.jsonl.
#
#   Input is the hook JSON on stdin (lib/hook_io): the path and body come from
#   tool_input, the agent from agent_type (else 'unknown'). XENIA_ROOT selects
#   the pack root (default: two levels above this script).
#
#   Event schema (consumed by TheEights xenia-bridge; keep stable):
#     event_id   - monotonic-ish: x-<epoch_nanoseconds>-<4 random hex>
#     ts         - ISO-8601 UTC
#     kind       - xenia.ticket_created | xenia.ticket_resolved |
#                  xenia.escalated | xenia.voc_report | xenia.output_written
#     agent      - calling agent slug
#     phase      - tickets | escalations | voc | quality | kb-gaps | other
#     ticket_id  - parsed from path or body when present, else null
#     severity   - P1..P4 | unknown
#     category   - intent label | general
#     customer_ref - customer:<hash> | null
#     outcome    - delight | resolved | null
#     path       - pack-relative output path
#     sla_state  - ok | warn | breach | n/a
#     tokens     - {"in":<int>,"out":<int>} | null
#     cost_usd   - <number> | null
#     model_tier - opus | sonnet | haiku | null
#   The hook input provides no token, cost or tier data, so the last three are
#   always present and null.
#
#   Exit codes: always 0 (non-blocking telemetry; failures degrade silently
#   to stderr so a telemetry outage can never block customer work).
#   Stdout: nothing. Stderr: audit and warning lines.
#
#   Dependencies: bash, python3, date, grep, sed, tr, od or awk, mkdir.
# =============================================================================

# The library needs bash. Under another sh, hand over to bash or skip.
if [ -z "${BASH_VERSION:-}" ]; then
    command -v bash >/dev/null 2>&1 && exec bash "$0"
    exit 0
fi

# Always exit 0, including when the library itself cannot start.
trap 'exit 0' EXIT
. "$(dirname "$0")/lib/hook_io.sh" || exit 0

_stamp_exit() {
    rm -f "$HOOK_TMP"/* 2>/dev/null
    rmdir "$HOOK_TMP" 2>/dev/null
    exit 0
}
trap _stamp_exit EXIT

warn() { printf 'post-output-sla-stamp WARNING (non-blocking): %s\n' "$1" >&2; }

try_read_hook_input || { warn 'hook input is not a usable JSON object'; exit 0; }
read_hook_text || { warn 'tool_input could not be read'; exit 0; }

# ---------- resolve root -------------------------------------------------------
if [ -n "${XENIA_ROOT:-}" ]; then
    root="$XENIA_ROOT"
else
    root=$(cd "$(dirname "$0")/../.." 2>/dev/null && pwd) || exit 0
fi

agent_slug="${HOOK_IDENTITY:-unknown}"
body="$HOOK_BODY"
norm_path=$(printf '%s' "$HOOK_PATH" | tr '\\' '/')

# Only stamp writes under hearth/output/
# Pack-relative from here on: parent directories must not reach any field.
norm_path=$(printf '%s' "$norm_path" | grep -aoiE 'hearth/output/.*' | head -1)
[ -n "$norm_path" ] || exit 0

# ---------- derive fields ------------------------------------------------------
# First match of an ERE in the body, case-insensitive.
body_match() { printf '%s' "$body" | grep -aoiE "$1" | head -1; }

phase="other"
phase_match=$(printf '%s' "$norm_path" | grep -aoiE 'hearth/output/(tickets|escalations|voc|quality|kb-gaps)/' | head -1 | tr '[:upper:]' '[:lower:]' | sed 's|hearth/output/||' | tr -d '/')
if [ -n "$phase_match" ]; then
    case "$phase_match" in
        tickets|escalations|voc|quality|kb-gaps) phase="$phase_match" ;;
    esac
fi

# ticket_id: prefer body field, fall back to path
ticket_id="null"
t=$(body_match 'ticket_id:[[:space:]]*[A-Za-z0-9_-]+' | sed 's/^[^:]*:[[:space:]]*//')
if [ -n "$t" ]; then
    ticket_id="\"$t\""
else
    t=$(printf '%s' "$norm_path" | grep -aoiE '(TICKET[-_][A-Za-z0-9]+(-[0-9]{1,4})?|[A-Z]{2,5}-[0-9]{2,8})' | head -1)
    if [ -n "$t" ]; then ticket_id="\"$t\""; fi
fi

# kind
kind="xenia.output_written"
case "$phase" in
    escalations) kind="xenia.escalated" ;;
    voc)         kind="xenia.voc_report" ;;
    tickets)
        if [ -n "$(body_match 'terminal_state:[[:space:]]*RESOLVED')" ]; then
            kind="xenia.ticket_resolved"
        elif [ -n "$(body_match 'terminal_state:[[:space:]]*ESCALATED_TO_HUMAN')" ]; then
            kind="xenia.escalated"
        else
            kind="xenia.ticket_created"
        fi
        ;;
esac

# sla_state
sla_state="n/a"
sla_m=$(body_match 'sla[_-]?state:[[:space:]]*(ok|warn|breach)' | grep -oiE '(ok|warn|breach)$' | tr '[:upper:]' '[:lower:]')
if [ -n "$sla_m" ]; then
    sla_state="$sla_m"
elif [ -n "$(body_match 'breached:[[:space:]]*true')" ]; then
    sla_state="breach"
fi

# severity
severity="unknown"
sev_m=$(body_match 'priority:[[:space:]]*(P[1-4])' | grep -oiE 'P[1-4]$' | tr '[:lower:]' '[:upper:]')
if [ -n "$sev_m" ]; then severity="$sev_m"; fi

# category
category="general"
cat_m=$(body_match 'intent:[[:space:]]*[a-z-]+' | sed 's/^[^:]*:[[:space:]]*//' | tr '[:upper:]' '[:lower:]')
if [ -n "$cat_m" ]; then category="$cat_m"; fi

# customer_ref (opaque hash only - Article IV)
customer_ref="null"
cref=$(body_match 'customer:[0-9a-f]{6,}' | tr '[:upper:]' '[:lower:]')
if [ -n "$cref" ]; then customer_ref="\"$cref\""; fi

# outcome
outcome="null"
if [ -n "$(body_match 'outcome:[[:space:]]*delight')" ]; then
    outcome='"delight"'
elif [ -n "$(body_match 'terminal_state:[[:space:]]*RESOLVED')" ]; then
    outcome='"resolved"'
fi

# ---------- monotonic-ish event_id --------------------------------------------
# date +%s%N gives epoch-nanoseconds on Linux; on macOS %N is literal.
epoch_ns=$(date -u '+%s%N' 2>/dev/null)
if printf '%s' "$epoch_ns" | grep -qE 'N$'; then
    # macOS: %N not supported - use epoch seconds
    epoch_ns=$(date -u '+%s')
fi
# 4 random hex chars
rand_hex=$(od -An -N2 -tx1 /dev/urandom 2>/dev/null | tr -d ' \n' | head -c 4)
if [ -z "$rand_hex" ]; then
    rand_hex=$(awk 'BEGIN{srand(); printf "%04x", int(rand()*65536)}')
fi
event_id="x-${epoch_ns}-${rand_hex}"

ts=$(date -u '+%Y-%m-%dT%H:%M:%S.000Z' 2>/dev/null || date -u '+%Y-%m-%dT%H:%M:%SZ')

# ---------- build JSON event line (no jq - hand-rolled) ----------------------
# json_str: a plain string for embedding in JSON. Control characters become
# spaces, so the event stays on one line.
json_str() {
    printf '%s' "$1" | LC_ALL=C tr '\000-\037' '[ *]' | sed 's/\\/\\\\/g; s/"/\\"/g'
}

# Build the JSON object (fields in the same order as the .ps1)
line=$(printf '{"event_id":"%s","ts":"%s","kind":"%s","agent":"%s","phase":"%s","ticket_id":%s,"severity":"%s","category":"%s","customer_ref":%s,"outcome":%s,"path":"%s","sla_state":"%s","tokens":null,"cost_usd":null,"model_tier":null}' \
    "$(json_str "$event_id")" \
    "$(json_str "$ts")" \
    "$(json_str "$kind")" \
    "$(json_str "$agent_slug")" \
    "$(json_str "$phase")" \
    "$ticket_id" \
    "$(json_str "$severity")" \
    "$(json_str "$category")" \
    "$customer_ref" \
    "$outcome" \
    "$(json_str "$norm_path")" \
    "$(json_str "$sla_state")")

# ---------- append to events.jsonl (BOM-less UTF-8) ---------------------------
progress_dir="${root}/hearth/progress"
mkdir -p "$progress_dir" 2>/dev/null
events_file="${progress_dir}/events.jsonl"

# printf ensures no BOM; >> is atomic for short lines on POSIX filesystems
printf '%s\n' "$line" >> "$events_file" || { warn 'could not append the event'; exit 0; }

printf '%s | agent=%s | event=%s | kind=%s | stamped\n' \
    "$ts" "$agent_slug" "$event_id" "$kind" >&2

exit 0
