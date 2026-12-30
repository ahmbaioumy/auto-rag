Attribute VB_Name = "modForecastVsActual"
Option Explicit

' Prognose gegen Ist - Formeln werden hier eingefügt.
Sub ForecastVsActual()
    Dim ws As Worksheet, cn As Object, rs As Object
    Dim sql As String, dte As String, r As Long, lastRow As Long
    Set ws = ThisWorkbook.Worksheets("Forecast")
    dte = Format$(ws.Range("B1").Value, "yyyy-mm-dd")
    Set cn = CreateObject("ADODB.Connection")
    cn.Open "Provider=SQLOLEDB;Data Source=KestrelSQL;Initial Catalog=CCDW;Integrated Security=SSPI;"
    sql = "SELECT IntervalStart, ForecastCalls, ActualCalls " & _
          "FROM dbo.ForecastActual " & _
          "WHERE BusinessDate = '" & dte & "' AND QueueID = 7 " & _
          "ORDER BY IntervalStart"
    Set rs = cn.Execute(sql)
    ws.Range("A4:F100").ClearContents
    ws.Range("A4:F4").Value = Array("IntervalStart", "Forecast", "Actual", "Variance", "AbsErrorPct", "Flag")
    r = 5
    Do Until rs.EOF
        ws.Cells(r, 1).Value = rs!IntervalStart
        ws.Cells(r, 2).Value = rs!ForecastCalls
        ws.Cells(r, 3).Value = rs!ActualCalls
        r = r + 1
        rs.MoveNext
    Loop
    lastRow = r - 1
    ws.Range("D5:D" & lastRow).Formula = "=C5-B5"
    ws.Range("E5:E" & lastRow).Formula = "=IFERROR(ABS(D5)/B5,"""")"
    ws.Range("F5:F" & lastRow).Formula = "=IF(E5>0.15,""REVIEW"",""OK"")"
    ws.Range("E5:E" & lastRow).NumberFormat = "0.0%"
    rs.Close
    cn.Close
    ws.Range("A1").Value = "Forecast vs actual " & dte
    ' Alte Abfrage (ohne Intervalle), nur als Notiz:
    ' SELECT BusinessDate, ForecastCalls, ActualCalls FROM dbo.ForecastDaily WHERE QueueID = 7
    ThisWorkbook.SaveAs "C:\CCReports\forecast_vs_actual.xlsx", xlOpenXMLWorkbook
    ActiveWorkbook.Close False
End Sub
