Attribute VB_Name = "frmAdherence"
Option Explicit

' UserForm code-behind. Controls: txtStart, txtEnd, cboTeam, cmdRun, lstResult.
Private Sub UserForm_Initialize()
    cboTeam.AddItem "BILLING"
    cboTeam.AddItem "SUPPORT"
    cboTeam.AddItem "RETENTION"
    txtStart.Text = Format$(Date - 6, "yyyy-mm-dd")
    txtEnd.Text = Format$(Date, "yyyy-mm-dd")
End Sub

Private Sub cmdRun_Click()
    Dim cn As Object, rs As Object, sql As String
    Dim sDate As String, eDate As String, team As String
    If Trim$(txtStart.Text) = "" Or Trim$(txtEnd.Text) = "" Then
        MsgBox "Please enter both dates.", vbExclamation
        Exit Sub
    End If
    If cboTeam.ListIndex < 0 Then
        MsgBox "Pick a team first.", vbExclamation
        Exit Sub
    End If
    sDate = Replace(Trim$(txtStart.Text), "'", "''")
    eDate = Replace(Trim$(txtEnd.Text), "'", "''")
    team = Replace(Trim$(cboTeam.Text), "'", "''")
    Set cn = CreateObject("ADODB.Connection")
    cn.Open "Provider=SQLOLEDB;Data Source=KestrelSQL;Initial Catalog=CCDW;Integrated Security=SSPI;"
    sql = "SELECT a.AgentCode, a.DisplayName, SUM(s.ScheduledMin) AS ScheduledMin, " & _
          "SUM(s.AdherentMin) AS AdherentMin " & _
          "FROM dbo.Adherence s JOIN dbo.Agents a ON a.AgentID = s.AgentID " & _
          "WHERE s.BusinessDate BETWEEN '" & sDate & "' AND '" & eDate & "' " & _
          "AND a.TeamCode = '" & team & "' " & _
          "GROUP BY a.AgentCode, a.DisplayName ORDER BY a.DisplayName"
    Set rs = cn.Execute(sql)
    lstResult.Clear
    lstResult.AddItem "Agent | Scheduled | Adherent"
    Do Until rs.EOF
        lstResult.AddItem rs!AgentCode & " | " & rs!ScheduledMin & " | " & rs!AdherentMin
        rs.MoveNext
    Loop
    rs.Close
    cn.Close
    ExportAdherencePdf team
    SendAdherenceMail team
    ' Altcode für die alte Schaltfläche "cmdOld":
    ' SELECT AgentCode, AdherentPct FROM dbo.AdherenceDaily WHERE BusinessDate = '2025-06-30'
End Sub

Private Sub ExportAdherencePdf(ByVal team As String)
    Dim p As String
    p = "C:\CCReports\Adherence_" & team & ".pdf"
    ActiveSheet.ExportAsFixedFormat Type:=xlTypePDF, Filename:=p
End Sub

Private Sub SendAdherenceMail(ByVal team As String)
    Dim ol As Object, mi As Object
    Set ol = CreateObject("Outlook.Application")
    Set mi = ol.CreateItem(0)
    mi.To = "team.leaders@kestrelcc.example"
    mi.Subject = "Adherence " & team
    mi.Body = "Attached PDF."
    mi.Attachments.Add "C:\CCReports\Adherence_" & team & ".pdf"
    mi.Send
End Sub
