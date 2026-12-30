"""Web reading against a small local server made here: borders, redirects, limits, sign-in, robots, the guard."""

from __future__ import annotations

import ast
import dataclasses
import socket
import threading
import time
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from autorag.engine.egress_guard import EgressBlockedError, SocketGuard
from autorag.engine.source_rows import ReadError
from autorag.engine.web_source import WebReader, WebRules

HANDBOOK = """<html><head><title>Handbook</title></head><body><article><h1>Call handling</h1>
<p>Calls are counted when an agent answers them. Abandoned calls are reported on their own line.</p>
<table><tr><th>Queue</th><th>Calls</th></tr><tr><td>North</td><td>4</td></tr><tr><td>South</td><td>5</td></tr></table>
<a rel="next" href="page2">Next</a></article></body></html>"""
SECOND = "<html><body><article><p>The second page explains how waiting time is measured in seconds.</p></article></body></html>"
PAGES = {
    "/docs/start": (200, {}, HANDBOOK), "/docs/page2": (200, {}, SECOND),
    "/docs/moved": (302, {"Location": "/docs/start"}, ""), "/docs/away": (302, {"Location": "/private/x"}, ""),
    "/docs/offsite": (302, {"Location": "http://example.invalid/"}, ""),
    "/docs/locked": (401, {}, ""), "/docs/tosignin": (302, {"Location": "/docs/login?next=1"}, ""),
    "/docs/form": (200, {}, "<html><body><form><input type='password'></form></body></html>"),
    "/docs/big": (200, {}, "x" * 100_000), "/docs/hidden": (200, {}, SECOND), "/docs/slow": (200, {}, SECOND),
    "/private/x": (200, {}, SECOND),
    "/robots.txt": (200, {}, "User-agent: *\nDisallow: /docs/hidden\n"),
}


class Handler(BaseHTTPRequestHandler):
    asked: list[str] = []

    def do_GET(self):
        type(self).asked.append(self.path)
        status, headers, body = PAGES.get(self.path.partition("?")[0], (404, {}, ""))
        if self.path == "/docs/slow":
            time.sleep(3)
        data = body.encode("utf-8")
        self.send_response(status)
        for key, value in headers.items():
            self.send_header(key, value)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except OSError:
            pass

    def log_message(self, *args):
        pass


@pytest.fixture()
def server():
    Handler.asked = []
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()
    httpd.server_close()


def _rules(server: str, **changes) -> WebRules:
    rules = WebRules(approved=(server + "/docs/",), enabled=True, private_hosts=("127.0.0.1",), timeout_sec=10)
    return dataclasses.replace(rules, **changes)


def test_page_with_table_text_address_time_and_following_page(server):
    read = WebReader(_rules(server)).read(server + "/docs/start")
    assert read.complete and [page.url for page in read.pages] == [server + "/docs/start", server + "/docs/page2"]
    first = read.pages[0]
    assert first.title == "Handbook" and first.read_at.tzinfo is not None and first.fingerprint
    assert "Abandoned calls" in first.texts[0].text
    assert [[cell.value for cell in row.cells] for row in first.tables[0].rows()] == [["North", Decimal(4)],
                                                                                    ["South", Decimal(5)]]


def test_page_limit_is_stated(server):
    read = WebReader(_rules(server, max_pages=1)).read(server + "/docs/start")
    assert not read.complete and read.notes == ("page_limit_reached",)


@pytest.mark.parametrize("path, reason", [
    ("/private/x", "address_outside_the_approved_border"), ("/docs/away", "address_outside_the_approved_border"),
    ("/docs/offsite", "address_outside_the_approved_border"), ("/docs/%2e%2e/private/x", "address_outside_the_approved_border"),
    ("/docs/locked", "sign_in_page_not_read"), ("/docs/tosignin", "sign_in_page_not_read"),
    ("/docs/form", "sign_in_page_not_read"), ("/docs/hidden", "refused_by_robots_rules"),
    ("/docs/none", "page_does_not_exist"), ("/docs/big", "size_limit_exceeded"),
])
def test_not_read_is_named(server, path, reason):
    read = WebReader(_rules(server, max_bytes=50_000)).read(server + path)
    assert not read.complete and read.pages[0].reason == reason and not read.pages[0].texts


def test_redirect_inside_is_followed(server):
    assert WebReader(_rules(server)).read(server + "/docs/moved").pages[0].url == server + "/docs/start"


def test_time_limit(server):
    assert WebReader(_rules(server, timeout_sec=1)).read(server + "/docs/slow").pages[0].reason == "time_limit_exceeded"


def test_local_address_needs_approval_by_name(server):
    read = WebReader(_rules(server, private_hosts=())).read(server + "/docs/start")
    assert read.pages[0].reason == "private_or_local_address_not_approved" and not Handler.asked


def test_a_name_that_points_inside_is_refused(server):
    def to_local(host, port, *args):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]

    rules = WebRules(approved=("http://pages.example/",), enabled=True)
    read = WebReader(rules, resolve=to_local).read("http://pages.example/a")
    assert read.pages[0].reason == "private_or_local_address_not_approved" and not Handler.asked


def test_off_by_default_nothing_is_contacted_and_the_guard_stays(server):
    port = int(server.rsplit(":", 1)[1])
    guard = SocketGuard()
    with pytest.raises(ReadError, match="web_reading_is_off"):
        WebReader(WebRules(approved=(server + "/docs/",)), guard=guard).read(server + "/docs/start")
    assert not Handler.asked and not guard.allowlist
    with guard.intercept_sockets():
        with pytest.raises(EgressBlockedError):
            socket.create_connection(("127.0.0.1", port), timeout=2)


def test_with_the_guard_only_the_request_itself_is_allowed(server):
    port = int(server.rsplit(":", 1)[1])
    guard = SocketGuard()
    reader = WebReader(_rules(server), guard=guard)
    with guard.intercept_sockets():
        final, status, _headers, body = reader.fetch(server + "/docs/page2")
        assert status == 200 and b"waiting time" in body and not guard.allowlist
        with pytest.raises(EgressBlockedError):
            socket.create_connection(("127.0.0.1", port), timeout=2)


def test_chat_path_never_imports_the_web_reader():
    """No module of the app imports it, directly or inside a function. A build step that will: name it here."""
    root = Path(__file__).resolve().parents[1]
    importers = set()
    for path in root.rglob("*.py"):
        if "tests" in path.parts or path.name == "web_source.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""] + [alias.name for alias in node.names]
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                names = [node.value] if node.value.endswith("web_source") else []
            if any(name.rsplit(".", 1)[-1] == "web_source" for name in names):
                importers.add(path.relative_to(root).as_posix())
    assert importers == {"engine/web_package_adapter.py"}
