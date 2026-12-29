"""Two long invented macros used to show what the app reads."""

_HEAD = '''Option Explicit
Private Const BASE_TABLE As String = "dbo.Calls"

Sub MonthlyCallReport()
    Dim sql As String
    Dim totalsSql As String
    Dim reportMonth As Date
    Dim teamName As String
    Dim target As Worksheet
    Dim region As Variant
    Dim rowNo As Long

    On Error GoTo Failed
    Application.ScreenUpdating = False
    reportMonth = Sheets("Control").Range("B2").Value
    teamName = Sheets("Control").Range("B3").Value
    Set target = Sheets("Report")
    cn.Open "Server=demo-sql;Database=Contact;User ID=report;Password=Invented123"

    ' totals of all calls
    totalsSql = "SELECT COUNT(*) AS Offered, SUM(Answered) AS Answered" & _
        " FROM " & BASE_TABLE
    Set rs = cn.Execute(totalsSql)
    target.Range("A5").CopyFromRecordset rs

    ' calls of the chosen month
    sql = "SELECT Queue, COUNT(*) AS Offered, AVG(TalkSeconds) AS Talk"
    sql = sql & " FROM " & BASE_TABLE
    sql = sql & " WHERE CallDate >= '" & Format(reportMonth, "yyyy-mm-dd") & "'"
    If teamName <> "" Then
        sql = sql & " AND Team = '" & teamName & "'"
    End If
    sql = sql & " GROUP BY Queue"
    rs.Open sql, cn
    Sheets("Report").Range("A10").CopyFromRecordset rs
'''
_TAIL = '''    For Each region In Array("North", "South")
        sql = "SELECT AVG(WaitSeconds) FROM " & BASE_TABLE & " WHERE Region = '" & region & "'"
        cn.Execute sql
    Next region

    ActiveWorkbook.SaveAs Filename:="C:\\Reports\\calls_" & Format(reportMonth, "yyyymm") & ".xlsx"
    SendSummary teamName
    Application.ScreenUpdating = True
    Exit Sub
Failed:
    MsgBox "The report failed: " & Err.Description
End Sub

Sub SendSummary(teamName As String)
    Dim body As String
    Dim mail As Object
    body = "Report for team " & teamName
    Set mail = CreateObject("Outlook.Application").CreateItem(0)
    mail.Subject = "Monthly calls"
    mail.Body = body
    mail.Send
End Sub

Sub AnsweredShare()
    Dim sql As String
    sql = "SELECT CAST(SUM(Answered) AS float) / NULLIF(COUNT(*), 0) AS AnsweredShare"
    sql = sql & " FROM " & BASE_TABLE
    With Sheets("Report").QueryTables(1)
        .CommandText = sql
        .Refresh BackgroundQuery:=False
    End With
End Sub
'''
_FORMATTING = ['    target.Range("A{n}").Font.Bold = True', '    target.Columns({n}).AutoFit',
               "    ' column {n} of the printed page", '    target.Range("H{n}").Value = "checked"',
               '    rowNo = rowNo + 1']


def long_macro(length: int) -> str:
    """The same report, filled with the usual formatting lines up to about the wanted length."""
    fill = length - len((_HEAD + _TAIL).splitlines())
    middle = "".join(_FORMATTING[n % len(_FORMATTING)].format(n=n % 30 + 1) + "\n" for n in range(max(fill, 0)))
    return _HEAD + middle + _TAIL
