"""KEY, NOT FOR BUILDERS. Chinook (music store)."""
from autorag.tests.anydata_key import q

EXTRA_TRUE_LINKS: list[tuple[str, str, str, str]] = []
ADDITIVITY = {("Invoice", "Total"): "additive", ("InvoiceLine", "UnitPrice"): "non-additive", ("InvoiceLine", "Quantity"): "additive",
              ("Track", "Milliseconds"): "additive", ("Track", "Bytes"): "additive", ("Track", "UnitPrice"): "non-additive"}
QUESTIONS = [
    q("q01", "Total sales", "Invoice", "SUM(<Invoice.Total>)", "SELECT SUM(Total) FROM Invoice", meas=(("Invoice", "Total"),)),
    q("q02", "Total sales by customer country", "Invoice", "<Customer.Country>, SUM(<Invoice.Total>)",
      "SELECT c.Country, SUM(i.Total) FROM Invoice i JOIN Customer c ON c.CustomerId=i.CustomerId GROUP BY c.Country",
      tables=("Customer",), group="<Customer.Country>", meas=(("Invoice", "Total"),), links=(("Invoice", "CustomerId", "Customer", "CustomerId"),)),
    q("q03", "Number of tracks per genre", "Track", "<Genre.Name>, COUNT(<Track.TrackId>)",
      "SELECT g.Name, COUNT(t.TrackId) FROM Track t JOIN Genre g ON g.GenreId=t.GenreId GROUP BY g.Name",
      tables=("Genre",), group="<Genre.Name>", links=(("Track", "GenreId", "Genre", "GenreId"),)),
    q("q04", "Revenue by genre", "InvoiceLine", "<Genre.Name>, SUM(<InvoiceLine.UnitPrice>*<InvoiceLine.Quantity>)",
      "SELECT g.Name, SUM(il.UnitPrice*il.Quantity) FROM InvoiceLine il JOIN Track t ON t.TrackId=il.TrackId JOIN Genre g ON g.GenreId=t.GenreId GROUP BY g.Name",
      tables=("Track", "Genre"), group="<Genre.Name>", meas=(("InvoiceLine", "UnitPrice"), ("InvoiceLine", "Quantity")),
      links=(("InvoiceLine", "TrackId", "Track", "TrackId"), ("Track", "GenreId", "Genre", "GenreId"))),
    q("q05", "Albums per artist", "Album", "<Artist.Name>, COUNT(<Album.AlbumId>)",
      "SELECT a.Name, COUNT(al.AlbumId) FROM Album al JOIN Artist a ON a.ArtistId=al.ArtistId GROUP BY a.Name",
      tables=("Artist",), group="<Artist.Name>", links=(("Album", "ArtistId", "Artist", "ArtistId"),)),
    q("q06", "Total sales by year", "Invoice", "SUBSTR(<Invoice.InvoiceDate>,1,4), SUM(<Invoice.Total>)",
      "SELECT SUBSTR(InvoiceDate,1,4), SUM(Total) FROM Invoice GROUP BY SUBSTR(InvoiceDate,1,4)",
      group="SUBSTR(<Invoice.InvoiceDate>,1,4)", meas=(("Invoice", "Total"),)),
    q("q07", "Customers per support representative", "Customer", "<Employee.EmployeeId>, COUNT(<Customer.CustomerId>)",
      "SELECT e.EmployeeId, COUNT(c.CustomerId) FROM Customer c JOIN Employee e ON e.EmployeeId=c.SupportRepId GROUP BY e.EmployeeId",
      tables=("Employee",), group="<Employee.EmployeeId>", links=(("Customer", "SupportRepId", "Employee", "EmployeeId"),)),
    q("q08", "Tracks per playlist", "PlaylistTrack", "<Playlist.PlaylistId>, COUNT(<PlaylistTrack.TrackId>)",
      "SELECT p.PlaylistId, COUNT(pt.TrackId) FROM PlaylistTrack pt JOIN Playlist p ON p.PlaylistId=pt.PlaylistId GROUP BY p.PlaylistId",
      tables=("Playlist",), group="<Playlist.PlaylistId>", links=(("PlaylistTrack", "PlaylistId", "Playlist", "PlaylistId"),)),
    q("q09", "Quantity sold per media type", "InvoiceLine", "<MediaType.Name>, SUM(<InvoiceLine.Quantity>)",
      "SELECT m.Name, SUM(il.Quantity) FROM InvoiceLine il JOIN Track t ON t.TrackId=il.TrackId JOIN MediaType m ON m.MediaTypeId=t.MediaTypeId GROUP BY m.Name",
      tables=("Track", "MediaType"), group="<MediaType.Name>", meas=(("InvoiceLine", "Quantity"),),
      links=(("InvoiceLine", "TrackId", "Track", "TrackId"), ("Track", "MediaTypeId", "MediaType", "MediaTypeId"))),
    q("q10", "Average track length (ms) per artist", "Track", "<Artist.Name>, AVG(<Track.Milliseconds>)",
      "SELECT ar.Name, AVG(t.Milliseconds) FROM Track t JOIN Album al ON al.AlbumId=t.AlbumId JOIN Artist ar ON ar.ArtistId=al.ArtistId GROUP BY ar.Name",
      tables=("Album", "Artist"), group="<Artist.Name>", meas=(("Track", "Milliseconds"),),
      links=(("Track", "AlbumId", "Album", "AlbumId"), ("Album", "ArtistId", "Artist", "ArtistId"))),
]
