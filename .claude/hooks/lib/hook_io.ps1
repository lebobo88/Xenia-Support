# hook_io.ps1 - stdin/stdout contract for Xenia PreToolUse hooks. Dot-source it.
#
#   Read-HookInput              read all of stdin once; sets $Hook with
#                               ToolName, ToolInput (object), ToolInputJson,
#                               SessionId, HookEventName, Identity, TicketId,
#                               IsMonetary
#   Test-Approval <dir> <json>  true when the shared core finds the approvals
#   emit_block <code> <reason>  reason to stderr, exit 2
#   emit_allow_updated <json>   one stdout JSON object, exit 0
#
# Audit and log lines go to stderr only.

# The pack root whose hearth/ the hooks use: HYDRA_XENIA_ROOT, then XENIA_ROOT,
# then the checkout these scripts sit in (a plugin install's cache copy).
function Get-XeniaRoot {
    if ($env:HYDRA_XENIA_ROOT) { return $env:HYDRA_XENIA_ROOT }
    if ($env:XENIA_ROOT) { return $env:XENIA_ROOT }
    Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $PSScriptRoot))  # lib -> pack root
}

function Write-Audit {
    param([string]$Decision)
    [Console]::Error.WriteLine(
        "$(([datetime]::UtcNow).ToString('yyyy-MM-ddTHH:mm:ss.fffZ')) | decision=$Decision"
    )
}

function emit_block {
    param([string]$Code, [string]$Reason)
    [Console]::Error.WriteLine("WS-AUTH-HOOK: ${Code}: $Reason")
    Write-Audit -Decision "BLOCK_$Code"
    exit 2
}

function emit_allow_updated {
    param([string]$UpdatedInputJson)
    [Console]::Out.WriteLine('{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"allow","updatedInput":' + $UpdatedInputJson + '}}')
    exit 0
}

# Windows command-line quoting for one argument.
function ConvertTo-HookArgument {
    param([string]$Value)
    '"' + (($Value -replace '(\\*)"', '$1$1\"') -replace '(\\+)$', '$1$1') + '"'
}

# Run a child with UTF-8 bytes on stdin. Returns ExitCode and StdOut; child
# stderr is drained and never relayed.
function Invoke-HookProcess {
    param(
        [string]$FileName,
        [string[]]$Arguments,
        [byte[]]$InputBytes,
        [hashtable]$ChildEnv = @{}
    )
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $FileName
    $psi.Arguments = (@($Arguments | ForEach-Object { ConvertTo-HookArgument $_ }) -join ' ')
    $psi.UseShellExecute = $false
    $psi.RedirectStandardInput = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.StandardOutputEncoding = New-Object System.Text.UTF8Encoding($false)
    foreach ($key in $ChildEnv.Keys) { $psi.EnvironmentVariables[$key] = $ChildEnv[$key] }

    $proc = [System.Diagnostics.Process]::Start($psi)
    $outTask = $proc.StandardOutput.ReadToEndAsync()
    $errTask = $proc.StandardError.ReadToEndAsync()
    if ($InputBytes) { $proc.StandardInput.BaseStream.Write($InputBytes, 0, $InputBytes.Length) }
    $proc.StandardInput.Close()
    $proc.WaitForExit()
    [void]$errTask.Result
    [pscustomobject]@{ ExitCode = $proc.ExitCode; StdOut = $outTask.Result }
}

$HookPy = Join-Path $PSScriptRoot 'hook_io.py'
# run-hook.py names the interpreter that works on this host.
$HookPython = if ($env:XENIA_PYTHON) { $env:XENIA_PYTHON } else { 'python' }

function Read-HookInput {
    if (-not (Get-HookInput)) { emit_block 'BAD_STDIN' 'hook input is not a usable JSON object' }
}

# As Read-HookInput, but returns $false instead of blocking (fail-open hooks).
function Get-HookInput {
    $buffer = New-Object System.IO.MemoryStream
    [Console]::OpenStandardInput().CopyTo($buffer)
    $parsed = Invoke-HookProcess -FileName $HookPython -Arguments @('-I', $HookPy, 'parse') -InputBytes $buffer.ToArray()
    if ($parsed.ExitCode -ne 0) { return $false }
    $f = $parsed.StdOut.Split([char]0)
    # ConvertFrom-Json rejects keys differing only in case; ToolInput is then null.
    $inputObject = $null
    try { $inputObject = $f[4] | ConvertFrom-Json } catch { $inputObject = $null }
    $script:Hook = [pscustomobject]@{
        ToolName      = $f[0]
        SessionId     = $f[1]
        HookEventName = $f[2]
        Identity      = $f[3]
        ToolInputJson = $f[4]
        ToolInput     = $inputObject
        TicketId      = $f[5]
        IsMonetary    = $f[6] -cne '0'
    }
    $true
}

# Target path and body from tool_input, or $null when they cannot be read.
function Get-HookText {
    param([string]$ToolInputJson)
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($ToolInputJson)
    $read = Invoke-HookProcess -FileName $HookPython -Arguments @('-I', $HookPy, 'text') -InputBytes $bytes
    if ($read.ExitCode -ne 0) { return $null }
    $f = $read.StdOut.Split([char]0)
    [pscustomobject]@{ Path = $f[0]; Body = $f[1] }
}

# Approval matching lives in hook_io.py; any non-zero exit means not approved.
function Test-Approval {
    param([string]$ApprovalsDir, [string]$ToolInputJson)
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($ToolInputJson)
    $checked = Invoke-HookProcess -FileName $HookPython -Arguments @('-I', $HookPy, 'approve', $ApprovalsDir) -InputBytes $bytes
    $checked.ExitCode -eq 0
}

# Deep copy of the original tool_input with only capability_token replaced.
function Merge-CapabilityToken {
    param([string]$ToolInputJson, [string]$TokenJson)
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($ToolInputJson + [char]0 + $TokenJson)
    $merged = Invoke-HookProcess -FileName $HookPython -Arguments @('-I', $HookPy, 'merge') -InputBytes $bytes
    if ($merged.ExitCode -ne 0 -or -not $merged.StdOut) { emit_block 'MERGE_FAILED' 'could not inject the capability token' }
    $merged.StdOut
}
