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
$proc = $null
$startError = $null
try {
    $proc = Start-Process -FilePath $plan.PowerShellExe -ArgumentList $plan.ArgList -Verb RunAs -WindowStyle Hidden -PassThru
}
catch {
    $startError = $_.Exception
}

if ($null -ne $startError) {
    $outcome = Resolve-FixtureRunOutcome -StartException $startError -Cleanup { Remove-TempSecretFiles }
    Write-Output $outcome.Output
    exit $outcome.ExitCode
}

Write-Host "Admin process started (PID=$($proc.Id)); waiting for result at $ResultPath..."
$outcome = Resolve-FixtureRunOutcome `
    -WaitForExit { param([int]$Ms) $proc.WaitForExit($Ms) } `
    -TestResultExists { Test-Path -LiteralPath $ResultPath } `
    -ReadResult { Get-Content -LiteralPath $ResultPath -Raw -Encoding UTF8 } `
    -TestStateExists { Test-Path -LiteralPath $StatePath } `
    -Cleanup { Remove-TempSecretFiles } `
    -ProcessId $proc.Id -ProcessTimeoutSec $ProcessTimeoutSec -MaxResultWaitSec $MaxResultWaitSec `
    -StatePath $StatePath -ResultPath $ResultPath
Write-Output $outcome.Output
exit $outcome.ExitCode
