<#
.SYNOPSIS
    WO-G1-SQL injectable core module for sql_test_fixture_admin.ps1 (S2 fix1b).
    All OS interactions (registry hive/base, service, cert store, certutil/icacls,
    event log, port/excluded-range, DPAPI) run through one injectable $Ops hashtable
    so behavior tests run the exact same code path against an HKCU scratch root.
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

function Invoke-NativeCommand {
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [Parameter(Mandatory = $true)][string[]]$Arguments
    )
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
    $mkDir = $script:DefaultMachineKeysDir
    return @{
        RegistryHive = [Microsoft.Win32.RegistryHive]::LocalMachine
        RegistryView = [Microsoft.Win32.RegistryView]::Registry64
        BaseSqlKey = $script:DefaultBaseSqlKey
        MachineKeysDir = $mkDir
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
            if ($null -ne $depSvc -and $depSvc.Status -ne [ServiceProcess.ServiceControllerStatus]::Running) {
                Start-Service -Name $Name
                $depSvc.WaitForStatus([ServiceProcess.ServiceControllerStatus]::Running, [TimeSpan]::FromSeconds($WaitSec))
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
            return Invoke-NativeCommand -FilePath 'certutil.exe' -Arguments @('-f', '-p', $Password, '-csp', $CspProvider, '-importpfx', 'My', $PfxPath, 'NoRoot')
        }
        GetCertKeyInfo = {
            param([string]$Thumbprint)
            $kc = ''
            $ukc = ''
            try {
                $cert = Get-Item -LiteralPath "Cert:\LocalMachine\My\$Thumbprint" -ErrorAction Stop
                $cspInfo = $cert.PrivateKey.CspKeyContainerInfo
                if ($null -ne $cspInfo) {
                    $kc = [string]$cspInfo.KeyContainerName
                    $ukc = [string]$cspInfo.UniqueKeyContainerName
                }
            }
            catch {
                $kc = ''
                $ukc = ''
            }
            return @{ key_container_name = $kc; unique_key_container_name = $ukc }
        }
        VerifyCertStore = {
            param([string]$Thumbprint)
            return Invoke-NativeCommand -FilePath 'certutil.exe' -Arguments @('-store', 'My', $Thumbprint)
        }
        TestMachineKeyFile = {
            param([string]$UniqueName)
            if (-not $UniqueName) { return $false }
            return (Test-Path -LiteralPath (Join-Path $mkDir $UniqueName))
        }
        GrantMachineKeyAcl = {
            param([string]$UniqueName, [string]$Account)
            return Invoke-NativeCommand -FilePath 'icacls.exe' -Arguments @((Join-Path $mkDir $UniqueName), '/grant', "${Account}:R")
        }
        ReadMachineKeyAcl = {
            param([string]$UniqueName)
            return Invoke-NativeCommand -FilePath 'icacls.exe' -Arguments @((Join-Path $mkDir $UniqueName))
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
            return Invoke-NativeCommand -FilePath 'certutil.exe' -Arguments @('-delkey', '-csp', $CspProvider, $KeyContainerName)
        }
        GetTcpListeners = {
            param([int]$Port)
            return @(Get-NetTCPConnection -LocalPort $Port -ErrorAction SilentlyContinue)
        }
        GetExcludedPortRanges = {
            return Invoke-NativeCommand -FilePath 'netsh.exe' -Arguments @('int', 'ipv4', 'show', 'excludedportrange', 'protocol=tcp')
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
            $fs = [IO.File]::Open($LogPath, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite)
            try {
                $sr = [IO.StreamReader]::new($fs, [Text.Encoding]::Unicode, $true)
                try { return $sr.ReadToEnd() } finally { $sr.Close() }
            }
            finally { $fs.Close() }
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
            $values[$safeKey] = @{
                kind = $kind
                value = Encode-RegistryValueForJson -Value $val -Kind $kind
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
    $deadlineLog = (Get-Date).AddSeconds([int]$Ops.LogVerifyTimeoutSec)
    $thumbLower = if ($ExpectedThumbprint) { $ExpectedThumbprint.ToLowerInvariant() } else { '' }
    $logPath = Get-SqlErrorLogPath -Ops $Ops -BaseSqlKey $BaseSqlKey

    while ($true) {
        $events = @(& $Ops.GetWinEvents $script:ServiceName $RestartStart)

        foreach ($ev in $events) {
            if ($failIds -contains $ev.Id) {
                throw "SQL Server startup error event $($ev.Id): $($ev.Message)"
            }
        }

        if ($IsRestore) {
            if ($events.Count -gt 0) {
                $hasSelfOrListen = @($events | Where-Object { $_.Id -in @(26018, 26022, 17126, 26026) }).Count -gt 0
                if ($hasSelfOrListen) {
                    return @{ verified = $true; mode = 'restore'; event_count = $events.Count }
                }
            }
        }
        else {
            $ev26013 = @($events | Where-Object {
                $_.Id -eq 26013 -and
                $_.Message -match 'was successfully loaded for encryption' -and
                $_.Message.ToLowerInvariant().Contains($thumbLower)
            })
            $ev26018 = @($events | Where-Object { $_.Id -eq 26018 })
            $ev26022All = @($events | Where-Object { $_.Id -eq 26022 })
            $ev26022Loopback = @($ev26022All | Where-Object {
                $_.Message -match "Server is listening on \[\s*127\.0\.0\.1\s+<ipv4>\s+$($script:TargetPort)\s*\]"
            })
            $otherTcpListen = @($ev26022All | Where-Object {
                $_.Message -match 'Server is listening on \[' -and
                $_.Message -match '<ipv4>|<ipv6>' -and
                $_.Message -notmatch "Server is listening on \[\s*127\.0\.0\.1\s+<ipv4>\s+$($script:TargetPort)\s*\]"
            })

            if ($ev26018.Count -gt 0) {
                throw "F4 failed: SQL Server loaded self-generated certificate (event 26018)."
            }
            if ($otherTcpListen.Count -gt 0) {
                throw "F4 failed: unexpected TCP listener event 26022: $($otherTcpListen[0].Message)"
            }

            if ($ev26013.Count -gt 0 -and $ev26022Loopback.Count -gt 0) {
                $tcpConns = @(& $Ops.GetTcpListeners $script:TargetPort | Where-Object { $_.State -eq 'Listen' })
                $addrs = @($tcpConns | ForEach-Object { $_.LocalAddress } | Select-Object -Unique)
                if ($addrs.Count -eq 1 -and $addrs[0] -eq $script:TargetIp) {
                    return @{
                        verified = $true
                        mode = 'apply'
                        listening_ips = $addrs
                        event_26013 = $ev26013[0].Message
                        event_26022 = $ev26022Loopback[0].Message
                    }
                }
            }
        }
        if ((Get-Date) -ge $deadlineLog) {
            break
        }
        & $Ops.SleepMs 1000
    }

    $tail = & $Ops.ReadErrorLogTail $logPath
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
            $tcpSubKeys = @(Get-TcpIpSubKeys -Ops $Ops -TcpSubKey $TcpSubKey)
            $loopbackIpSubKey = $null
            $snapshots = [System.Collections.Generic.List[object]]::new()
            $loginSnap = Read-RegistryKeySnapshot -Ops $Ops -SubKeyPath $BaseSqlKey -OnlyNames @('LoginMode')
            if ($null -ne $loginSnap) { $snapshots.Add($loginSnap) }
            $snapshots.Add((Read-RegistryKeySnapshot -Ops $Ops -SubKeyPath $NetLibSubKey))
            $snapshots.Add((Read-RegistryKeySnapshot -Ops $Ops -SubKeyPath $TcpSubKey))
            $snapshots.Add((Read-RegistryKeySnapshot -Ops $Ops -SubKeyPath $NpSubKey))
            foreach ($sub in $tcpSubKeys) {
                $fullSub = "$TcpSubKey\$sub"
                $snap = Read-RegistryKeySnapshot -Ops $Ops -SubKeyPath $fullSub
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
                $importedCerts.Add(@{
                    thumbprint = $th
                    key_container_name = [string]$kInfo.key_container_name
                    unique_key_container_name = [string]$kInfo.unique_key_container_name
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
            $importedThumb = $importedCerts[0].thumbprint
            $uniqueKeyContainer = $importedCerts[0].unique_key_container_name
            if (-not $uniqueKeyContainer) {
                throw "Could not resolve UniqueKeyContainerName for imported certificate $importedThumb."
            }

            # Verify provider and KeySpec = 1 via certutil -store before any registry write
            $storeRes = & $Ops.VerifyCertStore $importedThumb
            $storeOut = $storeRes.output -join "`n"
            if ($storeRes.exit_code -ne 0) {
                throw "certutil -store My $importedThumb failed (exit=$($storeRes.exit_code))."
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
            $aclPattern = [regex]::Escape($script:ServiceAccount) + ':\([^)]*[RF][^)]*\)'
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

Export-ModuleMember -Function @(
    'New-RealSqlFixtureOps',
    'Invoke-SqlTestFixtureAdmin',
    'Read-RegistryKeySnapshot',
    'Set-RegistryValueWithKind',
    'Remove-RegistryValueIfPresent',
    'Restore-WrittenRegistryValues',
    'Test-RestoredRegistrySnapshots'
)
