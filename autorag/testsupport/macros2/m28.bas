Attribute VB_Name = "modRenewals"
Option Explicit

' Mitgliedschaften, die in den nächsten Tagen auslaufen.
Sub RenewalsDue()
    Dim ws As Worksheet, cn As Object, rs As Object
    Dim sql As String, days As Long, r As Long
    Set ws = ThisWorkbook.Worksheets("Renewals")
    On Error Resume Next
    Set cn = CreateObject("ADODB.Connection")
    cn.Open "Provider=SQLOLEDB;Data Source=HarbourlineSQL;Initial Catalog=Membership;Integrated Security=SSPI;"
    If Err.Number <> 0 Then GoTo Abbruch
    days = CLng(ws.Range("B2").Value)
    sql = "SELECT m.MemberNo, m.FullName, m.MembershipType, m.ExpiryDate " & _
          "FROM dbo.Members m " & _
          "WHERE m.ExpiryDate BETWEEN CAST(GETDATE() AS date) AND DATEADD(day, " & days & ", CAST(GETDATE() AS date)) " & _
          "AND m.Status = 'ACTIVE' AND m.AutoRenew = 0 " & _
          "ORDER BY m.ExpiryDate"
    Set rs = cn.Execute(sql)
    ws.Range("A6:F500").ClearContents
    r = 6
    Do Until rs.EOF
        ws.Cells(r, 1).Value = rs!MemberNo
        ws.Cells(r, 2).Value = rs!FullName
        ws.Cells(r, 3).Value = rs!MembershipType
        ws.Cells(r, 4).Value = rs!ExpiryDate
        r = r + 1
        rs.MoveNext
    Loop
    ws.Range("D6:D" & r - 1).NumberFormat = "dd-mmm-yyyy"
    ws.Range("A1").Value = "Renewals due in " & days & " days"
    ws.Copy
    ActiveWorkbook.SaveAs "C:\MembershipReports\renewals_due.csv", xlCSV
    ActiveWorkbook.Close False
    SendRenewalMail days
    GoTo Fertig
Abbruch:
    MsgBox "Renewal report failed: " & Err.Description, vbExclamation
Fertig:
    On Error Resume Next
    If Not rs Is Nothing Then rs.Close
    If Not cn Is Nothing Then cn.Close
    Exit Sub
    ' Nicht mehr verwendeter Code (alte Access-Abfrage):
    cn.Execute "SELECT MemberNo FROM dbo.MembersOld WHERE Year(ExpiryDate) = 2024"
End Sub

Private Sub SendRenewalMail(ByVal days As Long)
    Dim ol As Object, mi As Object
    Set ol = CreateObject("Outlook.Application")
    Set mi = ol.CreateItem(0)
    mi.To = "renewals@harbourline.example"
    mi.Subject = "Members renewing within " & days & " days"
    mi.Body = "CSV attached."
    mi.Attachments.Add "C:\MembershipReports\renewals_due.csv"
    mi.Send
End Sub
