/* RETAIL_MIN - contract test data for the minimal second pack. Not a product. */
IF DB_ID('RETAIL_MIN') IS NULL CREATE DATABASE RETAIL_MIN;
GO
USE RETAIL_MIN;
GO
IF OBJECT_ID('dbo.store_target_monthly','U') IS NOT NULL DROP TABLE dbo.store_target_monthly;
IF OBJECT_ID('dbo.sales_daily','U') IS NOT NULL DROP TABLE dbo.sales_daily;
IF OBJECT_ID('dbo.store','U') IS NOT NULL DROP TABLE dbo.store;
GO
CREATE TABLE dbo.store (store_id VARCHAR(10) NOT NULL PRIMARY KEY, store_name NVARCHAR(60) NOT NULL);
CREATE TABLE dbo.sales_daily (sale_date DATE NOT NULL, store_id VARCHAR(10) NOT NULL, sales_amount DECIMAL(12,2) NOT NULL, txn_count INT NOT NULL);
CREATE TABLE dbo.store_target_monthly (target_month CHAR(7) NOT NULL, store_id VARCHAR(10) NOT NULL, sales_target DECIMAL(12,2) NOT NULL);
GO
INSERT INTO dbo.store_target_monthly (target_month, store_id, sales_target) VALUES ('2026-11', 'ST01', 1300000.0), ('2026-11', 'ST02', 900000.0), ('2026-11', 'ST03', 520000.0);
INSERT INTO dbo.store (store_id, store_name) VALUES ('ST01', N'Marina Mall'), ('ST02', N'Deira City'), ('ST03', N'Al Ain Centre');
INSERT INTO dbo.sales_daily (sale_date, store_id, sales_amount, txn_count) VALUES
('2026-11-01', 'ST01', 39100.42, 219),
('2026-11-02', 'ST01', 41439.08, 234),
('2026-11-03', 'ST01', 41795.99, 229),
('2026-11-04', 'ST01', 38323.48, 207),
('2026-11-05', 'ST01', 37857.12, 206),
('2026-11-06', 'ST01', 36727.64, 207),
('2026-11-07', 'ST01', 42794.48, 224),
('2026-11-08', 'ST01', 37774.78, 210),
('2026-11-09', 'ST01', 45034.85, 233),
('2026-11-10', 'ST01', 42293.46, 231),
('2026-11-11', 'ST01', 43976.33, 249),
('2026-11-12', 'ST01', 44009.19, 243),
('2026-11-13', 'ST01', 37543.05, 211),
('2026-11-14', 'ST01', 41604.94, 218),
('2026-11-01', 'ST02', 29204.38, 204),
('2026-11-02', 'ST02', 31402.12, 224),
('2026-11-03', 'ST02', 29874.15, 220),
('2026-11-04', 'ST02', 27427.1, 199),
('2026-11-05', 'ST02', 31859.63, 226),
('2026-11-06', 'ST02', 30075.15, 210),
('2026-11-07', 'ST02', 30057.85, 216),
('2026-11-08', 'ST02', 33454.74, 231),
('2026-11-09', 'ST02', 29612.76, 207),
('2026-11-10', 'ST02', 32264.6, 219),
('2026-11-11', 'ST02', 31689.43, 228),
('2026-11-12', 'ST02', 32641.79, 239),
('2026-11-13', 'ST02', 31315.05, 215),
('2026-11-14', 'ST02', 28794.19, 203),
('2026-11-01', 'ST03', 16609.78, 135),
('2026-11-02', 'ST03', 19135.73, 157),
('2026-11-03', 'ST03', 18999.42, 160),
('2026-11-04', 'ST03', 18931.99, 155),
('2026-11-05', 'ST03', 18190.98, 151),
('2026-11-06', 'ST03', 20094.52, 159),
('2026-11-07', 'ST03', 18201.96, 148),
('2026-11-08', 'ST03', 16787.58, 136),
('2026-11-09', 'ST03', 19425.87, 153),
('2026-11-10', 'ST03', 18706.19, 158),
('2026-11-11', 'ST03', 17840.9, 145),
('2026-11-12', 'ST03', 16272.43, 135),
('2026-11-13', 'ST03', 16174.99, 139),
('2026-11-14', 'ST03', 16897.4, 136);
GO
IF NOT EXISTS (SELECT 1 FROM sys.server_principals WHERE name = 'poc_reader')
    CREATE LOGIN poc_reader WITH PASSWORD = 'PocReader#2026', CHECK_POLICY = OFF;
GO
USE RETAIL_MIN;
GO
IF NOT EXISTS (SELECT 1 FROM sys.database_principals WHERE name = 'poc_reader')
    CREATE USER poc_reader FOR LOGIN poc_reader;
ALTER ROLE db_datareader ADD MEMBER poc_reader;
GO