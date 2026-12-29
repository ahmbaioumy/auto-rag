param(
    [Parameter(Mandatory = $true)][string]$OutputFolder
)

$ErrorActionPreference = 'Stop'
$version = '5.5.0.20241111'
$setupUrl = "https://github.com/tesseract-ocr/tesseract/releases/download/5.5.0/tesseract-ocr-w64-setup-$version.exe"
$setupSha256 = 'f3fc4236425b690c8be756f35793f77394ee004be0a6460a440c754d892f68bc'
$dataUrl = 'https://github.com/tesseract-ocr/tessdata_fast/archive/refs/tags/4.1.0.tar.gz'
$dataSha256 = 'd0e3bb6f3b4e75748680524a1d116f2bfb145618f8ceed55b279d15098a530f9'
$outputPath = [IO.Path]::GetFullPath($OutputFolder)
$scratch = Join-Path ([IO.Path]::GetTempPath()) ([Guid]::NewGuid().ToString('N'))
$installer = Join-Path $scratch 'tesseract-setup.exe'
$dataArchive = Join-Path $scratch 'tessdata-fast.tar.gz'
$extracted = Join-Path $scratch 'unpacked'

try {
    New-Item -ItemType Directory -Force $scratch, $extracted | Out-Null
    Invoke-WebRequest -Uri $setupUrl -OutFile $installer
    if ((Get-FileHash -Algorithm SHA256 $installer).Hash.ToLowerInvariant() -ne $setupSha256) {
        throw 'Tesseract installer checksum did not match the pinned release.'
    }
    Invoke-WebRequest -Uri $dataUrl -OutFile $dataArchive
    if ((Get-FileHash -Algorithm SHA256 $dataArchive).Hash.ToLowerInvariant() -ne $dataSha256) {
        throw 'tessdata_fast archive checksum did not match the pinned release.'
    }
    $sevenZip = Get-Command '7z.exe' -ErrorAction Stop
    & $sevenZip.Source x $installer "-o$extracted" -y | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Could not unpack the pinned Tesseract release.' }
    $binary = Get-ChildItem -Path $extracted -Filter 'tesseract.exe' -File -Recurse | Select-Object -First 1
    if (-not $binary) { throw 'The pinned Tesseract release did not contain its executable.' }
    if (Test-Path -LiteralPath $outputPath) { throw 'Output folder must not already exist.' }
    New-Item -ItemType Directory -Force $outputPath | Out-Null
    Get-ChildItem -LiteralPath $binary.Directory.FullName -File | Copy-Item -Destination $outputPath -Force
    Get-ChildItem -LiteralPath $binary.Directory.FullName -Directory | Where-Object Name -ne 'tessdata' |
        Copy-Item -Destination $outputPath -Recurse -Force
    $dataExtracted = Join-Path $scratch 'tessdata-fast'
    New-Item -ItemType Directory -Force $dataExtracted | Out-Null
    tar -xzf $dataArchive -C $dataExtracted --wildcards '*/eng.traineddata' '*/ara.traineddata'
    if ($LASTEXITCODE -ne 0) { throw 'Could not unpack the pinned language data.' }
    $dataSource = Get-ChildItem -Path $dataExtracted -Directory | Select-Object -First 1
    $dataTarget = Join-Path $outputPath 'tessdata'
    New-Item -ItemType Directory -Force $dataTarget | Out-Null
    Copy-Item (Join-Path $dataSource.FullName 'eng.traineddata'), (Join-Path $dataSource.FullName 'ara.traineddata') -Destination $dataTarget
    $hashes = @{}
    Get-ChildItem -Path $outputPath -File -Recurse | ForEach-Object {
        $relative = [IO.Path]::GetRelativePath($outputPath, $_.FullName).Replace('\', '/')
        $hashes[$relative] = (Get-FileHash -Algorithm SHA256 $_.FullName).Hash.ToLowerInvariant()
    }
    @{ sha256 = $hashes } | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $outputPath 'manifest.sha256.json') -Encoding utf8
}
finally {
    Remove-Item -LiteralPath $scratch -Recurse -Force -ErrorAction SilentlyContinue
}
