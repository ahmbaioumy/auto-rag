Attribute VB_Name = "modOutageMinutes"
Option Explicit

Private Const OUT_BOOK As String = "C:\UtilityReports\outage_minutes.xlsx"

Sub OutageMinutes()
    Dim ws As Worksheet, cn As Object, rs As Object
    Dim sql As String, mStart As String, r As Long
    Set ws = ThisWorkbook.Worksheets("Outages")
    mStart = Format$(ws.Range("B2").Value, "yyyy-mm-dd")
    Set cn = CreateObject("ADODB.Connection")
    cn.Open "Provider=SQLOLEDB;Data Source=HarbourlineSQL;Initial Catalog=Grid;Integrated Security=SSPI;"
    sql = "SELECT s.SubstationCode, COUNT(*) AS Outages, " & _
          "SUM(o.DurationMin) AS CustomerMinutes " & _
          "FROM dbo.Outages o " & _
          "INNER JOIN dbo.Substations s ON s.SubstationID = o.SubstationID " & _
          "WHERE o.StartTime >= '" & mStart & "' " & _
          "AND o.StartTime < DATEADD(month,1,'" & mStart & "') " & _
          "AND o.CauseCode <> 'PLANNED' " & _
          "GROUP BY s.SubstationCode ORDER BY CustomerMinutes DESC"
    Set rs = cn.Execute(sql)
    ws.Range("A6:F100").ClearContents
    ws.Range("A6:F6").Value = Array("SubstationCode", "Outages", "CustomerMinutes")
    r = 7
    Do Until rs.EOF
        ws.Cells(r, 1).Value = rs!SubstationCode
        ws.Cells(r, 2).Value = rs!Outages
        ws.Cells(r, 3).Value = rs!CustomerMinutes
        r = r + 1
        rs.MoveNext
    Loop
    ws.Range("A1").Value = "Outage minutes from " & mStart
    rs.Close
    cn.Close
    ' Old query that still included planned maintenance:
    ' SELECT SubstationID, SUM(DurationMin) FROM dbo.Outages WHERE StartTime >= '2025-01-01' GROUP BY SubstationID
    ws.Copy
    ActiveWorkbook.SaveAs OUT_BOOK, xlOpenXMLWorkbook
    ActiveWorkbook.Close False
    SendOutageMail mStart
End Sub

Private Sub SendOutageMail(ByVal mStart As String)
    Dim ol As Object, mi As Object
    Set ol = CreateObject("Outlook.Application")
    Set mi = ol.CreateItem(0)
    mi.To = "grid.performance@harbourline.example"
    mi.Subject = "Outage minutes from " & mStart
    mi.Body = "Workbook attached."
    mi.Attachments.Add OUT_BOOK
    mi.Send
End Sub
