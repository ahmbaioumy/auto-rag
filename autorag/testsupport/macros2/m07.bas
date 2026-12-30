Attribute VB_Name = "modQaTop"
Option Explicit

Private Const CONN As String = "Provider=SQLOLEDB;Data Source=KestrelSQL;Initial Catalog=CCDW;Integrated Security=SSPI;"

Sub QaTopAgents()
    Dim ws As Worksheet, cn As Object, cmd As Object, rs As Object
    Dim dFrom As Date, dTo As Date, minScore As Integer
    Dim r As Long
    Set ws = ThisWorkbook.Worksheets("QA")
    dFrom = CDate(ws.Range("B2").Value)
    dTo = CDate(ws.Range("B3").Value)
    minScore = CInt(ws.Range("B4").Value)
    Set cn = CreateObject("ADODB.Connection")
    cn.Open CONN
    Set cmd = CreateObject("ADODB.Command")
    Set cmd.ActiveConnection = cn
    cmd.CommandType = 1
    cmd.CommandText = "SELECT TOP 10 q.AgentCode, a.DisplayName, AVG(q.Score) AS AvgScore, COUNT(*) AS Audits " & _
                      "FROM dbo.QAScore q INNER JOIN dbo.Agents a ON a.AgentID = q.AgentID " & _
                      "WHERE q.ReviewDate >= ? AND q.ReviewDate < DATEADD(day,1,?) AND q.Score >= ? " & _
                      "GROUP BY q.AgentCode, a.DisplayName ORDER BY AvgScore DESC"
    cmd.Parameters.Append cmd.CreateParameter("fromDate", 7, 1, , dFrom)
    cmd.Parameters.Append cmd.CreateParameter("toDate", 7, 1, , dTo)
    cmd.Parameters.Append cmd.CreateParameter("minScore", 3, 1, , minScore)
    Set rs = cmd.Execute
    ws.Range("A6:F30").ClearContents
    ws.Range("A6:F6").Value = Array("AgentCode", "DisplayName", "AvgScore", "Audits")
    r = 7
    Do Until rs.EOF
        ws.Cells(r, 1).Value = rs!AgentCode
        ws.Cells(r, 2).Value = rs!DisplayName
        ws.Cells(r, 3).Value = Round(rs!AvgScore, 1)
        ws.Cells(r, 4).Value = rs!Audits
        r = r + 1
        rs.MoveNext
    Loop
    rs.Close
    cn.Close
    ws.Copy
    ActiveWorkbook.SaveAs "C:\CCReports\qa_top_agents.csv", xlCSV
    ActiveWorkbook.Close False
End Sub
