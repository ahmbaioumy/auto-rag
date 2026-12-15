<#
.SYNOPSIS
    Non-elevated WO-G2-DISC S1 fixture helper (ops: setup, teardown, snapshot).
    Reads ONE JSON object from stdin (UTF-8, no BOM) and never echoes it.

.DESCRIPTION
    setup    - drops and recreates ONLY the dummy fixture store named in $FixtureDb, runs sql_g2_fixture.sql,
               loads the rows given in the payload (parameterised INSERTs, identifiers validated), prints one JSON line.
    teardown - drops ONLY the fixture store. The existing read-only login and every other store stay untouched.
    snapshot - read-only: per-table row count + content checksum of the store named in payload.db, plus the list of
               stores on the instance. The name comes from the payload, never from a literal in this script.

    Payload fields: op (required), server (optional, default lpc:.\SQLEXPRESS), rows (setup), db (snapshot).
    Runs as the caller's normal Windows login (Integrated Security). It never changes server settings, never creates
    or alters a login, and has no secret of any kind in its input or output.
#>
[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$FixtureDb = 'AutoRAG_G2_Discovery'
$IdPattern = '^[A-Za-z_][A-Za-z0-9_]{0,127}$'

[Console]::InputEncoding = [Text.UTF8Encoding]::new($false)
$rawInput = [Console]::In.ReadToEnd()
if ([string]::IsNullOrWhiteSpace($rawInput)) {
    throw "Expected JSON payload on stdin."
}
$req = $rawInput | ConvertFrom-Json
$rawInput = $null

$op = [string]$req.op
if ($op -notin @('setup', 'teardown', 'snapshot')) {
    throw "Unsupported op: $op"
}

$server = 'lpc:.\SQLEXPRESS'
if ($req.PSObject.Properties['server']) {
    $server = [string]$req.server
}
if ($server -notmatch '^lpc:[A-Za-z0-9_.\\]+$') {
    throw "Only a local lpc: instance name is accepted."
}
$connStr = "Server=$server;Integrated Security=SSPI;Encrypt=False;"

function Invoke-NonQuery([System.Data.SqlClient.SqlConnection]$Conn, [string]$Text) {
    $c = $Conn.CreateCommand()
    $c.CommandText = $Text
    $c.CommandTimeout = 120
    [void]$c.ExecuteNonQuery()
}

function Invoke-Scalar([System.Data.SqlClient.SqlConnection]$Conn, [string]$Text) {
    $c = $Conn.CreateCommand()
    $c.CommandText = $Text
    $c.CommandTimeout = 120
    return $c.ExecuteScalar()
}

function Get-Rows([System.Data.SqlClient.SqlConnection]$Conn, [string]$Text) {
    $c = $Conn.CreateCommand()
    $c.CommandText = $Text
    $c.CommandTimeout = 120
    $r = $c.ExecuteReader()
    $out = New-Object System.Collections.ArrayList
    try {
        while ($r.Read()) {
            $vals = New-Object object[] $r.FieldCount
            [void]$r.GetValues($vals)
            [void]$out.Add($vals)
        }
    }
    finally {
        $r.Close()
    }
    return , $out
}

function Remove-FixtureDb([System.Data.SqlClient.SqlConnection]$Conn) {
    $c = $Conn.CreateCommand()
    $c.CommandText = @"
IF DB_ID(@db) IS NOT NULL
BEGIN
    DECLARE @s nvarchar(max) = N'ALTER DATABASE ' + QUOTENAME(@db) + N' SET SINGLE_USER WITH ROLLBACK IMMEDIATE; DROP DATABASE ' + QUOTENAME(@db) + N';';
    EXEC sp_executesql @s;
END
"@
    $p = $c.Parameters.Add('@db', [System.Data.SqlDbType]::NVarChar, 128)
    $p.Value = $FixtureDb
    [void]$c.ExecuteNonQuery()
}

function Test-Id([string]$Name) {
    if ($Name -notmatch $IdPattern) {
        throw "Rejected identifier in payload."
    }
}

$conn = [System.Data.SqlClient.SqlConnection]::new($connStr)
$conn.Open()

try {
    if ($op -eq 'teardown') {
        Remove-FixtureDb $conn
        Write-Output (@{ status = 'PASS'; op = 'teardown' } | ConvertTo-Json -Compress)
        exit 0
    }

    if ($op -eq 'snapshot') {
        $db = [string]$req.db
        if ($db -notmatch '^[A-Za-z0-9_]{1,128}$') {
            throw "Rejected store name in payload."
        }
        $dbList = Get-Rows $conn "SELECT name FROM sys.databases ORDER BY name"
        $names = @($dbList | ForEach-Object { [string]$_[0] })
        if ($names -notcontains $db) {
            throw "Requested store does not exist."
        }
        $tabList = Get-Rows $conn "SELECT s.name, t.name FROM [$db].sys.tables AS t INNER JOIN [$db].sys.schemas AS s ON s.schema_id = t.schema_id ORDER BY s.name, t.name"
        $tables = New-Object System.Collections.ArrayList
        foreach ($tr in $tabList) {
            $sn = ([string]$tr[0]).Replace(']', ']]')
            $tn = ([string]$tr[1]).Replace(']', ']]')
            $res = Get-Rows $conn "SELECT COUNT_BIG(*), CHECKSUM_AGG(BINARY_CHECKSUM(*)) FROM [$db].[$sn].[$tn]"
            $cs = $res[0][1]
            if ($cs -is [System.DBNull]) { $cs = 0 }
            [void]$tables.Add([ordered]@{ schema = [string]$tr[0]; name = [string]$tr[1]; rows = [int64]$res[0][0]; checksum = [int64]$cs })
        }
        $out = [ordered]@{ status = 'PASS'; op = 'snapshot'; db = $db; databases = @($names); tables = @($tables) }
        Write-Output ($out | ConvertTo-Json -Depth 6 -Compress)
        exit 0
    }

    # ---- setup ----
    $sqlFile = Join-Path $PSScriptRoot 'sql_g2_fixture.sql'
    if (-not (Test-Path -LiteralPath $sqlFile)) {
        throw "Missing fixture SQL file."
    }
    Remove-FixtureDb $conn
    $sqlText = Get-Content -LiteralPath $sqlFile -Raw -Encoding UTF8
    foreach ($batch in ($sqlText -split '(?m)^\s*GO\s*$')) {
        if (-not [string]::IsNullOrWhiteSpace($batch)) {
            Invoke-NonQuery $conn $batch
        }
    }
    $conn.ChangeDatabase($FixtureDb)

    $loaded = [ordered]@{}
    $tx = $conn.BeginTransaction()
    try {
        foreach ($t in $req.rows) {
            $schema = [string]$t.schema
            $table = [string]$t.table
            Test-Id $schema
            Test-Id $table
            $cols = @($t.columns | ForEach-Object { [string]$_ })
            foreach ($c in $cols) { Test-Id $c }
            $chk = $conn.CreateCommand()
            $chk.Transaction = $tx
            $chk.CommandText = "SELECT COUNT(*) FROM sys.tables AS t INNER JOIN sys.schemas AS s ON s.schema_id = t.schema_id WHERE s.name = @s AND t.name = @t"
            [void]$chk.Parameters.AddWithValue('@s', $schema)
            [void]$chk.Parameters.AddWithValue('@t', $table)
            if ([int]$chk.ExecuteScalar() -ne 1) { throw "Payload table is not part of the fixture." }

            $colList = ($cols | ForEach-Object { "[$_]" }) -join ', '
            $parList = (0..($cols.Count - 1) | ForEach-Object { "@p$_" }) -join ', '
            $n = 0
            foreach ($row in $t.rows) {
                $ins = $conn.CreateCommand()
                $ins.Transaction = $tx
                $ins.CommandText = "INSERT INTO [$schema].[$table] ($colList) VALUES ($parList)"
                for ($i = 0; $i -lt $cols.Count; $i++) {
                    $v = $row[$i]
                    if ($null -eq $v) { [void]$ins.Parameters.AddWithValue("@p$i", [System.DBNull]::Value) }
                    else { [void]$ins.Parameters.AddWithValue("@p$i", $v) }
                }
                [void]$ins.ExecuteNonQuery()
                $n++
            }
            $loaded["$schema.$table"] = $n
        }
        $tx.Commit()
    }
    catch {
        $tx.Rollback()
        throw
    }

    Write-Output (@{ status = 'PASS'; op = 'setup'; loaded = $loaded } | ConvertTo-Json -Compress)
}
finally {
    $conn.Close()
}
