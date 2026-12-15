<#
.SYNOPSIS
    WO-G1-SQL D4/E1-E4/F2/F4/F6/G5 dev-PC SQLEXPRESS test-fixture admin script (Apply / Undo).
    Stands in for company IT on the dev PC (OWN-19). Never takes a plaintext password parameter.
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
    [string]$RepoRoot
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

Add-Type -AssemblyName System.Security
. (Join-Path $PSScriptRoot 'sql_test_fixture_reglib.ps1')

$ServiceName = 'MSSQL$SQLEXPRESS'
$ServiceAccount = 'NT Service\MSSQL$SQLEXPRESS'
$TargetPort = 14330
$TargetIp = '127.0.0.1'
$CspProvider = 'Microsoft Enhanced RSA and AES Cryptographic Provider'
$BaseSqlKey = 'SOFTWARE\Microsoft\Microsoft SQL Server\MSSQL16.SQLEXPRESS\MSSQLServer'
$NetLibSubKey = "$BaseSqlKey\SuperSocketNetLib"
$TcpSubKey = "$NetLibSubKey\Tcp"
$NpSubKey = "$NetLibSubKey\Np"
$MachineKeysDir = Join-Path $env:ProgramData 'Microsoft\Crypto\RSA\MachineKeys'

function Test-IsElevated {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = [Security.Principal.WindowsPrincipal]::new($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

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
        [string]$SubKeyPath,
        [string[]]$OnlyNames = @()
    )
    $hklm = [Microsoft.Win32.RegistryKey]::OpenBaseKey([Microsoft.Win32.RegistryHive]::LocalMachine, [Microsoft.Win32.RegistryView]::Registry64)
    $key = $hklm.OpenSubKey($SubKeyPath, $false)
    if ($null -eq $key) {
        $hklm.Close()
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
        $hklm.Close()
    }
}

function Set-RegistryValueWithKind {
    param([string]$SubKeyPath, [string]$Name, $Value, [string]$Kind)
    $realName = ConvertFrom-SnapshotValueKey -Key $Name
    $hklm = [Microsoft.Win32.RegistryKey]::OpenBaseKey([Microsoft.Win32.RegistryHive]::LocalMachine, [Microsoft.Win32.RegistryView]::Registry64)
    $key = $hklm.OpenSubKey($SubKeyPath, $true)
    if ($null -eq $key) {
        $hklm.Close()
        throw "Registry subkey not found: HKLM:\$SubKeyPath"
    }
    try {
        $regKind = [Microsoft.Win32.RegistryValueKind]::$Kind
        $typedVal = Convert-RegistryValueForKind -Value $Value -Kind $Kind
        $key.SetValue($realName, $typedVal, $regKind)
    }
    finally {
        $key.Close()
        $hklm.Close()
    }
}

function Remove-RegistryValueIfPresent {
    param([string]$SubKeyPath, [string]$Name)
    $realName = ConvertFrom-SnapshotValueKey -Key $Name
    $hklm = [Microsoft.Win32.RegistryKey]::OpenBaseKey([Microsoft.Win32.RegistryHive]::LocalMachine, [Microsoft.Win32.RegistryView]::Registry64)
    $key = $hklm.OpenSubKey($SubKeyPath, $true)
    if ($null -eq $key) {
        $hklm.Close()
        throw "Registry subkey not found: HKLM:\$SubKeyPath"
    }
    try {
        $key.DeleteValue($realName, $false)
    }
    finally {
        $key.Close()
        $hklm.Close()
    }
}

function Restore-WrittenRegistryValues {
    param([array]$WrittenValues)
    if ($null -eq $WrittenValues -or $WrittenValues.Count -eq 0) {
        return
    }
    for ($i = $WrittenValues.Count - 1; $i -ge 0; $i--) {
        $entry = $WrittenValues[$i]
        $subkey = [string]$entry.subkey
        $name = [string]$entry.name
        if ([bool]$entry.existed) {
            Set-RegistryValueWithKind -SubKeyPath $subkey -Name $name -Value $entry.prev_value -Kind ([string]$entry.prev_kind)
        }
        else {
            Remove-RegistryValueIfPresent -SubKeyPath $subkey -Name $name
        }
    }
}

