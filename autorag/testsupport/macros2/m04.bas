Attribute VB_Name = "modFcrBuilder"
Option Explicit

Const CONN As String = "Provider=SQLOLEDB;Data Source=KestrelSQL;Initial Catalog=CCDW;Integrated Security=SSPI;"

Sub RunFcrReport()
    Dim ws As Worksheet, cn As Object, rs As Object
    Dim sql As String, wherePart As String
    Set ws = ThisWorkbook.Worksheets("FCR")
    Set cn = CreateObject("ADODB.Connection")
    cn.Open CONN
    wherePart = BuildWhere(ws.Range("B2").Value, CDate(ws.Range("B3").Value))
    sql = BuildSelect() & " " & wherePart & " ORDER BY a.TeamCode, a.AgentCode"
    Set rs = cn.Execute(sql)
    DumpRecordset rs, ws.Range("A6")
    rs.Close
    cn.Close
    ws.Range("A1").Value = "First contact resolution"
    ' Old inline query, superseded by BuildWhere on 2026-04-14:
    ' SELECT AgentCode, SUM(Resolved) / COUNT(*) FROM dbo.CaseLog WHERE Team = 'BILLING' GROUP BY AgentCode
    ws.Copy
    ActiveWorkbook.SaveAs "C:\CCReports\fcr_by_agent.xlsx", xlOpenXMLWorkbook
    ActiveWorkbook.Close False
End Sub

Private Function BuildSelect() As String
    BuildSelect = "SELECT a.TeamCode, a.AgentCode, COUNT(*) AS Cases, " & _
                  "SUM(CASE WHEN f.ResolvedFirstContact = 1 THEN 1 ELSE 0 END) AS Resolved, " & _
                  "CAST(100.0 * SUM(CASE WHEN f.ResolvedFirstContact = 1 THEN 1 ELSE 0 END) / NULLIF(COUNT(*),0) AS decimal(5,2)) AS FcrPct " & _
                  "FROM dbo.InteractionFact f INNER JOIN dbo.AgentDim a ON a.AgentID = f.AgentID " & _
                  "WHERE f.ContactType = 'CALL'"
End Function

Private Function BuildWhere(ByVal team As String, ByVal d As Date) As String
    Dim t As String
    t = Replace(team, "'", "''")
    BuildWhere = "AND a.TeamCode = '" & t & "' AND f.BusinessDate = '" & Format$(d, "yyyy-mm-dd") & "'"
End Function

Private Sub DumpRecordset(rs As Object, startCell As Range)
    Dim r As Long, c As Long
    For c = 0 To rs.Fields.Count - 1
        startCell.Offset(0, c).Value = rs.Fields(c).Name
    Next
    r = 1
    Do Until rs.EOF
        For c = 0 To rs.Fields.Count - 1
            startCell.Offset(r, c).Value = rs.Fields(c).Value
        Next
        r = r + 1
        rs.MoveNext
    Loop
End Sub
