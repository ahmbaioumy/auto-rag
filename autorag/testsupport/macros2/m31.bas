Attribute VB_Name = "modRentArrears"
Option Explicit

Private Const CONN As String = "Provider=SQLOLEDB;Data Source=HarbourlineSQL;Initial Catalog=Housing;Integrated Security=SSPI;"

Sub RentArrears()
    Dim ws As Worksheet, cn As Object, cmd As Object, rs As Object
    Dim asOf As Date, threshold As Currency, r As Long
    Set ws = ThisWorkbook.Worksheets("Arrears")
    asOf = CDate(ws.Range("B2").Value)
    threshold = CCur(ws.Range("B3").Value)
    Set cn = CreateObject("ADODB.Connection")
    cn.Open CONN
    Set cmd = CreateObject("ADODB.Command")
    Set cmd.ActiveConnection = cn
    cmd.CommandType = 1
    cmd.CommandText = "SELECT t.TenancyRef, t.TenantName, SUM(b.Balance) AS Arrears " & _
                      "FROM dbo.Tenancies t " & _
                      "INNER JOIN dbo.RentBalances b ON b.TenancyRef = t.TenancyRef " & _
                      "WHERE b.AsOfDate = ? AND b.Balance > ? AND t.Status = 'ACTIVE' " & _
                      "GROUP BY t.TenancyRef, t.TenantName ORDER BY Arrears DESC"
    cmd.Parameters.Append cmd.CreateParameter("asOf", 7, 1, , asOf)
    cmd.Parameters.Append cmd.CreateParameter("threshold", 6, 1, , threshold)
    Set rs = cmd.Execute
    ws.Range("A6:E400").ClearContents
    ws.Range("A6:E6").Value = Array("TenancyRef", "TenantName", "Arrears")
    r = 7
    Do Until rs.EOF
        ws.Cells(r, 1).Value = rs!TenancyRef
        ws.Cells(r, 2).Value = rs!TenantName
        ws.Cells(r, 3).Value = rs!Arrears
        r = r + 1
        rs.MoveNext
    Loop
    ws.Range("C7:C" & r - 1).NumberFormat = "#,##0.00"
    ws.Range("A1").Value = "Rent arrears at " & Format$(asOf, "yyyy-mm-dd")
    rs.Close
    cn.Close
    ws.Copy
    ActiveWorkbook.SaveAs "C:\HousingReports\rent_arrears.csv", xlCSV
    ActiveWorkbook.Close False
    SendArrearsMail asOf, r - 7
End Sub

Private Sub SendArrearsMail(ByVal asOf As Date, ByVal cnt As Long)
    Dim ol As Object, mi As Object
    Set ol = CreateObject("Outlook.Application")
    Set mi = ol.CreateItem(0)
    mi.To = "income.team@harbourline.example"
    mi.Subject = "Rent arrears " & Format$(asOf, "yyyy-mm-dd")
    mi.Body = cnt & " tenancies above threshold. CSV attached."
    mi.Attachments.Add "C:\HousingReports\rent_arrears.csv"
    mi.Send
End Sub
