-- WO-G1-SQL D5/F5/G6 Test Fixture Schema (AutoRAG_G1_Test + autorag_ro only)
IF DB_ID(N'AutoRAG_G1_Test') IS NULL
BEGIN
    CREATE DATABASE [AutoRAG_G1_Test];
END;
GO

USE [AutoRAG_G1_Test];
GO

IF OBJECT_ID(N'dbo.dim_store', N'U') IS NULL
CREATE TABLE dbo.dim_store (
    store_id INT PRIMARY KEY,
    store_name NVARCHAR(200) NOT NULL,
    region NVARCHAR(100) NOT NULL
);

IF OBJECT_ID(N'dbo.dim_date', N'U') IS NULL
CREATE TABLE dbo.dim_date (
    date_id INT PRIMARY KEY,
    cal_date NVARCHAR(20) NOT NULL,
    month_id NVARCHAR(20) NOT NULL
);

IF OBJECT_ID(N'dbo.fact_sales_daily', N'U') IS NULL
CREATE TABLE dbo.fact_sales_daily (
    store_id INT NOT NULL,
    date_id INT NOT NULL,
    revenue FLOAT NOT NULL,
    gross_margin FLOAT NOT NULL,
    units INT NOT NULL,
    avg_price FLOAT NOT NULL,
    opening_inventory INT NOT NULL,
    receipts INT NOT NULL,
    sales_qty INT NOT NULL,
    closing_inventory INT NOT NULL,
    PRIMARY KEY (store_id, date_id)
);

IF OBJECT_ID(N'dbo.[مبيعات_يومية]', N'U') IS NULL
CREATE TABLE dbo.[مبيعات_يومية] (
    [معرف_المتجر] INT NOT NULL,
    [al_iyradat] FLOAT NOT NULL,
    [al_mintaqa] NVARCHAR(100) NOT NULL
);

IF OBJECT_ID(N'dbo.al_mabi_at_yawmiyya', N'U') IS NULL
CREATE TABLE dbo.al_mabi_at_yawmiyya (
    muarrif_al_matjar INT NOT NULL,
    al_iyradat FLOAT NOT NULL
);

IF OBJECT_ID(N'dbo.ro_write_probe', N'U') IS NULL
CREATE TABLE dbo.ro_write_probe (
    id INT NOT NULL
);

IF OBJECT_ID(N'dbo.ro_slow_probe', N'U') IS NULL
CREATE TABLE dbo.ro_slow_probe (
    n INT NOT NULL
);

IF USER_ID(N'autorag_ro') IS NULL
BEGIN
    CREATE USER [autorag_ro] FOR LOGIN [autorag_ro] WITH DEFAULT_SCHEMA = dbo;
END;

ALTER ROLE [db_datareader] ADD MEMBER [autorag_ro];
GRANT SELECT ON DATABASE::[AutoRAG_G1_Test] TO [autorag_ro];
DENY INSERT, UPDATE, DELETE, ALTER, EXECUTE ON DATABASE::[AutoRAG_G1_Test] TO [autorag_ro];
GO
