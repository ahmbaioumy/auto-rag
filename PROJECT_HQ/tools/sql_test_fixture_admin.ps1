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

$entryNotes = @()
try {
    Add-Type -AssemblyName System.Security
    $defaultCore = Join-Path $PSScriptRoot 'sql_test_fixture_core.psm1'
    # Elevated => never honour the test-only core-path override. AUTORAG_FIXTURE_TEST_ASSUME_ELEVATED=1 can only make
    # this script BEHAVE AS IF elevated (more restrictive); it never grants anything.
    $isElevated = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    if ([Environment]::GetEnvironmentVariable('AUTORAG_FIXTURE_TEST_ASSUME_ELEVATED') -eq '1') { $isElevated = $true }
    $overridePath = [Environment]::GetEnvironmentVariable('AUTORAG_FIXTURE_CORE_PATH')
    $corePath = $defaultCore
    if ($overridePath) {
        if ($isElevated) {
            $entryNotes += 'AUTORAG_FIXTURE_CORE_PATH ignored (elevated)'
        }
        else {
            $corePath = $overridePath
        }
    }
    # The resolved core module must live under the script folder (full path, case-insensitive).
    $rootFull = [IO.Path]::GetFullPath($PSScriptRoot).TrimEnd('\') + '\'
    $coreFull = [IO.Path]::GetFullPath($corePath)
    if (-not $coreFull.StartsWith($rootFull, [StringComparison]::OrdinalIgnoreCase)) {
        throw "core module path is not under the script folder: $coreFull"
    }
    Import-Module -Name $coreFull -Force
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

if ($entryNotes.Count -gt 0) {
    try {
        if (Test-Path -LiteralPath $ResultPath) {
            $obj = Get-Content -LiteralPath $ResultPath -Raw -Encoding UTF8 | ConvertFrom-Json
            $obj | Add-Member -NotePropertyName notes -NotePropertyValue @($entryNotes) -Force
            [IO.File]::WriteAllText($ResultPath, ($obj | ConvertTo-Json -Depth 12), [Text.UTF8Encoding]::new($false))
        }
    }
    catch { [Console]::Error.WriteLine("NOTE_WRITE_FAILED: $($_.Exception.Message)") }
}
