Attribute VB_Name = "frmLineDowntime"
Option Explicit

' UserForm: cboLine, txtWeek, cmdShow, lstDowntime
Private Sub UserForm_Initialize()
    cboLine.AddItem "LINE-A"
    cboLine.AddItem "LINE-B"
    cboLine.AddItem "LINE-C"
    txtWeek.Text = Format$(Date - Weekday(Date, vbMonday) + 1, "yyyy-mm-dd")
End Sub

Private Sub cmdShow_Click()
    Dim cn As Object, rs As Object, sql As String
    Dim wk As String, line As String, total As Double
    If cboLine.ListIndex < 0 Then Exit Sub
    If Len(Trim$(txtWeek.Text)) <> 10 Then
        MsgBox "Week start must be yyyy-mm-dd."
        Exit Sub
    End If
    wk = Replace(Trim$(txtWeek.Text), "'", "''")
    line = Replace(Trim$(cboLine.Text), "'", "''")
    Set cn = CreateObject("ADODB.Connection")
    cn.Open "Provider=SQLOLEDB;Data Source=HarbourlineSQL;Initial Catalog=Plant;Integrated Security=SSPI;"
    sql = "SELECT d.LineCode, d.ReasonCode, SUM(d.Minutes) AS DownMin " & _
          "FROM dbo.Downtime d " & _
          "WHERE d.WeekStart = '" & wk & "' AND d.LineCode = '" & line & "' " & _
          "AND d.Planned = 0 " & _
          "GROUP BY d.LineCode, d.ReasonCode ORDER BY DownMin DESC"
    Set rs = cn.Execute(sql)
    lstDowntime.Clear
    Do Until rs.EOF
        lstDowntime.AddItem rs!LineCode & " | " & rs!ReasonCode & " | " & rs!DownMin
        total = total + rs!DownMin
        rs.MoveNext
    Loop
    rs.Close
    cn.Close
    ActiveSheet.Range("A1").Value = "Unplanned downtime " & line & " week of " & wk
    ActiveSheet.Range("A2").Value = total & " minutes"
    ' Old query including planned maintenance, replaced in 2026:
    ' SELECT LineCode, SUM(Minutes) FROM dbo.Downtime WHERE WeekStart = '2025-10-06' GROUP BY LineCode
    ActiveSheet.ExportAsFixedFormat Type:=xlTypePDF, Filename:="C:\PlantReports\downtime_" & line & ".pdf"
    SendDowntimeMail line, "C:\PlantReports\downtime_" & line & ".pdf"
End Sub

Private Sub SendDowntimeMail(ByVal line As String, ByVal p As String)
    Dim ol As Object, mi As Object
    Set ol = CreateObject("Outlook.Application")
    Set mi = ol.CreateItem(0)
    mi.To = "plant.manager@harbourline.example"
    mi.Subject = "Downtime " & line
    mi.Body = "PDF attached."
    mi.Attachments.Add p
    mi.Send
End Sub
