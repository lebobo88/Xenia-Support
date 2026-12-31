# =============================================================================
# post-output-sla-stamp.ps1 - PostToolUse hook for Xenia (telemetry single-writer)
#
# CONTRACT
#   Triggered after any successful Write / xenia output_write tool call that
#   targets hearth/output/**. Appends ONE event line to
#   hearth/progress/events.jsonl. This hook is the ONLY writer of
#   events.jsonl (single-writer rule; TheEights watcher tails this file).
#
#   Input is the hook JSON on stdin (lib/hook_io): the path and body come from
#   tool_input, the agent from agent_type (else 'unknown'). XENIA_ROOT selects
#   the pack root (default: script-relative).
#
#   Event schema (consumed by TheEights xenia-bridge; keep stable):
#     event_id   - monotonic, unique: x-<utc-ticks>-<4 random hex>
#     ts         - ISO-8601 UTC
#     kind       - xenia.ticket_created | xenia.ticket_resolved |
#                  xenia.escalated | xenia.voc_report | xenia.output_written
#     agent      - calling agent slug
#     phase      - tickets | escalations | voc | quality | kb-gaps | other
#     ticket_id  - parsed from path when present, else null
#     path       - pack-relative output path
#     sla_state  - ok | warn | breach | n/a (best-effort from body markers)
#     tokens     - {in:<int>,out:<int>} | null
#     cost_usd   - <number> | null
#     model_tier - opus | sonnet | haiku | null
#   The hook input provides no token, cost or tier data, so the last three are
#   always present and null.
#
#   Exit codes: always 0 (non-blocking telemetry; failures degrade silently
#   to stderr so a telemetry outage can never block customer work).
#   Stdout: nothing. Stderr: audit and warning lines.
# =============================================================================

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

try {
    . (Join-Path $PSScriptRoot 'lib/hook_io.ps1')

    if (-not (Get-HookInput)) {
        [Console]::Error.WriteLine('post-output-sla-stamp WARNING (non-blocking): hook input is not a usable JSON object')
        exit 0
    }

    # ---------- resolve root ---------------------------------------------------
    $root = $env:XENIA_ROOT
    if (-not $root) {
        $root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)  # .claude/hooks -> pack root
    }

    # ---------- resolve agent + payload ----------------------------------------
    $agentSlug = $Hook.Identity
    if (-not $agentSlug) { $agentSlug = 'unknown' }

    $payload = Get-HookText -ToolInputJson $Hook.ToolInputJson
    if ($null -eq $payload) {
        [Console]::Error.WriteLine('post-output-sla-stamp WARNING (non-blocking): tool_input could not be read')
        exit 0
    }
    $body = $payload.Body
    $normPath = $payload.Path.Replace('\', '/')

    # Only stamp writes under hearth/output/ (the deliverable tree).
    if ($normPath -notmatch '(?i)hearth/output/.*') { exit 0 }
    # Pack-relative from here on: parent directories must not reach any field.
    $normPath = $Matches[0]

    # ---------- derive fields ---------------------------------------------------
    $phase = 'other'
    if ($normPath -match '(?i)hearth/output/(tickets|escalations|voc|quality|kb-gaps)/') {
        $phase = $Matches[1].ToLower()
    }

    $ticketId = $null
    # Prefer the body's explicit ticket_id field; fall back to the path.
    if ($body -match '(?i)ticket_id:\s*([A-Za-z0-9_-]+)') { $ticketId = $Matches[1] }
    elseif ($normPath -match '(?i)(TICKET[-_][A-Za-z0-9]+(?:-\d{1,4})?|[A-Z]{2,5}-\d{2,8})') { $ticketId = $Matches[1] }

    $kind = 'xenia.output_written'
    switch ($phase) {
        'escalations' { $kind = 'xenia.escalated' }
        'voc'         { $kind = 'xenia.voc_report' }
        'tickets'     {
            if ($body -match '(?i)terminal_state:\s*RESOLVED') { $kind = 'xenia.ticket_resolved' }
            elseif ($body -match '(?i)terminal_state:\s*ESCALATED_TO_HUMAN') { $kind = 'xenia.escalated' }
            else { $kind = 'xenia.ticket_created' }
        }
    }

    $slaState = 'n/a'
    if ($body -match '(?i)sla[_-]?state:\s*(ok|warn|breach)') { $slaState = $Matches[1].ToLower() }
    elseif ($body -match '(?i)breached:\s*true') { $slaState = 'breach' }

    $severity = 'unknown'
    if ($body -match '(?i)priority:\s*(P[1-4])') { $severity = $Matches[1].ToUpper() }

    $category = 'general'
    if ($body -match '(?i)intent:\s*([a-z-]+)') { $category = $Matches[1].ToLower() }

    # Opaque customer ref (constitution Article IV: hash only, never raw identity)
    $customerRef = $null
    if ($body -match '(?i)customer:([0-9a-f]{6,})') { $customerRef = "customer:$($Matches[1].ToLower())" }

    # Outcome tagging (Soteria's delight convention rides the event too)
    $outcome = $null
    if ($body -match '(?i)outcome:\s*delight') { $outcome = 'delight' }
    elseif ($body -match '(?i)terminal_state:\s*RESOLVED') { $outcome = 'resolved' }

    # ---------- build + append event (single line, atomic append) ----------------
    $rand = -join ((48..57) + (97..102) | Get-Random -Count 4 | ForEach-Object { [char]$_ })
    $evt = [ordered]@{
        event_id     = "x-$([datetime]::UtcNow.Ticks)-$rand"
        ts           = [datetime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ss.fffZ')
        kind         = $kind
        agent        = $agentSlug
        phase        = $phase
        ticket_id    = $ticketId
        severity     = $severity
        category     = $category
        customer_ref = $customerRef
        outcome      = $outcome
        path         = $normPath
        sla_state    = $slaState
        tokens       = $null
        cost_usd     = $null
        model_tier   = $null
    }

    $progressDir = Join-Path $root 'hearth/progress'
    if (-not (Test-Path $progressDir)) { New-Item -ItemType Directory -Force $progressDir | Out-Null }
    $eventsFile = Join-Path $progressDir 'events.jsonl'

    $line = ($evt | ConvertTo-Json -Compress -Depth 4)
    # BOM-less UTF-8 append (Windows PowerShell 5.1's Add-Content -Encoding utf8
    # writes a BOM on file creation, which breaks JSON.parse on the first line
    # for the TheEights watcher). AppendAllText with explicit no-BOM encoding.
    [System.IO.File]::AppendAllText($eventsFile, $line + "`n", (New-Object System.Text.UTF8Encoding($false)))

    [Console]::Error.WriteLine("$($evt.ts) | agent=$agentSlug | event=$($evt.event_id) | kind=$kind | stamped")
} catch {
    [Console]::Error.WriteLine("post-output-sla-stamp WARNING (non-blocking): $_")
}

exit 0
