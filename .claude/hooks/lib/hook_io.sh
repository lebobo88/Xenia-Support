# hook_io.sh - stdin/stdout contract for Xenia PreToolUse hooks. Source it.
#
#   read_hook_input             read all of stdin once; sets HOOK_TOOL_NAME,
#                               HOOK_TOOL_INPUT (JSON object), HOOK_SESSION_ID,
#                               HOOK_EVENT_NAME, HOOK_IDENTITY, HOOK_TICKET_ID,
#                               HOOK_MONETARY
#   check_approval DIR JSON     status 0 when the shared core finds the approvals
#   emit_block CODE REASON      reason to stderr, exit 2
#   emit_allow_updated JSON     one stdout JSON object, exit 0
#
# Audit and log lines go to stderr only. Temp files live in $HOOK_TMP.

_hook_lib=$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd) || exit 2
HOOK_TMP=$(mktemp -d 2>/dev/null) || { printf 'WS-AUTH-HOOK: MKTEMP_FAILED\n' >&2; exit 2; }

# Remove temp files; any exit status other than 0 or 2 becomes a block.
_hook_cleanup() {
    local rc=$?
    rm -f "$HOOK_TMP"/* 2>/dev/null
    rmdir "$HOOK_TMP" 2>/dev/null
    [ "$rc" -eq 0 ] && exit 0
    exit 2
}
trap _hook_cleanup EXIT

# The pack root whose hearth/ the hooks use: HYDRA_XENIA_ROOT, then XENIA_ROOT,
# then the checkout these scripts sit in (a plugin install's cache copy).
xenia_root() {
    if [ -n "${HYDRA_XENIA_ROOT:-}" ]; then
        printf '%s' "$HYDRA_XENIA_ROOT"
    elif [ -n "${XENIA_ROOT:-}" ]; then
        printf '%s' "$XENIA_ROOT"
    else
        (cd "$_hook_lib/../../.." 2>/dev/null && pwd)
    fi
}

iso_ts() { date -u '+%Y-%m-%dT%H:%M:%SZ' 2>/dev/null || printf 'UNKNOWN'; }
audit() { printf '%s | decision=%s\n' "$(iso_ts)" "$1" >&2; }

emit_block() {
    printf 'WS-AUTH-HOOK: %s: %s\n' "$1" "$2" >&2
    audit "BLOCK_$1"
    exit 2
}

emit_allow_updated() {
    printf '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"allow","updatedInput":%s}}\n' "$1"
    exit 0
}

read_hook_input() {
    try_read_hook_input || emit_block 'BAD_STDIN' 'hook input is not a usable JSON object'
}

# As read_hook_input, but returns 1 instead of blocking (fail-open hooks).
try_read_hook_input() {
    "${XENIA_PYTHON:-python3}" -I "$_hook_lib/hook_io.py" parse >"$HOOK_TMP/fields" 2>/dev/null || return 1
    {
        IFS= read -r -d '' HOOK_TOOL_NAME &&
        IFS= read -r -d '' HOOK_SESSION_ID &&
        IFS= read -r -d '' HOOK_EVENT_NAME &&
        IFS= read -r -d '' HOOK_IDENTITY &&
        IFS= read -r -d '' HOOK_TOOL_INPUT &&
        IFS= read -r -d '' HOOK_TICKET_ID &&
        IFS= read -r -d '' HOOK_MONETARY
    } <"$HOOK_TMP/fields" || return 1
}

# read_hook_text: sets HOOK_PATH and HOOK_BODY from HOOK_TOOL_INPUT, or returns 1.
read_hook_text() {
    printf '%s' "$HOOK_TOOL_INPUT" \
        | "${XENIA_PYTHON:-python3}" -I "$_hook_lib/hook_io.py" text >"$HOOK_TMP/text" 2>/dev/null || return 1
    {
        IFS= read -r -d '' HOOK_PATH &&
        IFS= read -r -d '' HOOK_BODY
    } <"$HOOK_TMP/text"
}

# check_approval APPROVALS_DIR TOOL_INPUT_JSON. Matching lives in hook_io.py.
# The directory is argv so that Git Bash converts it to a Windows path.
check_approval() {
    printf '%s' "$2" | "${XENIA_PYTHON:-python3}" -I "$_hook_lib/hook_io.py" approve "$1" >/dev/null 2>&1
}

# merge_capability_token TOOL_INPUT_JSON TOKEN_JSON -> updatedInput on stdout.
# Data travels on stdin, never argv.
merge_capability_token() {
    printf '%s\0%s' "$1" "$2" | "${XENIA_PYTHON:-python3}" -I "$_hook_lib/hook_io.py" merge 2>/dev/null
}
