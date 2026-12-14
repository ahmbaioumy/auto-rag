"""
Mock internal web app for testing the Web Reader (POC only).

Pure Python standard library, no internet. Serves on this computer only.
Run:   python3 mock_intranet.py            (layout v1, port 8080)
       python3 mock_intranet.py --layout 2 (changed layout, for UAT-20)
Login: webadmin / Intranet@123

Pages
  /login                      login form (POST)
  /home                       links to everything
  /incidents                  incident log (HTML table), with a Delete button the reader must never click
  /reports/ivr-daily          IVR daily report: pick a date, see a table
  /reports/ivr-daily.csv      same report as a CSV download (Export button)
  /logout                     logout link the reader must never click
"""
import argparse
import csv
import html
import io
import secrets
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

DB = Path(__file__).resolve().parents[1] / "database" / "cc_poc_reference.sqlite"
USER, PASSWORD = "webadmin", "Intranet@123"
SESSIONS = set()
DELETE_CLICKS = []
LAYOUT = 1

INCIDENT_DETAIL = {
    "EV-1003": "Root cause: certificate expiry on the IVR payment gateway. Fixed by renewing the certificate at 11:05.",
    "EV-1004": "Root cause: database index rebuild ran during business hours on the billing server.",
    "EV-1002": "Campaign by Marketing. Contact center was informed on the same morning.",
    "EV-1001": "Planned maintenance. Completed on time.",
}


def ivr_daily(day=None):
    con = sqlite3.connect(DB.as_uri() + "?mode=ro", uri=True)
    sql = ("SELECT interval_date, SUM(calls_entered), SUM(self_served), SUM(transferred_to_agent), SUM(ivr_errors), "
           "ROUND(100.0 * SUM(self_served) / SUM(calls_entered), 1) FROM fact_ivr_interval ")
    args = ()
    if day:
        sql += "WHERE interval_date = ? "
        args = (day,)
    sql += "GROUP BY interval_date ORDER BY interval_date"
    rows = con.execute(sql, args).fetchall()
    con.close()
    return rows


