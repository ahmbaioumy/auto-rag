Attribute VB_Name = "modMonthlyVolume"
Option Explicit

Private Const OUT_BOOK As String = "C:\CCReports\monthly_call_volume.xlsx"
Private Const CONN_STR As String = "Provider=SQLOLEDB;Data Source=KestrelSQL;Initial Catalog=CCDW;User ID=report;Password=Volume#26;"

Sub RollUpCallVolume()
    Dim cn As Object, rs As Object
    Dim wsData As Worksheet, wsSum As Worksheet
    Dim yr As String, m As Integer
    Dim sql As String, r As Long, lastRow As Long
    Set wsData = ThisWorkbook.Worksheets("Monthly")
    Set wsSum = ThisWorkbook.Worksheets("Summary")
    yr = CStr(wsData.Range("B1").Value)
    Set cn = CreateObject("ADODB.Connection")
    cn.Open CONN_STR
    wsData.Range("A4:E20000").ClearContents
    wsData.Range("A4:E4").Value = Array("MonthStart", "Calls", "TalkSeconds", "AvgSeconds", "Month")
    r = 5
    For m = 1 To 12
        sql = "SELECT CONVERT(date, DATEADD(month, " & (m - 1) & ", '" & yr & "-01-01')) AS MonthStart, " & _
              "COUNT(*) AS Calls, SUM(DurationSec) AS TalkSeconds, " & _
              "CAST(AVG(DurationSec) AS decimal(8,1)) AS AvgSeconds " & _
              "FROM dbo.CallLog WHERE CallStart >= DATEADD(month, " & (m - 1) & ", '" & yr & "-01-01') " & _
              "AND CallStart < DATEADD(month, " & m & ", '" & yr & "-01-01') " & _
              "AND QueueGroup = 'Consumer' " & _
              "GROUP BY CONVERT(date, DATEADD(month, " & (m - 1) & ", '" & yr & "-01-01'))"
        Set rs = cn.Execute(sql)
        If Not rs.EOF Then
            wsData.Cells(r, 1).Value = rs!MonthStart
            wsData.Cells(r, 2).Value = rs!Calls
            wsData.Cells(r, 3).Value = rs!TalkSeconds
            wsData.Cells(r, 4).Value = rs!AvgSeconds
            wsData.Cells(r, 5).Value = m
            r = r + 1
        End If
        rs.Close
    Next m
    lastRow = r - 1
    wsSum.Range("A3").Value = "Year " & yr
    wsSum.Range("B3").Value = Application.WorksheetFunction.Sum(wsData.Range("B5:B" & lastRow))
    wsSum.Range("C3").Value = Application.WorksheetFunction.Max(wsData.Range("B5:B" & lastRow))
    wsSum.Range("D3").Value = Application.WorksheetFunction.Average(wsData.Range("B5:B" & lastRow))
    cn.Close
    ' OLD 2019 extract, still requested by one auditor:
    ' SELECT DATEPART(month, CallStart) AS Mth, COUNT(*) FROM dbo.CallLog_2019 GROUP BY DATEPART(month, CallStart)
    ThisWorkbook.SaveAs Filename:=OUT_BOOK, FileFormat:=xlOpenXMLWorkbook
    ActiveWorkbook.Close False
End Sub
