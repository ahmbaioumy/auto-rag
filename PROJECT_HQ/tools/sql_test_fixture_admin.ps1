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

Add-Type -AssemblyName System.Security
Import-Module -Name (Join-Path $PSScriptRoot 'sql_test_fixture_core.psm1') -Force

Invoke-SqlTestFixtureAdmin `
    -Mode $Mode `
    -PfxPath $PfxPath `
    -PfxPasswordPath $PfxPasswordPath `
    -StatePath $StatePath `
    -ResultPath $ResultPath `
    -RepoRoot $RepoRoot `
    -ExpectedUserSid $ExpectedUserSid `
    -Ops (New-RealSqlFixtureOps)
