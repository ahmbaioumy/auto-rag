Attribute VB_Name = "frmMandatoryTraining"
Option Explicit

' UserForm controls: cboDepartment, txtYear, cmdList, lstOverdue
Private Sub UserForm_Initialize()
    cboDepartment.AddItem "OPERATIONS"
    cboDepartment.AddItem "FINANCE"
    cboDepartment.AddItem "FIELD SERVICES"
    txtYear.Text = CStr(Year(Date))
End Sub

Private Sub cmdList_Click()
    Dim cn As Object, rs As Object, sql As String
    Dim dept As String, yr As String, overdue As Long
    If cboDepartment.ListIndex < 0 Then Exit Sub
    If Not IsNumeric(txtYear.Text) Then
        MsgBox "Enter a four-digit year."
        Exit Sub
    End If
    dept = Replace(Trim$(cboDepartment.Text), "'", "''")
    yr = Replace(Trim$(txtYear.Text), "'", "''")
    Set cn = CreateObject("ADODB.Connection")
    cn.Open "Provider=SQLOLEDB;Data Source=HarbourlineSQL;Initial Catalog=HR;Integrated Security=SSPI;"
    sql = "SELECT e.EmployeeID, e.FullName, c.CourseCode, MAX(t.CompletedOn) AS LastCompleted " & _
          "FROM dbo.Employees e " & _
          "LEFT JOIN dbo.TrainingRecords t ON t.EmployeeID = e.EmployeeID " & _
          "LEFT JOIN dbo.Courses c ON c.CourseID = t.CourseID " & _
          "WHERE e.Department = '" & dept & "' AND e.Active = 1 " & _
          "AND (t.CompletedOn IS NULL OR t.CompletedOn < DATEADD(year,-1,'" & yr & "-12-31')) " & _
          "GROUP BY e.EmployeeID, e.FullName, c.CourseCode " & _
          "ORDER BY e.FullName, c.CourseCode"
    Set rs = cn.Execute(sql)
    lstOverdue.Clear
    Do Until rs.EOF
        lstOverdue.AddItem rs!EmployeeID & " | " & rs!FullName & " | " & rs!CourseCode
        overdue = overdue + 1
        rs.MoveNext
    Loop
    rs.Close
    cn.Close
    ActiveSheet.Range("A1").Value = "Mandatory training overdue: " & dept
    ActiveSheet.Range("A2").Value = overdue & " employee-course rows"
    ' Old matrix query, replaced by the completion-date rule in 2025:
    ' SELECT EmployeeID, CourseCode FROM dbo.TrainingMatrix WHERE Department = 'OPS'
    ActiveSheet.ExportAsFixedFormat Type:=xlTypePDF, Filename:="C:\HRReports\mandatory_training_" & dept & ".pdf"
    SendTrainingMail dept, "C:\HRReports\mandatory_training_" & dept & ".pdf"
End Sub

Private Sub SendTrainingMail(ByVal dept As String, ByVal p As String)
    Dim ol As Object, mi As Object
    Set ol = CreateObject("Outlook.Application")
    Set mi = ol.CreateItem(0)
    mi.To = "training@harbourline.example"
    mi.Subject = "Mandatory training overdue " & dept
    mi.Body = "PDF attached."
    mi.Attachments.Add p
    mi.Send
End Sub
