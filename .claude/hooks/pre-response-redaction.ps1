# =============================================================================
# pre-response-redaction.ps1 - PreToolUse hook for Xenia (Layer 3 redaction)
#
# CONTRACT
#   Triggered before any Write / xenia output_write tool call.
#
#   Input is the hook JSON on stdin (lib/hook_io). From tool_input it takes the
#   target path (file_path, else path) and the body (content, else body, else
#   new_string). The caller is the stdin agent_type, else 'unknown'.
#
#   Checks:
#     1. PII scan of the outbound body (email, phone, SSN, payment card,
#        API key/credential patterns). Unredacted PII blocks the write
#        unless the body carries the Eunomia clearance marker.
#     2. Customer-facing bodies (under hearth/output/tickets or
#        escalations) must carry the AI-disclosure marker.
#
#   Fail-closed: unparseable stdin, a tool_input that cannot be read, or any
#   internal error blocks.
#
#   Exit codes:
#     0 - allow the write to proceed
#     2 - block the write (Claude Code hard-refusal; Hydra logs as GATE_BLOCK)
#
#   Stdout  : nothing
#   Stderr  : audit line, and the refusal reason when blocking
# =============================================================================

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
# An unhandled error would exit 1, which does not block. Block instead.
trap { [Console]::Error.WriteLine('pre-response-redaction: BLOCKED: internal error'); exit 2 }

. (Join-Path $PSScriptRoot 'lib/hook_io.ps1')

function Write-AuditLine {
    param([string]$Agent, [string]$TargetPath, [string]$Decision)
    $ts = [datetime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ss.fffZ')
    [Console]::Error.WriteLine("$ts | agent=$Agent | path=$TargetPath | decision=$Decision")
}

# ---------- read the hook input (blocks on unparseable stdin) ------------------

Read-HookInput
$agentSlug = $Hook.Identity
if (-not $agentSlug) { $agentSlug = 'unknown' }

$payload = Get-HookText -ToolInputJson $Hook.ToolInputJson
if ($null -eq $payload) {
    emit_block 'BAD_TOOL_INPUT' 'the write payload in tool_input could not be read'
}
$targetPath = $payload.Path
$body = $payload.Body

if (-not $body) {
    Write-AuditLine -Agent $agentSlug -TargetPath $targetPath -Decision 'ALLOW_NO_BODY'
    exit 0
}

$normPath = $targetPath.Replace('\', '/')

# Internal working files (approvals, progress, tasks) hold operational data,
# not customer-facing bodies; PII scan still applies, disclosure does not.
$isCustomerFacing = $normPath -match '(?i)hearth/output/(tickets|escalations)/'

# ---------- Eunomia clearance marker ------------------------------------------

$hasClearance = $body -match '(?i)eunomia-cleared|clearance:\s*cleared|seal:\s*cleared'

# ---------- PII scan -----------------------------------------------------------

$piiPatterns = @{
    'EMAIL'      = '[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}'
    'SSN'        = '\b\d{3}-\d{2}-\d{4}\b'
    'CARD'       = '\b(?:\d[ -]*?){13,16}\b'
    'PHONE'      = '\b(?:\+?1[-. ]?)?\(?\d{3}\)?[-. ]\d{3}[-. ]\d{4}\b'
    'APIKEY'     = '(?i)\b(sk-[a-zA-Z0-9]{20,}|api[_-]?key\s*[:=]\s*\S{16,}|bearer\s+[a-zA-Z0-9._-]{20,})'
}

# Typed placeholders and opaque refs are the *output* of redaction; ignore them.
$findings = @()
foreach ($kind in $piiPatterns.Keys) {
    $rx = [regex]::new($piiPatterns[$kind])
    foreach ($m in $rx.Matches($body)) {
        $val = $m.Value
        if ($val -match '^\[(EMAIL|PHONE|CARD|SSN|APIKEY)\]$') { continue }
        if ($val -match '(?i)customer:[0-9a-f]{6,}') { continue }
        # Card pattern false-positive guard: require Luhn-ish density of digits
        if ($kind -eq 'CARD') {
            $digits = ($val -replace '[^\d]', '')
            if ($digits.Length -lt 13 -or $digits.Length -gt 16) { continue }
        }
        $findings += $kind
        break  # one finding per kind is enough to decide
    }
}

if ($findings.Count -gt 0 -and -not $hasClearance) {
    $refusal = @(
        "BLOCKED: outbound body contains unredacted PII ($($findings -join ', '))",
        "and carries no Eunomia clearance marker. Route the artifact through",
        "compliance-redaction (Eunomia) before writing. Constitution Article IV:",
        "redaction at every boundary; no single layer is ever trusted alone."
    ) -join ' '
    [Console]::Error.WriteLine($refusal)
    Write-AuditLine -Agent $agentSlug -TargetPath $targetPath -Decision "BLOCK_PII_$($findings -join '_')"
    exit 2
}

# ---------- AI-disclosure marker on customer-facing bodies ---------------------

if ($isCustomerFacing) {
    $hasDisclosure = $body -match '(?i)\[AI-assisted response\]|AI-assisted|automated assistant'
    if (-not $hasDisclosure) {
        $refusal = @(
            "BLOCKED: customer-facing body under hearth/output/ lacks the",
            "AI-disclosure marker '[AI-assisted response]'. Constitution",
            "Article III: AI involvement is always disclosed."
        ) -join ' '
        [Console]::Error.WriteLine($refusal)
        Write-AuditLine -Agent $agentSlug -TargetPath $targetPath -Decision 'BLOCK_NO_DISCLOSURE'
        exit 2
    }
}

Write-AuditLine -Agent $agentSlug -TargetPath $targetPath -Decision 'ALLOW'
exit 0
