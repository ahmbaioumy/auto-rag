Attribute VB_Name = "modSalesCommission"
Option Explicit

Private Const OUT_BOOK As String = "C:\SalesReports\commission_calc.xlsx"

Sub CommissionSheet()
    Dim ws As Worksheet, cn As Object, rs As Object
    Dim sql As String, per As String, reg As String, r As Long, lastRow As Long
    Set ws = ThisWorkbook.Worksheets("Commission")
    per = Replace(CStr(ws.Range("B2").Value), "'", "''")
    reg = Replace(CStr(ws.Range("B3").Value), "'", "''")
    Set cn = CreateObject("ADODB.Connection")
    cn.Open "Provider=SQLOLEDB;Data Source=HarbourlineSQL;Initial Catalog=Sales;Integrated Security=SSPI;"
    sql = "SELECT s.SalesRepCode, s.RepName, SUM(s.InvoiceTotal) AS SalesTotal, " & _
          "SUM(s.Margin) AS MarginTotal " & _
          "FROM dbo.Sales s " & _
          "WHERE s.PeriodCode = '" & per & "' AND s.RegionCode = '" & reg & "' " & _
          "GROUP BY s.SalesRepCode, s.RepName ORDER BY SalesTotal DESC"
    Set rs = cn.Execute(sql)
    ws.Range("A6:H300").ClearContents
    ws.Range("A6:H6").Value = Array("SalesRepCode", "RepName", "SalesTotal", "MarginTotal", "Rate", "Commission", "Bonus", "Payable")
    r = 7
    Do Until rs.EOF
        ws.Cells(r, 1).Value = rs!SalesRepCode
        ws.Cells(r, 2).Value = rs!RepName
        ws.Cells(r, 3).Value = rs!SalesTotal
        ws.Cells(r, 4).Value = rs!MarginTotal
        r = r + 1
        rs.MoveNext
    Loop
    lastRow = r - 1
    ws.Range("E7:E" & lastRow).Formula = "=IFERROR(VLOOKUP(C7,CommissionRates,2,FALSE),0)"
    ws.Range("F7:F" & lastRow).Formula = "=C7*E7"
    ws.Range("G7:G" & lastRow).Formula = "=IF(F7>2500,500,0)"
    ws.Range("H7:H" & lastRow).Formula = "=F7+G7"
    ws.Range("C7:D" & lastRow).NumberFormat = "#,##0.00"
    ws.Range("E7:E" & lastRow).NumberFormat = "0.0%"
    ws.Range("F7:H" & lastRow).NumberFormat = "#,##0.00"
    ws.Range("A1").Value = "Commission calculation " & per & " / " & reg
    rs.Close
    cn.Close
    ' Old commission query with rates joined in SQL (retired):
    ' SELECT s.SalesRepCode, SUM(s.InvoiceTotal * r.Rate) FROM dbo.Sales s JOIN dbo.CommissionRate r ON r.RepCode = s.SalesRepCode GROUP BY s.SalesRepCode
    ws.Copy
    ActiveWorkbook.SaveAs OUT_BOOK, xlOpenXMLWorkbook
    ActiveWorkbook.Close False
    SendCommissionMail per, reg
End Sub

Private Sub SendCommissionMail(ByVal per As String, ByVal reg As String)
    Dim ol As Object, mi As Object
    Set ol = CreateObject("Outlook.Application")
    Set mi = ol.CreateItem(0)
    mi.To = "sales.comp@harbourline.example"
    mi.Subject = "Commission " & per & " " & reg
    mi.Body = "Workbook attached for review."
    mi.Attachments.Add OUT_BOOK
    mi.Send
End Sub
