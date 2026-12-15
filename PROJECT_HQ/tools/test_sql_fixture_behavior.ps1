<#
.SYNOPSIS
    Real standard-user behavior test suite for sql_test_fixture_core.psm1 (WO-G1-SQL S2 fix1b).
    Uses a scratch HKCU:\Software\AutoRAG_TestFixture_<random> key and fake OS ops (zero HKLM,
    zero real service/cert-store side effects). Exits 0 on all PASS, non-zero on any failure.
#>
[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

Add-Type -AssemblyName System.Security
Import-Module -Name (Join-Path $PSScriptRoot 'sql_test_fixture_core.psm1') -Force
. (Join-Path $PSScriptRoot 'sql_test_fixture_reglib.ps1')

$script:PassedCases = [System.Collections.Generic.List[string]]::new()
$script:FailedCases = [System.Collections.Generic.List[string]]::new()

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
        [switch]$OmitLoopbackIp
    )
    $hkcu = [Microsoft.Win32.RegistryKey]::OpenBaseKey([Microsoft.Win32.RegistryHive]::CurrentUser, [Microsoft.Win32.RegistryView]::Registry64)
    try {
        $base = $hkcu.CreateSubKey($BasePath)
        $base.SetValue('LoginMode', [int]2, [Microsoft.Win32.RegistryValueKind]::DWord)
        $base.Close()

        $net = $hkcu.CreateSubKey("$BasePath\SuperSocketNetLib")
        $net.SetValue('', 'default-netlib-val', [Microsoft.Win32.RegistryValueKind]::String)
        $net.SetValue('Certificate', '', [Microsoft.Win32.RegistryValueKind]::String)
        $net.SetValue('ForceEncryption', [int]0, [Microsoft.Win32.RegistryValueKind]::DWord)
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
                $vals[$safeKey] = @{
                    kind = $kind
                    value = Encode-RegistryValueForJson -Value $val -Kind $kind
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
        fail_provider = $false
        fail_keyspec = $false
        fail_key_names = $false
        fail_icacls_grant = $false
        fail_icacls_readback = $false
        fail_port_initial = $false
        fail_port_excluded = $false
        fail_port_recheck = $false
        fail_at_write_idx = 0
        fail_restart = $false
        fail_f4_26018 = $false
        fail_f4_26014 = $false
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

    # Create real temp .pfx and real CurrentUser DPAPI .dpapi files
    $pfxPath = Join-Path $TempDir 'srv.pfx'
    $dpapiPath = Join-Path $TempDir 'pfx.pw.dpapi'
    [IO.File]::WriteAllBytes($pfxPath, [byte[]]@(0x30, 0x82, 0x01, 0x00))
    $pwBytes = [Text.Encoding]::UTF8.GetBytes('TestOnlyThrowawayPfxSecret123!')
    $dpapiBytes = [Security.Cryptography.ProtectedData]::Protect($pwBytes, $null, [Security.Cryptography.DataProtectionScope]::CurrentUser)
    [IO.File]::WriteAllBytes($dpapiPath, $dpapiBytes)

    $ops = @{
        RegistryHive = [Microsoft.Win32.RegistryHive]::CurrentUser
        RegistryView = [Microsoft.Win32.RegistryView]::Registry64
        BaseSqlKey = $BasePath
        MachineKeysDir = $TempDir
        ServiceWaitTimeoutSec = 5
        LogVerifyTimeoutSec = 5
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
            if ($n -eq 1 -and $fake.fail_restart) {
                throw "Injected RestartService failure on call #$n"
            }
            if ($n -ge 2 -and $fake.fail_restore_restart) {
                throw "Injected restore RestartService failure on call #$n"
            }
            if ($n -eq 1 -and -not $fake.fail_f4_26018 -and -not $fake.fail_f4_26014) {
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
            if ($fake.fail_key_names) {
                return @{ key_container_name = ''; unique_key_container_name = '' }
            }
            return @{ key_container_name = "kc_$Thumb"; unique_key_container_name = "ukc_$Thumb" }
        }.GetNewClosure()
        VerifyCertStore = {
            param([string]$Thumb)
            $fake.calls.Add("verify_cert_store:$Thumb")
            $prov = if ($fake.fail_provider) { 'Microsoft Software Key Storage Provider' } else { 'Microsoft Enhanced RSA and AES Cryptographic Provider' }
            $ks = if ($fake.fail_keyspec) { 'KeySpec = 2' } else { 'KeySpec = 1 -- AT_KEYEXCHANGE' }
            return @{ exit_code = 0; output = @("Provider = $prov", $ks) }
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
            if ($fake.fail_icacls_readback) {
                return @{ exit_code = 0; output = @("$UniqueName BUILTIN\Administrators:(F)") }
            }
            return @{ exit_code = 0; output = @("$UniqueName NT Service\MSSQL`$SQLEXPRESS:(R)") }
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
            [void]$fake.key_files.Remove("ukc_$thumb")
            return @{ exit_code = 0; output = @('CertUtil: -delkey command completed successfully.') }
        }.GetNewClosure()
        GetTcpListeners = {
            param([int]$Port)
            if ($fake.post_apply_listening) {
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
                return @{ exit_code = 0; output = @('Start Port    End Port', '----------    --------', '     14300       14400') }
            }
            return @{ exit_code = 0; output = @('Start Port    End Port', '----------    --------', '     50000       50100') }
        }.GetNewClosure()
        GetWinEvents = {
            param([string]$ProviderName, [datetime]$StartTime)
            if ($fake.restart_count -eq 1 -and $fake.fail_f4_26018) {
                return @([pscustomobject]@{ Id = 26018; Message = 'A self-generated certificate was successfully loaded for encryption.' })
            }
            if ($fake.restart_count -eq 1 -and $fake.fail_f4_26014) {
                return @([pscustomobject]@{ Id = 26014; Message = "Unable to load user-specified certificate [Cert Hash(sha1) `"$newThumb`"]." })
            }
            if ($fake.post_apply_listening) {
                return @(
                    [pscustomobject]@{ Id = 26013; Message = "The certificate [Cert Hash(sha1) `"$newThumb`"] was successfully loaded for encryption." },
                    [pscustomobject]@{ Id = 26022; Message = 'Server is listening on [ 127.0.0.1 <ipv4> 14330] accept sockets 1.' }
                )
            }
            # Restore / Undo start events (26018 self-generated cert allowed)
            return @([pscustomobject]@{ Id = 26018; Message = 'A self-generated certificate was successfully loaded for encryption.' })
        }.GetNewClosure()
        ReadErrorLogTail = { param([string]$P) return '' }.GetNewClosure()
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
        $script:FailedCases.Add("${Name}: $($_.Exception.Message)")
    }
    finally {
        Remove-ScratchHkcuTree -BasePath $basePath
        if (Test-Path -LiteralPath $tempDir) {
            Remove-Item -LiteralPath $tempDir -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
}

# =============================================================================
# (a) Happy path (Apply)
# =============================================================================
Invoke-Case -Name 'a_happy_path_apply' -Body {
    param($basePath, $tempDir)
    New-ScratchHkcuTree -BasePath $basePath
    $envObj = New-FakeEnv -BasePath $basePath -TempDir $tempDir
    Invoke-SqlTestFixtureAdmin -Mode Apply -PfxPath $envObj.pfx_path -PfxPasswordPath $envObj.dpapi_path `
        -StatePath $envObj.state_path -ResultPath $envObj.result_path -RepoRoot $tempDir -Ops $envObj.ops

    Assert-True (Test-Path -LiteralPath $envObj.result_path) 'Result JSON must exist'
    $res = Get-Content -LiteralPath $envObj.result_path -Raw | ConvertFrom-Json
    Assert-Equal 'PASS' $res.status 'Apply happy path must return PASS'
    Assert-Equal $envObj.fake.new_thumb $res.thumbprint 'Thumbprint must match'
    Assert-Equal 'IP12' $res.loopback_ip_subkey 'Loopback subkey must be resolved by IpAddress'
    Assert-True (-not (Test-Path -LiteralPath $envObj.pfx_path)) 'PFX must be deleted'
    Assert-True (-not (Test-Path -LiteralPath $envObj.dpapi_path)) 'DPAPI file must be deleted'
    Assert-True (Test-Path -LiteralPath $envObj.state_path) 'State file must stay for Undo'
    Assert-True ($envObj.fake.restarted_deps.Contains('SQLAgent$SQLEXPRESS')) 'Running dependent service must be restarted'
    Assert-True (-not $envObj.fake.restarted_deps.Contains('StoppedDep')) 'Stopped dependent service must NOT be started'

    # Verify applied registry values & preserved untouched values
    $netSnap = Read-RegistryKeySnapshot -Ops $envObj.ops -SubKeyPath "$basePath\SuperSocketNetLib"
    Assert-Equal $envObj.fake.new_thumb $netSnap.values['Certificate'].value 'Certificate thumbprint written'
    Assert-Equal 0 $netSnap.values['ForceEncryption'].value 'ForceEncryption untouched'
    Assert-Equal 'default-netlib-val' $netSnap.values['__DEFAULT__'].value '(Default) untouched'
    $ip12Snap = Read-RegistryKeySnapshot -Ops $envObj.ops -SubKeyPath "$basePath\SuperSocketNetLib\Tcp\IP12"
    Assert-Equal 1 $ip12Snap.values['Enabled'].value 'IP12 Enabled=1'
    Assert-Equal '14330' $ip12Snap.values['TcpPort'].value 'IP12 TcpPort=14330'
    Assert-Equal '' $ip12Snap.values['TcpDynamicPorts'].value 'IP12 TcpDynamicPorts empty'
    $ip1Snap = Read-RegistryKeySnapshot -Ops $envObj.ops -SubKeyPath "$basePath\SuperSocketNetLib\Tcp\IP1"
    Assert-Equal 0 $ip1Snap.values['Enabled'].value 'IP1 Enabled=0'
}

# =============================================================================
# (b) Failure injected at EVERY step
# =============================================================================
$preRegFaults = @(
    @{ name = 'b_fail_import'; ov = @{ fail_import = $true }; expect_cert_removed = $false },
    @{ name = 'b_fail_import_multi_certs'; ov = @{ import_two_certs = $true }; expect_cert_removed = $true },
    @{ name = 'b_fail_provider_check'; ov = @{ fail_provider = $true }; expect_cert_removed = $true },
    @{ name = 'b_fail_keyspec_check'; ov = @{ fail_keyspec = $true }; expect_cert_removed = $true },
    @{ name = 'b_fail_key_names'; ov = @{ fail_key_names = $true }; expect_cert_removed = $true },
    @{ name = 'b_fail_icacls_grant'; ov = @{ fail_icacls_grant = $true; delkey_fallback_needed = $true }; expect_cert_removed = $true },
    @{ name = 'b_fail_icacls_readback'; ov = @{ fail_icacls_readback = $true }; expect_cert_removed = $true },
    @{ name = 'b_fail_port_recheck'; ov = @{ fail_port_recheck = $true }; expect_cert_removed = $true }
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
        Assert-Equal 0 $envObj.fake.restart_count "$($f.name) must NOT restart SQL Server before registry writes"
        Assert-Equal $beforeExport (Export-FullHkcuTree -BasePath $basePath) "$($f.name) registry must be byte-exact"
        Assert-True ($envObj.fake.certs.Count -eq 1 -and $envObj.fake.certs.Contains($envObj.fake.existing_thumb)) "$($f.name) must leave only existing unrelated cert"
        Assert-Equal 0 $envObj.fake.key_files.Count "$($f.name) must leave zero imported key files"
        Assert-True (-not (Test-Path -LiteralPath $envObj.pfx_path)) 'PFX must be deleted'
        Assert-True (-not (Test-Path -LiteralPath $envObj.dpapi_path)) 'DPAPI file must be deleted'
        Assert-True (Test-Path -LiteralPath "$($envObj.state_path).rolled_back.json") 'State renamed to .rolled_back.json'
    }
}

# Failure injected at EVERY single registry write (1..10: Tcp Enabled, ListenOnAllIPs, IP1 Enabled, IP12 Enabled/TcpPort/TcpDynamicPorts, IP2 Enabled, IPAll TcpPort/TcpDynamicPorts, NetLib Certificate)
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
        Assert-Equal $beforeExport (Export-FullHkcuTree -BasePath $basePath) "Write #$caseIdx rollback must restore HKCU tree byte-exact (incl. removing created TcpPort & preserving MultiString/Binary)"
        # Cert removed strictly AFTER restore restart
        $idxRestart = $envObj.fake.calls.IndexOf('restart_service#1:MSSQL$SQLEXPRESS')
        $idxDelCert = $envObj.fake.calls.IndexOf("remove_cert:$($envObj.fake.new_thumb)")
        Assert-True ($idxRestart -ge 0 -and $idxDelCert -gt $idxRestart) "Cert must be deleted AFTER restore restart (write #$caseIdx)"
        Assert-True ($envObj.fake.certs.Count -eq 1 -and $envObj.fake.certs.Contains($envObj.fake.existing_thumb)) 'Only existing cert remains'
        Assert-True (-not (Test-Path -LiteralPath $envObj.pfx_path)) 'PFX deleted'
        Assert-True (-not (Test-Path -LiteralPath $envObj.dpapi_path)) 'DPAPI deleted'
    }
}

# Post-registry failures: restart, F4 26018, F4 26014
$postRegFaults = @(
    @{ name = 'b_fail_restart'; ov = @{ fail_restart = $true } },
    @{ name = 'b_fail_f4_26018'; ov = @{ fail_f4_26018 = $true } },
    @{ name = 'b_fail_f4_26014'; ov = @{ fail_f4_26014 = $true } }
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
        Assert-True (-not (Test-Path -LiteralPath $envObj.pfx_path)) 'PFX deleted'
        Assert-True (-not (Test-Path -LiteralPath $envObj.dpapi_path)) 'DPAPI deleted'
    }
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
    @{ name = 'c_precheck_not_elevated'; ov = @{ is_elevated = $false }; omit_loop = $false; pre_state = $false; omit_pfx = $false },
    @{ name = 'c_precheck_state_exists'; ov = @{}; omit_loop = $false; pre_state = $true; omit_pfx = $false },
    @{ name = 'c_precheck_service_not_running'; ov = @{ service_status = 'Stopped' }; omit_loop = $false; pre_state = $false; omit_pfx = $false },
    @{ name = 'c_precheck_port_in_use'; ov = @{ fail_port_initial = $true }; omit_loop = $false; pre_state = $false; omit_pfx = $false },
    @{ name = 'c_precheck_port_excluded'; ov = @{ fail_port_excluded = $true }; omit_loop = $false; pre_state = $false; omit_pfx = $false },
    @{ name = 'c_precheck_no_loopback_ipn'; ov = @{}; omit_loop = $true; pre_state = $false; omit_pfx = $false },
    @{ name = 'c_precheck_missing_params'; ov = @{}; omit_loop = $false; pre_state = $false; omit_pfx = $true }
)

foreach ($pc in $precheckCases) {
    Invoke-Case -Name $pc.name -Body {
        param($basePath, $tempDir)
        New-ScratchHkcuTree -BasePath $basePath -OmitLoopbackIp:($pc.omit_loop)
        $beforeExport = Export-FullHkcuTree -BasePath $basePath
        $envObj = New-FakeEnv -BasePath $basePath -TempDir $tempDir -Overrides $pc.ov
        if ($pc.pre_state) {
            [IO.File]::WriteAllText($envObj.state_path, '{"preexisting":true}')
        }
        $pfxArg = if ($pc.omit_pfx) { '' } else { $envObj.pfx_path }
        Invoke-SqlTestFixtureAdmin -Mode Apply -PfxPath $pfxArg -PfxPasswordPath $envObj.dpapi_path `
            -StatePath $envObj.state_path -ResultPath $envObj.result_path -RepoRoot $tempDir -Ops $envObj.ops

        $res = Get-Content -LiteralPath $envObj.result_path -Raw | ConvertFrom-Json
        Assert-Equal 'PRECHECK_FAILED' $res.status "$($pc.name) must write PRECHECK_FAILED"
        Assert-Equal $false $res.changed "$($pc.name) changed must be false"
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

    # First Apply
    Invoke-SqlTestFixtureAdmin -Mode Apply -PfxPath $envObj.pfx_path -PfxPasswordPath $envObj.dpapi_path `
        -StatePath $envObj.state_path -ResultPath $envObj.result_path -RepoRoot $tempDir -Ops $envObj.ops
    Assert-True ((Export-FullHkcuTree -BasePath $basePath) -ne $beforeExport) 'Apply must have modified HKCU'

    # Now Undo
    $undoResult = Join-Path $tempDir 'undo_result.json'
    Invoke-SqlTestFixtureAdmin -Mode Undo -StatePath $envObj.state_path -ResultPath $undoResult -RepoRoot $tempDir -Ops $envObj.ops
    $res = Get-Content -LiteralPath $undoResult -Raw | ConvertFrom-Json
    Assert-Equal 'PASS' $res.status 'Undo happy path must return PASS'
    Assert-Equal $beforeExport (Export-FullHkcuTree -BasePath $basePath) 'Undo must restore full HKCU tree byte-exact (removing created TcpPort & preserving MultiString/Binary/Default/LoginMode)'
    Assert-True (-not (Test-Path -LiteralPath $envObj.state_path)) 'Undo must delete state file'
    Assert-True ($envObj.fake.certs.Count -eq 1 -and $envObj.fake.certs.Contains($envObj.fake.existing_thumb)) 'Undo deletes only imported cert'
    $idxUndoRestart = $envObj.fake.calls.IndexOf('restart_service#2:MSSQL$SQLEXPRESS')
    $idxUndoDelCert = $envObj.fake.calls.IndexOf("remove_cert:$($envObj.fake.new_thumb)")
    Assert-True ($idxUndoRestart -ge 0 -and $idxUndoDelCert -gt $idxUndoRestart) 'Undo deletes cert only AFTER verified restart'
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

$summary = @{
    passed_count = $script:PassedCases.Count
    failed_count = $script:FailedCases.Count
    passed = @($script:PassedCases)
    failed = @($script:FailedCases)
}
Write-Output ($summary | ConvertTo-Json -Depth 5 -Compress)
if ($script:FailedCases.Count -gt 0) {
    exit 1
}
exit 0
