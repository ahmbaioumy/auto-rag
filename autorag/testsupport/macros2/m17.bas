Attribute VB_Name = "modOutboundCampaigns"
Option Explicit

Private Const DSN As String = "ODBC;DSN=SalesDW;UID=outbound_ro;PWD=Outbound%44"

Sub OutboundConversion()
    Dim ws As Worksheet, sql As String, qt As QueryTable
    Dim s As String, e As String
    Set ws = ThisWorkbook.Worksheets("Outbound")
    ' named ranges: campaignStart = B2, campaignEnd = B3
    s = Format$(ws.Range("campaignStart").Value, "yyyy-mm-dd")
    e = Format$(ws.Range("campaignEnd").Value, "yyyy-mm-dd")
    sql = "SELECT d.CampaignCode, COUNT(*) AS Dials, " & _
          "SUM(CASE WHEN d.Outcome = 'SALE' THEN 1 ELSE 0 END) AS Sales, " & _
          "CAST(100.0 * SUM(CASE WHEN d.Outcome = 'SALE' THEN 1 ELSE 0 END) / NULLIF(COUNT(*),0) AS decimal(5,2)) AS ConvPct " & _
          "FROM dbo.DialAttempts d " & _
          "WHERE d.DialTime >= '" & s & "' AND d.DialTime < DATEADD(day,1,'" & e & "') " & _
          "AND d.CampaignCode LIKE 'OUT%' " & _
          "GROUP BY d.CampaignCode ORDER BY ConvPct DESC"
    ws.Range("A6:F100").ClearContents
    Set qt = ws.QueryTables.Add(Connection:=DSN, Destination:=ws.Range("A6"), Sql:=sql)
    With qt
        .Name = "qryOutboundConv"
        .FieldNames = True
        .Refresh BackgroundQuery:=False
        .PreserveFormatting = True
    End With
    ws.Range("A1").Value = "Outbound conversion " & s & " to " & e
    ws.Range("A1:F1").Font.Bold = True
    ws.Columns("A:F").AutoFit
    ' Old conversion query using the fixed Q4-2025 window:
    ' SELECT CampaignCode, COUNT(*) FROM dbo.DialAttempts WHERE DialTime >= '2025-10-01' GROUP BY CampaignCode
    ws.Copy
    ActiveWorkbook.SaveAs "C:\CCReports\outbound_conversion.csv", xlCSV
    ActiveWorkbook.Close False
End Sub
