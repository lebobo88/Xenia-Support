# =============================================================================
# pre-tool-privilege.ps1 - PreToolUse hook for Xenia (least-privilege + Article V)
#
# Mirrors pre-tool-privilege.sh. Input is the hook JSON on stdin (lib/hook_io).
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

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
# An unhandled error would exit 1, which does not block. Block instead.
trap { [Console]::Error.WriteLine('WS-AUTH-HOOK: INTERNAL_ERROR'); exit 2 }

. (Join-Path $PSScriptRoot 'lib/hook_io.ps1')

$root = $env:XENIA_ROOT
if (-not $root) { $root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot) }
$hydraRoot = $env:HYDRA_ROOT
if (-not $hydraRoot) { $hydraRoot = Join-Path (Split-Path -Parent $root) 'Hydra' }

Read-HookInput
$agentSlug = $Hook.Identity
$ticketId = $Hook.TicketId

# ---------------------------------------------------------------------------
# Capability matching: strip exactly ONE prefix, then exact (server, tool).
# The gateway fragment mirrors Hydra tool_names.GATEWAY_PREFIX_FRAGMENT.
# ---------------------------------------------------------------------------
$toolNameLc = $Hook.ToolName.ToLowerInvariant()
$gatewayPrefix = '^mcp__(?:plugin_[A-Za-z0-9-]+(?:_[A-Za-z0-9-]+)*_)?hydra_gateway__'
$via = $null
$rest = ''
if ($toolNameLc -cmatch $gatewayPrefix) {
    $via = 'gateway'
    $rest = $toolNameLc.Substring($Matches[0].Length)
} elseif ($toolNameLc -cmatch '^mcp__') {
    $via = 'direct'
    $rest = $toolNameLc.Substring(5)
}

$capabilityTable = @{
    'gateway|xenia_tickets|xenia-tickets_send_response'    = 'send_response'
    'gateway|xenia_tickets|xenia-tickets_execute_approved' = 'execute_approved'
    'direct|xenia-tickets|send_response'                   = 'send_response'
    'direct|xenia_tickets|send_response'                   = 'send_response'
    'direct|xenia-tickets|execute_approved'                = 'execute_approved'
    'direct|xenia_tickets|execute_approved'                = 'execute_approved'
}

$mintToolName = $null
$split = $rest.IndexOf('__')
if ($via -and $split -gt 0) {
    $key = "$via|$($rest.Substring(0, $split))|$($rest.Substring($split + 2))"
    if ($capabilityTable.ContainsKey($key)) { $mintToolName = "xenia-tickets.$($capabilityTable[$key])" }
}
$isCapabilityTool = [bool]$mintToolName

# Keyword guard.
if (-not $isCapabilityTool -and ($toolNameLc.Contains('send_response') -or $toolNameLc.Contains('execute_approved'))) {
    emit_block 'CAPABILITY_TOOL_NOT_IN_ALLOWLIST' 'unrecognised capability tool name'
}

# Monetary pattern detection (Rule 2). $actionWord is never logged.
$monetaryPattern = '(?i)\b(refund|credit|chargeback|plan[_ -]?change|upgrade|downgrade|cancel(lation)?|terminate|delete|deletion|purge|entitlement|comp(ensate|ensation))\b'
$isMonetary = $Hook.ToolInputJson -match $monetaryPattern
$actionWord = if ($isMonetary) { $Matches[1].ToLower() } else { '' }

# Rule 1: caller allow-list.
$allowedAgents = @('iris', 'intake-router', 'soteria', 'retention-success', 'hermes', 'escalation-handoff', 'plutus', 'billing-account')
# IndexOf is ordinal; -ccontains is culture-aware and ignores e.g. U+00AD.
if ([Array]::IndexOf($allowedAgents, $agentSlug) -lt 0) {
    emit_block 'AGENT_NOT_ALLOWED' 'no verified caller identity on the allow-list'
}

# Defense in depth, matching server.py.
$responders = @('hermes', 'escalation-handoff')
$isResponder = [Array]::IndexOf($responders, $agentSlug) -ge 0
if ($isCapabilityTool -and -not $isResponder) {
    emit_block 'CAPABILITY_NOT_PERMITTED' 'this caller may not use capability tools'
}

# ---------------------------------------------------------------------------
# Rule 2: monetary / irreversible actions require Article V approval.
# ---------------------------------------------------------------------------
if ($isMonetary) {
    if (-not $isResponder) {
        emit_block 'NOT_HERMES' 'monetary action from a caller that may not carry it'
    }

    $approvalsDir = Join-Path $root 'hearth/approvals'
    $valid = $false

    if (Test-Path $approvalsDir) {
        $files = Get-ChildItem -LiteralPath $approvalsDir -Filter 'APPROVAL-*.yaml' -ErrorAction SilentlyContinue
        foreach ($f in $files) {
            $txt = Get-Content -LiteralPath $f.FullName -Raw -ErrorAction SilentlyContinue
            if (-not $txt) { continue }
            if ($txt -notmatch '(?i)status:\s*approved') { continue }
            if ($ticketId -and $txt -notmatch [regex]::Escape($ticketId)) { continue }
            if ($txt -notmatch "(?i)action:\s*[`"']?$([regex]::Escape($actionWord))") {
                if ($txt -notmatch '(?i)action:\s*[\"'']?(refund|credit|plan-change|cancellation|deletion)') { continue }
            }
            if ($txt -match '(?i)expires_at:\s*[\"'']?([0-9T:\.\-Z\+]+)') {
                try {
                    $exp = [datetime]::Parse($Matches[1], $null, [System.Globalization.DateTimeStyles]::AdjustToUniversal)
                    if ($exp -lt [datetime]::UtcNow) { continue }
                } catch { continue }
            }
            $valid = $true
            Write-Audit -Decision 'ALLOW_APPROVED'
            break
        }
    }

    if (-not $valid) { emit_block 'NO_APPROVAL' 'no valid approval artifact' }
}

# ---------------------------------------------------------------------------
# WS-AUTH Phase 2: mint + inject capability_token
# ---------------------------------------------------------------------------
if ($isCapabilityTool) {
    if (-not $ticketId) { emit_block 'NO_TICKET_ID' 'a top-level ticket_id string is required' }

    $mintScript = Join-Path $hydraRoot 'mcp_servers/xenia_tickets/mint_for_tool.py'
    if (-not (Test-Path -LiteralPath $mintScript)) { emit_block 'MINT_MISSING' 'mint script not found' }

    # Mint EXACTLY ONCE; identity reaches the mint only through its child env.
    $mint = Invoke-HookProcess -FileName 'python' `
        -Arguments @($mintScript, '--tool-name', $mintToolName, '--ticket-id', $ticketId) `
        -ChildEnv @{ CLAUDE_HOOK_AGENT_NAME = $agentSlug }
    $tokenJson = $mint.StdOut.Trim()
    if ($mint.ExitCode -ne 0 -or -not $tokenJson) { emit_block 'MINT_FAILED' 'mint returned no token' }

    $updated = Merge-CapabilityToken -ToolInputJson $Hook.ToolInputJson -TokenJson $tokenJson
    Write-Audit -Decision 'ALLOW_CAP_INJECTED'
    emit_allow_updated $updated
}

Write-Audit -Decision $(if ($isMonetary) { 'ALLOW_MONETARY_APPROVED' } else { 'ALLOW_NON_MONETARY' })
exit 0