function Verify-RestoredRegistrySnapshots {
    param([array]$Snapshots)
    $currentSnapshots = [System.Collections.Generic.List[object]]::new()
    foreach ($snap in $Snapshots) {
        $subkey = [string]$snap.subkey
        $onlyNames = @()
        if ($snap.PSObject.Properties['only_names'] -and $null -ne $snap.only_names) {
            $onlyNames = @($snap.only_names | ForEach-Object { [string]$_ })
        }
        $cur = Read-RegistryKeySnapshot -SubKeyPath $subkey -OnlyNames $onlyNames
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
    $hklm = [Microsoft.Win32.RegistryKey]::OpenBaseKey([Microsoft.Win32.RegistryHive]::LocalMachine, [Microsoft.Win32.RegistryView]::Registry64)
    $tcpKey = $hklm.OpenSubKey($TcpSubKey, $false)
    if ($null -eq $tcpKey) {
        $hklm.Close()
        throw "Missing registry key: HKLM:\$TcpSubKey"
    }
    try {
        return @($tcpKey.GetSubKeyNames() | Sort-Object)
    }
    finally {
        $tcpKey.Close()
        $hklm.Close()
    }
}

function Get-DependentServiceStates {
    $svc = Get-Service -Name $ServiceName
    $deps = @()
    foreach ($d in @($svc.DependentServices)) {
        $deps += @{
            name = $d.Name
            status = $d.Status.ToString()
        }
    }
    return $deps
}

function Restore-DependentServices {
    param([array]$DependentStates, [System.Collections.Generic.List[string]]$Steps)
    $restarted = @()
    foreach ($dep in @($DependentStates)) {
        if ([string]$dep.status -eq 'Running') {
            $depName = [string]$dep.name
            $depSvc = Get-Service -Name $depName -ErrorAction SilentlyContinue
            if ($null -ne $depSvc -and $depSvc.Status -ne [ServiceProcess.ServiceControllerStatus]::Running) {
                Start-Service -Name $depName
                $depSvc.WaitForStatus([ServiceProcess.ServiceControllerStatus]::Running, [TimeSpan]::FromSeconds(60))
                $restarted += $depName
                $Steps.Add("dependent_restarted:$depName")
            }
        }
    }
    return $restarted
}

function Test-PortFreeAndNotExcluded {
    param([int]$Port)
    $existing = @(Get-NetTCPConnection -LocalPort $Port -ErrorAction SilentlyContinue)
    if ($existing.Count -gt 0) {
        throw "Pre-check failed: TCP port $Port is already in use."
    }
    $netshRes = Invoke-NativeCommand -FilePath 'netsh.exe' -Arguments @('int', 'ipv4', 'show', 'excludedportrange', 'protocol=tcp')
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
    $paramSnap = Read-RegistryKeySnapshot -SubKeyPath "$BaseSqlKey\Parameters"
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

function Read-SqlErrorLogTail {
    param([string]$LogPath)
    if (-not $LogPath -or -not (Test-Path -LiteralPath $LogPath)) {
        return ''
    }
    $fs = [IO.File]::Open($LogPath, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite)
    try {
        $sr = [IO.StreamReader]::new($fs, [Text.Encoding]::Unicode, $true)
        try {
            return $sr.ReadToEnd()
        }
        finally {
            $sr.Close()
        }
    }
    finally {
        $fs.Close()
    }
}

function Wait-SqlRestartAndVerify {
    param(
        [datetime]$RestartStart,
        [string]$ExpectedThumbprint,
        [switch]$IsRestore
    )
    $svc = Get-Service -Name $ServiceName
    $deadlineSvc = (Get-Date).AddSeconds(90)
    while ((Get-Date) -lt $deadlineSvc) {
        $svc.Refresh()
        if ($svc.Status -eq [ServiceProcess.ServiceControllerStatus]::Running) {
            break
        }
        Start-Sleep -Milliseconds 500
    }
    $svc.Refresh()
    if ($svc.Status -ne [ServiceProcess.ServiceControllerStatus]::Running) {
        throw "Service '$ServiceName' did not reach Running within 90 s (state=$($svc.Status))."
    }

    $failIds = @(26014, 17182, 17120, 26023, 26024)
    $deadlineLog = (Get-Date).AddSeconds(120)
    $thumbLower = if ($ExpectedThumbprint) { $ExpectedThumbprint.ToLowerInvariant() } else { '' }
    $logPath = Get-SqlErrorLogPath

    while ((Get-Date) -lt $deadlineLog) {
        $events = @()
        try {
            $events = @(Get-WinEvent -FilterHashtable @{
                LogName = 'Application'
                ProviderName = $ServiceName
                StartTime = $RestartStart
            } -ErrorAction SilentlyContinue)
        }
        catch {
            $events = @()
        }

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
                $_.Message -match "Server is listening on \[\s*127\.0\.0\.1\s+<ipv4>\s+$TargetPort\s*\]"
            })
            $otherTcpListen = @($ev26022All | Where-Object {
                $_.Message -match 'Server is listening on \[' -and
                $_.Message -match '<ipv4>|<ipv6>' -and
                $_.Message -notmatch "Server is listening on \[\s*127\.0\.0\.1\s+<ipv4>\s+$TargetPort\s*\]"
            })

            if ($ev26018.Count -gt 0) {
                throw "F4 failed: SQL Server loaded self-generated certificate (event 26018)."
            }
            if ($otherTcpListen.Count -gt 0) {
                throw "F4 failed: unexpected TCP listener event 26022: $($otherTcpListen[0].Message)"
            }

            if ($ev26013.Count -gt 0 -and $ev26022Loopback.Count -gt 0) {
                $tcpConns = @(Get-NetTCPConnection -LocalPort $TargetPort -State Listen -ErrorAction SilentlyContinue)
                $addrs = @($tcpConns | ForEach-Object { $_.LocalAddress } | Select-Object -Unique)
                if ($addrs.Count -eq 1 -and $addrs[0] -eq $TargetIp) {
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
        Start-Sleep -Seconds 1
    }

    $tail = Read-SqlErrorLogTail -LogPath $logPath
    throw "Timed out after 120 s waiting for SQL Server startup verification. ErrorLog tail length=$($tail.Length)."
}

function Remove-ImportedCertAndKey {
    param(
        [string]$Thumbprint,
        [string]$KeyContainerName,
        [string]$UniqueKeyContainerName,
        [System.Collections.Generic.List[string]]$Steps
    )
    if (-not $Thumbprint) {
        return
    }
    $certPath = "Cert:\LocalMachine\My\$Thumbprint"
    if (Test-Path -LiteralPath $certPath) {
        Remove-Item -LiteralPath $certPath -DeleteKey -Force
    }
    $keyFile = if ($UniqueKeyContainerName) { Join-Path $MachineKeysDir $UniqueKeyContainerName } else { '' }
    if ($keyFile -and (Test-Path -LiteralPath $keyFile)) {
        if ($KeyContainerName) {
            $delRes = Invoke-NativeCommand -FilePath 'certutil.exe' -Arguments @('-delkey', '-csp', $CspProvider, $KeyContainerName)
            if ($null -ne $Steps) {
                $Steps.Add("certutil_delkey_exit=$($delRes.exit_code)")
            }
        }
        if (Test-Path -LiteralPath $keyFile) {
            throw "Failed to delete MachineKeys private key file: $keyFile"
        }
    }
    if (Test-Path -LiteralPath $certPath) {
        throw "Failed to delete certificate from LocalMachine\My: $Thumbprint"
    }
}

function Get-CertKeyContainerInfo {
    param($Cert)
    $kc = ''
    $ukc = ''
    try {
        $cspInfo = $Cert.PrivateKey.CspKeyContainerInfo
        if ($null -ne $cspInfo) {
            $kc = [string]$cspInfo.KeyContainerName
            $ukc = [string]$cspInfo.UniqueKeyContainerName
        }
    }
    catch {
        $kc = ''
        $ukc = ''
    }
    return @{
        key_container_name = $kc
        unique_key_container_name = $ukc
    }
}

$startUtc = (Get-Date).ToUniversalTime().ToString('o')
$steps = [System.Collections.Generic.List[string]]::new()
$stage = 'PRECHECK'
$registryModified = $false
$importedCerts = [System.Collections.Generic.List[hashtable]]::new()
$dependentServices = @()
$savedStateForUndo = $null

try {
    if (-not (Test-IsElevated)) {
        throw "Elevation required: run $PSCommandPath elevated via Start-Process -Verb RunAs."
    }

    if ($Mode -eq 'Apply') {
        if (-not $PfxPath -or -not $PfxPasswordPath) {
            throw "-PfxPath and -PfxPasswordPath are required for -Mode Apply."
        }
        if (Test-Path -LiteralPath $StatePath) {
            throw "Write-once guard: state file already exists at $StatePath. Run -Mode Undo first."
        }

        $svc = Get-Service -Name $ServiceName -ErrorAction Stop
        if ($svc.Status -ne [ServiceProcess.ServiceControllerStatus]::Running) {
            throw "Service '$ServiceName' must be Running before Apply (current=$($svc.Status))."
        }
        $steps.Add('prechecks_ok')

        Test-PortFreeAndNotExcluded -Port $TargetPort
        $steps.Add('port_precheck_ok')

        # Snapshot all relevant registry keys with exact kinds (including LoginMode read-only)
        $tcpSubKeys = Get-TcpIpSubKeys
        $loopbackIpSubKey = $null
        $snapshots = [System.Collections.Generic.List[object]]::new()
        $snapshots.Add((Read-RegistryKeySnapshot -SubKeyPath $BaseSqlKey -OnlyNames @('LoginMode')))
        $snapshots.Add((Read-RegistryKeySnapshot -SubKeyPath $NetLibSubKey))
        $snapshots.Add((Read-RegistryKeySnapshot -SubKeyPath $TcpSubKey))
        $snapshots.Add((Read-RegistryKeySnapshot -SubKeyPath $NpSubKey))
        foreach ($sub in $tcpSubKeys) {
            $fullSub = "$TcpSubKey\$sub"
            $snap = Read-RegistryKeySnapshot -SubKeyPath $fullSub
            $snapshots.Add($snap)
            if ($sub -ne 'IPAll' -and $snap.values.ContainsKey('IpAddress') -and ([string]$snap.values['IpAddress'].value).Trim() -eq $TargetIp) {
                $loopbackIpSubKey = $sub
            }
        }
        if (-not $loopbackIpSubKey) {
            throw "Could not find any IPn subkey with IpAddress = '$TargetIp' under HKLM:\$TcpSubKey"
        }

        $dependentServices = Get-DependentServiceStates
        $existingThumbs = @(Get-ChildItem Cert:\LocalMachine\My | ForEach-Object { $_.Thumbprint.ToLowerInvariant() })

        $writtenValues = [System.Collections.Generic.List[hashtable]]::new()
        $stateObj = @{
            schema_version = 2
            created_utc = $startUtc
            service_name = $ServiceName
            service_status = $svc.Status.ToString()
            dependent_services = $dependentServices
            loopback_ip_subkey = $loopbackIpSubKey
            existing_thumbprints = $existingThumbs
            registry_snapshots = $snapshots
            written_values = $writtenValues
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
        $pwBytes = [Security.Cryptography.ProtectedData]::Unprotect($encBytes, $null, [Security.Cryptography.DataProtectionScope]::CurrentUser)
        $pfxPw = [Text.Encoding]::UTF8.GetString($pwBytes)
        [Array]::Clear($pwBytes, 0, $pwBytes.Length)

        $importRes = Invoke-NativeCommand -FilePath 'certutil.exe' -Arguments @('-f', '-p', $pfxPw, '-csp', $CspProvider, '-importpfx', 'My', $PfxPath, 'NoRoot')
        $pfxPw = $null
        if ($importRes.exit_code -ne 0) {
            throw "certutil -importpfx failed (exit=$($importRes.exit_code)): $($importRes.output -join ' ')"
        }

        # Immediately capture all newly imported certs & key container names (never touching existingThumbs)
        $afterCerts = @(Get-ChildItem Cert:\LocalMachine\My | Where-Object { $existingThumbs -notcontains $_.Thumbprint.ToLowerInvariant() })
        foreach ($c in $afterCerts) {
            $kInfo = Get-CertKeyContainerInfo -Cert $c
            $importedCerts.Add(@{
                thumbprint = $c.Thumbprint.ToLowerInvariant()
                key_container_name = $kInfo.key_container_name
                unique_key_container_name = $kInfo.unique_key_container_name
            })
        }
        $stateObj['imported_certs'] = @($importedCerts)
        if ($importedCerts.Count -ge 1) {
            $stateObj['imported_thumbprint'] = $importedCerts[0].thumbprint
            $stateObj['key_container_name'] = $importedCerts[0].key_container_name
            $stateObj['unique_key_container_name'] = $importedCerts[0].unique_key_container_name
        }
        Write-JsonAtomic -Path $StatePath -Data $stateObj

        if ($afterCerts.Count -ne 1) {
            throw "Expected exactly 1 newly imported certificate in LocalMachine\My, found $($afterCerts.Count)."
        }
        $importedThumb = $importedCerts[0].thumbprint
        $keyContainer = $importedCerts[0].key_container_name
        $uniqueKeyContainer = $importedCerts[0].unique_key_container_name
        if (-not $uniqueKeyContainer) {
            throw "Could not resolve UniqueKeyContainerName for imported certificate $importedThumb."
        }

        # Verify provider and KeySpec = 1 via certutil -store before any registry write
        $storeRes = Invoke-NativeCommand -FilePath 'certutil.exe' -Arguments @('-store', 'My', $importedThumb)
        $storeOut = $storeRes.output -join "`n"
        if ($storeRes.exit_code -ne 0) {
            throw "certutil -store My $importedThumb failed (exit=$($storeRes.exit_code))."
        }
        if ($storeOut -notmatch [regex]::Escape($CspProvider)) {
            throw "Imported certificate provider mismatch; expected '$CspProvider'."
        }
        if ($storeOut -notmatch 'KeySpec\s*=\s*1\b') {
            throw "Imported certificate KeySpec is not 1 (AT_KEYEXCHANGE)."
        }
        $steps.Add('cert_imported_and_verified')

        # Grant Read ACL on MachineKeys file and verify (check exit code AND Read permission)
        $keyFilePath = Join-Path $MachineKeysDir $uniqueKeyContainer
        if (-not (Test-Path -LiteralPath $keyFilePath)) {
            throw "MachineKeys file not found: $keyFilePath"
        }
        $grantRes = Invoke-NativeCommand -FilePath 'icacls.exe' -Arguments @($keyFilePath, '/grant', "${ServiceAccount}:R")
        if ($grantRes.exit_code -ne 0) {
            throw "icacls grant failed (exit=$($grantRes.exit_code)): $($grantRes.output -join ' ')"
        }
        $checkRes = Invoke-NativeCommand -FilePath 'icacls.exe' -Arguments @($keyFilePath)
        if ($checkRes.exit_code -ne 0) {
            throw "icacls read-back failed (exit=$($checkRes.exit_code)): $($checkRes.output -join ' ')"
        }
        $icaclsCheck = $checkRes.output -join "`n"
        $aclPattern = [regex]::Escape($ServiceAccount) + ':\([^)]*[RF][^)]*\)'
        if ($icaclsCheck -notmatch $aclPattern) {
            throw "Private key ACL verification failed: '$ServiceAccount' Read permission not present in icacls output."
        }
        $steps.Add('private_key_acl_verified')

        # Re-check port right before registry writes
        Test-PortFreeAndNotExcluded -Port $TargetPort

        # Helper to record each write in state.written_values BEFORE applying it
        $snapBySubkey = @{}
        foreach ($s in $snapshots) {
            $snapBySubkey[[string]$s.subkey] = $s
        }
        $applyWrite = {
            param([string]$SubKeyPath, [string]$ValName, $NewValue, [string]$NewKind)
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
            $script:registryModified = $true
            Set-RegistryValueWithKind -SubKeyPath $SubKeyPath -Name $safeKey -Value $NewValue -Kind $NewKind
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
                & $applyWrite $fullSub 'TcpPort' ([string]$TargetPort) 'String'
                & $applyWrite $fullSub 'TcpDynamicPorts' '' 'String'
            }
            else {
                & $applyWrite $fullSub 'Enabled' 0 'DWord'
            }
        }
        & $applyWrite $NetLibSubKey 'Certificate' $importedThumb 'String'
        $steps.Add('registry_applied')

        $restartStart = Get-Date
        Restart-Service -Name $ServiceName -Force
        $verifyRes = Wait-SqlRestartAndVerify -RestartStart $restartStart -ExpectedThumbprint $importedThumb
        $restartedDeps = Restore-DependentServices -DependentStates $dependentServices -Steps $steps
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
        $dependentServices = Get-DependentServiceStates
        $steps.Add('state_loaded')
        $stage = 'UNDO'

        # G5 order: restore ONLY written values -> read back & compare ALL snapshots -> restart & verify -> delete cert & key -> delete state
        Restore-WrittenRegistryValues -WrittenValues @($savedStateForUndo.written_values)
        Verify-RestoredRegistrySnapshots -Snapshots @($savedStateForUndo.registry_snapshots)
        $steps.Add('registry_restored_and_verified')

        $rbStart = Get-Date
        Restart-Service -Name $ServiceName -Force
        Wait-SqlRestartAndVerify -RestartStart $rbStart -ExpectedThumbprint '' -IsRestore | Out-Null
        $restartedDeps = Restore-DependentServices -DependentStates $dependentServices -Steps $steps
        $steps.Add('service_restarted_and_verified')

        Remove-ImportedCertAndKey `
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
            if ($registryModified) {
                $savedState = Get-Content -LiteralPath $StatePath -Raw -Encoding UTF8 | ConvertFrom-Json
                Restore-WrittenRegistryValues -WrittenValues @($savedState.written_values)
                Verify-RestoredRegistrySnapshots -Snapshots @($savedState.registry_snapshots)
                $steps.Add('rollback_registry_restored')
                $rbStart = Get-Date
                Restart-Service -Name $ServiceName -Force
                Wait-SqlRestartAndVerify -RestartStart $rbStart -ExpectedThumbprint '' -IsRestore | Out-Null
                [void](Restore-DependentServices -DependentStates $dependentServices -Steps $steps)
                $steps.Add('rollback_service_verified')
            }
            foreach ($ic in @($importedCerts)) {
                Remove-ImportedCertAndKey `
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
                manual_recovery = "MANUAL_RECOVERY: Restore HKLM:\$NetLibSubKey from $StatePath, restart service '$ServiceName', and only after restart succeeds remove cert '$thumbsList' from LocalMachine\My."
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
            manual_recovery = "MANUAL_RECOVERY: Restore HKLM:\$NetLibSubKey from $StatePath, restart service '$ServiceName', then delete cert '$undoThumb'."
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
