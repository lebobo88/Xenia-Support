#!/usr/bin/env bash
# =============================================================================
# pre-response-redaction.sh - PreToolUse hook for Xenia (Layer 3 redaction)
#
# MIRRORS: .claude/hooks/pre-response-redaction.ps1  (POSIX equivalent)
# PLATFORM NOTE: A deployment runs EITHER the .ps1 (Windows) OR the .sh set
#   (POSIX/Linux/macOS), never both.
#
# CONTRACT
#   Triggered before any Write / xenia output_write tool call.
#
#   Input is the hook JSON on stdin (lib/hook_io, a real JSON parse). From
#   tool_input it takes the target path (file_path, else path) and the body
#   (content, else body, else new_string). The caller is the stdin agent_type,
#   else 'unknown'.
#
#   Checks:
#     1. PII scan of the outbound body (email, phone, SSN, payment card,
#        API key/credential patterns). Unredacted PII blocks the write
#        unless the body carries the Eunomia clearance marker.
#     2. Customer-facing bodies (under hearth/output/tickets or
#        escalations) must carry the AI-disclosure marker.
#
#   Fail-closed: unparseable stdin, a tool_input that cannot be read, or any
#   unexpected status blocks.
#
#   Exit codes:
#     0 - allow the write to proceed
#     2 - block the write (Claude Code hard-refusal; Hydra logs as GATE_BLOCK)
#
#   Stdout  : nothing
#   Stderr  : audit line, and the refusal reason when blocking
#   Dependencies: bash, python3, grep, tr, date (no jq required)
# =============================================================================

# The library needs bash. Under another sh, hand over to bash or block.
if [ -z "${BASH_VERSION:-}" ]; then
    command -v bash >/dev/null 2>&1 && exec bash "$0"
    exit 2
fi
set -uo pipefail

. "$(dirname "$0")/lib/hook_io.sh" || exit 2

# ---------- audit line --------------------------------------------------------
write_audit_line() {
    # $1=agent $2=path $3=decision
    printf '%s | agent=%s | path=%s | decision=%s\n' \
        "$(iso_ts)" "$1" "$2" "$3" >&2
}

# ---------- read the hook input (blocks on unparseable stdin) -----------------
read_hook_input
agent_slug="${HOOK_IDENTITY:-unknown}"

read_hook_text \
    || emit_block 'BAD_TOOL_INPUT' 'the write payload in tool_input could not be read'
target_path="$HOOK_PATH"
body="$HOOK_BODY"

# ---------- short-circuit: no body means nothing to scan ----------------------
if [ -z "$body" ]; then
    write_audit_line "$agent_slug" "$target_path" "ALLOW_NO_BODY"
    exit 0
fi

# Normalise path separators (bash expansion: no external command to fail)
norm_path="${target_path//\\//}"

# ---------- matching ----------------------------------------------------------
# grep -a: the input is always text. Status 1 means no match; anything above 1
# is a grep failure and blocks.
text_has() {
    printf '%s' "$1" | grep -aqiE "$2"
    local rc=("${PIPESTATUS[@]}")
    [ "${rc[1]}" -le 1 ] || emit_block 'SCAN_FAILED' 'the write could not be scanned'
    return "${rc[1]}"
}
body_has() { text_has "$body" "$1"; }

# ---------- customer-facing check (tickets or escalations under hearth/output)
is_customer_facing=0
if text_has "$norm_path" 'hearth/output/(tickets|escalations)/'; then
    is_customer_facing=1
fi

# ---------- Eunomia clearance marker ------------------------------------------
has_clearance=0
if body_has 'eunomia-cleared|clearance:[[:space:]]*cleared|seal:[[:space:]]*cleared'; then
    has_clearance=1
fi

# ---------- PII scan (grep over the decoded body) -----------------------------
# Each pattern mirrors the PowerShell regex.
# Typed placeholders and opaque refs are excluded AFTER a match by a second check.

findings=""

# Helper: add a finding kind if any match of the pattern is real, i.e. not a
# typed placeholder or customer-opaque ref
add_finding_if_real() {
    local kind="$1" pattern="$2" matches match digits

    body_has "$pattern" || return 0
    # body_has matched, so any non-zero status here is a failure.
    matches=$(printf '%s' "$body" | grep -aoiE "$pattern") \
        || emit_block 'SCAN_FAILED' 'the write could not be scanned'

    while IFS= read -r match; do
        # Suppress typed placeholders  [EMAIL] [PHONE] etc.
        if printf '%s' "$match" | grep -qiE '^\[(EMAIL|PHONE|CARD|SSN|APIKEY)\]$'; then continue; fi
        # Suppress opaque customer refs
        if printf '%s' "$match" | grep -qiE 'customer:[0-9a-f]{6,}'; then continue; fi
        # Kind-specific: CARD - require 13-16 digits
        if [ "$kind" = "CARD" ]; then
            digits="${match//[^0-9]/}"
            if [ "${#digits}" -lt 13 ] || [ "${#digits}" -gt 16 ]; then continue; fi
        fi
        findings="${findings:+${findings}_}${kind}"
        return 0
    done <<<"$matches"
}

add_finding_if_real "EMAIL"  '[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}'
add_finding_if_real "SSN"    '\b[0-9]{3}-[0-9]{2}-[0-9]{4}\b'
add_finding_if_real "CARD"   '\b([0-9][ -]*?){13,16}\b'
add_finding_if_real "PHONE"  '\b(\+?1[-. ]?)?\(?[0-9]{3}\)?[-. ][0-9]{3}[-. ][0-9]{4}\b'
add_finding_if_real "APIKEY" '(sk-[a-zA-Z0-9]{20,}|api[_\-]?key[[:space:]]*[:=][[:space:]]*[^[:space:]]{16,}|bearer[[:space:]]+[a-zA-Z0-9._\-]{20,})'

# ---------- block on PII (if any findings and no clearance) -------------------
if [ -n "$findings" ] && [ "$has_clearance" -eq 0 ]; then
    msg="BLOCKED: outbound body contains unredacted PII ($(printf '%s' "$findings" | tr '_' ', ')) and carries no Eunomia clearance marker. Route the artifact through compliance-redaction (Eunomia) before writing. Constitution Article IV: redaction at every boundary; no single layer is ever trusted alone."
    printf '%s\n' "$msg" >&2
    write_audit_line "$agent_slug" "$target_path" "BLOCK_PII_${findings}"
    exit 2
fi

# ---------- AI-disclosure check on customer-facing bodies ---------------------
if [ "$is_customer_facing" -eq 1 ]; then
    if ! body_has '\[AI-assisted response\]|AI-assisted|automated assistant'; then
        msg="BLOCKED: customer-facing body under hearth/output/ lacks the AI-disclosure marker '[AI-assisted response]'. Constitution Article III: AI involvement is always disclosed."
        printf '%s\n' "$msg" >&2
        write_audit_line "$agent_slug" "$target_path" "BLOCK_NO_DISCLOSURE"
        exit 2
    fi
fi

write_audit_line "$agent_slug" "$target_path" "ALLOW"
exit 0
