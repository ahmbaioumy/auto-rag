Attribute VB_Name = "modTimesheetBillable"
Option Explicit

Private Const OUT_CSV As String = "C:\ProjectReports\billable_by_consultant.csv"

Sub BillableByConsultant()
    Dim ws As Worksheet, cn As Object, rs As Object
    Dim sql As String, r As Long
    Set ws = ThisWorkbook.Worksheets("Timesheets")
    Set cn = CreateObject("ADODB.Connection")
    cn.Open "Provider=SQLOLEDB;Data Source=HarbourlineSQL;Initial Catalog=Projects;Integrated Security=SSPI;"
    sql = "SELECT c.ConsultantCode, c.Grade, SUM(ts.Hours) AS Hours, " & _
          "SUM(ts.BillableHours) AS BillableHours " & _
          "FROM dbo.TimeSheets ts " & _
          "INNER JOIN dbo.Consultants c ON c.ConsultantID = ts.ConsultantID " & _
          "WHERE ts.Approved = 1 " & BuildPeriodFilter(ws.Range("B2"), ws.Range("B3")) & " " & _
          "GROUP BY c.ConsultantCode, c.Grade " & _
          "ORDER BY BillableHours DESC"
    Set rs = cn.Execute(sql)
    ws.Range("A6:F300").ClearContents
    ws.Range("A6:F6").Value = Array("ConsultantCode", "Grade", "Hours", "BillableHours", "UtilPct")
    r = 7
    Do Until rs.EOF
        ws.Cells(r, 1).Value = rs!ConsultantCode
        ws.Cells(r, 2).Value = rs!Grade
        ws.Cells(r, 3).Value = rs!Hours
        ws.Cells(r, 4).Value = rs!BillableHours
        If rs!Hours > 0 Then ws.Cells(r, 5).Value = rs!BillableHours / rs!Hours
        r = r + 1
        rs.MoveNext
    Loop
    ws.Range("E7:E" & r - 1).NumberFormat = "0.0%"
    ws.Range("A1").Value = "Billable hours by consultant"
    rs.Close
    cn.Close
    ' Old query based on the fixed Q3-2025 period:
    ' SELECT ConsultantID, SUM(BillableHours) FROM dbo.TimeSheets WHERE WorkDate >= '2025-07-01' AND WorkDate < '2025-10-01' GROUP BY ConsultantID
    ws.Copy
    ActiveWorkbook.SaveAs OUT_CSV, xlCSV
    ActiveWorkbook.Close False
    SendTimesheetMail
End Sub

Private Function BuildPeriodFilter(ByVal rngStart As Range, ByVal rngEnd As Range) As String
    Dim s As String, e As String
    s = Format$(CDate(rngStart.Value), "yyyy-mm-dd")
    e = Format$(CDate(rngEnd.Value), "yyyy-mm-dd")
    BuildPeriodFilter = "AND ts.WorkDate BETWEEN '" & s & "' AND '" & e & "'"
End Function

Private Sub SendTimesheetMail()
    Dim ol As Object, mi As Object
    Set ol = CreateObject("Outlook.Application")
    Set mi = ol.CreateItem(0)
    mi.To = "pmo@harbourline.example"
    mi.Subject = "Billable hours by consultant"
    mi.Body = "CSV attached."
    mi.Attachments.Add OUT_CSV
    mi.Send
End Sub
