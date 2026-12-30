Attribute VB_Name = "modFleetFuel"
Option Explicit

Private Const OUT_FILE As String = "C:\FleetReports\fuel_efficiency.xlsx"

Sub FuelEfficiency()
    Dim ws As Worksheet, cn As Object, rs As Object
    Dim sql As String, s As String, e As String, depot As String, r As Long
    Set ws = ThisWorkbook.Worksheets("Fuel")
    ' named range depotCode = B4 on sheet Fuel
    s = Format$(ws.Range("B2").Value, "yyyy-mm-dd")
    e = Format$(ws.Range("B3").Value, "yyyy-mm-dd")
    depot = Replace(CStr(ws.Range("depotCode").Value), "'", "''")
    Set cn = CreateObject("ADODB.Connection")
    cn.Open "Provider=SQLOLEDB;Data Source=HarbourlineSQL;Initial Catalog=Fleet;User ID=fleet_ro;Password=Fuel$2026;"
    sql = "SELECT v.VehicleID, v.Registration, SUM(f.Litres) AS Litres, SUM(f.DistanceKm) AS Km, " & _
          "CAST(SUM(f.Litres) * 100.0 / NULLIF(SUM(f.DistanceKm),0) AS decimal(6,2)) AS LPer100Km " & _
          "FROM dbo.FuelLog f INNER JOIN dbo.Vehicles v ON v.VehicleID = f.VehicleID " & _
          "WHERE f.FillDate >= '" & s & "' AND f.FillDate <= '" & e & "' " & _
          "AND v.DepotCode = '" & depot & "' " & _
          "GROUP BY v.VehicleID, v.Registration " & _
          "ORDER BY LPer100Km DESC"
    Set rs = cn.Execute(sql)
    ws.Range("A6:H300").ClearContents
    ws.Range("A6:H6").Value = Array("VehicleID", "Registration", "Litres", "Km", "LPer100Km", "Flag")
    r = 7
    Do Until rs.EOF
        ws.Cells(r, 1).Value = rs!VehicleID
        ws.Cells(r, 2).Value = rs!Registration
        ws.Cells(r, 3).Value = rs!Litres
        ws.Cells(r, 4).Value = rs!Km
        ws.Cells(r, 5).Value = rs!LPer100Km
        r = r + 1
        rs.MoveNext
    Loop
    ws.Range("F7:F" & r - 1).Formula = "=IF(E7>35,""CHECK"",""OK"")"
    ws.Range("A1").Value = "Fuel efficiency " & depot & " " & s & " to " & e
    rs.Close
    cn.Close
    ' Old fuel-card extract before telematics replaced card imports:
    ' SELECT CardNo, Litres FROM dbo.FuelCardImport WHERE FillDate >= '2024-01-01'
    ws.Copy
    ActiveWorkbook.SaveAs OUT_FILE, xlOpenXMLWorkbook
    ActiveWorkbook.Close False
    SendFuelMail depot, s, e
End Sub

Private Sub SendFuelMail(ByVal depot As String, ByVal s As String, ByVal e As String)
    Dim ol As Object, mi As Object
    Set ol = CreateObject("Outlook.Application")
    Set mi = ol.CreateItem(0)
    mi.To = "transport@harbourline.example"
    mi.Subject = "Fuel efficiency " & depot & " " & s & " to " & e
    mi.Body = "Workbook attached."
    mi.Attachments.Add OUT_FILE
    mi.Send
End Sub
