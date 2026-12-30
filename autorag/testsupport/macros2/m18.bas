Attribute VB_Name = "modComplaints"
Option Explicit

Private Const CONN As String = "Provider=SQLOLEDB;Data Source=KestrelSQL;Initial Catalog=CCDW;Integrated Security=SSPI;"

Sub ComplaintsByCategory()
    Dim ws As Worksheet, cn As Object, rs As Object
    Dim sql As String, r As Long, lastRow As Long
    Set ws = ThisWorkbook.Worksheets("Complaints")
    Set cn = CreateObject("ADODB.Connection")
    cn.Open CONN
    sql = "SELECT Category, COUNT(*) AS Complaints, AVG(DaysToResolve) AS AvgDays " & _
          "FROM dbo.Complaints " & _
          "WHERE ReceivedDate >= DATEADD(month,-3,GETDATE()) " & _
          ComplaintFilter(CStr(ws.Range("B2").Value)) & " " & _
          "GROUP BY Category HAVING COUNT(*) > 2 ORDER BY Complaints DESC"
    Set rs = cn.Execute(sql)
    ws.Range("A6:F200").ClearContents
    ws.Range("A6:F6").Value = Array("Category", "Complaints", "AvgDays", "SharePct")
    r = 7
    Do Until rs.EOF
        ws.Cells(r, 1).Value = rs!Category
        ws.Cells(r, 2).Value = rs!Complaints
        ws.Cells(r, 3).Value = Round(rs!AvgDays, 1)
        r = r + 1
        rs.MoveNext
    Loop
    lastRow = r - 1
    ws.Range("D7:D" & lastRow).Formula = "=B7/SUM($B$7:$B$" & lastRow & ")"
    ws.Range("D7:D" & lastRow).NumberFormat = "0.0%"
    rs.Close
    cn.Close
    ws.Range("A1").Value = "Complaints by category"
    ' Old query for the regional pilot (not used in the national report):
    ' SELECT Category, COUNT(*) FROM dbo.ComplaintsRegional WHERE RegionCode = 'MID' GROUP BY Category
    ws.Copy
    ActiveWorkbook.SaveAs "C:\CCReports\complaints_by_category.xlsx", xlOpenXMLWorkbook
    ActiveWorkbook.Close False
    SendComplaintsMail
End Sub

Private Function ComplaintFilter(ByVal dept As String) As String
    If Len(Trim$(dept)) = 0 Then
        ComplaintFilter = ""
    Else
        ComplaintFilter = "AND Department = '" & Replace(Trim$(dept), "'", "''") & "'"
    End If
End Function

Private Sub SendComplaintsMail()
    Dim ol As Object, mi As Object
    Set ol = CreateObject("Outlook.Application")
    Set mi = ol.CreateItem(0)
    mi.To = "complaints@kestrelcc.example"
    mi.Subject = "Complaints by category"
    mi.Body = "Workbook attached."
    mi.Attachments.Add "C:\CCReports\complaints_by_category.xlsx"
    mi.Send
End Sub
