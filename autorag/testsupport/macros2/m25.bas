Attribute VB_Name = "modParcelExceptions"
Option Explicit

Private Const OUT_DIR As String = "C:\OpsExports"

Sub ParcelExceptionsByMonth()
    Dim cn As Object, rs As Object
    Dim m As Integer, sql As String, r As Long
    Set cn = CreateObject("ADODB.Connection")
    cn.Open "Provider=SQLOLEDB;Data Source=HarbourlineSQL;Initial Catalog=Logistics;Integrated Security=SSPI;"
    ActiveSheet.Range("A1:D1").Value = Array("CarrierCode", "Parcels", "Exceptions", "Month")
    ActiveSheet.Range("A1:D1").Font.Bold = True
    r = 2
    For m = 1 To 6
        sql = "SELECT CarrierCode, COUNT(*) AS Parcels, " & _
              "SUM(CASE WHEN ExceptionFlag = 1 THEN 1 ELSE 0 END) AS Exceptions " & _
              "FROM dbo.ParcelScans " & _
              "WHERE ScanDate >= DATEADD(month, " & (m - 1) & ", '2025-07-01') " & _
              "AND ScanDate < DATEADD(month, " & m & ", '2025-07-01') " & _
              "AND ServiceLevel = 'NEXT_DAY' " & _
              "GROUP BY CarrierCode ORDER BY Exceptions DESC"
        Set rs = cn.Execute(sql)
        Do Until rs.EOF
            ActiveSheet.Cells(r, 1).Value = rs!CarrierCode
            ActiveSheet.Cells(r, 2).Value = rs!Parcels
            ActiveSheet.Cells(r, 3).Value = rs!Exceptions
            ActiveSheet.Cells(r, 4).Value = m
            r = r + 1
            rs.MoveNext
        Loop
        rs.Close
        ActiveSheet.Copy
        ActiveWorkbook.SaveAs OUT_DIR & "\parcel_" & Format$(DateSerial(2025, 6 + m, 1), "yyyy-mm") & ".csv", xlCSV
        ActiveWorkbook.Close False
    Next m
    cn.Close
    ' Old single-month query used before the six-month roll-up:
    ' SELECT CarrierCode, COUNT(*) FROM dbo.ParcelScans WHERE ScanDate >= '2025-01-01' AND ScanDate < '2025-02-01' GROUP BY CarrierCode
End Sub