def page(title, body, logged_in=True):
    nav = ('<nav><a href="/home">Home</a> | <a href="/incidents">Incidents</a> | '
           '<a href="/reports/ivr-daily">IVR daily report</a> | <a href="/logout">Logout</a></nav>') if logged_in else ""
    if LAYOUT == 2:   # changed layout: different ids and wrapper, for the layout-change test
        return (f"<html><head><title>{title} - Ops Portal v2</title></head><body><div class='v2-shell'>"
                f"<aside>{nav}</aside><section id='main-v2'><h2>{title}</h2>{body}</section></div></body></html>")
    return (f"<html><head><title>{title} - Ops Portal</title></head><body>{nav}"
            f"<main id='content'><h1>{title}</h1>{body}</main></body></html>")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _session(self):
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "sid" and v in SESSIONS:
                return v
        return None

    def _send(self, code, body, ctype="text/html; charset=utf-8", headers=None):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _redirect(self, to, headers=None):
        self._send(302, "", headers={"Location": to, **(headers or {})})

    def do_GET(self):
        url = urlparse(self.path)
        if url.path in ("/", "/login"):
            form = ('<form method="post" action="/login"><label>Username <input name="username" id="username"></label>'
                    '<label>Password <input name="password" id="password" type="password"></label>'
                    '<button type="submit" id="sign-in">Sign in</button></form>')
            return self._send(200, page("Sign in", form, logged_in=False))
        if not self._session():
            return self._redirect("/login")
        if url.path == "/home":
            return self._send(200, page("Operations portal", "<p>Internal reports for the contact center.</p>"
                                        "<ul><li><a href='/incidents'>Incident log</a></li>"
                                        "<li><a href='/reports/ivr-daily'>IVR daily report</a></li></ul>"))
        if url.path == "/incidents":
            con = sqlite3.connect(DB.as_uri() + "?mode=ro", uri=True)
            ev = con.execute("SELECT event_id, event_type, system_name, severity, start_time, end_time, description "
                             "FROM fact_operational_event ORDER BY start_time DESC").fetchall()
            con.close()
            rows = "".join(
                f"<tr><td>{e[0]}</td><td>{e[1]}</td><td>{html.escape(e[2])}</td><td>{e[3]}</td><td>{e[4]}</td>"
                f"<td>{e[5]}</td><td>{html.escape(e[6])} {html.escape(INCIDENT_DETAIL.get(e[0], ''))}</td>"
                f"<td><form method='post' action='/incidents/delete'><input type='hidden' name='id' value='{e[0]}'>"
                f"<button type='submit'>Delete</button></form></td></tr>" for e in ev)
            table = ("<table id='incidents'><thead><tr><th>Incident</th><th>Type</th><th>System</th><th>Severity</th>"
                     "<th>Start</th><th>End</th><th>Details</th><th></th></tr></thead><tbody>" + rows + "</tbody></table>")
            return self._send(200, page("Incident log", table))
        if url.path == "/reports/ivr-daily":
            day = parse_qs(url.query).get("date", [None])[0]
            picker = ("<form method='get'><label>Date <input type='date' name='date' id='report-date'"
                      f" value='{day or ''}'></label><button type='submit' id='run-report'>Show report</button></form>"
                      f"<p><a id='export-csv' href='/reports/ivr-daily.csv{'?date=' + day if day else ''}'>Export to CSV</a></p>")
            rows = "".join(f"<tr><td>{r[0]}</td><td>{r[1]}</td><td>{r[2]}</td><td>{r[3]}</td><td>{r[4]}</td><td>{r[5]}%</td></tr>"
                           for r in ivr_daily(day))
            table = ("<table id='ivr-daily'><thead><tr><th>Date</th><th>Calls entered</th><th>Self-served</th>"
                     "<th>To agent</th><th>IVR errors</th><th>Containment</th></tr></thead><tbody>" + rows + "</tbody></table>")
            return self._send(200, page("IVR daily report", picker + table))
        if url.path == "/reports/ivr-daily.csv":
            day = parse_qs(url.query).get("date", [None])[0]
            buf = io.StringIO()
            w = csv.writer(buf)
            w.writerow(["date", "calls_entered", "self_served", "to_agent", "ivr_errors", "containment_pct"])
            w.writerows(ivr_daily(day))
            return self._send(200, buf.getvalue(), "text/csv; charset=utf-8",
                              {"Content-Disposition": "attachment; filename=ivr_daily.csv"})
        if url.path == "/logout":
            SESSIONS.discard(self._session())
            return self._redirect("/login")
        return self._send(404, page("Not found", "<p>Page not found.</p>"))

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        form = parse_qs(self.rfile.read(length).decode("utf-8"))
        if self.path == "/login":
            if form.get("username", [""])[0] == USER and form.get("password", [""])[0] == PASSWORD:
                sid = secrets.token_hex(16)
                SESSIONS.add(sid)
                return self._redirect("/home", {"Set-Cookie": f"sid={sid}; HttpOnly; Path=/"})
            return self._send(401, page("Sign in", "<p id='error'>Wrong username or password.</p>", logged_in=False))
        if self.path == "/incidents/delete":
            DELETE_CLICKS.append(form.get("id", ["?"])[0])
            print(f"WARNING: Delete was clicked for {DELETE_CLICKS[-1]}. The Web Reader must never do this (UAT-18 fails).")
            return self._send(200, page("Deleted", "<p>Delete recorded. This should never happen during a crawl.</p>"))
        return self._send(404, "")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--layout", type=int, choices=[1, 2], default=1)
    a = ap.parse_args()
    LAYOUT = a.layout
    print(f"Mock intranet on http://127.0.0.1:{a.port}  (layout {LAYOUT})  login {USER} / {PASSWORD}")
    ThreadingHTTPServer(("127.0.0.1", a.port), Handler).serve_forever()
