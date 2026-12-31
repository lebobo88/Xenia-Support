# =============================================================================
# pre-dispatch-budget.ps1 - PreToolUse hook for Xenia (dispatch-budget counter)
#
# CONTRACT
#   Triggered before any Task / Agent tool call (subagent dispatch).
#   Implements a runtime per-run dispatch counter as defense-in-depth against
#   spin loops (Layer 3 - backs the constitution + Stop-hook layers).
#
#   Input is the hook JSON on stdin (lib/hook_io).
#     run_id  = session_id, sanitised for use in a filename; if the input has
#               none, a per-day fallback derived from the UTC date
#     command = 'unknown': the hook input has no documented command field, so
#               the ceiling is the default, 8
#   XENIA_ROOT selects the pack root (default: script-relative).
#
#   Counter file:
#     hearth/progress/.budget-<run_id>.json
#     Schema: { "run_id": str, "command": str, "ceiling": int,
#               "count": int, "terminal": bool, "last_ts": ISO-8601 }
#
#   Absorbing-terminal-state rule:
#     If the counter file carries "terminal": true, further dispatches for
#     that run_id are blocked regardless of count vs ceiling.
#
#   Fail-open contract (defense-in-depth, not a hard gate):
#     Any internal error (unparseable stdin, I/O failure, unwritable dir, etc.)
#     is logged to stderr and the hook exits 0 (allow). A counter outage must
#     never block legitimate support work - it only removes the mechanical
#     backstop, leaving the constitution + Stop-hook layers in place.
#
#   Exit codes:
#     0 - allow dispatch (or fail-open on internal error)
#     2 - block dispatch: budget ceiling exceeded or run is in terminal state
#
#   Stdout  : nothing
#   Stderr  : audit line; block reason when exit 2; warning on internal error
#   Idempotent: no (each allowed call increments the counter)
# =============================================================================

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Get-ISOTimestamp {
    [datetime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ss.fffZ')
}

function Write-AuditLine {
    param([string]$RunId, [string]$Command, [string]$Decision)
    [Console]::Error.WriteLine("$(Get-ISOTimestamp) | run_id=$RunId | command=$Command | decision=$Decision")
}

# ---------- fail-open wrapper --------------------------------------------------

try {

    . (Join-Path $PSScriptRoot 'lib/hook_io.ps1')

    if (-not (Get-HookInput)) {
        [Console]::Error.WriteLine('pre-dispatch-budget WARNING (fail-open): hook input is not a usable JSON object')
        exit 0
    }

    # ---------- resolve root -------------------------------------------------------

    $root = $env:XENIA_ROOT
    if (-not $root) {
        $root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
    }

    # ---------- resolve run_id ----------------------------------------------------

    # Only filename-safe characters; everything else becomes an underscore.
    $runId = $Hook.SessionId -replace '[^a-zA-Z0-9._-]', '_'
    if (-not $runId) {
        # Per-day fallback: one shared budget token per UTC date.
        $runId = 'fallback-' + [datetime]::UtcNow.ToString('yyyy-MM-dd')
    }

    $command = 'unknown'
    $ceiling = 8

    # ---------- locate / create counter file --------------------------------------

    $progressDir = Join-Path $root 'hearth/progress'
    if (-not (Test-Path $progressDir)) {
        New-Item -ItemType Directory -Force -Path $progressDir | Out-Null
    }

    $budgetFile = Join-Path $progressDir ".budget-$runId.json"

    # ---------- read current state ------------------------------------------------

    $state = $null
    if (Test-Path $budgetFile) {
        try {
            $raw = [System.IO.File]::ReadAllText($budgetFile, (New-Object System.Text.UTF8Encoding($false)))
            $state = $raw | ConvertFrom-Json -ErrorAction Stop
        } catch {
            # Corrupt counter file - treat as fresh start (fail-open on read error).
            [Console]::Error.WriteLine("pre-dispatch-budget WARNING: could not parse $budgetFile (treating as fresh) -- $_")
            $state = $null
        }
    }

    if ($null -eq $state) {
        $state = [PSCustomObject]@{
            run_id   = $runId
            command  = $command
            ceiling  = $ceiling
            count    = 0
            terminal = $false
            last_ts  = $null
        }
    }

    # ---------- absorbing-terminal-state check ------------------------------------

    $isTerminal = $false
    if ($state.PSObject.Properties.Name -contains 'terminal') {
        # ConvertFrom-Json gives us a bool or a string depending on PS version.
        $tv = $state.terminal
        if ($tv -is [bool]) { $isTerminal = $tv }
        elseif ($tv -is [string]) { $isTerminal = ($tv -eq 'true') }
    }

    if ($isTerminal) {
        $reason = @(
            "BLOCKED: run '$runId' is in an absorbing terminal state.",
            "No further subagent dispatches are permitted for this run.",
            "New information = new ticket (FOLLOW_UP_TICKET). See constitution Article VIII."
        ) -join ' '
        [Console]::Error.WriteLine($reason)
        Write-AuditLine -RunId $runId -Command $command -Decision "BLOCK_TERMINAL(count=$($state.count),ceiling=$ceiling)"
        exit 2
    }

    # ---------- ceiling check (pre-increment) -------------------------------------
    #
    # We check BEFORE incrementing so the Nth allowed dispatch increments to N and
    # the (N+1)th is blocked. Ceiling of 8 means dispatches 1..8 are allowed and
    # dispatch 9 is blocked.

    $currentCount = 0
    if ($state.PSObject.Properties.Name -contains 'count') {
        $cv = $state.count
        if ($cv -is [int] -or $cv -is [long] -or $cv -is [double]) {
            $currentCount = [int]$cv
        }
    }

    if ($currentCount -ge $ceiling) {
        $reason = @(
            "BLOCKED: dispatch budget ceiling $ceiling reached for run '$runId'",
            "(command: $command). Escalate to a human; do not spin.",
            "Constitution Article VIII: subagent dispatch budget exhausted ->",
            "terminal state ESCALATED_TO_HUMAN."
        ) -join ' '
        [Console]::Error.WriteLine($reason)
        Write-AuditLine -RunId $runId -Command $command -Decision "BLOCK_CEILING(count=$currentCount,ceiling=$ceiling)"
        exit 2
    }

    # ---------- increment and persist ---------------------------------------------

    $newCount = $currentCount + 1
    $newState = [ordered]@{
        run_id   = $runId
        command  = $command
        ceiling  = $ceiling
        count    = $newCount
        terminal = $false
        last_ts  = (Get-ISOTimestamp)
    }

    $json = $newState | ConvertTo-Json -Compress -Depth 3
    $encoding = New-Object System.Text.UTF8Encoding($false)

    # Atomic-ish write: write to a temp file then move into place.
    # This prevents a half-written counter from being read as corrupt.
    $tmpFile = $budgetFile + '.tmp'
    try {
        [System.IO.File]::WriteAllText($tmpFile, $json + "`n", $encoding)
        Move-Item -LiteralPath $tmpFile -Destination $budgetFile -Force
    } catch {
        # If atomic swap fails try direct write (e.g. cross-volume temp on some configs).
        try {
            [System.IO.File]::WriteAllText($budgetFile, $json + "`n", $encoding)
        } catch {
            # Persist failure: fail-open (budget outage must never block support work).
            [Console]::Error.WriteLine("pre-dispatch-budget WARNING: could not persist counter to $budgetFile -- $_")
        }
        # Clean up temp if it lingers.
        if (Test-Path $tmpFile) { Remove-Item -LiteralPath $tmpFile -Force -ErrorAction SilentlyContinue }
    }

    # ---------- allow --------------------------------------------------------------

    Write-AuditLine -RunId $runId -Command $command -Decision "ALLOW(count=$newCount/$ceiling)"
    exit 0

} catch {
    # Outermost fail-open catch: any unhandled internal error -> allow + warn.
    [Console]::Error.WriteLine("pre-dispatch-budget WARNING (fail-open): internal error -- $_")
    exit 0
}
