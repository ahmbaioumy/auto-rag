Attribute VB_Name = "modClinicDna"
Option Explicit

Private Const DSN As String = "ODBC;DSN=ClinicDW;UID=clinic_ro;PWD=Clinic$19"

Sub MissedAppointments()
    Dim ws As Worksheet, sql As String, qt As QueryTable
    Dim dte As String, clinic As String
    Set ws = ThisWorkbook.Worksheets("DNA")
    ' named range clinicCode = B3; B2 holds the report date
    dte = Format$(ws.Range("B2").Value, "yyyy-mm-dd")
    clinic = Replace(CStr(ws.Range("clinicCode").Value), "'", "''")
    sql = "SELECT ClinicCode, COUNT(*) AS Booked, " & _
          "SUM(CASE WHEN Status = 'DNA' THEN 1 ELSE 0 END) AS Missed, " & _
          "CAST(100.0 * SUM(CASE WHEN Status = 'DNA' THEN 1 ELSE 0 END) / NULLIF(COUNT(*),0) AS decimal(5,2)) AS DnaPct " & _
          "FROM dbo.Appointments " & _
          "WHERE AppointmentDate = '" & dte & "' " & _
          "AND ClinicCode = '" & clinic & "' " & _
          "GROUP BY ClinicCode"
    ws.Range("A6:F50").ClearContents
    Set qt = ws.QueryTables.Add(Connection:=DSN, Destination:=ws.Range("A6"), Sql:=sql)
    With qt
        .Name = "qryMissedAppointments"
        .FieldNames = True
        .Refresh BackgroundQuery:=False
        .PreserveFormatting = True
    End With
    ws.Range("A1").Value = "Missed appointments " & clinic & " " & dte
    ws.Range("A1:D1").Font.Bold = True
    ws.Columns("A:F").AutoFit
    ' Old query before the clinic filter was added:
    ' SELECT AppointmentDate, COUNT(*) FROM dbo.Appointments WHERE Status = 'DNA' GROUP BY AppointmentDate
    ws.Copy
    ActiveWorkbook.SaveAs "C:\ClinicReports\missed_appointments.csv", xlCSV
    ActiveWorkbook.Close False
    SendDnaMail clinic, dte
End Sub

Private Sub SendDnaMail(ByVal clinic As String, ByVal dte As String)
    Dim ol As Object, mi As Object
    Set ol = CreateObject("Outlook.Application")
    Set mi = ol.CreateItem(0)
    mi.To = "clinic.ops@valehealth.example"
    mi.Subject = "Missed appointments " & clinic & " " & dte
    mi.Body = "CSV attached."
    mi.Attachments.Add "C:\ClinicReports\missed_appointments.csv"
    mi.Send
End Sub
