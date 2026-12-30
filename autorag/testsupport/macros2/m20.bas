Attribute VB_Name = "modOccupancyHeatmap"
Option Explicit

Private Const OUT_CSV As String = "C:\CCReports\occupancy_by_hour.csv"

Sub OccupancyHeatmap()
    Dim ws As Worksheet, cn As Object, rs As Object
    Dim sql As String, dte As String, h As Integer, r As Long
    Set ws = ThisWorkbook.Worksheets("Occupancy")
    dte = Format$(ws.Range("B2").Value, "yyyy-mm-dd")
    Set cn = CreateObject("ADODB.Connection")
    cn.Open "Provider=SQLOLEDB;Data Source=KestrelSQL;Initial Catalog=CCDW;Integrated Security=SSPI;"
    ws.Range("A5:H5000").ClearContents
    ws.Range("A5:E5").Value = Array("Hour", "AgentCode", "TalkSec", "ReadySec", "LoggedSec")
    r = 6
    For h = 8 To 20
        sql = "SELECT AgentCode, " & _
              "SUM(CASE WHEN State='TALK' THEN Seconds ELSE 0 END) AS TalkSec, " & _
              "SUM(CASE WHEN State='READY' THEN Seconds ELSE 0 END) AS ReadySec, " & _
              "SUM(Seconds) AS LoggedSec " & _
              "FROM dbo.AgentStateHistory " & _
              "WHERE BusinessDate = '" & dte & "' " & _
              "AND DATEPART(hour, StateStart) = " & h & " " & _
              "GROUP BY AgentCode"
        Set rs = cn.Execute(sql)
        Do Until rs.EOF
            ws.Cells(r, 1).Value = h
            ws.Cells(r, 2).Value = rs!AgentCode
            ws.Cells(r, 3).Value = rs!TalkSec
            ws.Cells(r, 4).Value = rs!ReadySec
            ws.Cells(r, 5).Value = rs!LoggedSec
            r = r + 1
            rs.MoveNext
        Loop
        rs.Close
    Next h
    cn.Close
    ws.Range("A1").Value = "Occupancy heatmap source " & dte
    ws.Range("C6:C" & r - 1).NumberFormat = "#,##0"
    ' Old all-day summary, superseded by the hourly loop:
    ' SELECT AgentCode, SUM(Seconds) FROM dbo.AgentStateHistory WHERE BusinessDate = '2025-01-01' GROUP BY AgentCode
    ws.Copy
    ActiveWorkbook.SaveAs OUT_CSV, xlCSV
    ActiveWorkbook.Close False
    SendOccupancyMail dte
End Sub

Private Sub SendOccupancyMail(ByVal dte As String)
    Dim ol As Object, mi As Object
    Set ol = CreateObject("Outlook.Application")
    Set mi = ol.CreateItem(0)
    mi.To = "wfm@kestrelcc.example"
    mi.Subject = "Occupancy source " & dte
    mi.Body = "Hourly extract attached."
    mi.Attachments.Add OUT_CSV
    mi.Send
End Sub
