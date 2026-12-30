Attribute VB_Name = "modCourseEnrolment"
Option Explicit

Private Const CONN As String = "Provider=SQLOLEDB;Data Source=HarbourlineSQL;Initial Catalog=Education;Integrated Security=SSPI;"

Sub EnrolmentByCampus()
    Dim ws As Worksheet, cn As Object, rs As Object
    Dim sql As String, term As String, campus As String, r As Long
    Set ws = ThisWorkbook.Worksheets("Enrolment")
    ' named range campusCode = B3; B2 holds the term code
    term = Replace(CStr(ws.Range("B2").Value), "'", "''")
    campus = Replace(CStr(ws.Range("campusCode").Value), "'", "''")
    Set cn = CreateObject("ADODB.Connection")
    cn.Open CONN
    sql = "SELECT c.CourseCode, c.CourseName, COUNT(e.StudentID) AS Enrolled, c.Capacity " & _
          "FROM dbo.Courses c " & _
          "LEFT JOIN dbo.Enrolments e ON e.CourseID = c.CourseID " & _
          "AND e.TermCode = '" & term & "' " & _
          "WHERE c.CampusCode = '" & campus & "' " & _
          "GROUP BY c.CourseCode, c.CourseName, c.Capacity " & _
          "ORDER BY Enrolled DESC"
    Set rs = cn.Execute(sql)
    ws.Range("A6:F200").ClearContents
    ws.Range("A6:F6").Value = Array("CourseCode", "CourseName", "Enrolled", "Capacity", "FillPct")
    r = 7
    Do Until rs.EOF
        ws.Cells(r, 1).Value = rs!CourseCode
        ws.Cells(r, 2).Value = rs!CourseName
        ws.Cells(r, 3).Value = rs!Enrolled
        ws.Cells(r, 4).Value = rs!Capacity
        If rs!Capacity > 0 Then ws.Cells(r, 5).Value = rs!Enrolled / rs!Capacity
        r = r + 1
        rs.MoveNext
    Loop
    ws.Range("E7:E" & r - 1).NumberFormat = "0.0%"
    ws.Range("A1").Value = "Enrolment " & term & " " & campus
    rs.Close
    cn.Close
    ' Old query listing every campus without a term join:
    ' SELECT CourseCode, COUNT(*) FROM dbo.Enrolments WHERE TermCode = '2025-T1' GROUP BY CourseCode
    ws.Copy
    ActiveWorkbook.SaveAs "C:\EducationReports\enrolment_by_campus.csv", xlCSV
    ActiveWorkbook.Close False
    SendEnrolmentMail term, campus
End Sub

Private Sub SendEnrolmentMail(ByVal term As String, ByVal campus As String)
    Dim ol As Object, mi As Object
    Set ol = CreateObject("Outlook.Application")
    Set mi = ol.CreateItem(0)
    mi.To = "registrar@harbourline.example"
    mi.Subject = "Enrolment " & term & " " & campus
    mi.Body = "CSV attached."
    mi.Attachments.Add "C:\EducationReports\enrolment_by_campus.csv"
    mi.Send
End Sub
