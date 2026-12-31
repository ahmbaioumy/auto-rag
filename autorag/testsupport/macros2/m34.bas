Attribute VB_Name = "modMeterAnomalies"
Option Explicit

Private Const DSN As String = "ODBC;DSN=EnergyDW;UID=energy_ro;PWD=Meter%Leap7"

Sub MeterAnomalies()
    Dim ws As Worksheet, sql As String, qt As QueryTable
    Dim pStart As String, mult As Double
    Set ws = ThisWorkbook.Worksheets("Meters")
    ' named range periodStart = B2; B4 holds the multiplier
    pStart = Format$(ws.Range("periodStart").Value, "yyyy-mm-dd")
    mult = CDbl(ws.Range("B4").Value)
    sql = "SELECT m.MeterId, m.SiteCode, m.ReadingDate, m.Kwh " & _
          "FROM dbo.MeterReadings m " & _
          "WHERE m.ReadingDate >= '" & pStart & "' " & _
          "AND m.Kwh > (SELECT AVG(Kwh) * " & Replace(CStr(mult), ",", ".") & " " & _
          "FROM dbo.MeterReadings WHERE MeterId = m.MeterId) " & _
          "ORDER BY m.Kwh DESC"
    ws.Range("A6:F500").ClearContents
    Set qt = ws.QueryTables.Add(Connection:=DSN, Destination:=ws.Range("A6"), Sql:=sql)
    With qt
        .Name = "qryMeterAnomalies"
        .FieldNames = True
        .Refresh BackgroundQuery:=False
        .PreserveFormatting = True
    End With
    ws.Range("A1").Value = "Meter consumption anomalies from " & pStart
    ws.Range("A1:F1").Font.Bold = True
    ws.Columns("A:F").AutoFit
    ' Old fixed threshold query (replaced by the average multiplier):
    ' SELECT MeterId, ReadingDate, Kwh FROM dbo.MeterReadings WHERE Kwh > 5000
    ws.Copy
    ActiveWorkbook.SaveAs "C:\EnergyReports\meter_anomalies.csv", xlCSV
    ActiveWorkbook.Close False
    SendMeterMail pStart
End Sub

Private Sub SendMeterMail(ByVal pStart As String)
    Dim ol As Object, mi As Object
    Set ol = CreateObject("Outlook.Application")
    Set mi = ol.CreateItem(0)
    mi.To = "energy.analysts@harbourline.example"
    mi.Subject = "Meter anomalies from " & pStart
    mi.Body = "CSV attached."
    mi.Attachments.Add "C:\EnergyReports\meter_anomalies.csv"
    mi.Send
End Sub
