Attribute VB_Name = "modReorder"
Option Explicit

Private Const CONN As String = "Provider=SQLOLEDB;Data Source=HarbourlineSQL;Initial Catalog=Supply;Integrated Security=SSPI;"

Sub ReorderList()
    Dim ws As Worksheet, cn As Object, rs As Object
    Dim sql As String, wh As String, extra As Long, r As Long
    Set ws = ThisWorkbook.Worksheets("Reorder")
    wh = Replace(CStr(ws.Range("B2").Value), "'", "''")
    extra = CLng(ws.Range("B3").Value)
    Set cn = CreateObject("ADODB.Connection")
    cn.Open CONN
    sql = "SELECT p.Sku, p.Description, SUM(i.OnHand) AS OnHand, p.ReorderPoint " & _
          "FROM dbo.Products p " & _
          "INNER JOIN dbo.Inventory i ON i.Sku = p.Sku " & _
          "WHERE i.WarehouseCode = '" & wh & "' " & _
          "AND i.OnHand < p.ReorderPoint + " & extra & " " & _
          "GROUP BY p.Sku, p.Description, p.ReorderPoint " & _
          "ORDER BY OnHand"
    Set rs = cn.Execute(sql)
    ws.Range("A6:G400").ClearContents
    ws.Range("A6:G6").Value = Array("Sku", "Description", "OnHand", "ReorderPoint", "ToOrder")
    r = 7
    Do Until rs.EOF
        ws.Cells(r, 1).Value = rs!Sku
        ws.Cells(r, 2).Value = rs!Description
        ws.Cells(r, 3).Value = rs!OnHand
        ws.Cells(r, 4).Value = rs!ReorderPoint
        ws.Cells(r, 5).Value = Application.WorksheetFunction.Max(0, rs!ReorderPoint + extra - rs!OnHand)
        r = r + 1
        rs.MoveNext
    Loop
    rs.Close
    cn.Close
    ws.Range("A1").Value = "Reorder list for " & wh
    ws.Range("E7:E" & r - 1).NumberFormat = "0"
    ' OLD query - warehouse-level totals only, no product join:
    ' SELECT WarehouseCode, COUNT(*) FROM dbo.Inventory WHERE OnHand < 5 GROUP BY WarehouseCode
    ws.Copy
    ActiveWorkbook.SaveAs "C:\SupplyReports\reorder_list.xlsx", xlOpenXMLWorkbook
    ActiveWorkbook.Close False
    SendReorderMail wh
End Sub

Private Sub SendReorderMail(ByVal wh As String)
    Dim ol As Object, mi As Object
    Set ol = CreateObject("Outlook.Application")
    Set mi = ol.CreateItem(0)
    mi.To = "purchasing@harbourline.example"
    mi.Subject = "Reorder list " & wh
    mi.Body = "Attached."
    mi.Attachments.Add "C:\SupplyReports\reorder_list.xlsx"
    mi.Send
End Sub
