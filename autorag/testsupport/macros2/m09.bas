Attribute VB_Name = "modHoldTime"
Option Explicit

Private Const SCHEMA As String = "dbo."
Private Const EVENT_FILTER As String = "EventType IN ('HOLD','ABANDON')"
Private Const OUT_CSV As String = "C:\CCReports\hold_by_hour.csv"
Private Const CONN_STR As String = "Provider=SQLOLEDB;Data Source=KestrelSQL;Initial Catalog=CCDW;Integrated Security=SSPI;"
Private Const REPORT_SHEET As String = "HoldTime"

Sub HoldTimeByHour()
    Dim ws As Worksheet, cn As Object, rs As Object
    Dim sql As String, dte As String, r As Long
    Set ws = ThisWorkbook.Worksheets(REPORT_SHEET)
    dte = Format$(ws.Range("B2").Value, "yyyy-mm-dd")
    sql = "SELECT DATEPART(hour, QueueEnter) AS HourNo, COUNT(*) AS Calls, " & _
          "AVG(HoldSeconds) AS AvgHold, MAX(HoldSeconds) AS MaxHold " & _
          "FROM " & SCHEMA & "QueueEvents " & _
          "WHERE QueueEnter >= '" & dte & "' AND QueueEnter < DATEADD(day,1,'" & dte & "') " & _
          "AND " & EVENT_FILTER & " " & _
          "GROUP BY DATEPART(hour, QueueEnter) ORDER BY HourNo"
    Set cn = CreateObject("ADODB.Connection")
    cn.Open CONN_STR
    Set rs = cn.Execute(sql)
    ws.Range("A5:E60").ClearContents
    r = 5
    Do Until rs.EOF
        ws.Cells(r, 1).Value = rs!HourNo
        ws.Cells(r, 2).Value = rs!Calls
        ws.Cells(r, 3).Value = Round(rs!AvgHold, 1)
        ws.Cells(r, 4).Value = rs!MaxHold
        r = r + 1
        rs.MoveNext
    Loop
    rs.Close
    cn.Close
    ws.Copy
    ActiveWorkbook.SaveAs OUT_CSV, xlCSV
    ActiveWorkbook.Close False
End Sub

Sub LegacyHoldSummary_NotUsed()
    ' This routine was replaced on 2024-11-08. Kept only as a reference.
    Dim sql As String
    sql = "SELECT SiteCode, AVG(HoldSeconds) AS AvgHold FROM dbo.QueueEvents_Old " & _
          "WHERE QueueEnter >= '2024-01-01' GROUP BY SiteCode"
    ' Uncomment only for the legacy audit:
    ' Debug.Print sql
    ' cn.Execute sql
End Sub
