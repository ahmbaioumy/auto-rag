Attribute VB_Name = "modClaimsOpen"
Option Explicit

Sub Macro_OpenClaims()
    ' Recorded 2026-10-29 by L. Brandt, claims MI team.
    Range("A1:F1").Select
    With Selection
        .Font.Bold = True
        .Interior.Color = RGB(226, 239, 218)
    End With
    ActiveSheet.Range("A1").Value = "Open and review claims - Motor"
    ActiveSheet.Range("A2").Value = "Static extract; refresh after weekend batch"
    With ActiveSheet.QueryTables.Add(Connection:= _
        "ODBC;DSN=ClaimsDW;UID=claims_ro;PWD=Claims*77", Destination:=Range("A5"))
        .CommandText = Array("SELECT AdjusterCode, COUNT(*) AS OpenClaims, SUM(ReserveAmount) AS TotalReserve " & _
        "FROM dbo.Claims WHERE ClaimStatus IN ('OPEN','REVIEW') AND ProductLine = 'MOTOR' " & _
        "GROUP BY AdjusterCode ORDER BY TotalReserve DESC")
        .Name = "qryOpenClaims"
        .FieldNames = True
        .RowNumbers = False
        .PreserveFormatting = True
        .Refresh BackgroundQuery:=False
    End With
    Range("A5:C5").Font.Bold = True
    Range("C6:C40").NumberFormat = "#,##0.00"
    Columns("A:F").AutoFit
    ActiveWindow.SplitRow = 5
    ActiveWindow.FreezePanes = True
    Range("A5").Select
    ' Old all-claims query including settled items:
    ' SELECT AdjusterCode, COUNT(*) FROM dbo.Claims WHERE ProductLine = 'MOTOR' GROUP BY AdjusterCode
    ChDir "C:\ClaimsReports"
    ActiveWorkbook.SaveAs Filename:="C:\ClaimsReports\open_motor_claims.xlsx", FileFormat:=xlOpenXMLWorkbook
End Sub
