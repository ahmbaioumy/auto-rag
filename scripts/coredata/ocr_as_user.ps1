# GitHub only: runs as a new local user without administrator rights whose outbound network is blocked.
param([Parameter(Mandatory = $true)][string]$Root, [Parameter(Mandatory = $true)][string]$Python)

$ErrorActionPreference = 'Continue'
$env:TEMP = $env:TMP = Join-Path $Root 'out\tmp'
$env:PYTHONPATH = $Root
$env:PYTHONUTF8 = '1'
New-Item -ItemType Directory -Force $env:TEMP | Out-Null
Set-Location $Root
$me = [Security.Principal.WindowsIdentity]::GetCurrent()
$admin = ([Security.Principal.WindowsPrincipal]$me).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
"PROOF user=$($me.Name) administrator=$admin"
if ($admin) { exit 10 }
& $Python -c "import socket; socket.create_connection(('github.com', 443), 10)" 2>$null
"PROOF network connection from this user: exit=$LASTEXITCODE (not 0 = blocked)"
if ($LASTEXITCODE -eq 0) { exit 11 }
& $Python -m pytest -q -rs -p no:cacheprovider autorag/tests/test_ocr_reader.py autorag/tests/test_file_package_adapter.py autorag/tests/test_reader_registry.py autorag/tests/test_pdf_source.py autorag/tests/test_sources_page.py autorag/tests/test_build_layer.py autorag/tests/test_config.py autorag/tests/test_scan_build.py autorag/tests/test_build_review_pages.py autorag/tests/test_build_review_service.py autorag/tests/test_literal_scan.py
$tests = $LASTEXITCODE
"PROOF tests exit=$tests"
& $Python -u scripts/coredata/ocr_compare.py out
$compare = $LASTEXITCODE
"PROOF ocr_compare exit=$compare"
& $Python -u scripts/coredata/ocr_numbers.py out
$measure = $LASTEXITCODE
"PROOF ocr_numbers exit=$measure"
if ($tests -or $compare -or $measure) { exit 1 }
exit 0
