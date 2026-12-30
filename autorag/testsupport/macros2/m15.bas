Attribute VB_Name = "frmRecordingSample"
Option Explicit

' UserForm: cboSite, txtDate, cmdSample, lstCalls
Private Sub UserForm_Initialize()
    cboSite.AddItem "DUB"
    cboSite.AddItem "COR"
    cboSite.AddItem "LIM"
    txtDate.Text = Format$(Date, "yyyy-mm-dd")
End Sub

Private Sub cmdSample_Click()
    Dim cn As Object, rs As Object, sql As String
    Dim dte As String, site As String
    If Len(Trim$(txtDate.Text)) <> 10 Then
        MsgBox "Use yyyy-mm-dd."
        Exit Sub
    End If
    If cboSite.ListIndex < 0 Then Exit Sub
    dte = Replace(Trim$(txtDate.Text), "'", "''")
    site = Replace(Trim$(cboSite.Text), "'", "''")
    Set cn = CreateObject("ADODB.Connection")
    cn.Open "Provider=SQLOLEDB;Data Source=KestrelSQL;Initial Catalog=CCDW;Integrated Security=SSPI;"
    sql = "SELECT TOP 25 c.CallID, c.AgentCode, c.CallStart, c.RecordingURL " & _
          "FROM dbo.Calls c INNER JOIN dbo.AgentDim a ON a.AgentCode = c.AgentCode " & _
          "WHERE c.CallDate = '" & dte & "' AND a.SiteCode = '" & site & "' " & _
          "AND c.Recorded = 1 ORDER BY NEWID()"
    Set rs = cn.Execute(sql)
    lstCalls.Clear
    Do Until rs.EOF
        lstCalls.AddItem rs!CallID & " | " & rs!AgentCode & " | " & rs!CallStart
        rs.MoveNext
    Loop
    rs.Close
    cn.Close
    ' Old sampler (disabled after the 2025 QA pilot):
    ' SELECT TOP 10 CallID, AgentCode FROM dbo.Calls WHERE Recorded = 1 ORDER BY CallStart DESC
End Sub
