$ErrorActionPreference = 'Stop'
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$asset = Join-Path $repoRoot 'autorag\ui\static\htmx.min.js'
$uri = 'https://cdn.jsdelivr.net/npm/htmx.org@2.0.11/dist/htmx.min.js'
$expectedSha384 = '2OatzQy1H+Zd/IIrjr1TcuDGqLXeHhbooAyJY1KdQMKnr4LZ22k31GBLdYKHmVjg'
Invoke-WebRequest -Uri $uri -OutFile $asset
$hash = Get-FileHash -LiteralPath $asset -Algorithm SHA384
$actualSha384 = [Convert]::ToBase64String([Convert]::FromHexString($hash.Hash))
if ($actualSha384 -cne $expectedSha384) {
    Remove-Item -LiteralPath $asset
    throw 'The htmx asset did not match its pinned SHA-384 hash.'
}
