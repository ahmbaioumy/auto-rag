<#
.SYNOPSIS
    WO-G1-SQL D4/E1-E4/F2/F4/F6/G5 dev-PC SQLEXPRESS test-fixture admin entry point (Apply / Undo).
    Thin wrapper invoking sql_test_fixture_core.psm1 with the real HKLM/service/cert-store ops.
    Never takes a plaintext password parameter.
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
    [string]$ExpectedUserSid = ''
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

try {
    Add-Type -AssemblyName System.Security
    # Test-only override (AUTORAG_FIXTURE_CORE_PATH); unset in real use -> default module next to this script.
    $overridePath = [Environment]::GetEnvironmentVariable('AUTORAG_FIXTURE_CORE_PATH')
    $corePath = if ($overridePath) { $overridePath } else { Join-Path $PSScriptRoot 'sql_test_fixture_core.psm1' }
    Import-Module -Name $corePath -Force
}
catch {
    # Entry-point failure before the core module is usable: inline writer (no module needed) + temp secret cleanup.
    $entryError = $_.Exception.Message
    try {
        $parent = Split-Path -Parent $ResultPath
        if ($parent -and -not (Test-Path -LiteralPath $parent)) {
            New-Item -ItemType Directory -Path $parent -Force | Out-Null
        }
        $json = @{ status = 'PRECHECK_FAILED'; mode = $Mode; error = "Entry point failed before the fixture core loaded: $entryError"; changed = $false } | ConvertTo-Json -Compress
        $tmp = "$ResultPath.tmp"
        [IO.File]::WriteAllText($tmp, $json, [Text.UTF8Encoding]::new($false))
        Move-Item -LiteralPath $tmp -Destination $ResultPath -Force
    }
    catch {
        [Console]::Error.WriteLine("RESULT_WRITE_FAILED: $($_.Exception.Message)")
    }
    if ($Mode -eq 'Apply') {
        foreach ($f in @($PfxPath, $PfxPasswordPath)) {
            if ($f -and (Test-Path -LiteralPath $f)) {
                Remove-Item -LiteralPath $f -Force -ErrorAction SilentlyContinue
            }
        }
    }
    exit 1
}

Invoke-SqlTestFixtureAdmin `
    -Mode $Mode `
    -PfxPath $PfxPath `
    -PfxPasswordPath $PfxPasswordPath `
    -StatePath $StatePath `
    -ResultPath $ResultPath `
    -RepoRoot $RepoRoot `
    -ExpectedUserSid $ExpectedUserSid `
    -Ops (New-RealSqlFixtureOps)
