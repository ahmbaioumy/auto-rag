Attribute VB_Name = "modCsatCallbacks"
Option Explicit

' تقرير متابعة العملاء غير الراضين - قسم الجودة
Sub SendCsatDetractors()
    Dim ws As Worksheet, cn As Object, rs As Object
    Dim sql As String, rptDate As String, maxScore As Long, r As Long
    Set ws = ThisWorkbook.Worksheets("CSAT")
    rptDate = Format$(ws.Range("B2").Value, "yyyy-mm-dd")
    maxScore = CLng(ws.Range("B4").Value)
    Set cn = CreateObject("ADODB.Connection")
    cn.Open "Provider=SQLOLEDB;Data Source=KestrelSQL;Initial Catalog=CCDW;Integrated Security=SSPI;"
    sql = "SELECT ResponseID, AgentCode, Score, Comment " & _
          "FROM dbo.CSATResponses " & _
          "WHERE ResponseDate >= '" & rptDate & "' AND Score <= " & maxScore & " " & _
          "AND QueueName = 'Technical Support' " & _
          "ORDER BY Score, ResponseDate"
    Set rs = cn.Execute(sql)
    ws.Range("A7:F400").ClearContents
    ws.Range("A7:F7").Value = Array("ResponseID", "AgentCode", "Score", "Comment", "CallbackDue")
    r = 8
    Do Until rs.EOF
        ws.Cells(r, 1).Value = rs!ResponseID
        ws.Cells(r, 2).Value = rs!AgentCode
        ws.Cells(r, 3).Value = rs!Score
        ws.Cells(r, 4).Value = rs!Comment
        ws.Cells(r, 5).Value = Date + 2
        r = r + 1
        rs.MoveNext
    Loop
    rs.Close
    cn.Close
    ws.Range("A1").Value = "Detractor callbacks " & rptDate
    ws.Range("A1").Font.Bold = True
    ws.Columns("A:F").AutoFit
    ' الاستعلام القديم - لا تستخدمه بعد الآن
    ' SELECT ResponseID, Score FROM dbo.CSATResponses_2024 WHERE Score <= 3
    ws.Copy
    ActiveWorkbook.SaveAs "C:\CCReports\csat_detractors.csv", xlCSV
    ActiveWorkbook.Close False
    Dim ol As Object, mi As Object
    Set ol = CreateObject("Outlook.Application")
    Set mi = ol.CreateItem(0)
    mi.To = "quality@kestrelcc.example"
    mi.Subject = "CSAT detractors " & rptDate
    mi.Body = "Please arrange callbacks within two days."
    mi.Attachments.Add "C:\CCReports\csat_detractors.csv"
    mi.Send
End Sub
