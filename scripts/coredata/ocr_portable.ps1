# GitHub only: builds the program for reading scans from its official sources at fixed commits, static, without any
# picture library (the app decodes every picture itself and hands it over as PNM), so no other licence comes in.
param(
    [Parameter(Mandatory = $true)][string]$OutputFolder
)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
$leptonica = @{ url = 'https://github.com/DanBloomberg/leptonica.git'; tag = '1.85.0'; commit = '63aef18d98432b8582a1565e241f7bd2ee9cc8d9' }
$tesseract = @{ url = 'https://github.com/tesseract-ocr/tesseract.git'; tag = '5.5.0'; commit = '64eab6c457b2337dd690746a5fde5c222b40d5f8' }
$dataBase = 'https://github.com/tesseract-ocr/tessdata_fast/raw/4.1.0'
# The files' own identifiers in the official repository at tag 4.1.0 (git blob = SHA-1 of "blob <size>\0<content>").
$dataBlob = @{
    'eng.traineddata' = 'bbef4675053b5b468cdb477053e28b1c698ba08e'
    'ara.traineddata' = 'c8d129c67821c1592cac46836686b057ecc203dc'
}
$outputPath = [IO.Path]::GetFullPath($OutputFolder)
if (Test-Path -LiteralPath $outputPath) { throw 'Output folder must not already exist.' }
$scratch = Join-Path ([IO.Path]::GetTempPath()) ([Guid]::NewGuid().ToString('N'))
$prefix = Join-Path $scratch 'installed'

function Invoke-Step([string]$What, [scriptblock]$Step) {
    & $Step
    if ($LASTEXITCODE -ne 0) { throw "$What failed" }
}

function Get-Source($Source, [string]$Folder) {
    Invoke-Step "clone $($Source.url)" { git clone --quiet --depth 1 --branch $Source.tag $Source.url $Folder }
    $found = (git -C $Folder rev-parse HEAD).Trim()
    if ($found -ne $Source.commit) { throw "Source of $($Source.url) is not the pinned commit: $found" }
}

$common = @('-A', 'x64', '-DCMAKE_POLICY_VERSION_MINIMUM=3.5', '-DSW_BUILD=OFF', '-DBUILD_SHARED_LIBS=OFF',
    '-DCMAKE_POLICY_DEFAULT_CMP0091=NEW', '-DCMAKE_MSVC_RUNTIME_LIBRARY=MultiThreaded', "-DCMAKE_INSTALL_PREFIX=$prefix")

New-Item -ItemType Directory -Force $scratch | Out-Null
$leptonicaSource = Join-Path $scratch 'leptonica'
$tesseractSource = Join-Path $scratch 'tesseract'
Get-Source $leptonica $leptonicaSource
Get-Source $tesseract $tesseractSource

Invoke-Step 'configure leptonica' { cmake -S $leptonicaSource -B "$scratch\build-leptonica" @common -DBUILD_PROG=OFF -DENABLE_ZLIB=OFF -DENABLE_PNG=OFF -DENABLE_GIF=OFF -DENABLE_JPEG=OFF -DENABLE_TIFF=OFF -DENABLE_WEBP=OFF -DENABLE_OPENJPEG=OFF }
Invoke-Step 'build leptonica' { cmake --build "$scratch\build-leptonica" --config Release --target install --parallel | Select-Object -Last 5 }
$leptonicaConfig = (Get-ChildItem -Path $prefix -Recurse -Filter 'LeptonicaConfig.cmake' | Select-Object -First 1).DirectoryName
Invoke-Step 'configure tesseract' { cmake -S $tesseractSource -B "$scratch\build-tesseract" @common "-DLeptonica_DIR=$leptonicaConfig" -DBUILD_TRAINING_TOOLS=OFF -DDISABLE_TIFF=ON -DDISABLE_ARCHIVE=ON -DDISABLE_CURL=ON -DOPENMP_BUILD=OFF -DGRAPHICS_DISABLED=ON -DINSTALL_CONFIGS=OFF }
Invoke-Step 'build tesseract' { cmake --build "$scratch\build-tesseract" --config Release --target install --parallel | Select-Object -Last 5 }

New-Item -ItemType Directory -Force $outputPath, (Join-Path $outputPath 'tessdata'), (Join-Path $outputPath 'licences') | Out-Null
Copy-Item -LiteralPath (Join-Path $prefix 'bin\tesseract.exe') -Destination $outputPath
Copy-Item -LiteralPath (Join-Path $tesseractSource 'LICENSE') -Destination (Join-Path $outputPath 'licences\tesseract.LICENSE.txt')
Copy-Item -LiteralPath (Join-Path $leptonicaSource 'leptonica-license.txt') -Destination (Join-Path $outputPath 'licences\leptonica.LICENSE.txt')
$wrong = @()
foreach ($name in $dataBlob.Keys) {
    $target = Join-Path $outputPath "tessdata\$name"
    Invoke-WebRequest -Uri "$dataBase/$name" -OutFile $target
    $content = [IO.File]::ReadAllBytes($target)
    $head = [Text.Encoding]::ASCII.GetBytes("blob $($content.Length)`0")
    $actual = [Convert]::ToHexString([Security.Cryptography.SHA1]::HashData([byte[]]($head + $content))).ToLowerInvariant()
    if ($actual -ne $dataBlob[$name]) { $wrong += "$name $actual" }
}
if ($wrong) { throw "Language file checksum did not match the pinned release: $($wrong -join ', ')" }

# every file with its licence and SHA-256; refuses a file nobody named
Invoke-Step 'licence list' { python -I (Join-Path $PSScriptRoot 'ocr_closure.py') write $outputPath }
$hashes = @{}
Get-ChildItem -Path $outputPath -File -Recurse | ForEach-Object {
    $relative = [IO.Path]::GetRelativePath($outputPath, $_.FullName).Replace('\', '/')
    $hashes[$relative] = (Get-FileHash -Algorithm SHA256 $_.FullName).Hash.ToLowerInvariant()
}
@{ sha256 = $hashes } | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $outputPath 'manifest.sha256.json') -Encoding utf8
$files = Get-ChildItem -Path $outputPath -File -Recurse
"portable folder: $($files.Count) files, $([Math]::Round(($files | Measure-Object Length -Sum).Sum / 1MB, 1)) MB"
Get-Content -LiteralPath (Join-Path $outputPath 'licences\files.json')
