Attribute VB_Name = "modDailyInbound"
Option Explicit

Sub Macro_DailyInbound()
    ' Recorded 2026-11-03 by Kestrel CC reporting; edited by hand.
    Range("A1:H1").Select
    With Selection
        .Font.Bold = True
        .Interior.Color = RGB(221, 235, 247)
    End With
    ActiveSheet.Range("A1").Value = "Daily inbound summary"
    ActiveSheet.Range("A2").Value = "Run for 03-Nov-2026"
    With ActiveSheet.QueryTables.Add(Connection:= _
        "ODBC;DSN=KestrelCC;UID=report;PWD=Kestrel#47", Destination:=Range("A4"))
        .CommandText = Array("SELECT QueueName, COUNT(*) AS Offered, SUM(CASE WHEN Abandoned=1 THEN 1 ELSE 0 END) AS Abandoned " & _
        "FROM dbo.CallLog WHERE CallDate = '2026-11-03' AND QueueName IN ('Billing','Support') GROUP BY QueueName")
        .Name = "qryInbound"
        .FieldNames = True
        .RowNumbers = False
        .PreserveFormatting = True
        .Refresh BackgroundQuery:=False
    End With
    Range("A4:C4").Font.Bold = True
    Range("B5:C16").NumberFormat = "0"
    Range("D5").Formula = "=IFERROR(C5/B5,0)"
    Range("D5").AutoFill Destination:=Range("D5:D16")
    Range("D5:D16").NumberFormat = "0.0%"
    Range("D4").Value = "Abandon %"
    Columns("A:H").AutoFit
    ' Previous query, kept until the 2025 archive is retired:
    ' SELECT QueueName, Calls FROM dbo.CallSummary WHERE CallDate = '2025-01-01'
    ChDir "C:\CCReports"
    ActiveWorkbook.SaveAs Filename:="C:\CCReports\m01_daily_inbound.xlsx", FileFormat:=xlOpenXMLWorkbook
End Sub
