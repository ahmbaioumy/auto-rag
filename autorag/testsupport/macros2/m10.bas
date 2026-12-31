Attribute VB_Name = "modShrinkageSheets"
Option Explicit

Private Const BASE_SQL As String = "SELECT ReasonCode, SUM(Minutes) AS LostMin FROM dbo.Shinkage WHERE BusinessMonth = '{M}' AND SiteID = 'DUB' GROUP BY ReasonCode ORDER BY LostMin DESC"

Sub ShrinkageBySheetMonth()
    Dim ws As Worksheet, cn As Object, rs As Object
    Dim mon As String, sql As String, r As Long, sheetsDone As Long
    Set cn = CreateObject("ADODB.Connection")
    cn.Open "Provider=SQLOLEDB;Data Source=KestrelSQL;Initial Catalog=CCDW;Integrated Security=SSPI;"
    For Each ws In ThisWorkbook.Worksheets
        If ws.Name Like "2026-??" Then
            mon = ws.Name & "-01"
            sql = Replace(BASE_SQL, "{M}", mon)
            Set rs = cn.Execute(sql)
            r = 5
            Do Until rs.EOF
                ws.Cells(r, 1).Value = rs!ReasonCode
                ws.Cells(r, 2).Value = rs!LostMin
                r = r + 1
                rs.MoveNext
            Loop
            rs.Close
            ws.Range("A1").Value = "Shrinkage " & ws.Name
            sheetsDone = sheetsDone + 1
        End If
    Next ws
    cn.Close
    ' Old daily-run query, left in case the 2025 consolidation is reopened:
    ' SELECT ReasonCode, SUM(Minutes) FROM dbo.ShrinkageDaily WHERE BusinessDate = '2025-11-30' GROUP BY ReasonCode
    ThisWorkbook.SaveAs "C:\CCReports\shrinkage_monthly.xlsx", xlOpenXMLWorkbook
    ActiveWorkbook.Close False
    SendShrinkageMail sheetsDone
End Sub

Private Sub SendShrinkageMail(ByVal cnt As Long)
    Dim ol As Object, mi As Object
    Set ol = CreateObject("Outlook.Application")
    Set mi = ol.CreateItem(0)
    mi.To = "resource.planning@kestrelcc.example"
    mi.Subject = "Monthly shrinkage workbook"
    mi.Body = "Months refreshed: " & cnt
    mi.Attachments.Add "C:\CCReports\shrinkage_monthly.xlsx"
    mi.Send
End Sub
