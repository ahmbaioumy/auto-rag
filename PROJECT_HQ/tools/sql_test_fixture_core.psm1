<#
.SYNOPSIS
    WO-G1-SQL injectable core module for sql_test_fixture_admin.ps1 (S2 fix2).
    All OS interactions (registry hive/base, service, cert store, certutil -v / icacls,
    event log + ERRORLOG, port/excluded-range, DPAPI, user SID) run through one injectable
    $Ops hashtable so behavior tests execute the exact same code path against a scratch HKCU root.
#>

Set-StrictMode -Version Latest

Add-Type -AssemblyName System.Security
. (Join-Path $PSScriptRoot 'sql_test_fixture_reglib.ps1')

$script:ServiceName = 'MSSQL$SQLEXPRESS'
$script:ServiceAccount = 'NT Service\MSSQL$SQLEXPRESS'
$script:TargetPort = 14330
$script:TargetIp = '127.0.0.1'
$script:CspProvider = 'Microsoft Enhanced RSA and AES Cryptographic Provider'
$script:DefaultBaseSqlKey = 'SOFTWARE\Microsoft\Microsoft SQL Server\MSSQL16.SQLEXPRESS\MSSQLServer'
$script:DefaultMachineKeysDir = Join-Path $env:ProgramData 'Microsoft\Crypto\RSA\MachineKeys'
# Absolute native tool paths: a bare name can resolve to another tool earlier on PATH (e.g. Git's whoami.exe).
$script:System32Dir = Join-Path $env:SystemRoot 'System32'
$script:CertutilExe = Join-Path $script:System32Dir 'certutil.exe'
$script:IcaclsExe = Join-Path $script:System32Dir 'icacls.exe'
$script:NetshExe = Join-Path $script:System32Dir 'netsh.exe'
$script:WindowsPowerShellExe = Join-Path $script:System32Dir 'WindowsPowerShell\v1.0\powershell.exe'

function Invoke-NativeCommand {
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [Parameter(Mandatory = $true)][string[]]$Arguments
    )
    if (-not [IO.Path]::IsPathRooted($FilePath)) {
        throw "Native command must use an absolute path (PATH-hijack guard): $FilePath"
    }
    if (-not (Test-Path -LiteralPath $FilePath -PathType Leaf)) {
        throw "Native command not found: $FilePath"
    }
    $prevPref = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $output = @(& $FilePath @Arguments 2>&1 | ForEach-Object { $_.ToString() })
        $code = $LASTEXITCODE
        return @{
            exit_code = $code
            output = $output
        }
    }
    finally {
        $ErrorActionPreference = $prevPref
    }
}

