<#
.SYNOPSIS
    Non-elevated WO-G1-SQL D5/E6/F5/F8/G7 database fixture helper.
    Reads ONE JSON object from stdin (UTF-8, no BOM) and never echoes it.
#>
[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

[Console]::InputEncoding = [Text.UTF8Encoding]::new($false)
$rawInput = [Console]::In.ReadToEnd()
if ([string]::IsNullOrWhiteSpace($rawInput)) {
    throw "Expected JSON payload on stdin."
}

$req = $rawInput | ConvertFrom-Json
$rawInput = $null
$op = [string]$req.op
if ($op -notin @('setup', 'teardown')) {
    throw "Unsupported op: $op"
}

$SqlFile = Join-Path $PSScriptRoot 'sql_test_fixture.sql'
$connStr = 'Server=lpc:.\SQLEXPRESS;Integrated Security=SSPI;Encrypt=False;'
$conn = [System.Data.SqlClient.SqlConnection]::new($connStr)
$conn.Open()

try {
    if ($op -eq 'teardown') {
        $cmd = $conn.CreateCommand()
        $cmd.CommandText = @"
IF DB_ID(N'AutoRAG_G1_Test') IS NOT NULL
BEGIN
    ALTER DATABASE [AutoRAG_G1_Test] SET SINGLE_USER WITH ROLLBACK IMMEDIATE;
    DROP DATABASE [AutoRAG_G1_Test];
END;
IF SUSER_ID(N'autorag_ro') IS NOT NULL
BEGIN
    DROP LOGIN [autorag_ro];
END;
"@
        [void]$cmd.ExecuteNonQuery()
        Write-Output '{"status":"PASS","op":"teardown"}'
        exit 0
    }

    # setup
    $pw = [string]$req.password
    if ([string]::IsNullOrEmpty($pw)) {
        throw "Missing password in setup payload."
    }

    # Create DB first so DEFAULT_DATABASE=[AutoRAG_G1_Test] succeeds
    $cmdDb = $conn.CreateCommand()
    $cmdDb.CommandText = "IF DB_ID(N'AutoRAG_G1_Test') IS NULL CREATE DATABASE [AutoRAG_G1_Test];"
    [void]$cmdDb.ExecuteNonQuery()

    # Parameterized CREATE / ALTER LOGIN via QUOTENAME(@p, '''')
    $cmdLogin = $conn.CreateCommand()
    $cmdLogin.CommandText = @"
DECLARE @s nvarchar(max);
IF SUSER_ID(N'autorag_ro') IS NULL
    SET @s = N'CREATE LOGIN ' + QUOTENAME(N'autorag_ro') + N' WITH PASSWORD = ' + QUOTENAME(@p, '''') + N', CHECK_POLICY = ON, DEFAULT_DATABASE = [AutoRAG_G1_Test];';
ELSE
    SET @s = N'ALTER LOGIN ' + QUOTENAME(N'autorag_ro') + N' WITH PASSWORD = ' + QUOTENAME(@p, '''') + N', CHECK_POLICY = ON, DEFAULT_DATABASE = [AutoRAG_G1_Test];';
EXEC sp_executesql @s;
"@
    $pParam = $cmdLogin.Parameters.Add('@p', [System.Data.SqlDbType]::NVarChar, 128)
    $pParam.Value = $pw
    [void]$cmdLogin.ExecuteNonQuery()
    $pw = $null

    # Assert login exists
    $cmdAssert = $conn.CreateCommand()
    $cmdAssert.CommandText = "SELECT COUNT(*) FROM sys.server_principals WHERE name = N'autorag_ro';"
    $loginCount = [int]$cmdAssert.ExecuteScalar()
    if ($loginCount -ne 1) {
        throw "Login assertion failed: autorag_ro not found in sys.server_principals."
    }

    # Execute schema batches from sql_test_fixture.sql
    if (-not (Test-Path -LiteralPath $SqlFile)) {
        throw "Missing fixture SQL file: $SqlFile"
    }
    $sqlText = Get-Content -LiteralPath $SqlFile -Raw -Encoding UTF8
    $batches = $sqlText -split '(?m)^\s*GO\s*$'
    foreach ($batch in $batches) {
        if (-not [string]::IsNullOrWhiteSpace($batch)) {
            $cmdB = $conn.CreateCommand()
            $cmdB.CommandText = $batch
            [void]$cmdB.ExecuteNonQuery()
        }
    }

    # Clear and insert F1 rows + ro_slow_probe
    $cmdClear = $conn.CreateCommand()
    $cmdClear.CommandText = @"
USE [AutoRAG_G1_Test];
DELETE FROM dbo.fact_sales_daily;
DELETE FROM dbo.dim_store;
DELETE FROM dbo.dim_date;
DELETE FROM dbo.[مبيعات_يومية];
DELETE FROM dbo.al_mabi_at_yawmiyya;
DELETE FROM dbo.ro_write_probe;
DELETE FROM dbo.ro_slow_probe;
"@
    [void]$cmdClear.ExecuteNonQuery()

    foreach ($row in $req.rows.dim_store) {
        $c = $conn.CreateCommand()
        $c.CommandText = "INSERT INTO [AutoRAG_G1_Test].dbo.dim_store (store_id, store_name, region) VALUES (@id, @name, @reg);"
        [void]$c.Parameters.AddWithValue('@id', [int]$row.store_id)
        [void]$c.Parameters.AddWithValue('@name', [string]$row.store_name)
        [void]$c.Parameters.AddWithValue('@reg', [string]$row.region)
        [void]$c.ExecuteNonQuery()
    }
    foreach ($row in $req.rows.dim_date) {
        $c = $conn.CreateCommand()
        $c.CommandText = "INSERT INTO [AutoRAG_G1_Test].dbo.dim_date (date_id, cal_date, month_id) VALUES (@id, @cd, @mid);"
        [void]$c.Parameters.AddWithValue('@id', [int]$row.date_id)
        [void]$c.Parameters.AddWithValue('@cd', [string]$row.cal_date)
        [void]$c.Parameters.AddWithValue('@mid', [string]$row.month_id)
        [void]$c.ExecuteNonQuery()
    }
    foreach ($row in $req.rows.fact_sales_daily) {
        $c = $conn.CreateCommand()
        $c.CommandText = @"
INSERT INTO [AutoRAG_G1_Test].dbo.fact_sales_daily
(store_id, date_id, revenue, gross_margin, units, avg_price, opening_inventory, receipts, sales_qty, closing_inventory)
VALUES (@sid, @did, @rev, @gm, @u, @ap, @oi, @rec, @sq, @ci);
"@
        [void]$c.Parameters.AddWithValue('@sid', [int]$row.store_id)
        [void]$c.Parameters.AddWithValue('@did', [int]$row.date_id)
        [void]$c.Parameters.AddWithValue('@rev', [double]$row.revenue)
        [void]$c.Parameters.AddWithValue('@gm', [double]$row.gross_margin)
        [void]$c.Parameters.AddWithValue('@u', [int]$row.units)
        [void]$c.Parameters.AddWithValue('@ap', [double]$row.avg_price)
        [void]$c.Parameters.AddWithValue('@oi', [int]$row.opening_inventory)
        [void]$c.Parameters.AddWithValue('@rec', [int]$row.receipts)
        [void]$c.Parameters.AddWithValue('@sq', [int]$row.sales_qty)
        [void]$c.Parameters.AddWithValue('@ci', [int]$row.closing_inventory)
        [void]$c.ExecuteNonQuery()
    }
    foreach ($row in $req.rows.arabic_sales) {
        $c = $conn.CreateCommand()
        $c.CommandText = "INSERT INTO [AutoRAG_G1_Test].dbo.[مبيعات_يومية] ([معرف_المتجر], [al_iyradat], [al_mintaqa]) VALUES (@id, @iyr, @reg);"
        [void]$c.Parameters.AddWithValue('@id', [int]$row.store_id)
        [void]$c.Parameters.AddWithValue('@iyr', [double]$row.al_iyradat)
        [void]$c.Parameters.AddWithValue('@reg', [string]$row.al_mintaqa)
        [void]$c.ExecuteNonQuery()
    }
    foreach ($row in $req.rows.al_mabi_at_yawmiyya) {
        $c = $conn.CreateCommand()
        $c.CommandText = "INSERT INTO [AutoRAG_G1_Test].dbo.al_mabi_at_yawmiyya (muarrif_al_matjar, al_iyradat) VALUES (@id, @iyr);"
        [void]$c.Parameters.AddWithValue('@id', [int]$row.muarrif_al_matjar)
        [void]$c.Parameters.AddWithValue('@iyr', [double]$row.al_iyradat)
        [void]$c.ExecuteNonQuery()
    }

    $slowRows = if ($req.PSObject.Properties['slow_probe_rows']) { [int]$req.slow_probe_rows } else { 400 }
    if ($slowRows -gt 0) {
        $cSlow = $conn.CreateCommand()
        $cSlow.CommandText = @"
WITH nums AS (
    SELECT 1 AS n
    UNION ALL
    SELECT n + 1 FROM nums WHERE n < @maxN
)
INSERT INTO [AutoRAG_G1_Test].dbo.ro_slow_probe (n)
SELECT n FROM nums
OPTION (MAXRECURSION 0);
"@
        [void]$cSlow.Parameters.AddWithValue('@maxN', $slowRows)
        [void]$cSlow.ExecuteNonQuery()
    }

    Write-Output (@{ status = 'PASS'; op = 'setup'; slow_probe_rows = $slowRows } | ConvertTo-Json -Compress)
}
finally {
    $conn.Close()
}
