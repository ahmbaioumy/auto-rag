Attribute VB_Name = "modAhtTeam"
Option Explicit

Private Const DB_CONN As String = "Provider=SQLOLEDB;Data Source=AHT-SQL;Initial Catalog=Workforce;Trusted_Connection=Yes;"
Private Const RPT_SHEET As String = "AHT"
Private Const OUT_FILE As String = "C:\CCReports\aht_by_team.csv"
Private Const MAIL_TO As String = "teamleaders@kestrelcc.example"

Sub AgentAhtByTeam()
    Dim cn As Object, rs As Object, ws As Worksheet
    Dim sql As String, dte As String, outRow As Long
    Set ws = ThisWorkbook.Worksheets(RPT_SHEET)
    ' named range rptDate = B1 on sheet AHT
    dte = Format$(ws.Range("rptDate").Value, "yyyy-mm-dd")
    Set cn = CreateObject("ADODB.Connection")
    cn.Open DB_CONN
    sql = "SELECT a.TeamCode, a.AgentCode, a.DisplayName, " & _
          "COUNT(*) AS Calls, " & _
          "CAST(SUM(f.TalkSeconds + f.HoldSeconds + f.WrapSeconds) * 1.0 / NULLIF(COUNT(*), 0) AS decimal(8,1)) AS AhtSec, " & _
          "CAST(SUM(f.WrapSeconds) * 1.0 / NULLIF(COUNT(*), 0) AS decimal(8,1)) AS WrapSec " & _
          "FROM dbo.AgentInterval f " & _
          "INNER JOIN dbo.Agent a ON a.AgentID = f.AgentID " & _
          "WHERE f.IntervalDate = '" & dte & "' " & _
          "AND f.QueueGroup = 'CONSUMER' AND f.CallsHandled > 0 " & _
          "GROUP BY a.TeamCode, a.AgentCode, a.DisplayName " & _
          "ORDER BY a.TeamCode, AhtSec DESC"
    Set rs = cn.Execute(sql)
    ws.Range("A4:F500").ClearContents
    outRow = 4
    Do Until rs.EOF
        ws.Cells(outRow, 1).Value = rs!TeamCode
        ws.Cells(outRow, 2).Value = rs!AgentCode
        ws.Cells(outRow, 3).Value = rs!DisplayName
        ws.Cells(outRow, 4).Value = rs!Calls
        ws.Cells(outRow, 5).Value = rs!AhtSec
        ws.Cells(outRow, 6).Value = rs!WrapSec
        outRow = outRow + 1
        rs.MoveNext
    Loop
    rs.Close
    cn.Close
    ws.Range("A1").Value = "Agent AHT for " & dte
    ExportCsv ws, OUT_FILE
    SendReport OUT_FILE, "AHT by team " & dte
    ' Old query - kept while the 2024 interval table is still queried by finance
    ' SELECT TeamCode, AgentCode, AVG(AhtSeconds) AS Aht FROM dbo.AgentAhtDaily WHERE AhtDate = '2024-12-31' GROUP BY TeamCode, AgentCode
End Sub

Private Sub ExportCsv(ws As Worksheet, ByVal p As String)
    ws.Copy
    ActiveWorkbook.SaveAs Filename:=p, FileFormat:=xlCSV
    ActiveWorkbook.Close SaveChanges:=False
End Sub

Private Sub SendReport(ByVal p As String, ByVal subj As String)
    Dim ol As Object, mi As Object
    Set ol = CreateObject("Outlook.Application")
    Set mi = ol.CreateItem(0)
    mi.To = MAIL_TO
    mi.Subject = subj
    mi.Body = "Please see attached."
    mi.Attachments.Add p
    mi.Send
End Sub
