Attribute VB_Name = "modLibraryOverdue"
Option Explicit

Private Const OUT_CSV As String = "C:\LibraryReports\overdue_items.csv"

Sub OverdueItems()
    Dim cn As Object, rs As Object
    Dim sql As String, r As Long
    Set cn = CreateObject("ADODB.Connection")
    cn.Open "Provider=SQLOLEDB;Data Source=HarbourlineSQL;Initial Catalog=Library;Integrated Security=SSPI;"
    sql = "SELECT l.ItemBarcode, l.Title, l.DueDate, " & _
          "DATEDIFF(day, l.DueDate, GETDATE()) AS DaysLate, b.BranchName " & _
          "FROM dbo.Loans l " & _
          "INNER JOIN dbo.Branches b ON b.BranchCode = l.BranchCode " & _
          "WHERE l.ReturnedOn IS NULL AND l.DueDate < GETDATE() " & _
          BranchClause(InputBox("Branch code (blank for all)", "Library")) & " " & _
          "ORDER BY DaysLate DESC"
    Set rs = cn.Execute(sql)
    ActiveSheet.Range("A4:F2000").ClearContents
    ActiveSheet.Range("A4:F4").Value = Array("ItemBarcode", "Title", "DueDate", "DaysLate", "BranchName")
    r = 5
    Do Until rs.EOF
        ActiveSheet.Cells(r, 1).Value = rs!ItemBarcode
        ActiveSheet.Cells(r, 2).Value = rs!Title
        ActiveSheet.Cells(r, 3).Value = rs!DueDate
        ActiveSheet.Cells(r, 4).Value = rs!DaysLate
        ActiveSheet.Cells(r, 5).Value = rs!BranchName
        r = r + 1
        rs.MoveNext
    Loop
    ActiveSheet.Range("A1").Value = "Overdue library items"
    rs.Close
    cn.Close
    ' Altcode: nur Zentralbibliothek, früher fest verdrahtet
    ' SELECT ItemBarcode, DueDate FROM dbo.Loans WHERE BranchCode = 'CENTRAL' AND ReturnedOn IS NULL
    ActiveSheet.Copy
    ActiveWorkbook.SaveAs OUT_CSV, xlCSV
    ActiveWorkbook.Close False
    SendLibraryMail r - 5
End Sub

Private Function BranchClause(ByVal branch As String) As String
    branch = Trim$(Replace(branch, "'", "''"))
    If Len(branch) = 0 Then
        BranchClause = ""
    Else
        BranchClause = "AND l.BranchCode = '" & branch & "'"
    End If
End Function

Private Sub SendLibraryMail(ByVal cnt As Long)
    Dim ol As Object, mi As Object
    Set ol = CreateObject("Outlook.Application")
    Set mi = ol.CreateItem(0)
    mi.To = "library.ops@harbourline.example"
    mi.Subject = "Overdue library items"
    mi.Body = cnt & " overdue rows attached."
    mi.Attachments.Add OUT_CSV
    mi.Send
End Sub
