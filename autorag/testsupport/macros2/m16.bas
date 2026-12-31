Attribute VB_Name = "modIvrPaths"
Option Explicit

Private Const CONN As String = "Provider=SQLOLEDB;Data Source=KestrelSQL;Initial Catalog=CCDW;Integrated Security=SSPI;"

Sub IvrPathCounts()
    Dim ws As Worksheet, cn As Object, rs As Object
    Dim sql As String, dte As String, r As Long
    Set ws = ThisWorkbook.Worksheets("IVR")
    dte = Format$(ws.Range("B2").Value, "yyyy-mm-dd")
    Set cn = CreateObject("ADODB.Connection")
    cn.Open CONN
    sql = "WITH FirstMenu AS ( " & _
          "  SELECT t.CallID, MIN(t.SequenceNo) AS FirstSeq " & _
          "  FROM dbo.IvrTrace t " & _
          "  WHERE t.EventTime >= '" & dte & "' AND t.EventTime < DATEADD(day,1,'" & dte & "') " & _
          "  GROUP BY t.CallID " & _
          ") " & _
          "SELECT m.MenuCode, m.MenuText, COUNT(*) AS Visits, " & _
          "SUM(CASE WHEN t.PressedKey = '0' THEN 1 ELSE 0 END) AS ZeroPresses " & _
          "FROM FirstMenu fm " & _
          "INNER JOIN dbo.IvrTrace t ON t.CallID = fm.CallID AND t.SequenceNo = fm.FirstSeq " & _
          "INNER JOIN dbo.IvrMenu m ON m.MenuID = t.MenuID " & _
          "WHERE t.PressedKey IS NOT NULL " & _
          "GROUP BY m.MenuCode, m.MenuText " & _
          "ORDER BY Visits DESC"
    Set rs = cn.Execute(sql)
    ws.Range("A6:G200").ClearContents
    ws.Range("A6:G6").Value = Array("MenuCode", "MenuText", "Visits", "ZeroPresses")
    r = 7
    Do Until rs.EOF
        ws.Cells(r, 1).Value = rs!MenuCode
        ws.Cells(r, 2).Value = rs!MenuText
        ws.Cells(r, 3).Value = rs!Visits
        ws.Cells(r, 4).Value = rs!ZeroPresses
        r = r + 1
        rs.MoveNext
    Loop
    rs.Close
    cn.Close
    ws.Range("A1").Value = "IVR first-menu visits " & dte
    ws.Copy
    ActiveWorkbook.SaveAs "C:\CCReports\ivr_paths.csv", xlCSV
    ActiveWorkbook.Close False
    ' Old flat query without the menu join (superseded 2025-09):
    ' SELECT MenuID, COUNT(*) FROM dbo.IvrTrace WHERE EventTime >= '2025-09-01' GROUP BY MenuID
    SendIvrMail dte
End Sub

Private Sub SendIvrMail(ByVal dte As String)
    Dim ol As Object, mi As Object
    Set ol = CreateObject("Outlook.Application")
    Set mi = ol.CreateItem(0)
    mi.To = "ivr.team@kestrelcc.example"
    mi.Subject = "IVR paths " & dte
    mi.Body = "See attached."
    mi.Attachments.Add "C:\CCReports\ivr_paths.csv"
    mi.Send
End Sub
