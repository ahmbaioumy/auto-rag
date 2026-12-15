<#
.SYNOPSIS
    Pure-PowerShell registry value kind conversion & snapshot comparison helpers (WO-G1-SQL S2 fix2).
    Contains zero registry I/O so it can be dot-sourced and unit-tested directly without elevation.
#>

Set-StrictMode -Version Latest

$script:DefaultValueSentinel = '__DEFAULT__'

function ConvertTo-SnapshotValueKey {
    param([AllowEmptyString()][string]$Name)
    if ([string]::IsNullOrEmpty($Name)) {
        return $script:DefaultValueSentinel
    }
    return $Name
}

function ConvertFrom-SnapshotValueKey {
    param([string]$Key)
    if ($Key -eq $script:DefaultValueSentinel) {
        return ''
    }
    return $Key
}

function Encode-RegistryValueForJson {
    param(
        [AllowNull()]$Value,
        [Parameter(Mandatory = $true)][string]$Kind
    )
    switch ($Kind) {
        'DWord' { return [int]$Value }
        'QWord' { return [long]$Value }
        'String' {
            if ($null -eq $Value) { return '' }
            return [string]$Value
        }
        'ExpandString' {
            if ($null -eq $Value) { return '' }
            return [string]$Value
        }
        'MultiString' {
            if ($null -eq $Value) { return ,([string[]]@()) }
            $list = [System.Collections.Generic.List[string]]::new()
            foreach ($item in @($Value)) {
                if ($null -ne $item) {
                    $list.Add([string]$item)
                }
            }
            return ,($list.ToArray())
        }
        'Binary' {
            if ($null -eq $Value) { return '' }
            return [Convert]::ToBase64String([byte[]]$Value)
        }
        default {
            return $Value
        }
    }
}

function Convert-RegistryValueForKind {
    param(
        [AllowNull()]$Value,
        [Parameter(Mandatory = $true)][string]$Kind
    )
    switch ($Kind) {
        'DWord' { return [int]$Value }
        'QWord' { return [long]$Value }
        'String' {
            if ($null -eq $Value) { return '' }
            return [string]$Value
        }
        'ExpandString' {
            if ($null -eq $Value) { return '' }
            return [string]$Value
        }
        'MultiString' {
            if ($null -eq $Value) { return ,([string[]]@()) }
            $list = [System.Collections.Generic.List[string]]::new()
            if ($Value -is [string]) {
                $list.Add($Value)
            }
            else {
                foreach ($item in @($Value)) {
                    if ($null -ne $item) {
                        $list.Add([string]$item)
                    }
                }
            }
            return ,($list.ToArray())
        }
        'Binary' {
            if ($null -eq $Value) { return ,([byte[]]@()) }
            if ($Value -is [string]) {
                if ([string]::IsNullOrEmpty($Value)) { return ,([byte[]]@()) }
                return ,([byte[]][Convert]::FromBase64String($Value))
            }
            return ,([byte[]]@($Value | ForEach-Object { [byte]$_ }))
        }
        default {
            return $Value
        }
    }
}

function Get-SnapshotValueMap {
    param($ValuesObj)
    $map = @{}
    if ($null -eq $ValuesObj) {
        return $map
    }
    if ($ValuesObj -is [System.Collections.IDictionary]) {
        foreach ($k in $ValuesObj.Keys) {
            $map[[string]$k] = $ValuesObj[$k]
        }
    }
    else {
        foreach ($prop in $ValuesObj.PSObject.Properties) {
            $map[$prop.Name] = $prop.Value
        }
    }
    return $map
}

function Test-RegistryValueEqual {
    param($ExpectedValue, $ActualValue, [string]$Kind)
    if ($Kind -eq 'MultiString') {
        $ea = [string[]](Convert-RegistryValueForKind -Value $ExpectedValue -Kind $Kind)
        $aa = [string[]](Convert-RegistryValueForKind -Value $ActualValue -Kind $Kind)
        if ($ea.Length -ne $aa.Length) { return $false }
        for ($i = 0; $i -lt $ea.Length; $i++) {
            if ($ea[$i] -cne $aa[$i]) { return $false }
        }
        return $true
    }
    if ($Kind -eq 'Binary') {
        $eb = [byte[]](Convert-RegistryValueForKind -Value $ExpectedValue -Kind $Kind)
        $ab = [byte[]](Convert-RegistryValueForKind -Value $ActualValue -Kind $Kind)
        if ($eb.Length -ne $ab.Length) { return $false }
        for ($i = 0; $i -lt $eb.Length; $i++) {
            if ($eb[$i] -ne $ab[$i]) { return $false }
        }
        return $true
    }
    $e = Convert-RegistryValueForKind -Value $ExpectedValue -Kind $Kind
    $a = Convert-RegistryValueForKind -Value $ActualValue -Kind $Kind
    if ($Kind -eq 'DWord' -or $Kind -eq 'QWord') {
        return ($e -eq $a)
    }
    return ([string]$e -ceq [string]$a)
}

function Compare-RegistrySnapshots {
    param(
        [Parameter(Mandatory = $true)][array]$ExpectedSnapshots,
        [Parameter(Mandatory = $true)][array]$ActualSnapshots
    )
    $diffs = [System.Collections.Generic.List[string]]::new()
    $actualBySubkey = @{}
    foreach ($as in $ActualSnapshots) {
        $actualBySubkey[[string]$as.subkey] = $as
    }

    foreach ($es in $ExpectedSnapshots) {
        $subkey = [string]$es.subkey
        if (-not $actualBySubkey.ContainsKey($subkey)) {
            $diffs.Add("missing_subkey:$subkey")
            continue
        }
        $expMap = Get-SnapshotValueMap -ValuesObj $es.values
        $actMap = Get-SnapshotValueMap -ValuesObj $actualBySubkey[$subkey].values

        foreach ($k in $expMap.Keys) {
            if (-not $actMap.ContainsKey($k)) {
                $diffs.Add("missing_value:$subkey\$k")
                continue
            }
            $expEntry = $expMap[$k]
            $actEntry = $actMap[$k]
            if ([string]$expEntry.kind -ne [string]$actEntry.kind) {
                $diffs.Add("kind_mismatch:$subkey\$k ($($actEntry.kind) != $($expEntry.kind))")
                continue
            }
            if (-not (Test-RegistryValueEqual -ExpectedValue $expEntry.value -ActualValue $actEntry.value -Kind ([string]$expEntry.kind))) {
                $diffs.Add("value_mismatch:$subkey\$k")
            }
        }
        foreach ($k in $actMap.Keys) {
            if (-not $expMap.ContainsKey($k)) {
                $diffs.Add("added_value:$subkey\$k")
            }
        }
    }

    return @{
        equal = ($diffs.Count -eq 0)
        diffs = @($diffs)
    }
}
