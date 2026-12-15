<#
.SYNOPSIS
    Non-elevated launcher/waiter for sql_test_fixture_admin.ps1 (E2 / F6 / G5 / Round-4 closure).
    Prompts UAC once (-Verb RunAs -WindowStyle Hidden), prints a non-elevated status line while waiting,
    handles Win32Exception 1223 (NO_ELEVATION), TIMEOUT_RUNNING (up to 30 min), and CRASHED.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('Apply', 'Undo')]
    [string]$Mode,

    [Parameter(Mandatory = $false)]
    [string]$PfxPath = '',

    [Parameter(Mandatory = $false)]
    [string]$PfxPasswordPath = '',

    [Parameter(Mandatory = $true)]
    [string]$StatePath,

    [Parameter(Mandatory = $true)]
    [string]$ResultPath,

    [Parameter(Mandatory = $true)]
    [string]$RepoRoot,

    [Parameter(Mandatory = $false)]
    [int]$ProcessTimeoutSec = 600,

    [Parameter(Mandatory = $false)]
    [int]$MaxResultWaitSec = 1800
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$AdminScript = Join-Path $PSScriptRoot 'sql_test_fixture_admin.ps1'
if (-not (Test-Path -LiteralPath $AdminScript)) {
    throw "Missing admin script: $AdminScript"
}

if (Test-Path -LiteralPath $ResultPath) {
    $ts = Get-Date -Format 'yyyyMMddHHmmss'
    $archived = "$ResultPath.old-$ts"
    Move-Item -LiteralPath $ResultPath -Destination $archived -Force
    Write-Host "Archived stale result file to $archived"
}

# Record caller Windows SID (whoami /user) so admin script detects UAC approval under a different account (DPAPI CurrentUser)
$callerSid = ''
$whoamiLine = (& whoami.exe /user /fo csv /nh 2>&1) | Select-Object -First 1
if ($LASTEXITCODE -eq 0 -and $whoamiLine -match '"[^"]+","([^"]+)"') {
    $callerSid = $Matches[1]
}

$argList = @(
    '-NoProfile',
    '-ExecutionPolicy', 'Bypass',
    '-File', "`"$AdminScript`"",
    '-Mode', "`"$Mode`"",
    '-StatePath', "`"$StatePath`"",
    '-ResultPath', "`"$ResultPath`"",
    '-RepoRoot', "`"$RepoRoot`""
)
if ($callerSid -and $Mode -eq 'Apply') {
    $argList += @('-ExpectedUserSid', "`"$callerSid`"")
}
if ($PfxPath) {
    $argList += @('-PfxPath', "`"$PfxPath`"")
}
if ($PfxPasswordPath) {
    $argList += @('-PfxPasswordPath', "`"$PfxPasswordPath`"")
}

Write-Host "Waiting for Windows admin prompt ($Mode)..."
try {
    $proc = Start-Process -FilePath 'powershell.exe' -ArgumentList $argList -Verb RunAs -WindowStyle Hidden -PassThru
}
catch [System.ComponentModel.Win32Exception] {
    if ($_.Exception.NativeErrorCode -eq 1223) {
        if ($PfxPath -and (Test-Path -LiteralPath $PfxPath)) {
            Remove-Item -LiteralPath $PfxPath -Force -ErrorAction SilentlyContinue
        }
        if ($PfxPasswordPath -and (Test-Path -LiteralPath $PfxPasswordPath)) {
            Remove-Item -LiteralPath $PfxPasswordPath -Force -ErrorAction SilentlyContinue
        }
        Write-Output '{"status":"NO_ELEVATION","reason":"User cancelled or declined UAC prompt (Win32 1223)."}'
        exit 2
    }
    throw
}

Write-Host "Admin process started (PID=$($proc.Id)); waiting for result at $ResultPath..."
$exited = $proc.WaitForExit($ProcessTimeoutSec * 1000)

if (-not $exited) {
    Write-Host "TIMEOUT_RUNNING: elevated process (PID=$($proc.Id)) still running after ${ProcessTimeoutSec}s; waiting for result file up to ${MaxResultWaitSec}s (never killing)."
    $deadline = (Get-Date).AddSeconds($MaxResultWaitSec - $ProcessTimeoutSec)
    while ((Get-Date) -lt $deadline) {
        if (Test-Path -LiteralPath $ResultPath) {
            break
        }
        Start-Sleep -Seconds 2
    }
}

if (Test-Path -LiteralPath $ResultPath) {
    $raw = Get-Content -LiteralPath $ResultPath -Raw -Encoding UTF8
    Write-Output $raw
    $parsed = $raw | ConvertFrom-Json
    if ($parsed.status -eq 'PASS') {
        exit 0
    }
    exit 1
}

$stateExists = Test-Path -LiteralPath $StatePath
Write-Output (@{
    status = if ($exited) { 'CRASHED' } else { 'TIMEOUT_RUNNING' }
    state_file_exists = $stateExists
    state_path = $StatePath
    result_path = $ResultPath
} | ConvertTo-Json -Compress)
exit 1
