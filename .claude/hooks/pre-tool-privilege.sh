#!/usr/bin/env bash
# =============================================================================
# pre-tool-privilege.sh - PreToolUse hook for Xenia (least-privilege + Article V)
#
# Mirrors pre-tool-privilege.ps1. Input is the hook JSON on stdin (lib/hook_io).
#
#   0. Capability tools are matched by an exact (server, tool) table after one
#      MCP prefix is stripped. Any other name containing a capability keyword
#      is blocked.
#   1. Caller allow-list. Identity is the stdin agent_type; none means block.
#   2. Monetary/irreversible actions require hermes or escalation-handoff plus
#      a valid unexpired approval under hearth/approvals/ (Article V).
#   3. Capability tools (hermes/escalation-handoff only) get a freshly minted
#      capability_token injected into updatedInput (WS-AUTH Phase 2).
#
# Audit lines carry fixed codes only. Exit codes: 0 = allow, 2 = block.
# =============================================================================

# No set -e: failures are checked explicitly; the library's EXIT trap turns any
# unexpected status into a block.
set -uo pipefail

. "$(dirname "$0")/lib/hook_io.sh" || exit 2

if [ -n "${XENIA_ROOT:-}" ]; then
    root="$XENIA_ROOT"
else
    root=$(cd "$(dirname "$0")/../.." 2>/dev/null && pwd) || root=""
fi
if [ -n "${HYDRA_ROOT:-}" ]; then
    hydra_root="$HYDRA_ROOT"
else
    hydra_root=$(cd "${root}/../Hydra" 2>/dev/null && pwd) || hydra_root=""
fi

read_hook_input
agent_slug="$HOOK_IDENTITY"

# ---------------------------------------------------------------------------
# Capability matching: strip exactly ONE prefix, then exact (server, tool).
# The gateway fragment mirrors Hydra tool_names.GATEWAY_PREFIX_FRAGMENT.
# ---------------------------------------------------------------------------
tool_name_lc="${HOOK_TOOL_NAME,,}"
gateway_prefix='^mcp__(plugin_[A-Za-z0-9-]+(_[A-Za-z0-9-]+)*_)?hydra_gateway__'
via=""
rest=""
if [[ "$tool_name_lc" =~ $gateway_prefix ]]; then
    via=gateway
    rest="${tool_name_lc:${#BASH_REMATCH[0]}}"
elif [[ "$tool_name_lc" == mcp__* ]]; then
    via=direct
    rest="${tool_name_lc#mcp__}"
fi

mint_tool_name=""
if [ -n "$via" ] && [[ "$rest" == ?*__* ]]; then
    case "$via|${rest%%__*}|${rest#*__}" in
        "gateway|xenia_tickets|xenia-tickets_send_response" \
        | "direct|xenia-tickets|send_response" \
        | "direct|xenia_tickets|send_response")
            mint_tool_name="xenia-tickets.send_response" ;;
        "gateway|xenia_tickets|xenia-tickets_execute_approved" \
        | "direct|xenia-tickets|execute_approved" \
        | "direct|xenia_tickets|execute_approved")
            mint_tool_name="xenia-tickets.execute_approved" ;;
    esac
fi
is_capability_tool=0
[ -n "$mint_tool_name" ] && is_capability_tool=1

# Keyword guard.
if [ "$is_capability_tool" -eq 0 ]; then
    case "$tool_name_lc" in
        *send_response*|*execute_approved*)
            emit_block 'CAPABILITY_TOOL_NOT_IN_ALLOWLIST' 'unrecognised capability tool name' ;;
    esac
fi

# ---------------------------------------------------------------------------
# Monetary detection (Rule 2) is done on decoded values by lib/hook_io.py.
# Anything but an explicit "0" is monetary.
# ---------------------------------------------------------------------------
is_monetary=1
[ "$HOOK_MONETARY" = "0" ] && is_monetary=0

# Rule 1: caller allow-list.
is_allowed=0
for _a in iris intake-router soteria retention-success hermes escalation-handoff plutus billing-account; do
    if [ "$agent_slug" = "$_a" ]; then is_allowed=1; break; fi
done
[ "$is_allowed" -eq 1 ] || emit_block 'AGENT_NOT_ALLOWED' 'no verified caller identity on the allow-list'

is_responder=0
case "$agent_slug" in hermes|escalation-handoff) is_responder=1 ;; esac

# Defense in depth, matching server.py.
if [ "$is_capability_tool" -eq 1 ] && [ "$is_responder" -eq 0 ]; then
    emit_block 'CAPABILITY_NOT_PERMITTED' 'this caller may not use capability tools'
fi

# ---------------------------------------------------------------------------
# Rule 2: monetary / irreversible actions require Article V approval.
# ---------------------------------------------------------------------------
if [ "$is_monetary" -eq 1 ]; then
    [ "$is_responder" -eq 1 ] || emit_block 'NOT_HERMES' 'monetary action from a caller that may not carry it'

    check_approval "${root}/hearth/approvals" "$HOOK_TOOL_INPUT" \
        || emit_block 'NO_APPROVAL' 'no valid approval artifact'
    audit 'ALLOW_APPROVED'
fi

# ---------------------------------------------------------------------------
# WS-AUTH Phase 2: mint + inject capability_token
# ---------------------------------------------------------------------------
if [ "$is_capability_tool" -eq 1 ]; then
    [ -n "$HOOK_TICKET_ID" ] || emit_block 'NO_TICKET_ID' 'a top-level ticket_id string is required'

    mint_script="${hydra_root}/mcp_servers/xenia_tickets/mint_for_tool.py"
    { [ -n "$hydra_root" ] && [ -f "$mint_script" ]; } || emit_block 'MINT_MISSING' 'mint script not found'

    # Mint EXACTLY ONCE; identity reaches the mint only through its child env.
    CLAUDE_HOOK_AGENT_NAME="$agent_slug" python3 "$mint_script" \
        --tool-name "$mint_tool_name" --ticket-id "$HOOK_TICKET_ID" \
        >"$HOOK_TMP/token" 2>/dev/null
    mint_rc=$?
    token_json=$(tr -d '\n\r' <"$HOOK_TMP/token" 2>/dev/null) || token_json=""
    if [ "$mint_rc" -ne 0 ] || [ -z "$token_json" ]; then
        emit_block 'MINT_FAILED' 'mint returned no token'
    fi

    updated_input=$(merge_capability_token "$HOOK_TOOL_INPUT" "$token_json") || updated_input=""
    [ -n "$updated_input" ] || emit_block 'MERGE_FAILED' 'could not inject the capability token'

    audit 'ALLOW_CAP_INJECTED'
    emit_allow_updated "$updated_input"
fi

if [ "$is_monetary" -eq 1 ]; then
    audit 'ALLOW_MONETARY_APPROVED'
else
    audit 'ALLOW_NON_MONETARY'
fi
exit 0
