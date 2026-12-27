# GitHub runner only: SQL Server Express with a server certificate, TCP on the port given, SQL sign-in allowed.
# Never run on a person's PC (it installs and changes a server).
param([Parameter(Mandatory = $true)][int]$Port)
$ErrorActionPreference = "Stop"
if (-not $env:GITHUB_ACTIONS) { throw "GitHub runner only" }

choco install sql-server-express -y --no-progress
if ($LASTEXITCODE -ne 0) {  # seen once: the installer failed on one of three runners. Say why, then once more.
    Get-ChildItem "C:\Program Files\Microsoft SQL Server\160\Setup Bootstrap\Log\Summary.txt" -ErrorAction SilentlyContinue |
        Get-Content -TotalCount 60
    choco install sql-server-express -y --no-progress --force
    if ($LASTEXITCODE -ne 0) { throw "SQL Server Express install failed" }
}

$id = (Get-ItemProperty "HKLM:\SOFTWARE\Microsoft\Microsoft SQL Server\Instance Names\SQL").SQLEXPRESS
if (-not $id) { throw "instance SQLEXPRESS not found" }
$root = "HKLM:\SOFTWARE\Microsoft\Microsoft SQL Server\$id\MSSQLServer"

$pki = Join-Path $env:RUNNER_TEMP "sqlpki"
python scripts/sqlserver/sqlsrv.py pki $pki
if ($LASTEXITCODE -ne 0) { throw "certificate failed" }
$secure = ConvertTo-SecureString (Get-Content (Join-Path $pki "pfx.pass") -Raw) -AsPlainText -Force
$cert = Import-PfxCertificate -FilePath (Join-Path $pki "server.pfx") -CertStoreLocation Cert:\LocalMachine\My -Password $secure
Import-Certificate -FilePath (Join-Path $pki "ca.pem") -CertStoreLocation Cert:\LocalMachine\Root | Out-Null

Set-ItemProperty "$root\SuperSocketNetLib" -Name Certificate -Value $cert.Thumbprint.ToLower()
Set-ItemProperty "$root\SuperSocketNetLib\Tcp" -Name Enabled -Value 1
Set-ItemProperty "$root\SuperSocketNetLib\Tcp\IPAll" -Name TcpPort -Value "$Port"
Set-ItemProperty "$root\SuperSocketNetLib\Tcp\IPAll" -Name TcpDynamicPorts -Value ""
Set-ItemProperty $root -Name LoginMode -Value 2

$service = 'MSSQL$SQLEXPRESS'
sc.exe config $service obj= LocalSystem
if ($LASTEXITCODE -ne 0) { throw "service account change failed" }
Restart-Service $service -Force
(Get-Service $service).WaitForStatus("Running", "00:02:00")
"CORECHECK_SQL_CA=$(Join-Path $pki 'ca.pem')" | Add-Content $env:GITHUB_ENV
"CORECHECK_SQL_PORT=$Port" | Add-Content $env:GITHUB_ENV
