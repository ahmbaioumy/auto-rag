# GitHub only (proof job): runs as a new local user WITHOUT administrator rights whose outbound network is blocked.
# It starts the copied folder with its own start file, hands the setup code to the browser side and waits until that is done.
# Same method as scripts/coredata/ocr_as_user.ps1.
param([Parameter(Mandatory = $true)][string]$Package, [Parameter(Mandatory = $true)][string]$Out)

$ErrorActionPreference = 'Continue'
$python = Join-Path $Package 'app\autorag_staging\python\python.exe'
function Set-Ready([int]$Code) { Set-Content -LiteralPath (Join-Path $Out 'ready.txt') -Value $Code; if ($Code) { exit $Code } }

$me = [Security.Principal.WindowsIdentity]::GetCurrent()
$admin = ([Security.Principal.WindowsPrincipal]$me).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
"PROOF user=$($me.Name) administrator=$admin"
if ($admin) { Set-Ready 10 }
foreach ($target in '1.1.1.1', 'github.com', 'pypi.org') {
    & $python -I -B -c "import socket,sys; socket.create_connection((sys.argv[1], 443), 10)" $target 2>$null
    "PROOF call outside from this user to ${target}: exit=$LASTEXITCODE (not 0 = blocked)"
    if ($LASTEXITCODE -eq 0) { Set-Ready 11 }
}
$env:AUTORAG_QUIET = '1'
& cmd.exe /d /c "`"$(Join-Path $Package 'Start Auto-RAG.cmd')`""
$started = $LASTEXITCODE
"PROOF start file exit=$started"
$data = Join-Path $env:LOCALAPPDATA 'AutoRAG'
if ($started -ne 0) {
    Get-Content (Join-Path $data 'app.log') -Tail 80 -ErrorAction SilentlyContinue
    Set-Ready 12
}
Copy-Item (Join-Path $data 'first_admin.token') (Join-Path $Out 'first_admin.token')
Set-Ready 0
$until = (Get-Date).AddMinutes(40)
while (-not (Test-Path (Join-Path $Out 'done.txt')) -and (Get-Date) -lt $until) { Start-Sleep -Seconds 2 }
foreach ($name in 'app.log', 'model-server.log') {
    Get-ChildItem -Path $data -Recurse -Filter $name -ErrorAction SilentlyContinue | Select-Object -First 1 |
        Copy-Item -Destination (Join-Path $Out $name)
}
& cmd.exe /d /c "`"$(Join-Path $Package 'Stop Auto-RAG.cmd')`""
"PROOF stop file exit=$LASTEXITCODE"
exit $LASTEXITCODE
