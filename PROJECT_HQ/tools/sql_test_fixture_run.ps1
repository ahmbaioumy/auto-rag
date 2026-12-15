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

Import-Module -Name (Join-Path $PSScriptRoot 'sql_test_fixture_core.psm1') -Force

function Remove-TempSecretFiles {
    foreach ($f in @($PfxPath, $PfxPasswordPath)) {
        if ($f -and (Test-Path -LiteralPath $f)) {
            Remove-Item -LiteralPath $f -Force -ErrorAction SilentlyContinue
        }
    }
}

# Pre-launch part (testable without RunAs): caller SID via .NET (never a bare whoami.exe) + absolute powershell.exe path. Fails CLOSED.
try {
    $plan = Get-FixtureLaunchPlan -Mode $Mode -AdminScript $AdminScript -StatePath $StatePath -ResultPath $ResultPath `
        -RepoRoot $RepoRoot -PfxPath $PfxPath -PfxPasswordPath $PfxPasswordPath
}
catch {
    Remove-TempSecretFiles
    Write-Output (@{ status = 'PRECHECK_FAILED'; changed = $false; error = $_.Exception.Message } | ConvertTo-Json -Compress)
    exit 1
}

if (Test-Path -LiteralPath $ResultPath) {
    $ts = Get-Date -Format 'yyyyMMddHHmmss'
    $archived = "$ResultPath.old-$ts"
    Move-Item -LiteralPath $ResultPath -Destination $archived -Force
    Write-Host "Archived stale result file to $archived"
}

Write-Host "Waiting for Windows admin prompt ($Mode)..."
try {
    $proc = Start-Process -FilePath $plan.PowerShellExe -ArgumentList $plan.ArgList -Verb RunAs -WindowStyle Hidden -PassThru
}
catch [System.ComponentModel.Win32Exception] {
    if ($_.Exception.NativeErrorCode -eq 1223) {
        Remove-TempSecretFiles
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
