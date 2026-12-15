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

function Read-RegistryKeySnapshot {
    param([string]$SubKeyPath)
    $hklm = [Microsoft.Win32.RegistryKey]::OpenBaseKey([Microsoft.Win32.RegistryHive]::LocalMachine, [Microsoft.Win32.RegistryView]::Registry64)
    $key = $hklm.OpenSubKey($SubKeyPath, $false)
    if ($null -eq $key) {
        return $null
    }
    try {
        $values = @{}
        foreach ($name in $key.GetValueNames()) {
            $kind = $key.GetValueKind($name).ToString()
            $val = $key.GetValue($name, $null, [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
            $values[$name] = @{
                kind = $kind
                value = $val
            }
        }
        return @{
            subkey = $SubKeyPath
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
    $hklm = [Microsoft.Win32.RegistryKey]::OpenBaseKey([Microsoft.Win32.RegistryHive]::LocalMachine, [Microsoft.Win32.RegistryView]::Registry64)
    $key = $hklm.OpenSubKey($SubKeyPath, $true)
    if ($null -eq $key) {
        throw "Registry subkey not found: HKLM:\$SubKeyPath"
    }
    try {
        $regKind = [Microsoft.Win32.RegistryValueKind]::$Kind
        if ($regKind -eq [Microsoft.Win32.RegistryValueKind]::DWord) {
            $key.SetValue($Name, [int]$Value, $regKind)
        }
        elseif ($regKind -eq [Microsoft.Win32.RegistryValueKind]::String -or $regKind -eq [Microsoft.Win32.RegistryValueKind]::ExpandString) {
            $strVal = if ($null -eq $Value) { '' } else { [string]$Value }
            $key.SetValue($Name, $strVal, $regKind)
        }
        else {
            $key.SetValue($Name, $Value, $regKind)
        }
    }
    finally {
        $key.Close()
        $hklm.Close()
    }
}

function Restore-RegistrySnapshots {
    param([array]$Snapshots)
    foreach ($snap in $Snapshots) {
        $subkey = [string]$snap.subkey
        foreach ($prop in $snap.values.PSObject.Properties) {
            $name = $prop.Name
            $entry = $prop.Value
            Set-RegistryValueWithKind -SubKeyPath $subkey -Name $name -Value $entry.value -Kind ([string]$entry.kind)
        }
    }
    # Read back and compare every restored key
    foreach ($snap in $Snapshots) {
        $subkey = [string]$snap.subkey
        $current = Read-RegistryKeySnapshot -SubKeyPath $subkey
        if ($null -eq $current) {
            throw "Registry verification failed: missing subkey $subkey"
        }
        foreach ($prop in $snap.values.PSObject.Properties) {
            $name = $prop.Name
            $expected = $prop.Value
            $actual = $current.values[$name]
            if ($null -eq $actual) {
                throw "Registry verification failed: missing value $subkey\$name"
            }
            if ([string]$actual.kind -ne [string]$expected.kind) {
                throw "Registry kind mismatch on $subkey\$name : $($actual.kind) != $($expected.kind)"
            }
            if ([string]$actual.value -ne [string]$expected.value) {
                throw "Registry value mismatch on $subkey\$name : '$($actual.value)' != '$($expected.value)'"
            }
        }
    }
}

function Get-TcpIpSubKeys {
    $hklm = [Microsoft.Win32.RegistryKey]::OpenBaseKey([Microsoft.Win32.RegistryHive]::LocalMachine, [Microsoft.Win32.RegistryView]::Registry64)
    $tcpKey = $hklm.OpenSubKey($TcpSubKey, $false)
    if ($null -eq $tcpKey) {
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

function Test-PortFreeAndNotExcluded {
    param([int]$Port)
    $existing = @(Get-NetTCPConnection -LocalPort $Port -ErrorAction SilentlyContinue)
    if ($existing.Count -gt 0) {
        throw "Pre-check failed: TCP port $Port is already in use."
    }
    $netshOut = & netsh int ipv4 show excludedportrange protocol=tcp 2>&1
    if ($LASTEXITCODE -ne 0) {
        throw "Pre-check failed: netsh excludedportrange returned $LASTEXITCODE"
    }
    foreach ($line in $netshOut) {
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
            # Inverted F4: self-generated 26018 or no user-cert error; service running is sufficient once startup events settle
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
    param([string]$Thumbprint, [string]$KeyContainerName, [string]$UniqueKeyContainerName)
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
            & certutil.exe -delkey -csp $CspProvider $KeyContainerName | Out-Null
        }
        if (Test-Path -LiteralPath $keyFile) {
            throw "Failed to delete MachineKeys private key file: $keyFile"
        }
    }
    if (Test-Path -LiteralPath $certPath) {
        throw "Failed to delete certificate from LocalMachine\My: $Thumbprint"
    }
}

$startUtc = (Get-Date).ToUniversalTime().ToString('o')
$steps = [System.Collections.Generic.List[string]]::new()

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

    # Snapshot all relevant registry keys with exact kinds
    $tcpSubKeys = Get-TcpIpSubKeys
    $loopbackIpSubKey = $null
    $snapshots = [System.Collections.Generic.List[object]]::new()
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

    $existingThumbs = @(Get-ChildItem Cert:\LocalMachine\My | ForEach-Object { $_.Thumbprint.ToLowerInvariant() })
    $stateObj = @{
        schema_version = 1
        created_utc = $startUtc
        service_name = $ServiceName
        service_status = $svc.Status.ToString()
        loopback_ip_subkey = $loopbackIpSubKey
        existing_thumbprints = $existingThumbs
        registry_snapshots = $snapshots
        imported_thumbprint = ''
        key_container_name = ''
        unique_key_container_name = ''
    }
    Write-JsonAtomic -Path $StatePath -Data $stateObj
    $steps.Add('state_saved')

    $registryModified = $false
    $importedThumb = ''
    $keyContainer = ''
    $uniqueKeyContainer = ''
    $downtimeSec = 0.0

    try {
        # Import PFX with DPAPI-protected password
        $encBytes = [IO.File]::ReadAllBytes($PfxPasswordPath)
        $pwBytes = [Security.Cryptography.ProtectedData]::Unprotect($encBytes, $null, [Security.Cryptography.DataProtectionScope]::CurrentUser)
        $pfxPw = [Text.Encoding]::UTF8.GetString($pwBytes)
        [Array]::Clear($pwBytes, 0, $pwBytes.Length)

        $importOut = & certutil.exe -f -p $pfxPw -csp $CspProvider -importpfx My $PfxPath NoRoot 2>&1
        $pfxPw = $null
        if ($LASTEXITCODE -ne 0) {
            throw "certutil -importpfx failed (exit=$LASTEXITCODE): $($importOut -join ' ')"
        }

        $afterCerts = @(Get-ChildItem Cert:\LocalMachine\My | Where-Object { $existingThumbs -notcontains $_.Thumbprint.ToLowerInvariant() })
        if ($afterCerts.Count -ne 1) {
            throw "Expected exactly 1 newly imported certificate in LocalMachine\My, found $($afterCerts.Count)."
        }
        $cert = $afterCerts[0]
        $importedThumb = $cert.Thumbprint.ToLowerInvariant()

        # Verify provider and KeySpec = 1 via certutil -store before any registry write
        $storeOut = (& certutil.exe -store My $importedThumb 2>&1) -join "`n"
        if ($LASTEXITCODE -ne 0) {
            throw "certutil -store My $importedThumb failed."
        }
        if ($storeOut -notmatch [regex]::Escape($CspProvider)) {
            throw "Imported certificate provider mismatch; expected '$CspProvider'."
        }
        if ($storeOut -notmatch 'KeySpec\s*=\s*1\b') {
            throw "Imported certificate KeySpec is not 1 (AT_KEYEXCHANGE)."
        }

        $cspInfo = $cert.PrivateKey.CspKeyContainerInfo
        $keyContainer = [string]$cspInfo.KeyContainerName
        $uniqueKeyContainer = [string]$cspInfo.UniqueKeyContainerName
        if (-not $uniqueKeyContainer) {
            throw "Could not resolve UniqueKeyContainerName for imported certificate $importedThumb."
        }

        $stateObj['imported_thumbprint'] = $importedThumb
        $stateObj['key_container_name'] = $keyContainer
        $stateObj['unique_key_container_name'] = $uniqueKeyContainer
        Write-JsonAtomic -Path $StatePath -Data $stateObj
        $steps.Add('cert_imported_and_verified')

        # Grant Read ACL on MachineKeys file and verify
        $keyFilePath = Join-Path $MachineKeysDir $uniqueKeyContainer
        if (-not (Test-Path -LiteralPath $keyFilePath)) {
            throw "MachineKeys file not found: $keyFilePath"
        }
        $icaclsGrant = & icacls.exe $keyFilePath /grant "${ServiceAccount}:R" 2>&1
        if ($LASTEXITCODE -ne 0) {
            throw "icacls grant failed (exit=$LASTEXITCODE): $($icaclsGrant -join ' ')"
        }
        $icaclsCheck = (& icacls.exe $keyFilePath 2>&1) -join "`n"
        if ($icaclsCheck -notmatch [regex]::Escape($ServiceAccount)) {
            throw "Private key ACL verification failed: '$ServiceAccount' not present in icacls output."
        }
        $steps.Add('private_key_acl_verified')

        # Re-check port right before registry writes
        Test-PortFreeAndNotExcluded -Port $TargetPort

        # Apply D1 + Certificate (ForceEncryption stays untouched)
        $registryModified = $true
        Set-RegistryValueWithKind -SubKeyPath $TcpSubKey -Name 'Enabled' -Value 1 -Kind 'DWord'
        Set-RegistryValueWithKind -SubKeyPath $TcpSubKey -Name 'ListenOnAllIPs' -Value 0 -Kind 'DWord'
        foreach ($sub in $tcpSubKeys) {
            $fullSub = "$TcpSubKey\$sub"
            if ($sub -eq 'IPAll') {
                Set-RegistryValueWithKind -SubKeyPath $fullSub -Name 'TcpPort' -Value '' -Kind 'String'
                Set-RegistryValueWithKind -SubKeyPath $fullSub -Name 'TcpDynamicPorts' -Value '' -Kind 'String'
            }
            elseif ($sub -eq $loopbackIpSubKey) {
                Set-RegistryValueWithKind -SubKeyPath $fullSub -Name 'Enabled' -Value 1 -Kind 'DWord'
                Set-RegistryValueWithKind -SubKeyPath $fullSub -Name 'TcpPort' -Value ([string]$TargetPort) -Kind 'String'
                Set-RegistryValueWithKind -SubKeyPath $fullSub -Name 'TcpDynamicPorts' -Value '' -Kind 'String'
            }
            else {
                Set-RegistryValueWithKind -SubKeyPath $fullSub -Name 'Enabled' -Value 0 -Kind 'DWord'
            }
        }
        Set-RegistryValueWithKind -SubKeyPath $NetLibSubKey -Name 'Certificate' -Value $importedThumb -Kind 'String'
        $steps.Add('registry_applied')

        $restartStart = Get-Date
        Restart-Service -Name $ServiceName -Force
        $verifyRes = Wait-SqlRestartAndVerify -RestartStart $restartStart -ExpectedThumbprint $importedThumb
        $downtimeSec = [math]::Round(((Get-Date) - $restartStart).TotalSeconds, 2)
        $steps.Add('service_restarted_and_verified')

        Write-JsonAtomic -Path $ResultPath -Data @{
            status = 'PASS'
            mode = 'Apply'
            started_utc = $startUtc
            finished_utc = (Get-Date).ToUniversalTime().ToString('o')
            downtime_sec = $downtimeSec
            thumbprint = $importedThumb
            loopback_ip_subkey = $loopbackIpSubKey
            verification = $verifyRes
            steps = $steps
        }
    }
    catch {
        $errMsg = $_.Exception.Message
        $steps.Add("error: $errMsg")
        try {
            if ($registryModified) {
                $savedState = Get-Content -LiteralPath $StatePath -Raw -Encoding UTF8 | ConvertFrom-Json
                Restore-RegistrySnapshots -Snapshots $savedState.registry_snapshots
                $steps.Add('rollback_registry_restored')
                $rbStart = Get-Date
                Restart-Service -Name $ServiceName -Force
                Wait-SqlRestartAndVerify -RestartStart $rbStart -ExpectedThumbprint '' -IsRestore | Out-Null
                $steps.Add('rollback_service_verified')
            }
            Remove-ImportedCertAndKey -Thumbprint $importedThumb -KeyContainerName $keyContainer -UniqueKeyContainerName $uniqueKeyContainer
            $steps.Add('rollback_cert_deleted')

            $rolledBackState = "$StatePath.rolled_back.json"
            Move-Item -LiteralPath $StatePath -Destination $rolledBackState -Force
            Write-JsonAtomic -Path $ResultPath -Data @{
                status = 'ROLLED_BACK'
                mode = 'Apply'
                error = $errMsg
                started_utc = $startUtc
                finished_utc = (Get-Date).ToUniversalTime().ToString('o')
                steps = $steps
            }
        }
        catch {
            $rbErr = $_.Exception.Message
            Write-JsonAtomic -Path $ResultPath -Data @{
                status = 'CRASHED'
                mode = 'Apply'
                error = $errMsg
                rollback_error = $rbErr
                manual_recovery = "MANUAL_RECOVERY: Restore HKLM:\$NetLibSubKey from $StatePath, restart service '$ServiceName', and only after restart succeeds remove cert '$importedThumb' from LocalMachine\My."
                started_utc = $startUtc
                finished_utc = (Get-Date).ToUniversalTime().ToString('o')
                steps = $steps
            }
        }
    }
    finally {
        if ($PfxPath -and (Test-Path -LiteralPath $PfxPath)) {
            Remove-Item -LiteralPath $PfxPath -Force -ErrorAction SilentlyContinue
        }
        if ($PfxPasswordPath -and (Test-Path -LiteralPath $PfxPasswordPath)) {
            Remove-Item -LiteralPath $PfxPasswordPath -Force -ErrorAction SilentlyContinue
        }
    }
}
elseif ($Mode -eq 'Undo') {
    if (-not (Test-Path -LiteralPath $StatePath)) {
        throw "Undo failed: state file not found at $StatePath."
    }
    $savedState = Get-Content -LiteralPath $StatePath -Raw -Encoding UTF8 | ConvertFrom-Json
    $steps.Add('state_loaded')

    try {
        # G5 order: restore registry -> read back & compare -> restart & verify -> delete cert & key -> delete state
        Restore-RegistrySnapshots -Snapshots $savedState.registry_snapshots
        $steps.Add('registry_restored_and_verified')

        $rbStart = Get-Date
        Restart-Service -Name $ServiceName -Force
        Wait-SqlRestartAndVerify -RestartStart $rbStart -ExpectedThumbprint '' -IsRestore | Out-Null
        $steps.Add('service_restarted_and_verified')

        Remove-ImportedCertAndKey `
            -Thumbprint ([string]$savedState.imported_thumbprint) `
            -KeyContainerName ([string]$savedState.key_container_name) `
            -UniqueKeyContainerName ([string]$savedState.unique_key_container_name)
        $steps.Add('cert_and_key_deleted')

        Remove-Item -LiteralPath $StatePath -Force
        $steps.Add('state_deleted')

        Write-JsonAtomic -Path $ResultPath -Data @{
            status = 'PASS'
            mode = 'Undo'
            started_utc = $startUtc
            finished_utc = (Get-Date).ToUniversalTime().ToString('o')
            reminder = 'Run non-elevated fixture teardown (sql_test_fixture_db.ps1 -Op teardown) if not already run.'
            steps = $steps
        }
    }
    catch {
        $errMsg = $_.Exception.Message
        Write-JsonAtomic -Path $ResultPath -Data @{
            status = 'CRASHED'
            mode = 'Undo'
            error = $errMsg
            manual_recovery = "MANUAL_RECOVERY: Restore HKLM:\$NetLibSubKey from $StatePath, restart service '$ServiceName', then delete cert '$($savedState.imported_thumbprint)'."
            started_utc = $startUtc
            finished_utc = (Get-Date).ToUniversalTime().ToString('o')
            steps = $steps
        }
    }
}
