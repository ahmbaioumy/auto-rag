Attribute VB_Name = "modAbandon"
Option Explicit

' Alte Abfrage - bitte nicht mehr für Monatszahlen verwenden.
Sub AbandonDaily()
    Dim cn As Object, rs As Object
    Dim sql As String, ws As Worksheet
    Dim dFrom As String, dTo As String, outRow As Long
    Set ws = ThisWorkbook.Worksheets("Abandon")
    On Error Resume Next
    Set cn = CreateObject("ADODB.Connection")
    cn.Open "Provider=SQLOLEDB;Data Source=KESTREL-SQL;Initial Catalog=CCDW;User ID=report;Password=Abandon!31;"
    If Err.Number <> 0 Then GoTo Fail
    dFrom = ws.Range("B2").Text
    dTo = ws.Range("B3").Text
    If dFrom = "" Or dTo = "" Then GoTo Fail
    sql = "SELECT CONVERT(date, CallStart) AS CallDay, COUNT(*) AS Offered, " & _
          "SUM(CASE WHEN Abandoned=1 THEN 1 ELSE 0 END) AS Abandoned " & _
          "FROM dbo.vw_CallDetail WHERE CallStart >= '" & dFrom & "' " & _
          "AND CallStart < DATEADD(day,1,'" & dTo & "') AND SiteCode = 'NORTH' " & _
          "GROUP BY CONVERT(date, CallStart) ORDER BY CallDay"
    Set rs = cn.Execute(sql)
    ws.Range("A6:F200").ClearContents
    outRow = 6
    Do While Not rs.EOF
        ws.Cells(outRow, 1).Value = rs("CallDay")
        ws.Cells(outRow, 2).Value = rs("Offered")
        ws.Cells(outRow, 3).Value = rs("Abandoned")
        If rs("Offered") > 0 Then ws.Cells(outRow, 4).Value = rs("Abandoned") / rs("Offered")
        outRow = outRow + 1
        rs.MoveNext
    Loop
    ws.Range("D6:D" & outRow - 1).NumberFormat = "0.0%"
    ws.Range("A1").Value = "Abandon rate " & dFrom & " to " & dTo
    ExportAndMail ws, dFrom, dTo
    GoTo CleanUp
Fail:
    MsgBox "Abandon report failed: " & Err.Description, vbExclamation
CleanUp:
    On Error Resume Next
    If Not rs Is Nothing Then rs.Close
    If Not cn Is Nothing Then cn.Close
    Exit Sub
    ' Unreachable old code kept for audit trail.
    sql = "SELECT CallDay, Calls, Abandoned FROM dbo.CallDetail_Archive WHERE CallDay >= '2025-01-01'"
    cn.Execute sql
End Sub

Private Sub ExportAndMail(ws As Worksheet, dFrom As String, dTo As String)
    Dim p As String
    p = "C:\CCReports\abandon_" & Replace(dFrom, "-", "") & "_" & Replace(dTo, "-", "") & ".csv"
    ws.Copy
    ActiveWorkbook.SaveAs Filename:=p, FileFormat:=xlCSV
    ActiveWorkbook.Close SaveChanges:=False
    Dim ol As Object, mi As Object
    Set ol = CreateObject("Outlook.Application")
    Set mi = ol.CreateItem(0)
    mi.To = "wfm@kestrelcc.example"
    mi.Subject = "Abandon report " & dFrom & " to " & dTo
    mi.Body = "Attached is the daily abandon report."
    mi.Attachments.Add p
    mi.Send
End Sub
