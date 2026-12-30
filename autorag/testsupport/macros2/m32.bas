Attribute VB_Name = "modHotelOccupancy"
Option Explicit

Private Const OUT_BOOK As String = "C:\HotelReports\roomnights_by_month.xlsx"

Sub RoomNightsByMonth()
    Dim ws As Worksheet, cn As Object, rs As Object
    Dim yr As String, m As Integer, sql As String, r As Long
    Set ws = ThisWorkbook.Worksheets("Monthly")
    yr = CStr(ws.Range("B1").Value)
    Set cn = CreateObject("ADODB.Connection")
    cn.Open "Provider=SQLOLEDB;Data Source=HarbourlineSQL;Initial Catalog=Hotel;Integrated Security=SSPI;"
    ws.Range("A5:E5000").ClearContents
    ws.Range("A5:E5").Value = Array("Month", "RoomType", "RoomNights", "Revenue")
    r = 6
    For m = 1 To 12
        sql = "SELECT r.RoomType, COUNT(*) AS RoomNights, SUM(r.Revenue) AS Revenue " & _
              "FROM dbo.RoomStays r " & _
              "WHERE r.StayDate >= DATEADD(month, " & (m - 1) & ", '" & yr & "-01-01') " & _
              "AND r.StayDate < DATEADD(month, " & m & ", '" & yr & "-01-01') " & _
              "GROUP BY r.RoomType ORDER BY r.RoomType"
        Set rs = cn.Execute(sql)
        Do Until rs.EOF
            ws.Cells(r, 1).Value = m
            ws.Cells(r, 2).Value = rs!RoomType
            ws.Cells(r, 3).Value = rs!RoomNights
            ws.Cells(r, 4).Value = rs!Revenue
            r = r + 1
            rs.MoveNext
        Loop
        rs.Close
    Next m
    cn.Close
    ws.Range("D6:D" & r - 1).NumberFormat = "#,##0.00"
    ws.Range("A1").Value = "Room nights " & yr
    ' Old annual query without the monthly loop:
    ' SELECT RoomType, COUNT(*) FROM dbo.RoomStays WHERE YEAR(StayDate) = 2024 GROUP BY RoomType
    ws.Copy
    ActiveWorkbook.SaveAs OUT_BOOK, xlOpenXMLWorkbook
    ActiveWorkbook.Close False
End Sub
