Attribute VB_Name = "modSchoolAttendance"
Option Explicit

Private Const MARKS_TABLE As String = "dbo.AttendanceMarks"
Private Const SCHOOL_CODE As String = "STMARYS"
Private Const OUT_BOOK As String = "C:\SchoolReports\attendance_by_year.xlsx"
Private Const CONN_STR As String = "Provider=SQLOLEDB;Data Source=HarbourlineSQL;Initial Catalog=Education;Integrated Security=SSPI;"

Sub AttendanceByYearGroup()
    Dim ws As Worksheet, cn As Object, rs As Object
    Dim sql As String, dStart As String, dEnd As String, r As Long
    Set ws = ThisWorkbook.Worksheets("Attendance")
    dStart = Format$(ws.Range("B2").Value, "yyyy-mm-dd")
    dEnd = Format$(ws.Range("B3").Value, "yyyy-mm-dd")
    Set cn = CreateObject("ADODB.Connection")
    cn.Open CONN_STR
    sql = "SELECT YearGroup, COUNT(*) AS Pupils, " & _
          "SUM(CASE WHEN Present = 0 THEN 1 ELSE 0 END) AS Absences " & _
          "FROM " & MARKS_TABLE & " " & _
          "WHERE MarkDate >= '" & dStart & "' AND MarkDate < '" & dEnd & "' " & _
          "AND SchoolCode = '" & SCHOOL_CODE & "' " & _
          "GROUP BY YearGroup ORDER BY YearGroup"
    Set rs = cn.Execute(sql)
    ws.Range("A6:E100").ClearContents
    ws.Range("A6:E6").Value = Array("YearGroup", "Pupils", "Absences", "AttendPct")
    r = 7
    Do Until rs.EOF
        ws.Cells(r, 1).Value = rs!YearGroup
        ws.Cells(r, 2).Value = rs!Pupils
        ws.Cells(r, 3).Value = rs!Absences
        If rs!Pupils > 0 Then ws.Cells(r, 4).Value = 1 - (rs!Absences / rs!Pupils)
        r = r + 1
        rs.MoveNext
    Loop
    ws.Range("D7:D" & r - 1).NumberFormat = "0.0%"
    ws.Range("A1").Value = "Attendance " & dStart & " to " & dEnd
    rs.Close
    cn.Close
    ws.Copy
    ActiveWorkbook.SaveAs OUT_BOOK, xlOpenXMLWorkbook
    ActiveWorkbook.Close False
    SendAttendanceMail dStart, dEnd
End Sub

Private Sub SendAttendanceMail(ByVal dStart As String, ByVal dEnd As String)
    Dim ol As Object, mi As Object
    Set ol = CreateObject("Outlook.Application")
    Set mi = ol.CreateItem(0)
    mi.To = "attendance@stmarys.example"
    mi.Subject = "Attendance " & dStart & " to " & dEnd
    mi.Body = "Workbook attached."
    mi.Attachments.Add OUT_BOOK
    mi.Send
End Sub

Private Function OldAttendanceSql() As String
    ' Former attendance extract kept for the 2024 timetable audit.
    OldAttendanceSql = "SELECT FormCode, COUNT(*) AS Lates FROM dbo.AttendanceArchive WHERE AcademicYear = '2023/24' GROUP BY FormCode"
End Function
