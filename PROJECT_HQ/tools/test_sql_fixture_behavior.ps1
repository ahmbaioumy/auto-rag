<#
.SYNOPSIS
    Real standard-user behavior test suite for sql_test_fixture_core.psm1 (WO-G1-SQL S2 fix2).
    Uses a scratch HKCU:\Software\AutoRAG_TestFixture_<random> key and fake OS ops fed from
    captured real outputs in autorag/tests/fixtures/real_outputs/ (zero HKLM, zero real
    service/cert-store side effects). Exits 0 on all PASS, non-zero on any failure.
#>
[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

Add-Type -AssemblyName System.Security
Import-Module -Name (Join-Path $PSScriptRoot 'sql_test_fixture_core.psm1') -Force
. (Join-Path $PSScriptRoot 'sql_test_fixture_reglib.ps1')

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$FixturesDir = Join-Path $RepoRoot 'autorag\tests\fixtures\real_outputs'

# Load captured real outputs (Finding 5b: zero hand-written OS formats)
$script:RealCertutilV = @(Get-Content -LiteralPath (Join-Path $FixturesDir 'certutil_v_store_csp.txt') -Encoding UTF8)
$script:RealIcaclsOk = @(Get-Content -LiteralPath (Join-Path $FixturesDir 'icacls_readback.txt') -Encoding UTF8)
$script:RealNetshOk = @(Get-Content -LiteralPath (Join-Path $FixturesDir 'netsh_excludedportrange.txt') -Encoding UTF8)
$script:RealSysMessages = Get-Content -LiteralPath (Join-Path $FixturesDir 'sys_messages_1033.json') -Raw -Encoding UTF8 | ConvertFrom-Json

function Format-SysMessage {
    param([string]$Id, [object[]]$ArgsList = @())
    $tpl = [string]$script:RealSysMessages.$Id
    if ($Id -eq '26013') { return ($tpl -replace '%hs', [string]$ArgsList[0]) }
    if ($Id -eq '26014') { return ($tpl -replace '%hs', [string]$ArgsList[0]) }
    if ($Id -eq '26018') { return $tpl }
    if ($Id -eq '26022') {
        $s = $tpl
        $s = ([regex]'%s').Replace($s, [string]$ArgsList[0], 1)
        $s = ([regex]'%s').Replace($s, [string]$ArgsList[1], 1)
        $s = ([regex]'%d').Replace($s, [string]$ArgsList[2], 1)
        $s = ([regex]'%d').Replace($s, [string]$ArgsList[3], 1)
        return $s
    }
    return $tpl
}

$script:PassedCases = [System.Collections.Generic.List[string]]::new()
$script:FailedCases = [System.Collections.Generic.List[string]]::new()
$script:SkippedCases = [System.Collections.Generic.List[string]]::new()

function Assert-True {
    param([bool]$Condition, [string]$Message)
    if (-not $Condition) {
        throw "ASSERTION FAILED: $Message"
    }
}

function Assert-Equal {
    param($Expected, $Actual, [string]$Message)
    if ($Expected -ne $Actual) {
        throw "ASSERTION FAILED: $Message (expected='$Expected', actual='$Actual')"
    }
}

function New-ScratchHkcuTree {
    param(
        [string]$BasePath,
        [switch]$OmitLoopbackIp,
        [switch]$OmitNetLib
    )
    $hkcu = [Microsoft.Win32.RegistryKey]::OpenBaseKey([Microsoft.Win32.RegistryHive]::CurrentUser, [Microsoft.Win32.RegistryView]::Registry64)
    try {
        $base = $hkcu.CreateSubKey($BasePath)
        $base.SetValue('LoginMode', [int]2, [Microsoft.Win32.RegistryValueKind]::DWord)
        $base.Close()

        if ($OmitNetLib) { return }

        $net = $hkcu.CreateSubKey("$BasePath\SuperSocketNetLib")
        $net.SetValue('', 'default-netlib-val', [Microsoft.Win32.RegistryValueKind]::String)
        $net.SetValue('Certificate', '', [Microsoft.Win32.RegistryValueKind]::String)
        $net.SetValue('ForceEncryption', [int]0, [Microsoft.Win32.RegistryValueKind]::DWord)
        $net.SetValue('AcceptedSPNs', [string[]]@(), [Microsoft.Win32.RegistryValueKind]::MultiString)
        $net.SetValue('SingleMulti', [string[]]@('only-one'), [Microsoft.Win32.RegistryValueKind]::MultiString)
        $net.SetValue('TestMulti', [string[]]@('alpha', 'beta', 'gamma'), [Microsoft.Win32.RegistryValueKind]::MultiString)
        $net.SetValue('TestBin', [byte[]]@(0x01, 0xA5, 0xFF, 0x00, 0x42), [Microsoft.Win32.RegistryValueKind]::Binary)
        $net.Close()

        $np = $hkcu.CreateSubKey("$BasePath\SuperSocketNetLib\Np")
        $np.SetValue('Enabled', [int]0, [Microsoft.Win32.RegistryValueKind]::DWord)
        $np.Close()

        $tcp = $hkcu.CreateSubKey("$BasePath\SuperSocketNetLib\Tcp")
        $tcp.SetValue('Enabled', [int]0, [Microsoft.Win32.RegistryValueKind]::DWord)
        $tcp.SetValue('ListenOnAllIPs', [int]1, [Microsoft.Win32.RegistryValueKind]::DWord)
        $tcp.Close()

        $ip1 = $hkcu.CreateSubKey("$BasePath\SuperSocketNetLib\Tcp\IP1")
        $ip1.SetValue('IpAddress', '192.168.0.168', [Microsoft.Win32.RegistryValueKind]::String)
        $ip1.SetValue('Enabled', [int]1, [Microsoft.Win32.RegistryValueKind]::DWord)
        $ip1.Close()

        $ip2 = $hkcu.CreateSubKey("$BasePath\SuperSocketNetLib\Tcp\IP2")
        $ip2.SetValue('IpAddress', '::1', [Microsoft.Win32.RegistryValueKind]::String)
        $ip2.SetValue('Enabled', [int]1, [Microsoft.Win32.RegistryValueKind]::DWord)
        $ip2.Close()

        if (-not $OmitLoopbackIp) {
            # Deliberately omit TcpPort here so Apply CREATES TcpPort, testing delete-on-rollback/Undo!
            $ip12 = $hkcu.CreateSubKey("$BasePath\SuperSocketNetLib\Tcp\IP12")
            $ip12.SetValue('IpAddress', '127.0.0.1', [Microsoft.Win32.RegistryValueKind]::String)
            $ip12.SetValue('Enabled', [int]0, [Microsoft.Win32.RegistryValueKind]::DWord)
            $ip12.SetValue('TcpDynamicPorts', '0', [Microsoft.Win32.RegistryValueKind]::String)
            $ip12.Close()
        }

        $ipAll = $hkcu.CreateSubKey("$BasePath\SuperSocketNetLib\Tcp\IPAll")
        $ipAll.SetValue('TcpPort', '', [Microsoft.Win32.RegistryValueKind]::String)
        $ipAll.SetValue('TcpDynamicPorts', '0', [Microsoft.Win32.RegistryValueKind]::String)
        $ipAll.Close()
    }
    finally {
        $hkcu.Close()
    }
}

function Remove-ScratchHkcuTree {
    param([string]$BasePath)
    $hkcu = [Microsoft.Win32.RegistryKey]::OpenBaseKey([Microsoft.Win32.RegistryHive]::CurrentUser, [Microsoft.Win32.RegistryView]::Registry64)
    try {
        $hkcu.DeleteSubKeyTree($BasePath, $false)
    }
    finally {
        $hkcu.Close()
    }
}

function Export-FullHkcuTree {
    param([string]$BasePath)
    $hkcu = [Microsoft.Win32.RegistryKey]::OpenBaseKey([Microsoft.Win32.RegistryHive]::CurrentUser, [Microsoft.Win32.RegistryView]::Registry64)
    $result = @{}
    function Walk-Key([string]$SubPath) {
        $k = $hkcu.OpenSubKey($SubPath, $false)
        if ($null -eq $k) { return }
        try {
            $vals = @{}
            foreach ($vn in ($k.GetValueNames() | Sort-Object)) {
                $kind = $k.GetValueKind($vn).ToString()
                $val = $k.GetValue($vn, $null, [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
                $safeKey = ConvertTo-SnapshotValueKey -Name $vn
                $enc = Encode-RegistryValueForJson -Value $val -Kind $kind
                if ($kind -eq 'MultiString') { $enc = [string[]]$enc }
                $vals[$safeKey] = @{
                    kind = $kind
                    value = $enc
                }
            }
            $result[$SubPath] = $vals
            foreach ($child in ($k.GetSubKeyNames() | Sort-Object)) {
                Walk-Key "$SubPath\$child"
            }
        }
        finally {
            $k.Close()
        }
    }
    try {
        Walk-Key $BasePath
        return ($result | ConvertTo-Json -Depth 12 -Compress)
    }
    finally {
        $hkcu.Close()
    }
}

function New-FakeEnv {
    param(
        [string]$BasePath,
        [string]$TempDir,
        [hashtable]$Overrides = @{}
    )
    $existingThumb = '55f6182c000000000000000000000000000000f4'
    $newThumb = '11223344556677889900aabbccddeeff00112233'
    $secondNewThumb = 'ffeeddccbbaa99887766554433221100ffeeddcc'

    $fake = @{
        is_elevated = $true
        current_user_sid = 'S-1-5-21-1000-2000-3000-1001'
        service_status = 'Running'
        dependents = @(@{ name = 'SQLAgent$SQLEXPRESS'; status = 'Running' }, @{ name = 'StoppedDep'; status = 'Stopped' })
        restarted_deps = [System.Collections.Generic.List[string]]::new()
        certs = [System.Collections.Generic.List[string]]::new()
        key_files = [System.Collections.Generic.HashSet[string]]::new()
        calls = [System.Collections.Generic.List[string]]::new()
        restart_count = 0
        port_check_count = 0
        # Fault switches
        fail_import = $false
        import_two_certs = $false
        fail_cng = $false
        fail_provider = $false
        fail_keyspec = $false
        fail_key_names = $false
        fail_icacls_grant = $false
        fail_icacls_readback_no_r = $false
        fail_port_initial = $false
        fail_port_excluded = $false
        fail_port_recheck = $false
        fail_at_write_idx = 0
        fail_restart = $false
        fail_f4_26018 = $false
        fail_f4_26018_with_valid = $false
        fail_f4_26014 = $false
        fail_f4_wrong_thumb = $false
        fail_f4_non_loopback_listener = $false
        use_errorlog_only = $false
        fail_errorlog_26018 = $false
        errorlog_wrong_thumb = $false
        errorlog_nonloopback = $false
        errorlog_with_26018 = $false
        errorlog_throw_polls = 0
        errorlog_reads = 0
        restore_listen_only = $false
        fail_restore_verify = $false
        fail_f4_nonloopback_26022_event = $false
        fail_cng_with_names = $false
        delkey_ineffective = $false
        inject_drift_on_restart = $false
        fail_restore_restart = $false
        post_apply_listening = $false
        delkey_fallback_needed = $false
        new_thumb = $newThumb
        existing_thumb = $existingThumb
    }
    $fake.certs.Add($existingThumb)
    foreach ($k in $Overrides.Keys) {
        $fake[$k] = $Overrides[$k]
    }

    $pfxPath = Join-Path $TempDir 'srv.pfx'
    $dpapiPath = Join-Path $TempDir 'pfx.pw.dpapi'
    [IO.File]::WriteAllBytes($pfxPath, [byte[]]@(0x30, 0x82, 0x01, 0x00))
    $pwBytes = [Text.Encoding]::UTF8.GetBytes('TestOnlyThrowawayPfxSecret123!')
    $dpapiBytes = [Security.Cryptography.ProtectedData]::Protect($pwBytes, $null, [Security.Cryptography.DataProtectionScope]::CurrentUser)
    [IO.File]::WriteAllBytes($dpapiPath, $dpapiBytes)

    $certVFixture = $script:RealCertutilV
    $icaclsFixture = $script:RealIcaclsOk
    $netshFixture = $script:RealNetshOk
    $msg26013Good = Format-SysMessage -Id '26013' -ArgsList @($newThumb)
    $msg26013Wrong = Format-SysMessage -Id '26013' -ArgsList @('deadbeefdeadbeefdeadbeefdeadbeefdeadbeef')
    $msg26014 = Format-SysMessage -Id '26014' -ArgsList @($newThumb)
    $msg26018 = Format-SysMessage -Id '26018'
    $msg26022Loop = Format-SysMessage -Id '26022' -ArgsList @('127.0.0.1', 'ipv4', 14330, 1)
    $msg26022Other = Format-SysMessage -Id '26022' -ArgsList @('192.168.0.168', 'ipv4', 14330, 1)
    $msg26022Any = Format-SysMessage -Id '26022' -ArgsList @('any', 'ipv4', 1433, 1)

    $ops = @{
        RegistryHive = [Microsoft.Win32.RegistryHive]::CurrentUser
        RegistryView = [Microsoft.Win32.RegistryView]::Registry64
        BaseSqlKey = $BasePath
        MachineKeysDir = $TempDir
        ServiceWaitTimeoutSec = 2
        LogVerifyTimeoutSec = 1
        SleepMs = { param([int]$Ms) }.GetNewClosure()
        OnBeforeRegistryWrite = {
            param([string]$Sub, [string]$Val, [int]$Idx)
            $fake.calls.Add("reg_write:${Idx}:${Sub}\${Val}")
            if ($fake.fail_at_write_idx -gt 0 -and $Idx -eq $fake.fail_at_write_idx) {
                throw "Injected failure before registry write #$Idx ($Sub\$Val)"
            }
        }.GetNewClosure()
        TestIsElevated = {
            $fake.calls.Add('test_elevated')
            return [bool]$fake.is_elevated
        }.GetNewClosure()
        GetCurrentUserSid = {
            return [string]$fake.current_user_sid
        }.GetNewClosure()
        UnprotectDpapi = {
            param([byte[]]$EncBytes)
            $fake.calls.Add('unprotect_dpapi')
            return ,([byte[]][Security.Cryptography.ProtectedData]::Unprotect(
                $EncBytes, $null, [Security.Cryptography.DataProtectionScope]::CurrentUser
            ))
        }.GetNewClosure()
        GetServiceStatus = {
            param([string]$Name)
            $fake.calls.Add("get_service:$Name")
            return [string]$fake.service_status
        }.GetNewClosure()
        GetDependentServices = {
            param([string]$Name)
            $fake.calls.Add("get_dependents:$Name")
            return $fake.dependents
        }.GetNewClosure()
        StartService = {
            param([string]$Name, [int]$WaitSec)
            $fake.calls.Add("start_dep:$Name")
            $fake.restarted_deps.Add($Name)
            return $true
        }.GetNewClosure()
        RestartService = {
            param([string]$Name)
            $fake.restart_count++
            $n = $fake.restart_count
            $fake.calls.Add("restart_service#$n`:$Name")
            if ($n -eq 1 -and $fake.inject_drift_on_restart) {
                # Inject an unexpected value in SuperSocketNetLib so rollback read-back MUST catch it (kills M2)
                $hkcu = [Microsoft.Win32.RegistryKey]::OpenBaseKey([Microsoft.Win32.RegistryHive]::CurrentUser, [Microsoft.Win32.RegistryView]::Registry64)
                $k = $hkcu.OpenSubKey("$BasePath\SuperSocketNetLib", $true)
                $k.SetValue('StrayDriftValue', [int]999, [Microsoft.Win32.RegistryValueKind]::DWord)
                $k.Close(); $hkcu.Close()
                throw "Injected failure with stray registry drift"
            }
            if ($n -eq 1 -and $fake.fail_restart) {
                throw "Injected RestartService failure on call #$n"
            }
            if ($n -ge 2 -and $fake.fail_restore_restart) {
                throw "Injected restore RestartService failure on call #$n"
            }
            if ($n -eq 1 -and -not $fake.fail_f4_26018 -and -not $fake.fail_f4_26014 -and -not $fake.fail_errorlog_26018) {
                $fake.post_apply_listening = $true
            }
            else {
                $fake.post_apply_listening = $false
            }
        }.GetNewClosure()
        ListCertThumbprints = {
            return @($fake.certs)
        }.GetNewClosure()
        ImportPfx = {
            param([string]$Pfx, [string]$Pw, [string]$Csp)
            $fake.calls.Add('import_pfx')
            if ($fake.fail_import) {
                return @{ exit_code = 1; output = @('CertUtil: -importPFX command FAILED') }
            }
            $fake.certs.Add($newThumb)
            [void]$fake.key_files.Add("ukc_$newThumb")
            if ($fake.import_two_certs) {
                $fake.certs.Add($secondNewThumb)
                [void]$fake.key_files.Add("ukc_$secondNewThumb")
            }
            return @{ exit_code = 0; output = @('CertUtil: -importPFX command completed successfully.') }
        }.GetNewClosure()
        GetCertKeyInfo = {
            param([string]$Thumb)
            $fake.calls.Add("get_key_info:$Thumb")
            if ($fake.fail_cng_with_names) {
                return @{ is_cng = $true; key_container_name = "kc_$Thumb"; unique_key_container_name = "ukc_$Thumb"; provider_name = ''; key_number = '' }
            }
            if ($fake.fail_cng) {
                return @{ is_cng = $true; key_container_name = ''; unique_key_container_name = ''; provider_name = ''; key_number = '' }
            }
            if ($fake.fail_key_names) {
                return @{ is_cng = $false; key_container_name = ''; unique_key_container_name = ''; provider_name = ''; key_number = '' }
            }
            return @{
                is_cng = $false
                key_container_name = "kc_$Thumb"
                unique_key_container_name = "ukc_$Thumb"
                provider_name = 'Microsoft Enhanced RSA and AES Cryptographic Provider'
                key_number = 'Exchange'
            }
        }.GetNewClosure()
        VerifyCertStore = {
            param([string]$Thumb)
            $fake.calls.Add("verify_cert_store:$Thumb")
            $lines = @($certVFixture)
            if ($fake.fail_provider) {
                $lines = @($lines | ForEach-Object { $_ -replace 'Microsoft Enhanced RSA and AES Cryptographic Provider', 'Microsoft Software Key Storage Provider' })
            }
            if ($fake.fail_keyspec) {
                $lines = @($lines | ForEach-Object { $_ -replace 'KeySpec = 1 -- AT_KEYEXCHANGE', 'KeySpec = 2 -- AT_SIGNATURE' })
            }
            return @{ exit_code = 0; output = $lines }
        }.GetNewClosure()
        TestMachineKeyFile = {
            param([string]$UniqueName)
            return $fake.key_files.Contains($UniqueName)
        }.GetNewClosure()
        GrantMachineKeyAcl = {
            param([string]$UniqueName, [string]$Account)
            $fake.calls.Add("icacls_grant:$UniqueName")
            if ($fake.fail_icacls_grant) {
                return @{ exit_code = 5; output = @('Access is denied.') }
            }
            return @{ exit_code = 0; output = @("processed file: $UniqueName") }
        }.GetNewClosure()
        ReadMachineKeyAcl = {
            param([string]$UniqueName)
            $fake.calls.Add("icacls_read:$UniqueName")
            if ($fake.fail_icacls_readback_no_r) {
                # Service name IS present, but WITHOUT R/F permission (kills mutant M8!)
                $bad = @($icaclsFixture | ForEach-Object { $_ -replace ':\(R\)', ':(WD)' })
                return @{ exit_code = 0; output = $bad }
            }
            return @{ exit_code = 0; output = $icaclsFixture }
        }.GetNewClosure()
        TestCertExists = {
            param([string]$Thumb)
            return $fake.certs.Contains($Thumb)
        }.GetNewClosure()
        RemoveCert = {
            param([string]$Thumb)
            $fake.calls.Add("remove_cert:$Thumb")
            [void]$fake.certs.Remove($Thumb)
            if (-not $fake.delkey_fallback_needed) {
                [void]$fake.key_files.Remove("ukc_$Thumb")
            }
        }.GetNewClosure()
        DelKeyCsp = {
            param([string]$Csp, [string]$Kc)
            $fake.calls.Add("delkey_csp:$Kc")
            $thumb = $Kc -replace '^kc_', ''
            if (-not $fake.delkey_ineffective) {
                [void]$fake.key_files.Remove("ukc_$thumb")
            }
            return @{ exit_code = 0; output = @('CertUtil: -delkey command completed successfully.') }
        }.GetNewClosure()
        GetTcpListeners = {
            param([int]$Port)
            if ($fake.post_apply_listening) {
                if ($fake.fail_f4_non_loopback_listener) {
                    return @(
                        [pscustomobject]@{ LocalAddress = '127.0.0.1'; LocalPort = $Port; State = 'Listen' },
                        [pscustomobject]@{ LocalAddress = '192.168.0.168'; LocalPort = $Port; State = 'Listen' }
                    )
                }
                return @([pscustomobject]@{ LocalAddress = '127.0.0.1'; LocalPort = $Port; State = 'Listen' })
            }
            $fake.port_check_count++
            if ($fake.fail_port_initial -and $fake.port_check_count -eq 1) {
                return @([pscustomobject]@{ LocalAddress = '0.0.0.0'; LocalPort = $Port; State = 'Listen' })
            }
            if ($fake.fail_port_recheck -and $fake.port_check_count -ge 2) {
                return @([pscustomobject]@{ LocalAddress = '0.0.0.0'; LocalPort = $Port; State = 'Listen' })
            }
            return @()
        }.GetNewClosure()
        GetExcludedPortRanges = {
            if ($fake.fail_port_excluded) {
                return @{ exit_code = 0; output = (@($netshFixture) + @('     14300       14400')) }
            }
            return @{ exit_code = 0; output = $netshFixture }
        }.GetNewClosure()
        GetWinEvents = {
            param([string]$ProviderName, [datetime]$StartTime)
            if ($fake.use_errorlog_only -or $fake.fail_errorlog_26018) {
                return @()
            }
            if ($fake.fail_restore_verify -and $fake.restart_count -ge 2) {
                return @()
            }
            if ($fake.restart_count -eq 1 -and $fake.fail_f4_nonloopback_26022_event) {
                return @(
                    [pscustomobject]@{ Id = 26013; Message = $msg26013Good },
                    [pscustomobject]@{ Id = 26022; Message = $msg26022Other }
                )
            }
            if ($fake.restart_count -eq 1 -and $fake.fail_f4_26018_with_valid) {
                # 26018 alongside 26013+26022 (kills mutant M7!)
                return @(
                    [pscustomobject]@{ Id = 26013; Message = $msg26013Good },
                    [pscustomobject]@{ Id = 26022; Message = $msg26022Loop },
                    [pscustomobject]@{ Id = 26018; Message = $msg26018 }
                )
            }
            if ($fake.restart_count -eq 1 -and $fake.fail_f4_26018) {
                return @([pscustomobject]@{ Id = 26018; Message = $msg26018 })
            }
            if ($fake.restart_count -eq 1 -and $fake.fail_f4_26014) {
                return @([pscustomobject]@{ Id = 26014; Message = $msg26014 })
            }
            if ($fake.restart_count -eq 1 -and $fake.fail_f4_wrong_thumb) {
                # Wrong thumbprint in 26013 (kills mutant M10!)
                return @(
                    [pscustomobject]@{ Id = 26013; Message = $msg26013Wrong },
                    [pscustomobject]@{ Id = 26022; Message = $msg26022Loop }
                )
            }
            if ($fake.post_apply_listening) {
                return @(
                    [pscustomobject]@{ Id = 26013; Message = $msg26013Good },
                    [pscustomobject]@{ Id = 26022; Message = $msg26022Loop }
                )
            }
            return @([pscustomobject]@{ Id = 26018; Message = $msg26018 })
        }.GetNewClosure()
        ReadErrorLogTail = {
            param([string]$P)
            $oldTs = (Get-Date).AddMinutes(-10).ToString('yyyy-MM-dd HH:mm:ss.ff')
            $nowTs = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss.ff')
            $fake.errorlog_reads++
            if ($fake.errorlog_reads -le $fake.errorlog_throw_polls) {
                throw [IO.IOException]::new('simulated transient ERRORLOG sharing violation')
            }
            if ($fake.fail_restore_verify -and $fake.restart_count -ge 2) {
                return ''
            }
            if ($fake.restore_listen_only -and $fake.restart_count -ge 2) {
                # Only the 'Server is listening on' line is available after restore (kills mutant N14)
                return "$nowTs Server      $msg26022Any`r`n"
            }
            if ($fake.fail_errorlog_26018) {
                return "$nowTs spid12s     $msg26018`r`n"
            }
            if ($fake.use_errorlog_only) {
                if ($fake.post_apply_listening) {
                    $goodMsg = if ($fake.errorlog_wrong_thumb) { $msg26013Wrong } else { $msg26013Good }
                    # Include an OLD pre-restart 26018 line to prove time filtering ignores it!
                    $txt = "$oldTs spid10s     $msg26018`r`n$nowTs spid12s     $goodMsg`r`n$nowTs Server      $msg26022Loop`r`n"
                    if ($fake.errorlog_nonloopback) { $txt += "$nowTs Server      $msg26022Other`r`n" }
                    if ($fake.errorlog_with_26018) { $txt += "$nowTs spid12s     $msg26018`r`n" }
                    return $txt
                }
                return "$nowTs spid12s     $msg26018`r`n"
            }
            return ''
        }.GetNewClosure()
    }

    return @{
        ops = $ops
        fake = $fake
        pfx_path = $pfxPath
        dpapi_path = $dpapiPath
        state_path = Join-Path $TempDir 'state.json'
        result_path = Join-Path $TempDir 'result.json'
    }
}

function Skip-IfElevated {
    # The core-path override is honoured only when NOT elevated. A CI runner (windows-latest) is always an
    # elevated admin, so this case cannot be exercised there; it still runs on a standard-user dev PC.
    if (([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'SKIP: process is elevated (CI runner); core-path override is only honoured when not elevated'
    }
}

function Invoke-Case {
    param(
        [string]$Name,
        [scriptblock]$Body
    )
    $guid = [guid]::NewGuid().ToString('N').Substring(0, 12)
    $basePath = "Software\AutoRAG_TestFixture_$guid"
    $tempDir = Join-Path ([IO.Path]::GetTempPath()) "autorag_bhv_$guid"
    New-Item -ItemType Directory -Path $tempDir -Force | Out-Null
    try {
        & $Body $basePath $tempDir
        $script:PassedCases.Add($Name)
    }
    catch {
        if ($_.Exception.Message -like 'SKIP:*') { $script:SkippedCases.Add("${Name}: $($_.Exception.Message)") }
        else { $script:FailedCases.Add("${Name}: $($_.Exception.Message)") }
    }
    finally {
        Remove-ScratchHkcuTree -BasePath $basePath
        if (Test-Path -LiteralPath $tempDir) {
            Remove-Item -LiteralPath $tempDir -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
}

# =============================================================================
# (a) Happy paths: WinEvent AND ERRORLOG-only F4 verification
# =============================================================================
Invoke-Case -Name 'a_happy_path_apply_winevent' -Body {
    param($basePath, $tempDir)
    New-ScratchHkcuTree -BasePath $basePath
    $envObj = New-FakeEnv -BasePath $basePath -TempDir $tempDir
    Invoke-SqlTestFixtureAdmin -Mode Apply -PfxPath $envObj.pfx_path -PfxPasswordPath $envObj.dpapi_path `
        -StatePath $envObj.state_path -ResultPath $envObj.result_path -RepoRoot $tempDir -ExpectedUserSid $envObj.fake.current_user_sid -Ops $envObj.ops

    Assert-True (Test-Path -LiteralPath $envObj.result_path) 'Result JSON must exist'
    $res = Get-Content -LiteralPath $envObj.result_path -Raw | ConvertFrom-Json
    Assert-Equal 'PASS' $res.status 'Apply happy path must return PASS'
    Assert-Equal 'winevent' $res.verification.source 'Source should be winevent'
    Assert-Equal $envObj.fake.new_thumb $res.thumbprint 'Thumbprint must match'
    Assert-Equal 'IP12' $res.loopback_ip_subkey 'Loopback subkey must be resolved by IpAddress'
    Assert-True (-not (Test-Path -LiteralPath $envObj.pfx_path)) 'PFX must be deleted'
    Assert-True (-not (Test-Path -LiteralPath $envObj.dpapi_path)) 'DPAPI file must be deleted'
    Assert-True (Test-Path -LiteralPath $envObj.state_path) 'State file must stay for Undo'
    Assert-True ($envObj.fake.restarted_deps.Contains('SQLAgent$SQLEXPRESS')) 'Running dependent service must be restarted'
    Assert-True (-not $envObj.fake.restarted_deps.Contains('StoppedDep')) 'Stopped dependent service must NOT be started'

    # Verify empty and 1-element MultiStrings were serialized as JSON arrays [] and ["only-one"]
    $stateRaw = Get-Content -LiteralPath $envObj.state_path -Raw
    Assert-True ($stateRaw -match '"AcceptedSPNs"\s*:\s*\{\s*"value"\s*:\s*\[\s*\]|"AcceptedSPNs"\s*:\s*\{\s*"kind"\s*:\s*"MultiString"\s*,\s*"value"\s*:\s*\[\s*\]') 'Empty MultiString must serialize as JSON array []'
    Assert-True ($stateRaw -match '"only-one"') 'SingleMulti value preserved'
}

Invoke-Case -Name 'a_happy_path_apply_errorlog_only' -Body {
    param($basePath, $tempDir)
    New-ScratchHkcuTree -BasePath $basePath
    $envObj = New-FakeEnv -BasePath $basePath -TempDir $tempDir -Overrides @{ use_errorlog_only = $true }
    Invoke-SqlTestFixtureAdmin -Mode Apply -PfxPath $envObj.pfx_path -PfxPasswordPath $envObj.dpapi_path `
        -StatePath $envObj.state_path -ResultPath $envObj.result_path -RepoRoot $tempDir -Ops $envObj.ops

    $res = Get-Content -LiteralPath $envObj.result_path -Raw | ConvertFrom-Json
    Assert-Equal 'PASS' $res.status 'ERRORLOG-only Apply must return PASS'
    Assert-Equal 'errorlog' $res.verification.source 'Source must be errorlog when WinEvent is empty'
}

Invoke-Case -Name 'a_errorlog_read_throws_for_n_polls_then_succeeds' -Body {
    param($basePath, $tempDir)
    New-ScratchHkcuTree -BasePath $basePath
    $envObj = New-FakeEnv -BasePath $basePath -TempDir $tempDir -Overrides @{ use_errorlog_only = $true; errorlog_throw_polls = 3 }
    Invoke-SqlTestFixtureAdmin -Mode Apply -PfxPath $envObj.pfx_path -PfxPasswordPath $envObj.dpapi_path `
        -StatePath $envObj.state_path -ResultPath $envObj.result_path -RepoRoot $tempDir -Ops $envObj.ops

    $res = Get-Content -LiteralPath $envObj.result_path -Raw | ConvertFrom-Json
    Assert-Equal 'PASS' $res.status 'Transient ERRORLOG read errors must be retried, then PASS'
    Assert-Equal 'errorlog' $res.verification.source 'Source must be errorlog'
    Assert-True ($envObj.fake.errorlog_reads -gt 3) 'ERRORLOG must have been polled again after the transient failures'
}

# =============================================================================
# (b) Failure injected at EVERY step + mutant killers (M2/M3/M7/M8/M10/M13)
# =============================================================================
$preRegFaults = @(
    @{ name = 'b_fail_import'; ov = @{ fail_import = $true } },
    @{ name = 'b_fail_import_multi_certs'; ov = @{ import_two_certs = $true } },
    @{ name = 'b_fail_cng_private_key'; ov = @{ fail_cng = $true }; err_like = '*CNG*' },
    @{ name = 'b_fail_cng_private_key_with_names'; ov = @{ fail_cng_with_names = $true }; err_like = '*CNG*' },
    @{ name = 'b_fail_provider_check'; ov = @{ fail_provider = $true } },
    @{ name = 'b_fail_keyspec_check'; ov = @{ fail_keyspec = $true } },
    @{ name = 'b_fail_key_names'; ov = @{ fail_key_names = $true } },
    @{ name = 'b_fail_icacls_grant'; ov = @{ fail_icacls_grant = $true; delkey_fallback_needed = $true } },
    @{ name = 'b_fail_icacls_readback_no_r'; ov = @{ fail_icacls_readback_no_r = $true } },
    @{ name = 'b_fail_port_recheck'; ov = @{ fail_port_recheck = $true } }
)

foreach ($f in $preRegFaults) {
    Invoke-Case -Name $f.name -Body {
        param($basePath, $tempDir)
        New-ScratchHkcuTree -BasePath $basePath
        $beforeExport = Export-FullHkcuTree -BasePath $basePath
        $envObj = New-FakeEnv -BasePath $basePath -TempDir $tempDir -Overrides $f.ov
        Invoke-SqlTestFixtureAdmin -Mode Apply -PfxPath $envObj.pfx_path -PfxPasswordPath $envObj.dpapi_path `
            -StatePath $envObj.state_path -ResultPath $envObj.result_path -RepoRoot $tempDir -Ops $envObj.ops

        $res = Get-Content -LiteralPath $envObj.result_path -Raw | ConvertFrom-Json
        Assert-Equal 'ROLLED_BACK' $res.status "$($f.name) must return ROLLED_BACK"
        if ($f.ContainsKey('err_like')) {
            Assert-True ($res.error -like $f.err_like) "$($f.name) error must match $($f.err_like) (got: $($res.error))"
        }
        Assert-Equal 0 $envObj.fake.restart_count "$($f.name) must NOT restart SQL Server before registry writes"
        Assert-Equal $beforeExport (Export-FullHkcuTree -BasePath $basePath) "$($f.name) registry must be byte-exact"
        Assert-True ($envObj.fake.certs.Count -eq 1 -and $envObj.fake.certs.Contains($envObj.fake.existing_thumb)) "$($f.name) must leave only existing unrelated cert"
        Assert-Equal 0 $envObj.fake.key_files.Count "$($f.name) must leave zero imported key files"
        Assert-True (-not (Test-Path -LiteralPath $envObj.pfx_path)) 'PFX must be deleted'
        Assert-True (-not (Test-Path -LiteralPath $envObj.dpapi_path)) 'DPAPI file must be deleted'
        Assert-True (Test-Path -LiteralPath "$($envObj.state_path).rolled_back.json") 'State renamed to .rolled_back.json'
    }
}

# Failure injected at EVERY single registry write (1..10)
for ($wIdx = 1; $wIdx -le 10; $wIdx++) {
    $caseIdx = $wIdx
    Invoke-Case -Name "b_fail_reg_write_$caseIdx" -Body {
        param($basePath, $tempDir)
        New-ScratchHkcuTree -BasePath $basePath
        $beforeExport = Export-FullHkcuTree -BasePath $basePath
        $envObj = New-FakeEnv -BasePath $basePath -TempDir $tempDir -Overrides @{ fail_at_write_idx = $caseIdx }
        Invoke-SqlTestFixtureAdmin -Mode Apply -PfxPath $envObj.pfx_path -PfxPasswordPath $envObj.dpapi_path `
            -StatePath $envObj.state_path -ResultPath $envObj.result_path -RepoRoot $tempDir -Ops $envObj.ops

        $res = Get-Content -LiteralPath $envObj.result_path -Raw | ConvertFrom-Json
        Assert-Equal 'ROLLED_BACK' $res.status "Write #$caseIdx failure must return ROLLED_BACK"
        Assert-Equal $beforeExport (Export-FullHkcuTree -BasePath $basePath) "Write #$caseIdx rollback must restore HKCU tree byte-exact"
        $idxRestart = $envObj.fake.calls.IndexOf('restart_service#1:MSSQL$SQLEXPRESS')
        $idxDelCert = $envObj.fake.calls.IndexOf("remove_cert:$($envObj.fake.new_thumb)")
        Assert-True ($idxRestart -ge 0 -and $idxDelCert -gt $idxRestart) "Cert must be deleted AFTER restore restart (write #$caseIdx)"
        Assert-True ($envObj.fake.restarted_deps.Contains('SQLAgent$SQLEXPRESS')) "Running dependent must be restarted after rollback (kills M3)"
        Assert-True ($envObj.fake.certs.Count -eq 1 -and $envObj.fake.certs.Contains($envObj.fake.existing_thumb)) 'Only existing cert remains'
        Assert-True (-not (Test-Path -LiteralPath $envObj.pfx_path)) 'PFX deleted'
        Assert-True (-not (Test-Path -LiteralPath $envObj.dpapi_path)) 'DPAPI deleted'
    }
}

# Post-registry failures (incl. M3/M7/M10/M13 killers + ERRORLOG 26018)
$postRegFaults = @(
    @{ name = 'b_fail_restart'; ov = @{ fail_restart = $true } },
    @{ name = 'b_fail_f4_26018'; ov = @{ fail_f4_26018 = $true } },
    @{ name = 'b_fail_f4_26018_alongside_26013_26022'; ov = @{ fail_f4_26018_with_valid = $true } },
    @{ name = 'b_fail_f4_26014'; ov = @{ fail_f4_26014 = $true } },
    @{ name = 'b_fail_f4_26013_wrong_thumbprint'; ov = @{ fail_f4_wrong_thumb = $true } },
    @{ name = 'b_fail_f4_non_loopback_listener'; ov = @{ fail_f4_non_loopback_listener = $true } },
    @{ name = 'b_fail_errorlog_26018'; ov = @{ fail_errorlog_26018 = $true } },
    @{ name = 'b_fail_errorlog_only_wrong_thumbprint'; ov = @{ use_errorlog_only = $true; errorlog_wrong_thumb = $true } },
    @{ name = 'b_fail_errorlog_only_non_loopback_listen_line'; ov = @{ use_errorlog_only = $true; errorlog_nonloopback = $true } },
    @{ name = 'b_fail_errorlog_only_26018_alongside_valid_lines'; ov = @{ use_errorlog_only = $true; errorlog_with_26018 = $true } },
    @{ name = 'b_fail_f4_non_loopback_26022_event'; ov = @{ fail_f4_nonloopback_26022_event = $true } }
)
foreach ($f in $postRegFaults) {
    Invoke-Case -Name $f.name -Body {
        param($basePath, $tempDir)
        New-ScratchHkcuTree -BasePath $basePath
        $beforeExport = Export-FullHkcuTree -BasePath $basePath
        $envObj = New-FakeEnv -BasePath $basePath -TempDir $tempDir -Overrides $f.ov
        Invoke-SqlTestFixtureAdmin -Mode Apply -PfxPath $envObj.pfx_path -PfxPasswordPath $envObj.dpapi_path `
            -StatePath $envObj.state_path -ResultPath $envObj.result_path -RepoRoot $tempDir -Ops $envObj.ops

        $res = Get-Content -LiteralPath $envObj.result_path -Raw | ConvertFrom-Json
        Assert-Equal 'ROLLED_BACK' $res.status "$($f.name) must return ROLLED_BACK"
        Assert-Equal $beforeExport (Export-FullHkcuTree -BasePath $basePath) "$($f.name) rollback must restore HKCU tree byte-exact"
        $idxRbRestart = $envObj.fake.calls.IndexOf('restart_service#2:MSSQL$SQLEXPRESS')
        $idxDelCert = $envObj.fake.calls.IndexOf("remove_cert:$($envObj.fake.new_thumb)")
        Assert-True ($idxRbRestart -ge 0 -and $idxDelCert -gt $idxRbRestart) "$($f.name) cert deleted only after verified restore restart"
        Assert-True ($envObj.fake.restarted_deps.Contains('SQLAgent$SQLEXPRESS')) "$($f.name) dependent service restarted after rollback (kills M3)"
        Assert-True (-not (Test-Path -LiteralPath $envObj.pfx_path)) 'PFX deleted'
        Assert-True (-not (Test-Path -LiteralPath $envObj.dpapi_path)) 'DPAPI deleted'
    }
}

# Rollback read-back catches stray registry drift -> CRASHED & cert KEPT (kills M2!)
Invoke-Case -Name 'b_fail_rollback_readback_detects_drift' -Body {
    param($basePath, $tempDir)
    New-ScratchHkcuTree -BasePath $basePath
    $envObj = New-FakeEnv -BasePath $basePath -TempDir $tempDir -Overrides @{ inject_drift_on_restart = $true }
    Invoke-SqlTestFixtureAdmin -Mode Apply -PfxPath $envObj.pfx_path -PfxPasswordPath $envObj.dpapi_path `
        -StatePath $envObj.state_path -ResultPath $envObj.result_path -RepoRoot $tempDir -Ops $envObj.ops

    $res = Get-Content -LiteralPath $envObj.result_path -Raw | ConvertFrom-Json
    Assert-Equal 'CRASHED' $res.status 'Rollback read-back drift must return CRASHED (kills M2)'
    Assert-True ($res.rollback_error -like '*StrayDriftValue*') 'Rollback error must name StrayDriftValue'
    Assert-True ($envObj.fake.certs.Contains($envObj.fake.new_thumb)) 'Cert kept on read-back verification failure'
    Assert-True (Test-Path -LiteralPath $envObj.state_path) 'State file kept on read-back verification failure'
}

# Restore verify (not the restart) fails -> CRASHED and cert KEPT (kills mutant N2)
Invoke-Case -Name 'b_fail_restore_verify_keeps_cert' -Body {
    param($basePath, $tempDir)
    New-ScratchHkcuTree -BasePath $basePath
    $envObj = New-FakeEnv -BasePath $basePath -TempDir $tempDir -Overrides @{ fail_f4_26018 = $true; fail_restore_verify = $true }
    Invoke-SqlTestFixtureAdmin -Mode Apply -PfxPath $envObj.pfx_path -PfxPasswordPath $envObj.dpapi_path `
        -StatePath $envObj.state_path -ResultPath $envObj.result_path -RepoRoot $tempDir -Ops $envObj.ops

    $res = Get-Content -LiteralPath $envObj.result_path -Raw | ConvertFrom-Json
    Assert-Equal 'CRASHED' $res.status 'Restore verification failure must return CRASHED (kills N2)'
    Assert-True ($res.rollback_error -like '*Timed out*') 'Rollback error must be the restore verification timeout'
    Assert-True ($envObj.fake.certs.Contains($envObj.fake.new_thumb)) 'Cert MUST BE KEPT when restore verification fails'
    Assert-True (Test-Path -LiteralPath $envObj.state_path) 'State file MUST BE KEPT when restore verification fails'
}

# MachineKeys file survives cert + delkey -> rollback must CRASH, not claim ROLLED_BACK (kills mutant N10)
Invoke-Case -Name 'b_fail_key_file_left_behind_crashes' -Body {
    param($basePath, $tempDir)
    New-ScratchHkcuTree -BasePath $basePath
    $envObj = New-FakeEnv -BasePath $basePath -TempDir $tempDir -Overrides @{ fail_icacls_grant = $true; delkey_fallback_needed = $true; delkey_ineffective = $true }
    Invoke-SqlTestFixtureAdmin -Mode Apply -PfxPath $envObj.pfx_path -PfxPasswordPath $envObj.dpapi_path `
        -StatePath $envObj.state_path -ResultPath $envObj.result_path -RepoRoot $tempDir -Ops $envObj.ops

    $res = Get-Content -LiteralPath $envObj.result_path -Raw | ConvertFrom-Json
    Assert-Equal 'CRASHED' $res.status 'Leftover MachineKeys file must return CRASHED (kills N10)'
    Assert-True ($res.rollback_error -like '*MachineKeys*') 'Rollback error must name the MachineKeys file'
    Assert-True ($envObj.fake.key_files.Contains("ukc_$($envObj.fake.new_thumb)")) 'Leftover key file is still present'
    Assert-True (Test-Path -LiteralPath $envObj.state_path) 'State file MUST BE KEPT'
}

# Restore-restart failure -> CRASHED and cert KEPT!
Invoke-Case -Name 'b_fail_restore_restart_keeps_cert' -Body {
    param($basePath, $tempDir)
    New-ScratchHkcuTree -BasePath $basePath
    $beforeExport = Export-FullHkcuTree -BasePath $basePath
    $envObj = New-FakeEnv -BasePath $basePath -TempDir $tempDir -Overrides @{ fail_f4_26018 = $true; fail_restore_restart = $true }
    Invoke-SqlTestFixtureAdmin -Mode Apply -PfxPath $envObj.pfx_path -PfxPasswordPath $envObj.dpapi_path `
        -StatePath $envObj.state_path -ResultPath $envObj.result_path -RepoRoot $tempDir -Ops $envObj.ops

    $res = Get-Content -LiteralPath $envObj.result_path -Raw | ConvertFrom-Json
    Assert-Equal 'CRASHED' $res.status 'Failed restore restart must return CRASHED'
    Assert-True ($res.manual_recovery -like 'MANUAL_RECOVERY:*') 'MANUAL_RECOVERY text must be present'
    Assert-Equal $beforeExport (Export-FullHkcuTree -BasePath $basePath) 'Registry was restored before failed restart'
    Assert-True ($envObj.fake.certs.Contains($envObj.fake.new_thumb)) 'Cert MUST BE KEPT when restore restart fails'
    Assert-True ($envObj.fake.key_files.Contains("ukc_$($envObj.fake.new_thumb)")) 'Key file MUST BE KEPT when restore restart fails'
    Assert-True (Test-Path -LiteralPath $envObj.state_path) 'State file MUST BE KEPT when restore restart fails'
    Assert-True (-not (Test-Path -LiteralPath $envObj.pfx_path)) 'Temp PFX still deleted in finally'
    Assert-True (-not (Test-Path -LiteralPath $envObj.dpapi_path)) 'Temp DPAPI still deleted in finally'
}

# =============================================================================
# (c) Early-check failures -> PRECHECK_FAILED, nothing changed, temp files deleted
# =============================================================================
$precheckCases = @(
    @{ name = 'c_precheck_not_elevated'; ov = @{ is_elevated = $false }; omit_loop = $false; omit_netlib = $false; pre_state = $false; omit_pfx = $false; expected_sid = '' },
    @{ name = 'c_precheck_different_user_sid'; ov = @{}; omit_loop = $false; omit_netlib = $false; pre_state = $false; omit_pfx = $false; expected_sid = 'S-1-5-21-9999-9999-9999-500' },
    @{ name = 'c_precheck_state_exists'; ov = @{}; omit_loop = $false; omit_netlib = $false; pre_state = $true; omit_pfx = $false; expected_sid = '' },
    @{ name = 'c_precheck_service_not_running'; ov = @{ service_status = 'Stopped' }; omit_loop = $false; omit_netlib = $false; pre_state = $false; omit_pfx = $false; expected_sid = '' },
    @{ name = 'c_precheck_port_in_use'; ov = @{ fail_port_initial = $true }; omit_loop = $false; omit_netlib = $false; pre_state = $false; omit_pfx = $false; expected_sid = '' },
    @{ name = 'c_precheck_port_excluded'; ov = @{ fail_port_excluded = $true }; omit_loop = $false; omit_netlib = $false; pre_state = $false; omit_pfx = $false; expected_sid = '' },
    @{ name = 'c_precheck_missing_netlib_key'; ov = @{}; omit_loop = $false; omit_netlib = $true; pre_state = $false; omit_pfx = $false; expected_sid = '' },
    @{ name = 'c_precheck_no_loopback_ipn'; ov = @{}; omit_loop = $true; omit_netlib = $false; pre_state = $false; omit_pfx = $false; expected_sid = '' },
    @{ name = 'c_precheck_missing_params'; ov = @{}; omit_loop = $false; omit_netlib = $false; pre_state = $false; omit_pfx = $true; expected_sid = '' }
)

foreach ($pc in $precheckCases) {
    Invoke-Case -Name $pc.name -Body {
        param($basePath, $tempDir)
        New-ScratchHkcuTree -BasePath $basePath -OmitLoopbackIp:($pc.omit_loop) -OmitNetLib:($pc.omit_netlib)
        $beforeExport = Export-FullHkcuTree -BasePath $basePath
        $envObj = New-FakeEnv -BasePath $basePath -TempDir $tempDir -Overrides $pc.ov
        if ($pc.pre_state) {
            [IO.File]::WriteAllText($envObj.state_path, '{"preexisting":true}')
        }
        $pfxArg = if ($pc.omit_pfx) { '' } else { $envObj.pfx_path }
        Invoke-SqlTestFixtureAdmin -Mode Apply -PfxPath $pfxArg -PfxPasswordPath $envObj.dpapi_path `
            -StatePath $envObj.state_path -ResultPath $envObj.result_path -RepoRoot $tempDir -ExpectedUserSid $pc.expected_sid -Ops $envObj.ops

        $res = Get-Content -LiteralPath $envObj.result_path -Raw | ConvertFrom-Json
        Assert-Equal 'PRECHECK_FAILED' $res.status "$($pc.name) must write PRECHECK_FAILED"
        Assert-Equal $false $res.changed "$($pc.name) changed must be false"
        if ($pc.name -eq 'c_precheck_different_user_sid') {
            Assert-True ($res.error -like '*approved with a different account*') 'Must explain different UAC account'
        }
        if ($pc.name -eq 'c_precheck_missing_netlib_key') {
            Assert-True ($res.error -like '*missing required registry key*') 'Must report missing NetLib key clearly'
        }
        Assert-Equal $beforeExport (Export-FullHkcuTree -BasePath $basePath) "$($pc.name) must change zero registry values"
        Assert-Equal 0 $envObj.fake.restart_count "$($pc.name) must not restart service"
        Assert-True (-not (Test-Path -LiteralPath $envObj.dpapi_path)) "$($pc.name) must delete temp DPAPI file in finally"
        if (-not $pc.omit_pfx) {
            Assert-True (-not (Test-Path -LiteralPath $envObj.pfx_path)) "$($pc.name) must delete temp PFX file in finally"
        }
    }
}

# =============================================================================
# (e) Undo: happy path, failed restore restart, missing state file
# =============================================================================
Invoke-Case -Name 'e_undo_happy_path' -Body {
    param($basePath, $tempDir)
    New-ScratchHkcuTree -BasePath $basePath
    $beforeExport = Export-FullHkcuTree -BasePath $basePath
    $envObj = New-FakeEnv -BasePath $basePath -TempDir $tempDir

    Invoke-SqlTestFixtureAdmin -Mode Apply -PfxPath $envObj.pfx_path -PfxPasswordPath $envObj.dpapi_path `
        -StatePath $envObj.state_path -ResultPath $envObj.result_path -RepoRoot $tempDir -Ops $envObj.ops
    Assert-True ((Export-FullHkcuTree -BasePath $basePath) -ne $beforeExport) 'Apply must have modified HKCU'
    $envObj.fake.restarted_deps.Clear()

    $undoResult = Join-Path $tempDir 'undo_result.json'
    Invoke-SqlTestFixtureAdmin -Mode Undo -StatePath $envObj.state_path -ResultPath $undoResult -RepoRoot $tempDir -Ops $envObj.ops
    $res = Get-Content -LiteralPath $undoResult -Raw | ConvertFrom-Json
    Assert-Equal 'PASS' $res.status 'Undo happy path must return PASS'
    Assert-Equal $beforeExport (Export-FullHkcuTree -BasePath $basePath) 'Undo must restore full HKCU tree byte-exact (incl. empty/1-elem MultiString)'
    Assert-True (-not (Test-Path -LiteralPath $envObj.state_path)) 'Undo must delete state file'
    Assert-True ($envObj.fake.certs.Count -eq 1 -and $envObj.fake.certs.Contains($envObj.fake.existing_thumb)) 'Undo deletes only imported cert'
    $idxUndoRestart = $envObj.fake.calls.IndexOf('restart_service#2:MSSQL$SQLEXPRESS')
    $idxUndoDelCert = $envObj.fake.calls.IndexOf("remove_cert:$($envObj.fake.new_thumb)")
    Assert-True ($idxUndoRestart -ge 0 -and $idxUndoDelCert -gt $idxUndoRestart) 'Undo deletes cert only AFTER verified restart'
    Assert-True ($envObj.fake.restarted_deps.Contains('SQLAgent$SQLEXPRESS')) 'Undo must restart the running dependent service (kills N7)'
    Assert-True (-not $envObj.fake.restarted_deps.Contains('StoppedDep')) 'Undo must NOT start the stopped dependent'
}

Invoke-Case -Name 'e_undo_registry_drift_detected' -Body {
    param($basePath, $tempDir)
    New-ScratchHkcuTree -BasePath $basePath
    $envObj = New-FakeEnv -BasePath $basePath -TempDir $tempDir
    Invoke-SqlTestFixtureAdmin -Mode Apply -PfxPath $envObj.pfx_path -PfxPasswordPath $envObj.dpapi_path `
        -StatePath $envObj.state_path -ResultPath $envObj.result_path -RepoRoot $tempDir -Ops $envObj.ops
    $hkcu = [Microsoft.Win32.RegistryKey]::OpenBaseKey([Microsoft.Win32.RegistryHive]::CurrentUser, [Microsoft.Win32.RegistryView]::Registry64)
    $k = $hkcu.OpenSubKey("$basePath\SuperSocketNetLib", $true)
    $k.SetValue('StrayDriftValue', [int]999, [Microsoft.Win32.RegistryValueKind]::DWord)
    $k.Close(); $hkcu.Close()

    $undoResult = Join-Path $tempDir 'undo_result.json'
    Invoke-SqlTestFixtureAdmin -Mode Undo -StatePath $envObj.state_path -ResultPath $undoResult -RepoRoot $tempDir -Ops $envObj.ops
    $res = Get-Content -LiteralPath $undoResult -Raw | ConvertFrom-Json
    Assert-Equal 'CRASHED' $res.status 'Undo with registry drift must return CRASHED (kills N6)'
    Assert-True ($res.error -like '*StrayDriftValue*') 'Undo error must name StrayDriftValue'
    Assert-True ($envObj.fake.certs.Contains($envObj.fake.new_thumb)) 'Undo drift must KEEP cert'
    Assert-True (Test-Path -LiteralPath $envObj.state_path) 'Undo drift must KEEP state file'
}

Invoke-Case -Name 'e_undo_restore_verified_by_errorlog_listening_line' -Body {
    param($basePath, $tempDir)
    New-ScratchHkcuTree -BasePath $basePath
    $envObj = New-FakeEnv -BasePath $basePath -TempDir $tempDir -Overrides @{ use_errorlog_only = $true; restore_listen_only = $true }
    Invoke-SqlTestFixtureAdmin -Mode Apply -PfxPath $envObj.pfx_path -PfxPasswordPath $envObj.dpapi_path `
        -StatePath $envObj.state_path -ResultPath $envObj.result_path -RepoRoot $tempDir -Ops $envObj.ops
    $undoResult = Join-Path $tempDir 'undo_result.json'
    Invoke-SqlTestFixtureAdmin -Mode Undo -StatePath $envObj.state_path -ResultPath $undoResult -RepoRoot $tempDir -Ops $envObj.ops
    $res = Get-Content -LiteralPath $undoResult -Raw | ConvertFrom-Json
    Assert-Equal 'PASS' $res.status 'Restore verified by the ERRORLOG listening line alone must PASS (kills N14)'
}

Invoke-Case -Name 'e_undo_failed_restart_keeps_cert' -Body {
    param($basePath, $tempDir)
    New-ScratchHkcuTree -BasePath $basePath
    $envObj = New-FakeEnv -BasePath $basePath -TempDir $tempDir
    Invoke-SqlTestFixtureAdmin -Mode Apply -PfxPath $envObj.pfx_path -PfxPasswordPath $envObj.dpapi_path `
        -StatePath $envObj.state_path -ResultPath $envObj.result_path -RepoRoot $tempDir -Ops $envObj.ops

    $envObj.fake.fail_restore_restart = $true
    $undoResult = Join-Path $tempDir 'undo_result.json'
    Invoke-SqlTestFixtureAdmin -Mode Undo -StatePath $envObj.state_path -ResultPath $undoResult -RepoRoot $tempDir -Ops $envObj.ops
    $res = Get-Content -LiteralPath $undoResult -Raw | ConvertFrom-Json
    Assert-Equal 'CRASHED' $res.status 'Undo failed restart must return CRASHED'
    Assert-True ($envObj.fake.certs.Contains($envObj.fake.new_thumb)) 'Undo failed restart must KEEP cert'
    Assert-True (Test-Path -LiteralPath $envObj.state_path) 'Undo failed restart must KEEP state file'
}

Invoke-Case -Name 'e_undo_missing_state_precheck_failed' -Body {
    param($basePath, $tempDir)
    New-ScratchHkcuTree -BasePath $basePath
    $envObj = New-FakeEnv -BasePath $basePath -TempDir $tempDir
    $undoResult = Join-Path $tempDir 'undo_result.json'
    Invoke-SqlTestFixtureAdmin -Mode Undo -StatePath (Join-Path $tempDir 'nonexistent_state.json') -ResultPath $undoResult -RepoRoot $tempDir -Ops $envObj.ops
    $res = Get-Content -LiteralPath $undoResult -Raw | ConvertFrom-Json
    Assert-Equal 'PRECHECK_FAILED' $res.status 'Undo with missing state must return PRECHECK_FAILED'
    Assert-Equal $false $res.changed 'Undo missing state changed must be false'
    Assert-Equal 0 $envObj.fake.restart_count 'No restart on missing state'
}

# =============================================================================
# (f) Real-op behaviour that needs no admin: ERRORLOG locks, PATH-hijack immunity, launch plan
# =============================================================================
Invoke-Case -Name 'f_real_readerrorlog_tolerates_locks' -Body {
    param($basePath, $tempDir)
    $ops = New-RealSqlFixtureOps
    $f = Join-Path $tempDir 'ERRORLOG'
    [IO.File]::WriteAllText($f, "2026-12-15 10:00:00.00 Server      line1`r`n", [Text.Encoding]::Unicode)
    $h = [IO.File]::Open($f, [IO.FileMode]::Open, [IO.FileAccess]::Write, ([IO.FileShare]::ReadWrite -bor [IO.FileShare]::Delete))
    try {
        $r = [string](& $ops.ReadErrorLogTail $f)
        Assert-True ($r -like '*line1*') 'ERRORLOG held open for write by another process must be readable'
    }
    finally { $h.Close() }
    $h = [IO.File]::Open($f, [IO.FileMode]::Open, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
    try {
        $r2 = [string](& $ops.ReadErrorLogTail $f)
        Assert-Equal '' $r2 'Exclusively locked ERRORLOG must return empty (retry next poll), not throw'
    }
    finally { $h.Close() }
    Assert-Equal '' ([string](& $ops.ReadErrorLogTail (Join-Path $tempDir 'missing.log'))) 'Missing ERRORLOG returns empty'
}

Invoke-Case -Name 'f_native_calls_ignore_hijacked_path' -Body {
    param($basePath, $tempDir)
    $fakeBin = Join-Path $tempDir 'fakebin'
    New-Item -ItemType Directory -Path $fakeBin -Force | Out-Null
    $src = @'
using System; using System.IO; using System.Reflection;
public static class FakeTool { public static int Main(string[] a) {
  File.AppendAllText(Assembly.GetExecutingAssembly().Location + ".called", string.Join(" ", a) + "\n");
  Console.WriteLine("FAKE_TOOL_HIJACKED"); return 77; } }
'@
    $master = Join-Path $fakeBin 'fake_master.exe'
    Add-Type -TypeDefinition $src -OutputAssembly $master -OutputType ConsoleApplication
    foreach ($n in @('whoami', 'certutil', 'icacls', 'netsh', 'powershell')) {
        Copy-Item -LiteralPath $master -Destination (Join-Path $fakeBin "$n.exe")
    }
    $oldPath = $env:PATH
    $env:PATH = "$fakeBin;$oldPath"
    try {
        foreach ($n in @('whoami', 'certutil', 'icacls', 'netsh', 'powershell')) {
            $resolved = (Get-Command "$n.exe" -CommandType Application | Select-Object -First 1).Source
            Assert-Equal (Join-Path $fakeBin "$n.exe") $resolved "Precondition: fake $n.exe must come first on PATH"
        }
        $realSid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
        $plan = Get-FixtureLaunchPlan -Mode Apply -AdminScript 'C:\x\admin.ps1' -StatePath 'C:\x\s.json' -ResultPath 'C:\x\r.json' -RepoRoot 'C:\x' -PfxPath 'C:\x\a.pfx' -PfxPasswordPath 'C:\x\a.dpapi'
        Assert-Equal $realSid $plan.CallerSid 'Caller SID must come from .NET, not a hijacked whoami.exe'
        Assert-Equal (Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe') $plan.PowerShellExe 'powershell.exe must be the absolute System32 path'
        Assert-True ($plan.ArgList -contains '-ExpectedUserSid') 'Apply plan must pass -ExpectedUserSid'
        $undoPlan = Get-FixtureLaunchPlan -Mode Undo -AdminScript 'C:\x\admin.ps1' -StatePath 'C:\x\s.json' -ResultPath 'C:\x\r.json' -RepoRoot 'C:\x'
        Assert-True (-not ($undoPlan.ArgList -contains '-ExpectedUserSid')) 'Undo plan must not pass -ExpectedUserSid'

        $ops = New-RealSqlFixtureOps
        $net = & $ops.GetExcludedPortRanges
        Assert-Equal 0 $net.exit_code 'Real netsh must be used (exit 0)'
        Assert-True (-not (($net.output -join "`n") -match 'FAKE_TOOL_HIJACKED')) 'netsh must not be the fake'
        $cu = & $ops.VerifyCertStore '0000000000000000000000000000000000000000' 'CurrentUser'
        Assert-True ($cu.exit_code -ne 77) 'certutil must not be the fake'
        Assert-True (-not (($cu.output -join "`n") -match 'FAKE_TOOL_HIJACKED')) 'certutil output must not come from the fake'
        Assert-True ((($cu.output -join "`n") -match '(?i)certutil')) 'Real certutil output expected'
        $ic = & $ops.ReadMachineKeyAcl 'nonexistent_probe_key_999'
        Assert-True ($ic.exit_code -ne 77) 'icacls must not be the fake'
        Assert-True (-not (($ic.output -join "`n") -match 'FAKE_TOOL_HIJACKED')) 'icacls output must not come from the fake'
        $threw = $false
        try { Invoke-NativeCommand -FilePath 'certutil.exe' -Arguments @('-?') | Out-Null } catch { $threw = $true }
        Assert-True $threw 'Invoke-NativeCommand must refuse a bare (non-absolute) command name'
    }
    finally { $env:PATH = $oldPath }
    $called = @(Get-ChildItem -LiteralPath $fakeBin -Filter '*.called' -ErrorAction SilentlyContinue)
    Assert-Equal 0 $called.Count 'No fake tool may have been executed'
}

Invoke-Case -Name 'f_launch_plan_fails_closed_on_empty_sid' -Body {
    param($basePath, $tempDir)
    $threw = $false
    $msg = ''
    try {
        Get-FixtureLaunchPlan -Mode Apply -AdminScript 'C:\x\admin.ps1' -StatePath 'C:\x\s.json' -ResultPath 'C:\x\r.json' -RepoRoot 'C:\x' -SidProvider { '' } | Out-Null
    }
    catch { $threw = $true; $msg = $_.Exception.Message }
    Assert-True $threw 'Empty SID must abort the launch plan'
    Assert-True ($msg -like 'PRECHECK_FAILED*') 'Empty SID error must be a PRECHECK_FAILED message'
}

# =============================================================================
# (g) Run-launcher outcome handling (secret-file cleanup on every dead-process path) + admin entry failure
# =============================================================================
function New-SecretFilePair {
    param([string]$Dir)
    $pfx = Join-Path $Dir 'srv.pfx'
    $pw = Join-Path $Dir 'pfx.pw.dpapi'
    [IO.File]::WriteAllBytes($pfx, [byte[]]@(0x30, 0x82))
    [IO.File]::WriteAllBytes($pw, [byte[]]@(1, 2, 3))
    return @{ pfx = $pfx; pw = $pw }
}

Invoke-Case -Name 'g_run_crashed_no_result_deletes_files' -Body {
    param($basePath, $tempDir)
    $sec = New-SecretFilePair -Dir $tempDir
    $resPath = Join-Path $tempDir 'result.json'
    $o = Resolve-FixtureRunOutcome -WaitForExit { param([int]$Ms) $true } -TestResultExists { Test-Path -LiteralPath $resPath } `
        -Cleanup { Remove-Item -LiteralPath $sec.pfx, $sec.pw -Force -ErrorAction SilentlyContinue } -ResultPath $resPath
    Assert-Equal 1 $o.ExitCode 'CRASHED exits 1'
    Assert-Equal 'CRASHED' ($o.Output | ConvertFrom-Json).status 'status CRASHED'
    Assert-True (-not (Test-Path -LiteralPath $sec.pfx)) 'PFX deleted on CRASHED'
    Assert-True (-not (Test-Path -LiteralPath $sec.pw)) 'DPAPI file deleted on CRASHED'
}

Invoke-Case -Name 'g_run_timeout_running_keeps_files' -Body {
    param($basePath, $tempDir)
    $sec = New-SecretFilePair -Dir $tempDir
    $resPath = Join-Path $tempDir 'result.json'
    $o = Resolve-FixtureRunOutcome -WaitForExit { param([int]$Ms) $false } -TestResultExists { Test-Path -LiteralPath $resPath } `
        -Cleanup { Remove-Item -LiteralPath $sec.pfx, $sec.pw -Force -ErrorAction SilentlyContinue } `
        -ProcessTimeoutSec 1 -MaxResultWaitSec 1 -Sleep { param([int]$Sec) } -ResultPath $resPath
    Assert-Equal 1 $o.ExitCode 'TIMEOUT_RUNNING exits 1'
    Assert-Equal 'TIMEOUT_RUNNING' ($o.Output | ConvertFrom-Json).status 'status TIMEOUT_RUNNING'
    Assert-True (Test-Path -LiteralPath $sec.pfx) 'PFX kept while elevated process still runs'
    Assert-True (Test-Path -LiteralPath $sec.pw) 'DPAPI file kept while elevated process still runs'
}

Invoke-Case -Name 'g_run_result_read_deletes_files' -Body {
    param($basePath, $tempDir)
    $sec = New-SecretFilePair -Dir $tempDir
    $resPath = Join-Path $tempDir 'result.json'
    [IO.File]::WriteAllText($resPath, '{"status":"PASS"}')
    $o = Resolve-FixtureRunOutcome -WaitForExit { param([int]$Ms) $true } -TestResultExists { Test-Path -LiteralPath $resPath } `
        -ReadResult { Get-Content -LiteralPath $resPath -Raw } `
        -Cleanup { Remove-Item -LiteralPath $sec.pfx, $sec.pw -Force -ErrorAction SilentlyContinue } -ResultPath $resPath
    Assert-Equal 0 $o.ExitCode 'PASS result exits 0'
    Assert-True (-not (Test-Path -LiteralPath $sec.pfx)) 'PFX deleted after result read'
    Assert-True (-not (Test-Path -LiteralPath $sec.pw)) 'DPAPI deleted after result read'
    [IO.File]::WriteAllText($resPath, '{"status":"ROLLED_BACK"}')
    $o2 = Resolve-FixtureRunOutcome -WaitForExit { param([int]$Ms) $true } -TestResultExists { $true } `
        -ReadResult { Get-Content -LiteralPath $resPath -Raw } -Cleanup { }
    Assert-Equal 1 $o2.ExitCode 'non-PASS result exits 1'
}

Invoke-Case -Name 'g_run_start_error_non_1223_deletes_files' -Body {
    param($basePath, $tempDir)
    $sec = New-SecretFilePair -Dir $tempDir
    $ex = [System.ComponentModel.Win32Exception]::new(5, 'Access is denied')
    $o = Resolve-FixtureRunOutcome -StartException $ex `
        -Cleanup { Remove-Item -LiteralPath $sec.pfx, $sec.pw -Force -ErrorAction SilentlyContinue }
    Assert-Equal 1 $o.ExitCode 'start failure exits 1'
    $j = $o.Output | ConvertFrom-Json
    Assert-Equal 'LAUNCH_FAILED' $j.status 'status LAUNCH_FAILED'
    Assert-Equal $false $j.changed 'changed false'
    Assert-True ($j.error -like '*Access is denied*') 'error text carried'
    Assert-True (-not (Test-Path -LiteralPath $sec.pfx)) 'PFX deleted on start failure'
    Assert-True (-not (Test-Path -LiteralPath $sec.pw)) 'DPAPI deleted on start failure'
    $generic = Resolve-FixtureRunOutcome -StartException ([InvalidOperationException]::new('boom')) -Cleanup { }
    Assert-Equal 'LAUNCH_FAILED' ($generic.Output | ConvertFrom-Json).status 'non-Win32 start error also reported'
}

Invoke-Case -Name 'g_run_start_error_1223_no_elevation_deletes_files' -Body {
    param($basePath, $tempDir)
    $sec = New-SecretFilePair -Dir $tempDir
    $ex = [System.ComponentModel.Win32Exception]::new(1223, 'The operation was canceled by the user')
    $o = Resolve-FixtureRunOutcome -StartException $ex `
        -Cleanup { Remove-Item -LiteralPath $sec.pfx, $sec.pw -Force -ErrorAction SilentlyContinue }
    Assert-Equal 2 $o.ExitCode '1223 exits 2'
    Assert-Equal 'NO_ELEVATION' ($o.Output | ConvertFrom-Json).status 'status NO_ELEVATION'
    Assert-True (-not (Test-Path -LiteralPath $sec.pfx)) 'PFX deleted on 1223'
}

Invoke-Case -Name 'g_admin_entry_import_failure_writes_precheck_failed' -Body {
    param($basePath, $tempDir)
    Skip-IfElevated
    $sec = New-SecretFilePair -Dir $tempDir
    $resPath = Join-Path $tempDir 'entry_result.json'
    $admin = Join-Path $PSScriptRoot 'sql_test_fixture_admin.ps1'
    $psExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $oldEnv = $env:AUTORAG_FIXTURE_CORE_PATH
    $env:AUTORAG_FIXTURE_CORE_PATH = Join-Path $PSScriptRoot 'does_not_exist_probe.psm1'
    try {
        $out = & $psExe -NoProfile -ExecutionPolicy Bypass -File $admin -Mode Apply -PfxPath $sec.pfx -PfxPasswordPath $sec.pw `
            -StatePath (Join-Path $tempDir 'state.json') -ResultPath $resPath -RepoRoot $tempDir 2>&1
        $rc = $LASTEXITCODE
    }
    finally { $env:AUTORAG_FIXTURE_CORE_PATH = $oldEnv }
    Assert-Equal 1 $rc "admin entry must exit 1 on import failure (out: $out)"
    Assert-True (Test-Path -LiteralPath $resPath) 'PRECHECK_FAILED result must be written'
    $res = Get-Content -LiteralPath $resPath -Raw | ConvertFrom-Json
    Assert-Equal 'PRECHECK_FAILED' $res.status 'status PRECHECK_FAILED'
    Assert-Equal 'Apply' $res.mode 'mode recorded'
    Assert-Equal $false $res.changed 'changed false'
    Assert-True ([bool]$res.error) 'error text present'
    Assert-True (-not (Test-Path -LiteralPath $sec.pfx)) 'PFX deleted by entry point'
    Assert-True (-not (Test-Path -LiteralPath $sec.pw)) 'DPAPI deleted by entry point'
}

Invoke-Case -Name 'g_admin_entry_core_path_outside_script_root_rejected' -Body {
    param($basePath, $tempDir)
    Skip-IfElevated
    $sec = New-SecretFilePair -Dir $tempDir
    $resPath = Join-Path $tempDir 'entry_result.json'
    $marker = Join-Path $tempDir 'marker.txt'
    $fake = Join-Path $tempDir 'fake_core.psm1'
    [IO.File]::WriteAllText($fake, "[IO.File]::WriteAllText('$($marker -replace "'", "''")', 'imported')")
    $admin = Join-Path $PSScriptRoot 'sql_test_fixture_admin.ps1'
    $psExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $oldEnv = $env:AUTORAG_FIXTURE_CORE_PATH
    $env:AUTORAG_FIXTURE_CORE_PATH = $fake
    try {
        $out = & $psExe -NoProfile -ExecutionPolicy Bypass -File $admin -Mode Apply -PfxPath $sec.pfx -PfxPasswordPath $sec.pw `
            -StatePath (Join-Path $tempDir 'state.json') -ResultPath $resPath -RepoRoot $tempDir 2>&1
        $rc = $LASTEXITCODE
    }
    finally { $env:AUTORAG_FIXTURE_CORE_PATH = $oldEnv }
    Assert-Equal 1 $rc "must exit 1 (out: $out)"
    Assert-True (-not (Test-Path -LiteralPath $marker)) 'fake module outside script folder must NOT be imported'
    $res = Get-Content -LiteralPath $resPath -Raw | ConvertFrom-Json
    Assert-Equal 'PRECHECK_FAILED' $res.status 'status PRECHECK_FAILED'
    Assert-True ($res.error -like '*not under the script folder*') 'error names the path rule'
    Assert-True (-not (Test-Path -LiteralPath $sec.pfx)) 'PFX deleted'
    Assert-True (-not (Test-Path -LiteralPath $sec.pw)) 'DPAPI deleted'
}

Invoke-Case -Name 'g_admin_entry_assume_elevated_ignores_core_path_override' -Body {
    param($basePath, $tempDir)
    Skip-IfElevated
    $sec = New-SecretFilePair -Dir $tempDir
    $resPath = Join-Path $tempDir 'entry_result.json'
    $marker = Join-Path $tempDir 'marker.txt'
    $fake = Join-Path $tempDir 'fake_core.psm1'
    [IO.File]::WriteAllText($fake, "[IO.File]::WriteAllText('$($marker -replace "'", "''")', 'imported')")
    $admin = Join-Path $PSScriptRoot 'sql_test_fixture_admin.ps1'
    $psExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $oldCore = $env:AUTORAG_FIXTURE_CORE_PATH
    $oldAssume = $env:AUTORAG_FIXTURE_TEST_ASSUME_ELEVATED
    $env:AUTORAG_FIXTURE_CORE_PATH = $fake
    $env:AUTORAG_FIXTURE_TEST_ASSUME_ELEVATED = '1'
    try {
        $out = & $psExe -NoProfile -ExecutionPolicy Bypass -File $admin -Mode Apply -PfxPath $sec.pfx -PfxPasswordPath $sec.pw `
            -StatePath (Join-Path $tempDir 'state.json') -ResultPath $resPath -RepoRoot $tempDir 2>&1
    }
    finally {
        $env:AUTORAG_FIXTURE_CORE_PATH = $oldCore
        $env:AUTORAG_FIXTURE_TEST_ASSUME_ELEVATED = $oldAssume
    }
    Assert-True (-not (Test-Path -LiteralPath $marker)) "fake module must NOT be imported when elevated (out: $out)"
    Assert-True (Test-Path -LiteralPath $resPath) 'real core must write a result'
    $res = Get-Content -LiteralPath $resPath -Raw | ConvertFrom-Json
    Assert-Equal 'PRECHECK_FAILED' $res.status 'real core reaches its own elevation pre-check (not really elevated)'
    Assert-True (@($res.notes) -contains 'AUTORAG_FIXTURE_CORE_PATH ignored (elevated)') 'ignored-override note recorded in result'
    Assert-True (-not (Test-Path -LiteralPath $sec.pfx)) 'PFX deleted'
    Assert-True (-not (Test-Path -LiteralPath $sec.pw)) 'DPAPI deleted'
}

$summary = @{
    passed_count = $script:PassedCases.Count
    skipped_count = $script:SkippedCases.Count
    skipped = @($script:SkippedCases)
    failed_count = $script:FailedCases.Count
    passed = @($script:PassedCases)
    failed = @($script:FailedCases)
}
Write-Output ($summary | ConvertTo-Json -Depth 5 -Compress)
if ($script:FailedCases.Count -gt 0) {
    exit 1
}
exit 0
