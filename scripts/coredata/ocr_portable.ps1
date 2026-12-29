param(
    [Parameter(Mandatory = $true)][string]$OutputFolder
)

$ErrorActionPreference = 'Stop'
$version = '5.5.0.20241111'
$setupUrl = "https://github.com/tesseract-ocr/tesseract/releases/download/5.5.0/tesseract-ocr-w64-setup-$version.exe"
$setupSha256 = 'f3fc4236425b690c8be756f35793f77394ee004be0a6460a440c754d892f68bc'
$dataBase = 'https://github.com/tesseract-ocr/tessdata_fast/raw/4.1.0'
# The files' own identifiers in the official repository at tag 4.1.0 (git blob = SHA-1 of "blob <size>\0<content>").
$dataBlob = @{
    'eng.traineddata' = 'bbef4675053b5b468cdb477053e28b1c698ba08e'
    'ara.traineddata' = 'c8d129c67821c1592cac46836686b057ecc203dc'
}
$outputPath = [IO.Path]::GetFullPath($OutputFolder)
$scratch = Join-Path ([IO.Path]::GetTempPath()) ([Guid]::NewGuid().ToString('N'))
$installer = Join-Path $scratch 'tesseract-setup.exe'
$extracted = Join-Path $scratch 'unpacked'

try {
    New-Item -ItemType Directory -Force $scratch, $extracted | Out-Null
    Invoke-WebRequest -Uri $setupUrl -OutFile $installer
    if ((Get-FileHash -Algorithm SHA256 $installer).Hash.ToLowerInvariant() -ne $setupSha256) {
        throw 'Tesseract installer checksum did not match the pinned release.'
    }
    $sevenZip = Get-Command '7z.exe' -ErrorAction Stop
    & $sevenZip.Source x $installer "-o$extracted" -y | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Could not unpack the pinned Tesseract release.' }
    $binary = Get-ChildItem -Path $extracted -Filter 'tesseract.exe' -File -Recurse | Select-Object -First 1
    if (-not $binary) { throw 'The pinned Tesseract release did not contain its executable.' }
    if (Test-Path -LiteralPath $outputPath) { throw 'Output folder must not already exist.' }
    New-Item -ItemType Directory -Force $outputPath | Out-Null
    $needed = & python -I (Join-Path $PSScriptRoot 'ocr_closure.py') $binary.FullName
    if ($LASTEXITCODE -ne 0 -or -not $needed) { throw 'Could not read the libraries the program needs.' }
    $needed | ForEach-Object { Copy-Item -LiteralPath $_ -Destination $outputPath }
    $dataTarget = Join-Path $outputPath 'tessdata'
    New-Item -ItemType Directory -Force $dataTarget | Out-Null
    $wrong = @()
    foreach ($name in $dataBlob.Keys) {
        $target = Join-Path $dataTarget $name
        Invoke-WebRequest -Uri "$dataBase/$name" -OutFile $target
        $content = [IO.File]::ReadAllBytes($target)
        $head = [Text.Encoding]::ASCII.GetBytes("blob $($content.Length)`0")
        $actual = [Convert]::ToHexString([Security.Cryptography.SHA1]::HashData([byte[]]($head + $content))).ToLowerInvariant()
        "language file $name blob $actual sha256 $((Get-FileHash -Algorithm SHA256 $target).Hash.ToLowerInvariant())"
        if ($actual -ne $dataBlob[$name]) { $wrong += $name }
    }
    if ($wrong) { throw "Language file checksum did not match the pinned release: $($wrong -join ', ')" }
    $hashes = @{}
    Get-ChildItem -Path $outputPath -File -Recurse | ForEach-Object {
        $relative = [IO.Path]::GetRelativePath($outputPath, $_.FullName).Replace('\', '/')
        $hashes[$relative] = (Get-FileHash -Algorithm SHA256 $_.FullName).Hash.ToLowerInvariant()
    }
    @{ sha256 = $hashes } | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $outputPath 'manifest.sha256.json') -Encoding utf8
    $files = Get-ChildItem -Path $outputPath -File -Recurse
    "portable folder: $($files.Count) files, $([Math]::Round(($files | Measure-Object Length -Sum).Sum / 1MB, 1)) MB"
    $files | Sort-Object Name | ForEach-Object { "  $($_.Name) $([Math]::Round($_.Length / 1KB)) KB" }
}
finally {
    Remove-Item -LiteralPath $scratch -Recurse -Force -ErrorAction SilentlyContinue
}