function New-RealSqlFixtureOps {
    return @{
        RegistryHive = [Microsoft.Win32.RegistryHive]::LocalMachine
        RegistryView = [Microsoft.Win32.RegistryView]::Registry64
        BaseSqlKey = $script:DefaultBaseSqlKey
        MachineKeysDir = $script:DefaultMachineKeysDir
        ServiceWaitTimeoutSec = 90
        LogVerifyTimeoutSec = 120
        OnBeforeRegistryWrite = $null
        SleepMs = {
            param([int]$Ms)
            Start-Sleep -Milliseconds $Ms
        }
        TestIsElevated = {
            $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
            $principal = [Security.Principal.WindowsPrincipal]::new($identity)
            return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
        }
        GetCurrentUserSid = {
            return [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
        }
        UnprotectDpapi = {
            param([byte[]]$EncBytes)
            return ,([byte[]][Security.Cryptography.ProtectedData]::Unprotect(
                $EncBytes,
                $null,
                [Security.Cryptography.DataProtectionScope]::CurrentUser
            ))
        }
        GetServiceStatus = {
            param([string]$Name)
            $s = Get-Service -Name $Name -ErrorAction Stop
            return $s.Status.ToString()
        }
        RestartService = {
            param([string]$Name)
            Restart-Service -Name $Name -Force
        }
        StartService = {
            param([string]$Name, [int]$WaitSec)
            $depSvc = Get-Service -Name $Name -ErrorAction SilentlyContinue
            if ($null -ne $depSvc -and $depSvc.Status -ne [System.ServiceProcess.ServiceControllerStatus]::Running) {
                Start-Service -Name $Name
                $depSvc.WaitForStatus([System.ServiceProcess.ServiceControllerStatus]::Running, [TimeSpan]::FromSeconds($WaitSec))
                return $true
            }
            return $false
        }
        GetDependentServices = {
            param([string]$Name)
            $s = Get-Service -Name $Name -ErrorAction Stop
            $deps = @()
            foreach ($d in @($s.DependentServices)) {
                $deps += @{ name = $d.Name; status = $d.Status.ToString() }
            }
            return $deps
        }
        ListCertThumbprints = {
            return @(Get-ChildItem Cert:\LocalMachine\My | ForEach-Object { $_.Thumbprint.ToLowerInvariant() })
        }
        ImportPfx = {
            param([string]$PfxPath, [string]$Password, [string]$CspProvider)
            return Invoke-NativeCommand -FilePath $script:CertutilExe -Arguments @('-f', '-p', $Password, '-csp', $CspProvider, '-importpfx', 'My', $PfxPath, 'NoRoot')
        }
        GetCertKeyInfo = {
            param([string]$Thumbprint, [string]$CertStoreRoot = 'Cert:\LocalMachine\My')
            $cert = Get-Item -LiteralPath (Join-Path $CertStoreRoot $Thumbprint) -ErrorAction Stop
            $privKey = $cert.PrivateKey
            if ($null -eq $privKey) {
                $isCng = $false
                try {
                    $rsaCng = [System.Security.Cryptography.X509Certificates.RSACertificateExtensions]::GetRSAPrivateKey($cert)
                    if ($null -ne $rsaCng) { $isCng = $true }
                }
                catch {
                    $isCng = $false
                }
                return @{
                    is_cng = $isCng
                    key_container_name = ''
                    unique_key_container_name = ''
                    provider_name = ''
                    key_number = ''
                }
            }
            $hasCspProp = ($null -ne $privKey.PSObject.Properties['CspKeyContainerInfo'])
            if (-not $hasCspProp -or $null -eq $privKey.CspKeyContainerInfo) {
                return @{
                    is_cng = $true
                    key_container_name = ''
                    unique_key_container_name = ''
                    provider_name = ''
                    key_number = ''
                }
            }
            $cspInfo = $privKey.CspKeyContainerInfo
            return @{
                is_cng = $false
                key_container_name = [string]$cspInfo.KeyContainerName
                unique_key_container_name = [string]$cspInfo.UniqueKeyContainerName
                provider_name = [string]$cspInfo.ProviderName
                key_number = [string]$cspInfo.KeyNumber
            }
        }
        VerifyCertStore = {
            param([string]$Thumbprint, [string]$StoreScope = 'LocalMachine')
            if ($StoreScope -eq 'CurrentUser') {
                return Invoke-NativeCommand -FilePath $script:CertutilExe -Arguments @('-user', '-v', '-store', 'My', $Thumbprint)
            }
            if ($StoreScope -ne 'LocalMachine') {
                throw "Unsupported certificate store scope: $StoreScope"
            }
            return Invoke-NativeCommand -FilePath $script:CertutilExe -Arguments @('-v', '-store', 'My', $Thumbprint)
        }
        TestMachineKeyFile = {
            param([string]$UniqueName)
            if (-not $UniqueName) { return $false }
            return (Test-Path -LiteralPath (Join-Path $script:DefaultMachineKeysDir $UniqueName))
        }
        GrantMachineKeyAcl = {
            param([string]$UniqueName, [string]$Account)
            return Invoke-NativeCommand -FilePath $script:IcaclsExe -Arguments @((Join-Path $script:DefaultMachineKeysDir $UniqueName), '/grant', "${Account}:R")
        }
        ReadMachineKeyAcl = {
            param([string]$UniqueName)
            return Invoke-NativeCommand -FilePath $script:IcaclsExe -Arguments @((Join-Path $script:DefaultMachineKeysDir $UniqueName))
        }
        TestCertExists = {
            param([string]$Thumbprint)
            return (Test-Path -LiteralPath "Cert:\LocalMachine\My\$Thumbprint")
        }
        RemoveCert = {
            param([string]$Thumbprint)
            $cp = "Cert:\LocalMachine\My\$Thumbprint"
            if (Test-Path -LiteralPath $cp) {
                Remove-Item -LiteralPath $cp -DeleteKey -Force
            }
        }
        DelKeyCsp = {
            param([string]$CspProvider, [string]$KeyContainerName)
            return Invoke-NativeCommand -FilePath $script:CertutilExe -Arguments @('-delkey', '-csp', $CspProvider, $KeyContainerName)
        }
        GetTcpListeners = {
            param([int]$Port)
            return @(Get-NetTCPConnection -LocalPort $Port -ErrorAction SilentlyContinue)
        }
        GetExcludedPortRanges = {
            return Invoke-NativeCommand -FilePath $script:NetshExe -Arguments @('int', 'ipv4', 'show', 'excludedportrange', 'protocol=tcp')
        }
        GetWinEvents = {
            param([string]$ProviderName, [datetime]$StartTime)
            try {
                return @(Get-WinEvent -FilterHashtable @{
                    LogName = 'Application'
                    ProviderName = $ProviderName
                    StartTime = $StartTime
                } -ErrorAction SilentlyContinue)
            }
            catch {
                return @()
            }
        }
        ReadErrorLogTail = {
            param([string]$LogPath)
            if (-not $LogPath -or -not (Test-Path -LiteralPath $LogPath)) { return '' }
            try {
                $share = [IO.FileShare]::ReadWrite -bor [IO.FileShare]::Delete
                $fs = [IO.File]::Open($LogPath, [IO.FileMode]::Open, [IO.FileAccess]::Read, $share)
                try {
                    $sr = [IO.StreamReader]::new($fs, [Text.Encoding]::Unicode, $true)
                    try { return $sr.ReadToEnd() } finally { $sr.Close() }
                }
                finally { $fs.Close() }
            }
            catch [IO.IOException] { return '' }
            catch [UnauthorizedAccessException] { return '' }
        }
    }
}

function Write-JsonAtomic {
    param([string]$Path, [hashtable]$Data)
    $parent = Split-Path -Parent $Path
    if ($parent -and -not (Test-Path -LiteralPath $parent)) {
        New-Item -ItemType Directory -Path $parent -Force | Out-Null
    }
    $tmpPath = "$Path.tmp"
    $json = $Data | ConvertTo-Json -Depth 12
    [IO.File]::WriteAllText($tmpPath, $json, [Text.UTF8Encoding]::new($false))
    Move-Item -LiteralPath $tmpPath -Destination $Path -Force
}

function Write-ResultSafe {
    param([string]$Path, [hashtable]$Data)
    try {
        Write-JsonAtomic -Path $Path -Data $Data
    }
    catch {
        $fallbackJson = $Data | ConvertTo-Json -Depth 12 -Compress
        [Console]::Error.WriteLine("RESULT_WRITE_FAILED: $($_.Exception.Message)")
        [Console]::Error.WriteLine($fallbackJson)
    }
}

function Read-RegistryKeySnapshot {
    param(
        [hashtable]$Ops,
        [string]$SubKeyPath,
        [string[]]$OnlyNames = @()
    )
    $baseKey = [Microsoft.Win32.RegistryKey]::OpenBaseKey($Ops.RegistryHive, $Ops.RegistryView)
    $key = $baseKey.OpenSubKey($SubKeyPath, $false)
    if ($null -eq $key) {
        $baseKey.Close()
        return $null
    }
    try {
        $values = @{}
        $names = if ($OnlyNames.Count -gt 0) { $OnlyNames } else { $key.GetValueNames() }
        foreach ($name in $names) {
            $val = $key.GetValue($name, $null, [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
            if ($OnlyNames.Count -gt 0 -and $null -eq $val) {
                continue
            }
            $kind = $key.GetValueKind($name).ToString()
            $safeKey = ConvertTo-SnapshotValueKey -Name $name
            $encoded = Encode-RegistryValueForJson -Value $val -Kind $kind
            if ($kind -eq 'MultiString') {
                $encoded = [string[]]$encoded
            }
            $values[$safeKey] = @{
                kind = $kind
                value = $encoded
            }
        }
        return @{
            subkey = $SubKeyPath
            only_names = @($OnlyNames)
            values = $values
        }
    }
    finally {
        $key.Close()
        $baseKey.Close()
    }
}

function Set-RegistryValueWithKind {
    param([hashtable]$Ops, [string]$SubKeyPath, [string]$Name, $Value, [string]$Kind)
    $realName = ConvertFrom-SnapshotValueKey -Key $Name
    $baseKey = [Microsoft.Win32.RegistryKey]::OpenBaseKey($Ops.RegistryHive, $Ops.RegistryView)
    $key = $baseKey.OpenSubKey($SubKeyPath, $true)
    if ($null -eq $key) {
        $baseKey.Close()
        throw "Registry subkey not found: $SubKeyPath"
    }
    try {
        $regKind = [Microsoft.Win32.RegistryValueKind]::$Kind
        $typedVal = Convert-RegistryValueForKind -Value $Value -Kind $Kind
        $key.SetValue($realName, $typedVal, $regKind)
    }
    finally {
        $key.Close()
        $baseKey.Close()
    }
}

function Remove-RegistryValueIfPresent {
    param([hashtable]$Ops, [string]$SubKeyPath, [string]$Name)
    $realName = ConvertFrom-SnapshotValueKey -Key $Name
    $baseKey = [Microsoft.Win32.RegistryKey]::OpenBaseKey($Ops.RegistryHive, $Ops.RegistryView)
    $key = $baseKey.OpenSubKey($SubKeyPath, $true)
    if ($null -eq $key) {
        $baseKey.Close()
        throw "Registry subkey not found: $SubKeyPath"
    }
    try {
        $key.DeleteValue($realName, $false)
    }
    finally {
        $key.Close()
        $baseKey.Close()
    }
}

function Restore-WrittenRegistryValues {
    param([hashtable]$Ops, [array]$WrittenValues)
    if ($null -eq $WrittenValues -or $WrittenValues.Count -eq 0) {
        return
    }
    for ($i = $WrittenValues.Count - 1; $i -ge 0; $i--) {
        $entry = $WrittenValues[$i]
        $subkey = [string]$entry.subkey
        $name = [string]$entry.name
        if ([bool]$entry.existed) {
            Set-RegistryValueWithKind -Ops $Ops -SubKeyPath $subkey -Name $name -Value $entry.prev_value -Kind ([string]$entry.prev_kind)
        }
        else {
            Remove-RegistryValueIfPresent -Ops $Ops -SubKeyPath $subkey -Name $name
        }
    }
}

function Test-RestoredRegistrySnapshots {
    param([hashtable]$Ops, [array]$Snapshots)
    $currentSnapshots = [System.Collections.Generic.List[object]]::new()
    foreach ($snap in $Snapshots) {
        $subkey = [string]$snap.subkey
        $onlyNames = @()
        if ($snap.PSObject.Properties['only_names'] -and $null -ne $snap.only_names) {
            $onlyNames = @($snap.only_names | ForEach-Object { [string]$_ })
        }
        $cur = Read-RegistryKeySnapshot -Ops $Ops -SubKeyPath $subkey -OnlyNames $onlyNames
        if ($null -ne $cur) {
            $currentSnapshots.Add($cur)
        }
    }
    $cmp = Compare-RegistrySnapshots -ExpectedSnapshots $Snapshots -ActualSnapshots @($currentSnapshots)
    if (-not $cmp.equal) {
        throw "Registry verification failed: $($cmp.diffs -join '; ')"
    }
}

function Get-TcpIpSubKeys {
    param([hashtable]$Ops, [string]$TcpSubKey)
    $baseKey = [Microsoft.Win32.RegistryKey]::OpenBaseKey($Ops.RegistryHive, $Ops.RegistryView)
    $tcpKey = $baseKey.OpenSubKey($TcpSubKey, $false)
    if ($null -eq $tcpKey) {
        $baseKey.Close()
        throw "Missing registry key: $TcpSubKey"
    }
    try {
        return @($tcpKey.GetSubKeyNames() | Sort-Object)
    }
    finally {
        $tcpKey.Close()
        $baseKey.Close()
    }
}

function Restore-DependentServices {
    param([hashtable]$Ops, [array]$DependentStates, [System.Collections.Generic.List[string]]$Steps)
    $restarted = @()
    foreach ($dep in @($DependentStates)) {
        if ([string]$dep.status -eq 'Running') {
            $depName = [string]$dep.name
            if (& $Ops.StartService $depName 60) {
                $restarted += $depName
                $Steps.Add("dependent_restarted:$depName")
            }
        }
    }
    return $restarted
}

function Test-PortFreeAndNotExcluded {
    param([hashtable]$Ops, [int]$Port)
    $existing = @(& $Ops.GetTcpListeners $Port)
    if ($existing.Count -gt 0) {
        throw "Pre-check failed: TCP port $Port is already in use."
    }
    $netshRes = & $Ops.GetExcludedPortRanges
    if ($netshRes.exit_code -ne 0) {
        throw "Pre-check failed: netsh excludedportrange returned $($netshRes.exit_code)"
    }
    foreach ($line in $netshRes.output) {
        if ($line -match '^\s*(\d+)\s+(\d+)\b') {
            $startP = [int]$Matches[1]
            $endP = [int]$Matches[2]
            if ($Port -ge $startP -and $Port -le $endP) {
                throw "Pre-check failed: TCP port $Port is inside Windows excluded range $startP-$endP."
            }
        }
    }
}

function Get-SqlErrorLogPath {
    param([hashtable]$Ops, [string]$BaseSqlKey)
    $paramSnap = Read-RegistryKeySnapshot -Ops $Ops -SubKeyPath "$BaseSqlKey\Parameters"
    if ($null -ne $paramSnap) {
        foreach ($kv in $paramSnap.values.GetEnumerator()) {
            $v = [string]$kv.Value.value
            if ($v -like '-e*') {
                return $v.Substring(2)
            }
        }
    }
    return $null
}

function Get-ErrorLogLinesSince {
    param(
        [AllowEmptyString()][string]$LogText,
        [datetime]$SinceTime
    )
    if ([string]::IsNullOrWhiteSpace($LogText)) {
        return @()
    }
    $cutoff = $SinceTime.AddSeconds(-2)
    $accepted = [System.Collections.Generic.List[string]]::new()
    $inWindow = $false
    foreach ($rawLine in ($LogText -split "`r?`n")) {
        if ($rawLine -match '^(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}(?:\.\d+)?)\s+') {
            $parsedTs = [datetime]::MinValue
            if ([datetime]::TryParse($Matches[1], [System.Globalization.CultureInfo]::InvariantCulture, [System.Globalization.DateTimeStyles]::AssumeLocal, [ref]$parsedTs)) {
                $inWindow = ($parsedTs -ge $cutoff)
            }
        }
        if ($inWindow -and -not [string]::IsNullOrWhiteSpace($rawLine)) {
            $accepted.Add($rawLine)
        }
    }
    return @($accepted)
}

function Read-ErrorLogTailSafe {
    param([hashtable]$Ops, [string]$LogPath)
    try {
        return [string](& $Ops.ReadErrorLogTail $LogPath)
    }
    catch [IO.IOException] { return '' }
    catch [UnauthorizedAccessException] { return '' }
}

function Wait-SqlRestartAndVerify {
    param(
        [hashtable]$Ops,
        [string]$BaseSqlKey,
        [datetime]$RestartStart,
        [string]$ExpectedThumbprint,
        [switch]$IsRestore
    )
    $deadlineSvc = (Get-Date).AddSeconds([int]$Ops.ServiceWaitTimeoutSec)
    $svcStatus = ''
    while ($true) {
        $svcStatus = [string](& $Ops.GetServiceStatus $script:ServiceName)
        if ($svcStatus -eq 'Running') {
            break
        }
        if ((Get-Date) -ge $deadlineSvc) {
            break
        }
        & $Ops.SleepMs 500
    }
    if ($svcStatus -ne 'Running') {
        throw "Service '$($script:ServiceName)' did not reach Running within $($Ops.ServiceWaitTimeoutSec) s (state=$svcStatus)."
    }

    $failIds = @(26014, 17182, 17120, 26023, 26024)
    $failErrorLogPatterns = @(
        'Unable to load user-specified certificate',
        'TDSSNIClient initialization failed',
        'SQL Server could not spawn',
        'Tcp port is already in use',
        'Server failed to listen on'
    )
    $deadlineLog = (Get-Date).AddSeconds([int]$Ops.LogVerifyTimeoutSec)
    $thumbLower = if ($ExpectedThumbprint) { $ExpectedThumbprint.ToLowerInvariant() } else { '' }
    $logPath = Get-SqlErrorLogPath -Ops $Ops -BaseSqlKey $BaseSqlKey

    while ($true) {
        $events = @(& $Ops.GetWinEvents $script:ServiceName $RestartStart)
        $rawLog = Read-ErrorLogTailSafe -Ops $Ops -LogPath $logPath
        $logLines = @(Get-ErrorLogLinesSince -LogText $rawLog -SinceTime $RestartStart)

        foreach ($ev in $events) {
            if ($failIds -contains $ev.Id) {
                throw "SQL Server startup error event $($ev.Id): $($ev.Message)"
            }
        }
        foreach ($ln in $logLines) {
            foreach ($pat in $failErrorLogPatterns) {
                if ($ln -match $pat) {
                    throw "SQL Server ERRORLOG startup error: $ln"
                }
            }
        }

        if ($IsRestore) {
            $hasEvRestore = @($events | Where-Object { $_.Id -in @(26018, 26022, 17126) }).Count -gt 0
            $hasLogRestore = @($logLines | Where-Object {
                $_ -match 'A self-generated certificate was successfully loaded for encryption' -or
                $_ -match 'Server is listening on \[' -or
                $_ -match 'SQL Server is now ready for client connections'
            }).Count -gt 0
            if ($hasEvRestore -or $hasLogRestore) {
                $src = if ($hasEvRestore -and $hasLogRestore) { 'both' } elseif ($hasEvRestore) { 'winevent' } else { 'errorlog' }
                return @{ verified = $true; mode = 'restore'; source = $src; event_count = $events.Count; log_line_count = $logLines.Count }
            }
        }
        else {
            # Check 26018 (self-generated cert) in EITHER WinEvent OR ERRORLOG -> fail fast
            $ev26018 = @($events | Where-Object { $_.Id -eq 26018 })
            $log26018 = @($logLines | Where-Object { $_ -match 'A self-generated certificate was successfully loaded for encryption' })
            if ($ev26018.Count -gt 0 -or $log26018.Count -gt 0) {
                throw "F4 failed: SQL Server loaded self-generated certificate (26018)."
            }

            # Check 26013 with our exact thumbprint in EITHER WinEvent OR ERRORLOG
            $ev26013 = @($events | Where-Object {
                $_.Id -eq 26013 -and
                $_.Message -match 'The certificate \[Cert Hash\(sha1\) "[^"]+"\] was successfully loaded for encryption\.' -and
                $_.Message.ToLowerInvariant().Contains($thumbLower)
            })
            $log26013 = @($logLines | Where-Object {
                $_ -match 'The certificate \[Cert Hash\(sha1\) "[^"]+"\] was successfully loaded for encryption\.' -and
                $_.ToLowerInvariant().Contains($thumbLower)
            })

            # Check 26022 loopback-only TCP listener in EITHER WinEvent OR ERRORLOG
            $loopbackPattern = "Server is listening on \[\s*127\.0\.0\.1\s+<ipv4>\s+$($script:TargetPort)\s*\]"
            $ev26022All = @($events | Where-Object { $_.Id -eq 26022 })
            $ev26022Loop = @($ev26022All | Where-Object { $_.Message -match $loopbackPattern })
            $evOtherTcp = @($ev26022All | Where-Object {
                $_.Message -match 'Server is listening on \[' -and
                $_.Message -match '<ipv4>|<ipv6>' -and
                $_.Message -notmatch $loopbackPattern
            })
            $log26022All = @($logLines | Where-Object { $_ -match 'Server is listening on \[' })
            $log26022Loop = @($log26022All | Where-Object { $_ -match $loopbackPattern })
            $logOtherTcp = @($log26022All | Where-Object {
                $_ -match '<ipv4>|<ipv6>' -and
                $_ -notmatch $loopbackPattern
            })

            if ($evOtherTcp.Count -gt 0) {
                throw "F4 failed: unexpected TCP listener event 26022: $($evOtherTcp[0].Message)"
            }
            if ($logOtherTcp.Count -gt 0) {
                throw "F4 failed: unexpected TCP listener in ERRORLOG: $($logOtherTcp[0])"
            }

            $has26013 = ($ev26013.Count -gt 0 -or $log26013.Count -gt 0)
            $has26022 = ($ev26022Loop.Count -gt 0 -or $log26022Loop.Count -gt 0)

            if ($has26013 -and $has26022) {
                $tcpConns = @(& $Ops.GetTcpListeners $script:TargetPort | Where-Object { $_.State -eq 'Listen' })
                $addrs = @($tcpConns | ForEach-Object { $_.LocalAddress } | Select-Object -Unique)
                if ($addrs.Count -eq 1 -and $addrs[0] -eq $script:TargetIp) {
                    $src = if ($ev26013.Count -gt 0 -and $ev26022Loop.Count -gt 0) { 'winevent' } elseif ($log26013.Count -gt 0 -and $log26022Loop.Count -gt 0) { 'errorlog' } else { 'mixed' }
                    return @{
                        verified = $true
                        mode = 'apply'
                        source = $src
                        listening_ips = $addrs
                        event_26013 = if ($ev26013.Count -gt 0) { $ev26013[0].Message } else { $log26013[0] }
                        event_26022 = if ($ev26022Loop.Count -gt 0) { $ev26022Loop[0].Message } else { $log26022Loop[0] }
                    }
                }
                elseif ($addrs.Count -gt 0) {
                    throw "F4 failed: TCP port $($script:TargetPort) listening on non-loopback address(es): $($addrs -join ', ')"
                }
            }
        }
        if ((Get-Date) -ge $deadlineLog) {
            break
        }
        & $Ops.SleepMs 1000
    }

    $tail = Read-ErrorLogTailSafe -Ops $Ops -LogPath $logPath
    throw "Timed out after $($Ops.LogVerifyTimeoutSec) s waiting for SQL Server startup verification. ErrorLog tail length=$($tail.Length)."
}

function Remove-ImportedCertAndKey {
    param(
        [hashtable]$Ops,
        [string]$Thumbprint,
        [string]$KeyContainerName,
        [string]$UniqueKeyContainerName,
        [System.Collections.Generic.List[string]]$Steps
    )
    if (-not $Thumbprint) {
        return
    }
    if (& $Ops.TestCertExists $Thumbprint) {
        & $Ops.RemoveCert $Thumbprint
    }
    if ($UniqueKeyContainerName -and (& $Ops.TestMachineKeyFile $UniqueKeyContainerName)) {
        if ($KeyContainerName) {
            $delRes = & $Ops.DelKeyCsp $script:CspProvider $KeyContainerName
            if ($null -ne $Steps) {
                $Steps.Add("certutil_delkey_exit=$($delRes.exit_code)")
            }
        }
        if (& $Ops.TestMachineKeyFile $UniqueKeyContainerName) {
            throw "Failed to delete MachineKeys private key file: $UniqueKeyContainerName"
        }
    }
    if (& $Ops.TestCertExists $Thumbprint) {
        throw "Failed to delete certificate from LocalMachine\My: $Thumbprint"
    }
}

function Get-FixtureLaunchPlan {
    param(
        [Parameter(Mandatory = $true)][ValidateSet('Apply', 'Undo')][string]$Mode,
        [Parameter(Mandatory = $true)][string]$AdminScript,
        [Parameter(Mandatory = $true)][string]$StatePath,
        [Parameter(Mandatory = $true)][string]$ResultPath,
        [Parameter(Mandatory = $true)][string]$RepoRoot,
        [string]$PfxPath = '',
        [string]$PfxPasswordPath = '',
        [scriptblock]$SidProvider = { [Security.Principal.WindowsIdentity]::GetCurrent().User.Value }
    )
    $callerSid = [string](& $SidProvider)
    if ([string]::IsNullOrWhiteSpace($callerSid)) {
        throw 'PRECHECK_FAILED: could not determine the current Windows user SID; refusing to launch the elevated process.'
    }
    if (-not (Test-Path -LiteralPath $script:WindowsPowerShellExe -PathType Leaf)) {
        throw "PRECHECK_FAILED: Windows PowerShell not found at $($script:WindowsPowerShellExe)."
    }
    $argList = @(
        '-NoProfile',
        '-ExecutionPolicy', 'Bypass',
        '-File', "`"$AdminScript`"",
        '-Mode', "`"$Mode`"",
        '-StatePath', "`"$StatePath`"",
        '-ResultPath', "`"$ResultPath`"",
        '-RepoRoot', "`"$RepoRoot`""
    )
    if ($Mode -eq 'Apply') {
        $argList += @('-ExpectedUserSid', "`"$callerSid`"")
    }
    if ($PfxPath) {
        $argList += @('-PfxPath', "`"$PfxPath`"")
    }
    if ($PfxPasswordPath) {
        $argList += @('-PfxPasswordPath', "`"$PfxPasswordPath`"")
    }
    return @{
        PowerShellExe = $script:WindowsPowerShellExe
        ArgList = $argList
        CallerSid = $callerSid
    }
}

function Invoke-SqlTestFixtureAdmin {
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
        [string]$ExpectedUserSid = '',

        [Parameter(Mandatory = $false)]
        [hashtable]$Ops = $null
    )

    $ErrorActionPreference = 'Stop'
    if ($null -eq $Ops) {
        $Ops = New-RealSqlFixtureOps
    }

    $BaseSqlKey = [string]$Ops.BaseSqlKey
    $NetLibSubKey = "$BaseSqlKey\SuperSocketNetLib"
    $TcpSubKey = "$NetLibSubKey\Tcp"
    $NpSubKey = "$NetLibSubKey\Np"

    $startUtc = (Get-Date).ToUniversalTime().ToString('o')
    $steps = [System.Collections.Generic.List[string]]::new()
    $stage = 'PRECHECK'
    $runCtx = @{ registry_modified = $false; write_idx = 0 }
    $importedCerts = [System.Collections.Generic.List[hashtable]]::new()
    $dependentServices = @()
    $savedStateForUndo = $null

    try {
        if (-not (& $Ops.TestIsElevated)) {
            throw "Elevation required: run sql_test_fixture_admin.ps1 elevated via Start-Process -Verb RunAs."
        }

        if ($Mode -eq 'Apply') {
            if (-not $PfxPath -or -not $PfxPasswordPath) {
                throw "-PfxPath and -PfxPasswordPath are required for -Mode Apply."
            }
            if ($ExpectedUserSid) {
                $actualSid = [string](& $Ops.GetCurrentUserSid)
                if ($actualSid -ne $ExpectedUserSid) {
                    throw "Pre-check failed: approved with a different account (expected SID $ExpectedUserSid, got $actualSid)."
                }
            }
            if (Test-Path -LiteralPath $StatePath) {
                throw "Write-once guard: state file already exists at $StatePath. Run -Mode Undo first."
            }

            $svcStatus = [string](& $Ops.GetServiceStatus $script:ServiceName)
            if ($svcStatus -ne 'Running') {
                throw "Service '$($script:ServiceName)' must be Running before Apply (current=$svcStatus)."
            }
            $steps.Add('prechecks_ok')

            Test-PortFreeAndNotExcluded -Ops $Ops -Port $script:TargetPort
            $steps.Add('port_precheck_ok')

            # Snapshot all relevant registry keys with exact kinds (including LoginMode read-only)
            $netSnap = Read-RegistryKeySnapshot -Ops $Ops -SubKeyPath $NetLibSubKey
            if ($null -eq $netSnap) { throw "Pre-check failed: missing required registry key $NetLibSubKey" }
            $tcpSnap = Read-RegistryKeySnapshot -Ops $Ops -SubKeyPath $TcpSubKey
            if ($null -eq $tcpSnap) { throw "Pre-check failed: missing required registry key $TcpSubKey" }
            $npSnap = Read-RegistryKeySnapshot -Ops $Ops -SubKeyPath $NpSubKey
            if ($null -eq $npSnap) { throw "Pre-check failed: missing required registry key $NpSubKey" }

            $tcpSubKeys = @(Get-TcpIpSubKeys -Ops $Ops -TcpSubKey $TcpSubKey)
            $loopbackIpSubKey = $null
            $snapshots = [System.Collections.Generic.List[object]]::new()
            $loginSnap = Read-RegistryKeySnapshot -Ops $Ops -SubKeyPath $BaseSqlKey -OnlyNames @('LoginMode')
            if ($null -ne $loginSnap) { $snapshots.Add($loginSnap) }
            $snapshots.Add($netSnap)
            $snapshots.Add($tcpSnap)
            $snapshots.Add($npSnap)
            foreach ($sub in $tcpSubKeys) {
                $fullSub = "$TcpSubKey\$sub"
                $snap = Read-RegistryKeySnapshot -Ops $Ops -SubKeyPath $fullSub
                if ($null -eq $snap) { throw "Pre-check failed: missing TCP subkey $fullSub" }
                $snapshots.Add($snap)
                if ($sub -ne 'IPAll' -and $snap.values.ContainsKey('IpAddress') -and ([string]$snap.values['IpAddress'].value).Trim() -eq $script:TargetIp) {
                    $loopbackIpSubKey = $sub
                }
            }
            if (-not $loopbackIpSubKey) {
                throw "Could not find any IPn subkey with IpAddress = '$($script:TargetIp)' under $TcpSubKey"
            }

            $dependentServices = @(& $Ops.GetDependentServices $script:ServiceName)
            $existingThumbs = @(& $Ops.ListCertThumbprints)

            $writtenValues = [System.Collections.Generic.List[hashtable]]::new()
            $stateObj = @{
                schema_version = 2
                created_utc = $startUtc
                service_name = $script:ServiceName
                service_status = $svcStatus
                dependent_services = $dependentServices
                loopback_ip_subkey = $loopbackIpSubKey
                existing_thumbprints = $existingThumbs
                registry_snapshots = @($snapshots)
                written_values = @()
                imported_thumbprint = ''
                key_container_name = ''
                unique_key_container_name = ''
                imported_certs = @()
            }
            Write-JsonAtomic -Path $StatePath -Data $stateObj
            $steps.Add('state_saved')
            $stage = 'APPLY'

            # Unprotect DPAPI password in memory
            $encBytes = [IO.File]::ReadAllBytes($PfxPasswordPath)
            $pwBytes = [byte[]](& $Ops.UnprotectDpapi $encBytes)
            $pfxPw = [Text.Encoding]::UTF8.GetString($pwBytes)
            [Array]::Clear($pwBytes, 0, $pwBytes.Length)

            $importRes = & $Ops.ImportPfx $PfxPath $pfxPw $script:CspProvider
            $pfxPw = $null
            if ($importRes.exit_code -ne 0) {
                throw "certutil -importpfx failed (exit=$($importRes.exit_code)): $($importRes.output -join ' ')"
            }

            # Immediately capture all newly imported certs & key container names (never touching existingThumbs)
            $afterThumbs = @(& $Ops.ListCertThumbprints | Where-Object { $existingThumbs -notcontains $_ })
            foreach ($th in $afterThumbs) {
                $kInfo = & $Ops.GetCertKeyInfo $th
                $isCng = $false
                if ($kInfo.ContainsKey('is_cng')) { $isCng = [bool]$kInfo.is_cng }
                $provName = if ($kInfo.ContainsKey('provider_name')) { [string]$kInfo.provider_name } else { '' }
                $keyNum = if ($kInfo.ContainsKey('key_number')) { [string]$kInfo.key_number } else { '' }
                $importedCerts.Add(@{
                    thumbprint = $th
                    is_cng = $isCng
                    key_container_name = [string]$kInfo.key_container_name
                    unique_key_container_name = [string]$kInfo.unique_key_container_name
                    provider_name = $provName
                    key_number = $keyNum
                })
            }
            $stateObj['imported_certs'] = @($importedCerts)
            if ($importedCerts.Count -ge 1) {
                $stateObj['imported_thumbprint'] = $importedCerts[0].thumbprint
                $stateObj['key_container_name'] = $importedCerts[0].key_container_name
                $stateObj['unique_key_container_name'] = $importedCerts[0].unique_key_container_name
            }
            Write-JsonAtomic -Path $StatePath -Data $stateObj

            if ($afterThumbs.Count -ne 1) {
                throw "Expected exactly 1 newly imported certificate in LocalMachine\My, found $($afterThumbs.Count)."
            }
            $importedCert = $importedCerts[0]
            $importedThumb = $importedCert.thumbprint
            $uniqueKeyContainer = $importedCert.unique_key_container_name

            if ($importedCert.is_cng) {
                throw "Imported certificate $importedThumb uses a CNG private key (no CspKeyContainerInfo); SQL Server 2022 RTM requires legacy CSP '$($script:CspProvider)'."
            }
            if (-not $uniqueKeyContainer) {
                throw "Could not resolve UniqueKeyContainerName for imported certificate $importedThumb."
            }
            if ($importedCert.provider_name -and $importedCert.provider_name -ne $script:CspProvider) {
                throw "Imported certificate .NET CSP ProviderName mismatch: '$($importedCert.provider_name)' != '$($script:CspProvider)'."
            }
            if ($importedCert.key_number -and $importedCert.key_number -ne 'Exchange') {
                throw "Imported certificate .NET CSP KeyNumber mismatch: '$($importedCert.key_number)' != 'Exchange'."
            }

            # Verify provider and KeySpec = 1 via certutil -v -store before any registry write
            $storeRes = & $Ops.VerifyCertStore $importedThumb
            $storeOut = $storeRes.output -join "`n"
            if ($storeRes.exit_code -ne 0) {
                throw "certutil -v -store My $importedThumb failed (exit=$($storeRes.exit_code))."
            }
            if ($storeOut -notmatch [regex]::Escape($script:CspProvider)) {
                throw "Imported certificate provider mismatch; expected '$($script:CspProvider)'."
            }
            if ($storeOut -notmatch 'KeySpec\s*=\s*1\b') {
                throw "Imported certificate KeySpec is not 1 (AT_KEYEXCHANGE)."
            }
            $steps.Add('cert_imported_and_verified')

            # Grant Read ACL on MachineKeys file and verify (check exit code AND Read permission)
            if (-not (& $Ops.TestMachineKeyFile $uniqueKeyContainer)) {
                throw "MachineKeys file not found: $uniqueKeyContainer"
            }
            $grantRes = & $Ops.GrantMachineKeyAcl $uniqueKeyContainer $script:ServiceAccount
            if ($grantRes.exit_code -ne 0) {
                throw "icacls grant failed (exit=$($grantRes.exit_code)): $($grantRes.output -join ' ')"
            }
            $checkRes = & $Ops.ReadMachineKeyAcl $uniqueKeyContainer
            if ($checkRes.exit_code -ne 0) {
                throw "icacls read-back failed (exit=$($checkRes.exit_code)): $($checkRes.output -join ' ')"
            }
            $icaclsCheck = $checkRes.output -join "`n"
            $aclPattern = [regex]::Escape($script:ServiceAccount) + ':(?:\(I\))*\([^)]*[RF][^)]*\)'
            if ($icaclsCheck -notmatch $aclPattern) {
                throw "Private key ACL verification failed: '$($script:ServiceAccount)' Read permission not present in icacls output."
            }
            $steps.Add('private_key_acl_verified')

            # Re-check port right before registry writes
            Test-PortFreeAndNotExcluded -Ops $Ops -Port $script:TargetPort

            # Record each write in state.written_values BEFORE applying it
            $snapBySubkey = @{}
            foreach ($s in $snapshots) {
                $snapBySubkey[[string]$s.subkey] = $s
            }
            $applyWrite = {
                param([string]$SubKeyPath, [string]$ValName, $NewValue, [string]$NewKind)
                $runCtx.write_idx++
                $safeKey = ConvertTo-SnapshotValueKey -Name $ValName
                $origSnap = $snapBySubkey[$SubKeyPath]
                $existed = ($null -ne $origSnap -and $origSnap.values.ContainsKey($safeKey))
                $prevKind = if ($existed) { [string]$origSnap.values[$safeKey].kind } else { '' }
                $prevVal = if ($existed) { $origSnap.values[$safeKey].value } else { $null }
                $writtenValues.Add(@{
                    subkey = $SubKeyPath
                    name = $safeKey
                    existed = $existed
                    prev_kind = $prevKind
                    prev_value = $prevVal
                })
                $stateObj['written_values'] = @($writtenValues)
                Write-JsonAtomic -Path $StatePath -Data $stateObj
                $runCtx.registry_modified = $true
                if ($null -ne $Ops.OnBeforeRegistryWrite) {
                    & $Ops.OnBeforeRegistryWrite $SubKeyPath $safeKey $runCtx.write_idx
                }
                Set-RegistryValueWithKind -Ops $Ops -SubKeyPath $SubKeyPath -Name $safeKey -Value $NewValue -Kind $NewKind
            }

            # Apply D1 + Certificate (ForceEncryption and LoginMode untouched)
            & $applyWrite $TcpSubKey 'Enabled' 1 'DWord'
            & $applyWrite $TcpSubKey 'ListenOnAllIPs' 0 'DWord'
            foreach ($sub in $tcpSubKeys) {
                $fullSub = "$TcpSubKey\$sub"
                if ($sub -eq 'IPAll') {
                    & $applyWrite $fullSub 'TcpPort' '' 'String'
                    & $applyWrite $fullSub 'TcpDynamicPorts' '' 'String'
                }
                elseif ($sub -eq $loopbackIpSubKey) {
                    & $applyWrite $fullSub 'Enabled' 1 'DWord'
                    & $applyWrite $fullSub 'TcpPort' ([string]$script:TargetPort) 'String'
                    & $applyWrite $fullSub 'TcpDynamicPorts' '' 'String'
                }
                else {
                    & $applyWrite $fullSub 'Enabled' 0 'DWord'
                }
            }
            & $applyWrite $NetLibSubKey 'Certificate' $importedThumb 'String'
            $steps.Add('registry_applied')

            $restartStart = Get-Date
            & $Ops.RestartService $script:ServiceName
            $verifyRes = Wait-SqlRestartAndVerify -Ops $Ops -BaseSqlKey $BaseSqlKey -RestartStart $restartStart -ExpectedThumbprint $importedThumb
            $restartedDeps = Restore-DependentServices -Ops $Ops -DependentStates $dependentServices -Steps $steps
            $downtimeSec = [math]::Round(((Get-Date) - $restartStart).TotalSeconds, 2)
            $steps.Add('service_restarted_and_verified')

            Write-ResultSafe -Path $ResultPath -Data @{
                status = 'PASS'
                mode = 'Apply'
                started_utc = $startUtc
                finished_utc = (Get-Date).ToUniversalTime().ToString('o')
                downtime_sec = $downtimeSec
                thumbprint = $importedThumb
                loopback_ip_subkey = $loopbackIpSubKey
                dependent_services = $dependentServices
                restarted_dependents = $restartedDeps
                verification = $verifyRes
                steps = @($steps)
            }
        }
        elseif ($Mode -eq 'Undo') {
            if (-not (Test-Path -LiteralPath $StatePath)) {
                throw "Undo pre-check failed: state file not found at $StatePath."
            }
            $savedStateForUndo = Get-Content -LiteralPath $StatePath -Raw -Encoding UTF8 | ConvertFrom-Json
            $dependentServices = @(& $Ops.GetDependentServices $script:ServiceName)
            $steps.Add('state_loaded')
            $stage = 'UNDO'

            # G5 order: restore ONLY written values -> read back & compare ALL snapshots -> restart & verify -> delete cert & key -> delete state
            Restore-WrittenRegistryValues -Ops $Ops -WrittenValues @($savedStateForUndo.written_values)
            Test-RestoredRegistrySnapshots -Ops $Ops -Snapshots @($savedStateForUndo.registry_snapshots)
            $steps.Add('registry_restored_and_verified')

            $rbStart = Get-Date
            & $Ops.RestartService $script:ServiceName
            Wait-SqlRestartAndVerify -Ops $Ops -BaseSqlKey $BaseSqlKey -RestartStart $rbStart -ExpectedThumbprint '' -IsRestore | Out-Null
            $restartedDeps = Restore-DependentServices -Ops $Ops -DependentStates $dependentServices -Steps $steps
            $steps.Add('service_restarted_and_verified')

            Remove-ImportedCertAndKey `
                -Ops $Ops `
                -Thumbprint ([string]$savedStateForUndo.imported_thumbprint) `
                -KeyContainerName ([string]$savedStateForUndo.key_container_name) `
                -UniqueKeyContainerName ([string]$savedStateForUndo.unique_key_container_name) `
                -Steps $steps
            $steps.Add('cert_and_key_deleted')

            Remove-Item -LiteralPath $StatePath -Force
            $steps.Add('state_deleted')

            Write-ResultSafe -Path $ResultPath -Data @{
                status = 'PASS'
                mode = 'Undo'
                started_utc = $startUtc
                finished_utc = (Get-Date).ToUniversalTime().ToString('o')
                dependent_services = $dependentServices
                restarted_dependents = $restartedDeps
                reminder = 'Run non-elevated fixture teardown (sql_test_fixture_db.ps1 -Op teardown) if not already run.'
                steps = @($steps)
            }
        }
    }
    catch {
        $errMsg = $_.Exception.Message
        $steps.Add("error: $errMsg")

        if ($stage -eq 'PRECHECK') {
            Write-ResultSafe -Path $ResultPath -Data @{
                status = 'PRECHECK_FAILED'
                mode = $Mode
                error = $errMsg
                changed = $false
                started_utc = $startUtc
                finished_utc = (Get-Date).ToUniversalTime().ToString('o')
                steps = @($steps)
            }
        }
        elseif ($stage -eq 'APPLY') {
            try {
                if ($runCtx.registry_modified) {
                    $savedState = Get-Content -LiteralPath $StatePath -Raw -Encoding UTF8 | ConvertFrom-Json
                    Restore-WrittenRegistryValues -Ops $Ops -WrittenValues @($savedState.written_values)
                    Test-RestoredRegistrySnapshots -Ops $Ops -Snapshots @($savedState.registry_snapshots)
                    $steps.Add('rollback_registry_restored')
                    $rbStart = Get-Date
                    & $Ops.RestartService $script:ServiceName
                    Wait-SqlRestartAndVerify -Ops $Ops -BaseSqlKey $BaseSqlKey -RestartStart $rbStart -ExpectedThumbprint '' -IsRestore | Out-Null
                    [void](Restore-DependentServices -Ops $Ops -DependentStates $dependentServices -Steps $steps)
                    $steps.Add('rollback_service_verified')
                }
                foreach ($ic in @($importedCerts)) {
                    Remove-ImportedCertAndKey `
                        -Ops $Ops `
                        -Thumbprint ([string]$ic.thumbprint) `
                        -KeyContainerName ([string]$ic.key_container_name) `
                        -UniqueKeyContainerName ([string]$ic.unique_key_container_name) `
                        -Steps $steps
                }
                $steps.Add('rollback_cert_deleted')

                $rolledBackState = "$StatePath.rolled_back.json"
                Move-Item -LiteralPath $StatePath -Destination $rolledBackState -Force
                Write-ResultSafe -Path $ResultPath -Data @{
                    status = 'ROLLED_BACK'
                    mode = 'Apply'
                    error = $errMsg
                    started_utc = $startUtc
                    finished_utc = (Get-Date).ToUniversalTime().ToString('o')
                    steps = @($steps)
                }
            }
            catch {
                $rbErr = $_.Exception.Message
                # Keep certificate, key, and state file when restore or post-restore restart fails
                $thumbsList = (@($importedCerts) | ForEach-Object { $_.thumbprint }) -join ','
                Write-ResultSafe -Path $ResultPath -Data @{
                    status = 'CRASHED'
                    mode = 'Apply'
                    error = $errMsg
                    rollback_error = $rbErr
                    manual_recovery = "MANUAL_RECOVERY: Restore $NetLibSubKey from $StatePath, restart service '$($script:ServiceName)', and only after restart succeeds remove cert '$thumbsList' from LocalMachine\My."
                    started_utc = $startUtc
                    finished_utc = (Get-Date).ToUniversalTime().ToString('o')
                    steps = @($steps)
                }
            }
        }
        else {
            # UNDO failure: keep certificate, key, and state file
            $undoThumb = if ($null -ne $savedStateForUndo) { [string]$savedStateForUndo.imported_thumbprint } else { '' }
            Write-ResultSafe -Path $ResultPath -Data @{
                status = 'CRASHED'
                mode = 'Undo'
                error = $errMsg
                manual_recovery = "MANUAL_RECOVERY: Restore $NetLibSubKey from $StatePath, restart service '$($script:ServiceName)', then delete cert '$undoThumb'."
                started_utc = $startUtc
                finished_utc = (Get-Date).ToUniversalTime().ToString('o')
                steps = @($steps)
            }
        }
    }
    finally {
        if ($Mode -eq 'Apply') {
            if ($PfxPath -and (Test-Path -LiteralPath $PfxPath)) {
                Remove-Item -LiteralPath $PfxPath -Force -ErrorAction SilentlyContinue
            }
            if ($PfxPasswordPath -and (Test-Path -LiteralPath $PfxPasswordPath)) {
                Remove-Item -LiteralPath $PfxPasswordPath -Force -ErrorAction SilentlyContinue
            }
        }
    }
}

function Resolve-FixtureRunOutcome {
    # Post-launch handling of sql_test_fixture_run.ps1, with injectable process/result probes so it is testable
    # without RunAs. Returns @{ ExitCode; Output }. Temp secret files (Cleanup) are removed on every path where the
    # elevated process is no longer running; NEVER while it still runs (TIMEOUT_RUNNING without a result).
    param(
        [object]$StartException = $null,
        [scriptblock]$WaitForExit = { param([int]$Ms) $true },
        [scriptblock]$TestResultExists = { $false },
        [scriptblock]$ReadResult = { '' },
        [scriptblock]$TestStateExists = { $false },
        [scriptblock]$Cleanup = { },
        [scriptblock]$Sleep = { param([int]$Sec) Start-Sleep -Seconds $Sec },
        [int]$ProcessId = 0,
        [int]$ProcessTimeoutSec = 600,
        [int]$MaxResultWaitSec = 1800,
        [string]$StatePath = '',
        [string]$ResultPath = ''
    )
    if ($null -ne $StartException) {
        & $Cleanup
        if (($StartException -is [System.ComponentModel.Win32Exception]) -and $StartException.NativeErrorCode -eq 1223) {
            return @{ ExitCode = 2; Output = '{"status":"NO_ELEVATION","reason":"User cancelled or declined UAC prompt (Win32 1223)."}' }
        }
        return @{
            ExitCode = 1
            Output = (@{ status = 'LAUNCH_FAILED'; mode = ''; changed = $false; error = [string]$StartException.Message } | ConvertTo-Json -Compress)
        }
    }

    $exited = [bool](& $WaitForExit ($ProcessTimeoutSec * 1000))
    if (-not $exited) {
        Write-Host "TIMEOUT_RUNNING: elevated process (PID=$ProcessId) still running after ${ProcessTimeoutSec}s; waiting for result file up to ${MaxResultWaitSec}s (never killing)."
        $deadline = (Get-Date).AddSeconds($MaxResultWaitSec - $ProcessTimeoutSec)
        while ((Get-Date) -lt $deadline) {
            if (& $TestResultExists) { break }
            & $Sleep 2
        }
    }

    if (& $TestResultExists) {
        $raw = [string](& $ReadResult)
        & $Cleanup   # the core already deletes them; harmless second guard
        $exitCode = 1
        try {
            if ((($raw | ConvertFrom-Json).status) -eq 'PASS') { $exitCode = 0 }
        }
        catch { $exitCode = 1 }
        return @{ ExitCode = $exitCode; Output = $raw }
    }

    if ($exited) { & $Cleanup }
    return @{
        ExitCode = 1
        Output = (@{
            status = if ($exited) { 'CRASHED' } else { 'TIMEOUT_RUNNING' }
            state_file_exists = [bool](& $TestStateExists)
            state_path = $StatePath
            result_path = $ResultPath
        } | ConvertTo-Json -Compress)
    }
}

Export-ModuleMember -Function @(
    'Resolve-FixtureRunOutcome',
    'New-RealSqlFixtureOps',
    'Invoke-SqlTestFixtureAdmin',
    'Invoke-NativeCommand',
    'Get-FixtureLaunchPlan',
    'Read-RegistryKeySnapshot',
    'Set-RegistryValueWithKind',
    'Remove-RegistryValueIfPresent',
    'Restore-WrittenRegistryValues',
    'Test-RestoredRegistrySnapshots',
    'Get-ErrorLogLinesSince'
)
