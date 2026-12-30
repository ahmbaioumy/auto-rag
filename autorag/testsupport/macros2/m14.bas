Attribute VB_Name = "modAttendance"
Option Explicit

Private Const CONN As String = "Provider=SQLOLEDB;Data Source=KestrelSQL;Initial Catalog=CCDW;Integrated Security=SSPI;"

Sub LateAttendance()
    Dim ws As Worksheet, cn As Object, cmd As Object, rs As Object
    Dim d As Date, team As String, grace As Long, r As Long
    Set ws = ThisWorkbook.Worksheets("Attendance")
    d = CDate(ws.Range("B2").Value)
    team = CStr(ws.Range("B3").Value)
    grace = CLng(ws.Range("B4").Value)
    Set cn = CreateObject("ADODB.Connection")
    cn.Open CONN
    Set cmd = CreateObject("ADODB.Command")
    Set cmd.ActiveConnection = cn
    cmd.CommandType = 1
    cmd.CommandText = "SELECT a.AgentCode, a.DisplayName, s.ShiftCode, s.ShiftStart, c.ClockIn " & _
                      "FROM dbo.Shifts s " & _
                      "INNER JOIN dbo.Agents a ON a.AgentID = s.AgentID " & _
                      "LEFT JOIN dbo.ClockEvents c ON c.AgentID = a.AgentID AND c.ClockDate = s.ShiftDate " & _
                      "WHERE s.ShiftDate = ? AND a.TeamCode = ? " & _
                      "AND DATEDIFF(minute, s.ShiftStart, c.ClockIn) > ? " & _
                      "ORDER BY a.DisplayName"
    cmd.Parameters.Append cmd.CreateParameter("shiftDate", 7, 1, , d)
    cmd.Parameters.Append cmd.CreateParameter("teamCode", 200, 1, 12, team)
    cmd.Parameters.Append cmd.CreateParameter("graceMin", 3, 1, , grace)
    Set rs = cmd.Execute
    r = 6
    ws.Range("A6:F200").ClearContents
    ws.Range("A6:F6").Value = Array("AgentCode", "DisplayName", "ShiftCode", "ShiftStart", "ClockIn")
    Do Until rs.EOF
        ws.Cells(r, 1).Value = rs!AgentCode
        ws.Cells(r, 2).Value = rs!DisplayName
        ws.Cells(r, 3).Value = rs!ShiftCode
        ws.Cells(r, 4).Value = rs!ShiftStart
        ws.Cells(r, 5).Value = rs!ClockIn
        r = r + 1
        rs.MoveNext
    Loop
    rs.Close
    cn.Close
    ws.Range("A1").Value = "Late attendance " & team
    ws.ExportAsFixedFormat Type:=xlTypePDF, Filename:="C:\CCReports\late_attendance.pdf"
End Sub
