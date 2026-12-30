Attribute VB_Name = "modDialler"
Option Explicit

Private Const CONNECTION As String = "ODBC;DSN=DiallerDW;UID=dialler_ro;PWD=Dialler!88"

Sub CampaignResults()
    Dim ws As Worksheet, camp As String, sql As String
    Dim qt As QueryTable
    Set ws = ThisWorkbook.Worksheets("Dialler")
    ' named range campaignId = B2 on sheet Dialler
    camp = CStr(ws.Range("campaignId").Value)
    sql = "SELECT d.AgentCode, COUNT(*) AS Attempts, " & _
          "SUM(CASE WHEN d.Outcome = 'CONNECT' THEN 1 ELSE 0 END) AS Connects, " & _
          "SUM(CASE WHEN d.Outcome = 'SALE' THEN 1 ELSE 0 END) AS Sales " & _
          "FROM dbo.DiallerAttempts d " & _
          "INNER JOIN dbo.Campaign c ON c.CampaignID = d.CampaignID " & _
          "WHERE d.CampaignID = " & CLng(camp) & " AND d.AttemptDate = CAST(GETDATE() AS date) " & _
          "GROUP BY d.AgentCode ORDER BY Sales DESC, Connects DESC"
    ws.Range("A6:F500").ClearContents
    Set qt = ws.QueryTables.Add(Connection:=CONNECTION, Destination:=ws.Range("A6"), Sql:=sql)
    With qt
        .Name = "qryDiallerCampaign"
        .FieldNames = True
        .Refresh BackgroundQuery:=False
        .PreserveFormatting = True
    End With
    ws.Range("A1").Value = "Dialler campaign " & camp
    ws.Range("A1:D1").Font.Bold = True
    ws.Columns("A:F").AutoFit
    ' Old campaign query for the 2025 dialler list (kept for reference):
    ' SELECT AgentCode, COUNT(*) FROM dbo.DiallerAttempts_2025 WHERE CampaignID = 114 GROUP BY AgentCode
    ws.Copy
    ActiveWorkbook.SaveAs "C:\CCReports\dialler_today.xlsx", xlOpenXMLWorkbook
    ActiveWorkbook.Close False
    SendDiallerMail "C:\CCReports\dialler_today.xlsx", camp
End Sub

Private Sub SendDiallerMail(ByVal p As String, ByVal camp As String)
    Dim ol As Object, mi As Object
    Set ol = CreateObject("Outlook.Application")
    Set mi = ol.CreateItem(0)
    mi.To = "dialler.ops@kestrelcc.example"
    mi.Subject = "Dialler results " & camp
    mi.Body = "Campaign results attached."
    mi.Attachments.Add p
    mi.Send
End Sub
