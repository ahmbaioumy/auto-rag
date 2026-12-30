Attribute VB_Name = "modTransfers"
Option Explicit

' Übertragungen je Team - alte Fassung, läuft aber noch.
Sub TransferReasons()
    Dim ws As Worksheet, cn As Object, rs As Object
    Dim sql As String, dte As String, team As String, r As Long
    Set ws = ThisWorkbook.Worksheets("Transfers")
    On Error Resume Next
    Set cn = CreateObject("ADODB.Connection")
    cn.Open "Provider=SQLOLEDB;Data Source=KestrelSQL;Initial Catalog=CCDW;User ID=report;Password=Transfer#12;"
    If Err.Number <> 0 Then GoTo Fehler
    dte = Format$(ws.Range("B2").Value, "yyyy-mm-dd")
    team = Replace(CStr(ws.Range("B3").Value), "'", "''")
    sql = "SELECT t.TeamCode, r.ReasonText, COUNT(*) AS Transfers " & _
          "FROM dbo.CallTransfer t " & _
          "INNER JOIN dbo.TransferReason r ON r.ReasonID = t.ReasonID " & _
          "WHERE t.TransferTime >= '" & dte & "' " & _
          "AND t.TransferTime < DATEADD(day,1,'" & dte & "') " & _
          "AND t.TeamCode = '" & team & "' " & _
          "GROUP BY t.TeamCode, r.ReasonText HAVING COUNT(*) >= 5 " & _
          "ORDER BY Transfers DESC"
    Set rs = cn.Execute(sql)
    ws.Range("A6:E200").ClearContents
    r = 6
    Do Until rs.EOF
        ws.Cells(r, 1).Value = rs!TeamCode
        ws.Cells(r, 2).Value = rs!ReasonText
        ws.Cells(r, 3).Value = rs!Transfers
        r = r + 1
        rs.MoveNext
    Loop
    ws.Range("A1").Value = "Transfers " & team & " " & dte
    ws.Copy
    ActiveWorkbook.SaveAs "C:\CCReports\transfers_" & team & "_" & Replace(dte, "-", "") & ".csv", xlCSV
    ActiveWorkbook.Close False
    SendTransferMail team, dte
    GoTo Ende
Fehler:
    MsgBox "Fehler: " & Err.Description, vbCritical
Ende:
    On Error Resume Next
    If Not rs Is Nothing Then rs.Close
    If Not cn Is Nothing Then cn.Close
    Exit Sub
    ' Alter Code, wird nicht mehr erreicht:
    cn.Execute "DELETE FROM dbo.TransferStaging WHERE TeamCode = 'OLD'"
End Sub

Private Sub SendTransferMail(ByVal team As String, ByVal dte As String)
    Dim ol As Object, mi As Object
    Dim p As String
    p = "C:\CCReports\transfers_" & team & "_" & Replace(dte, "-", "") & ".csv"
    Set ol = CreateObject("Outlook.Application")
    Set mi = ol.CreateItem(0)
    mi.To = "ops.leads@kestrelcc.example"
    mi.Subject = "Transfers " & team & " " & dte
    mi.Body = "CSV attached."
    mi.Attachments.Add p
    mi.Send
End Sub
