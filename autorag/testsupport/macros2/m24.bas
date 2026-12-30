Attribute VB_Name = "modOverdueInvoices"
Option Explicit

Private Const CONN_STR As String = "Provider=SQLOLEDB;Data Source=HarbourlineSQL;Initial Catalog=Ledger;User ID=finance_ro;Password=Fin#Ledger9;"
Private Const BASE_SQL As String = "SELECT c.CustomerCode, c.CustomerName, i.InvoiceNo, i.InvoiceDate, i.AmountDue, i.DueDate, DATEDIFF(day, i.DueDate, '{D}') AS DaysOverdue FROM dbo.Invoices i JOIN dbo.Customers c ON c.CustomerID = i.CustomerID WHERE i.AmountDue - i.AmountPaid > 0.005 AND i.DueDate < '{D}' AND i.Currency = 'EUR' ORDER BY DaysOverdue DESC"
Private Const OUT_CSV As String = "C:\FinanceReports\overdue_invoices.csv"

Sub OverdueInvoices()
    Dim ws As Worksheet, cn As Object, rs As Object
    Dim sql As String, asOf As String, r As Long
    Set ws = ThisWorkbook.Worksheets("Aging")
    ' named range AsOfDate = B2 on sheet Aging
    asOf = Format$(ws.Range("AsOfDate").Value, "yyyy-mm-dd")
    sql = Replace(BASE_SQL, "{D}", asOf)
    Set cn = CreateObject("ADODB.Connection")
    cn.Open CONN_STR
    Set rs = cn.Execute(sql)
    ws.Range("A6:H500").ClearContents
    ws.Range("A6:H6").Value = Array("CustomerCode", "CustomerName", "InvoiceNo", "InvoiceDate", "AmountDue", "DueDate", "DaysOverdue", "Bucket")
    r = 7
    Do Until rs.EOF
        ws.Cells(r, 1).Value = rs!CustomerCode
        ws.Cells(r, 2).Value = rs!CustomerName
        ws.Cells(r, 3).Value = rs!InvoiceNo
        ws.Cells(r, 4).Value = rs!InvoiceDate
        ws.Cells(r, 5).Value = rs!AmountDue
        ws.Cells(r, 6).Value = rs!DueDate
        ws.Cells(r, 7).Value = rs!DaysOverdue
        ws.Cells(r, 8).Value = BucketName(CLng(rs!DaysOverdue))
        r = r + 1
        rs.MoveNext
    Loop
    ws.Range("E7:E" & r - 1).NumberFormat = "#,##0.00"
    ws.Range("A1").Value = "Overdue invoices at " & asOf
    rs.Close
    cn.Close
    ws.Copy
    ActiveWorkbook.SaveAs OUT_CSV, xlCSV
    ActiveWorkbook.Close False
    SendAgingMail asOf
End Sub

Private Function BucketName(ByVal days As Long) As String
    If days <= 30 Then
        BucketName = "1-30"
    ElseIf days <= 60 Then
        BucketName = "31-60"
    Else
        BucketName = "60+"
    End If
End Function

Private Sub SendAgingMail(ByVal asOf As String)
    Dim ol As Object, mi As Object
    Set ol = CreateObject("Outlook.Application")
    Set mi = ol.CreateItem(0)
    mi.To = "credit.control@harbourline.example"
    mi.Subject = "Overdue invoices " & asOf
    mi.Body = "CSV attached."
    mi.Attachments.Add OUT_CSV
    mi.Send
End Sub

Sub OldAgingReport_Unused()
    ' Superseded by the AsOfDate version; kept for the 2024 audit.
    Dim sql As String
    sql = "SELECT CustomerCode, SUM(AmountDue) AS Due FROM dbo.InvoiceAgingOld WHERE AgingDate = '2024-12-31' GROUP BY CustomerCode"
End Sub
