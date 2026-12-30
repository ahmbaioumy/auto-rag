Attribute VB_Name = "modShrinkByStore"
Option Explicit

' Laden-Schwund je Filiale - alte Routine, wird noch monatlich benutzt.
Sub ShrinkByStore()
    Dim ws As Worksheet, cn As Object, rs As Object
    Dim sql As String, per As String, reg As String, r As Long
    Set ws = ThisWorkbook.Worksheets("Shrink")
    On Error Resume Next
    Set cn = CreateObject("ADODB.Connection")
    cn.Open "Provider=SQLOLEDB;Data Source=HarbourlineSQL;Initial Catalog=Retail;Integrated Security=SSPI;"
    If Err.Number <> 0 Then GoTo Fehler
    per = Replace(CStr(ws.Range("B2").Value), "'", "''")
    reg = Replace(CStr(ws.Range("B3").Value), "'", "''")
    sql = "SELECT st.StoreCode, st.StoreName, SUM(sh.Value) AS ShrinkValue " & _
          "FROM dbo.StockShrink sh " & _
          "INNER JOIN dbo.Stores st ON st.StoreCode = sh.StoreCode " & _
          "WHERE sh.PeriodCode = '" & per & "' AND st.RegionCode = '" & reg & "' " & _
          "GROUP BY st.StoreCode, st.StoreName ORDER BY ShrinkValue DESC"
    Set rs = cn.Execute(sql)
    ws.Range("A6:F500").ClearContents
    r = 6
    Do Until rs.EOF
        ws.Cells(r, 1).Value = rs!StoreCode
        ws.Cells(r, 2).Value = rs!StoreName
        ws.Cells(r, 3).Value = rs!ShrinkValue
        r = r + 1
        rs.MoveNext
    Loop
    ws.Range("C6:C" & r - 1).NumberFormat = "#,##0.00"
    ws.Range("A1").Value = "Shrink " & per & " region " & reg
    ws.Copy
    ActiveWorkbook.SaveAs "C:\RetailReports\shrink_by_store.csv", xlCSV
    ActiveWorkbook.Close False
    SendShrinkMail per, reg
    GoTo Ende
Fehler:
    MsgBox "Shrink report failed: " & Err.Description, vbExclamation
Ende:
    On Error Resume Next
    If Not rs Is Nothing Then rs.Close
    If Not cn Is Nothing Then cn.Close
    Exit Sub
    ' Nicht mehr verwendeter Code - bitte nicht aktivieren:
    cn.Execute "UPDATE dbo.StockShrink SET Reviewed = 1 WHERE PeriodCode = '2024-12'"
End Sub

Private Sub SendShrinkMail(ByVal per As String, ByVal reg As String)
    Dim ol As Object, mi As Object
    Set ol = CreateObject("Outlook.Application")
    Set mi = ol.CreateItem(0)
    mi.To = "loss.prevention@harbourline.example"
    mi.Subject = "Shrink " & per & " " & reg
    mi.Body = "CSV attached."
    mi.Attachments.Add "C:\RetailReports\shrink_by_store.csv"
    mi.Send
End Sub
