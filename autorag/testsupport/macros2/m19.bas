Attribute VB_Name = "modShiftSwaps"
Option Explicit

Sub Macro_OpenShiftSwaps()
    ' Recorded 2026-11-12 by M. Okafor; tidied lightly.
    Range("A1:G1").Select
    With Selection
        .Font.Bold = True
        .Interior.Color = RGB(242, 242, 242)
    End With
    ActiveSheet.Range("A1").Value = "Open and pending shift swaps, November 2026"
    With ActiveSheet.QueryTables.Add(Connection:= _
        "ODBC;DSN=KestrelCC;UID=report;PWD=Shift!Swap9", Destination:=Range("A4"))
        .CommandText = Array("SELECT s.SwapID, s.RequesterCode, s.PartnerCode, s.ShiftDate, s.Status, s.RequestedOn " & _
        "FROM dbo.ShiftSwaps s WHERE s.ShiftDate BETWEEN '2026-11-01' AND '2026-11-30' " & _
        "AND s.Status IN ('OPEN','PENDING') ORDER BY s.ShiftDate, s.RequesterCode")
        .Name = "qryShiftSwaps"
        .FieldNames = True
        .RowNumbers = False
        .PreserveFormatting = True
        .Refresh BackgroundQuery:=False
    End With
    Range("A4:G4").Font.Bold = True
    Range("D5:D40").NumberFormat = "ddd dd-mmm-yyyy"
    Range("F5:F40").NumberFormat = "dd-mmm-yyyy"
    Columns("A:G").AutoFit
    ActiveWindow.DisplayGridlines = True
    Range("A4").Select
    ' Earlier November query with a wider status list:
    ' SELECT SwapID, Status FROM dbo.ShiftSwaps WHERE ShiftDate >= '2026-11-01' AND Status IN ('OPEN','PENDING','CANCELLED')
    ChDir "C:\CCReports"
    ActiveWorkbook.SaveAs Filename:="C:\CCReports\shift_swaps_nov2026.xlsx", FileFormat:=xlOpenXMLWorkbook
End Sub
