Attribute VB_Name = "modGrantSpend"
Option Explicit

Private Const CONN As String = "Provider=SQLOLEDB;Data Source=HarbourlineSQL;Initial Catalog=Grants;Integrated Security=SSPI;"

Sub GrantSpend()
    Dim ws As Worksheet, cn As Object, cmd As Object, rs As Object
    Dim prog As String, yr As Long, r As Long
    Set ws = ThisWorkbook.Worksheets("Grants")
    prog = CStr(ws.Range("B2").Value)
    yr = CLng(ws.Range("B3").Value)
    Set cn = CreateObject("ADODB.Connection")
    cn.Open CONN
    Set cmd = CreateObject("ADODB.Command")
    Set cmd.ActiveConnection = cn
    cmd.CommandType = 1
    cmd.CommandText = "SELECT a.ApplicationRef, a.GranteeName, SUM(p.PaidAmount) AS PaidTotal, a.AwardAmount " & _
                      "FROM dbo.GrantApplications a " & _
                      "INNER JOIN dbo.GrantPayments p ON p.ApplicationRef = a.ApplicationRef " & _
                      "WHERE a.ProgrammeCode = ? AND YEAR(p.PaymentDate) = ? " & _
                      "GROUP BY a.ApplicationRef, a.GranteeName, a.AwardAmount " & _
                      "HAVING SUM(p.PaidAmount) > 0 ORDER BY PaidTotal DESC"
    cmd.Parameters.Append cmd.CreateParameter("programme", 200, 1, 10, prog)
    cmd.Parameters.Append cmd.CreateParameter("payYear", 3, 1, , yr)
    Set rs = cmd.Execute
    ws.Range("A6:F300").ClearContents
    ws.Range("A6:F6").Value = Array("ApplicationRef", "GranteeName", "PaidTotal", "AwardAmount", "PaidPct")
    r = 7
    Do Until rs.EOF
        ws.Cells(r, 1).Value = rs!ApplicationRef
        ws.Cells(r, 2).Value = rs!GranteeName
        ws.Cells(r, 3).Value = rs!PaidTotal
        ws.Cells(r, 4).Value = rs!AwardAmount
        If rs!AwardAmount > 0 Then ws.Cells(r, 5).Value = rs!PaidTotal / rs!AwardAmount
        r = r + 1
        rs.MoveNext
    Loop
    ws.Range("C7:D" & r - 1).NumberFormat = "#,##0.00"
    ws.Range("E7:E" & r - 1).NumberFormat = "0.0%"
    ws.Range("A1").Value = "Grant spend " & prog & " " & yr
    rs.Close
    cn.Close
    ws.Copy
    ActiveWorkbook.SaveAs "C:\FinanceReports\grant_spend.xlsx", xlOpenXMLWorkbook
    ActiveWorkbook.Close False
End Sub
