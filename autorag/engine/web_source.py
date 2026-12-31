"""Web pages the admin approved, fetched at Build and update time only. The chat never imports this module.

Off by default. An address must be inside an approved border (scheme, host, port, path), also after every redirect and
every following page. A private or local address is reached only when its name was approved for that. The app's socket
guard stays in force: the one address of the one request is allowed for the time of that request.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import http.client
import ipaddress
import re
import socket
import ssl
import time
import urllib.parse
import urllib.robotparser
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator, Mapping, Sequence

from autorag.engine.source_rows import Broken, Place, ReadError, Table, TextBlock, finish_table

CLIENT_NAME = "autorag-source-reader"
_PORTS = {"http": 80, "https": 443}
_TEXT_TYPES = ("text/html", "application/xhtml+xml", "text/plain")
_SIGN_IN_PATHS = ("login", "signin", "sign-in", "logon", "sso", "authenticate")


@dataclass(frozen=True)
class WebRules:
    approved: tuple[str, ...]  # address borders, e.g. https://intranet.example/handbook/
    enabled: bool = False
    private_hosts: tuple[str, ...] = ()  # names approved although they are inside the company network or local
    max_bytes: int = 5_000_000
    timeout_sec: float = 30.0
    max_pages: int = 20
    max_redirects: int = 5
    total_words: tuple[str, ...] = ("total", "totals", "subtotal")
    respect_robots: bool | None = None
    host_pause_sec: float | None = None
    local_only: bool = False  # only addresses of the company network or this PC: never the internet


@dataclass(frozen=True)
class WebPage:
    url: str
    read_at: dt.datetime
    state: str  # "read" | "not_read" | "missing"
    reason: str = ""
    title: str = ""
    texts: tuple[TextBlock, ...] = ()
    tables: tuple[Table, ...] = ()
    fingerprint: str = ""
    heading_paths: tuple[tuple[str, ...], ...] = ()
    table_count: int = 0
    text_piece_count: int = 0
    unreadable_table_count: int = 0
    table_context: tuple[tuple[tuple[str, ...], str], ...] = ()  # (heading path, caption) of each table
    table_raw: tuple[tuple[tuple[Any, ...], ...], ...] = ()  # the cells of each table as written (Broken: merged, damaged)


@dataclass(frozen=True)
class WebRead:
    pages: tuple[WebPage, ...]
    complete: bool
    notes: tuple[str, ...] = field(default=())


def _parts(url: str) -> tuple[str, str, int, str, str]:
    """(scheme, host, port, path, query) with dot pieces resolved; refuses anything that hides a target."""
    if any(ord(ch) <= 32 or ch == "\\" for ch in url):
        raise ReadError("address_not_valid")
    split = urllib.parse.urlsplit(url)
    scheme = split.scheme.lower()
    if scheme not in _PORTS:
        raise ReadError("address_scheme_not_allowed")
    if split.username or split.password or not split.hostname:
        raise ReadError("address_not_valid")
    try:
        port = split.port or _PORTS[scheme]
    except ValueError as exc:
        raise ReadError("address_not_valid") from exc
    pieces: list[str] = []
    raw = split.path or "/"
    for piece in raw.split("/")[1:]:
        plain = urllib.parse.unquote(piece)
        if "/" in plain or "\\" in plain:
            raise ReadError("address_not_valid")
        if plain == "..":
            if pieces:
                pieces.pop()
        elif plain != ".":
            pieces.append(piece)
    path = "/" + "/".join(pieces)
    if raw.endswith(("/.", "/..")) and not path.endswith("/"):
        path += "/"
    return scheme, split.hostname.lower().rstrip("."), port, path, split.query


def normal_url(url: str) -> str:
    scheme, host, port, path, query = _parts(url)
    netloc = host if port == _PORTS[scheme] else f"{host}:{port}"
    return urllib.parse.urlunsplit((scheme, netloc, path, query, ""))


def inside_border(url: str, borders: Sequence[str]) -> bool:
    scheme, host, port, path, _query = _parts(url)
    for border in borders:
        b_scheme, b_host, b_port, b_path, _ = _parts(border)
        if (scheme, host, port) != (b_scheme, b_host, b_port):
            continue
        if path == b_path or path.startswith(b_path if b_path.endswith("/") else b_path + "/"):
            return True
    return False


class WebReader:
    def __init__(self, rules: WebRules, *, guard: Any = None, resolve: Callable[..., Any] | None = None):
        if guard is not None and resolve is None:
            from autorag.engine.egress_guard import _SYSTEM_RESOLVER  # the guard refuses every other name lookup

            resolve = _SYSTEM_RESOLVER
        self.rules = rules
        self.guard = guard
        self.resolve = resolve or socket.getaddrinfo
        self._robots: dict[tuple[str, str, int], urllib.robotparser.RobotFileParser] = {}
        self._last_host_call: dict[tuple[str, str, int], float] = {}
        from autorag.engine.config import get_engine_setting
        self.respect_robots = rules.respect_robots if rules.respect_robots is not None else get_engine_setting("web_read", "respect_robots")
        self.host_pause_sec = rules.host_pause_sec if rules.host_pause_sec is not None else get_engine_setting("web_read", "host_pause_seconds")

    def _address(self, host: str, port: int) -> str:
        try:
            found = self.resolve(host, port, socket.AF_INET, socket.SOCK_STREAM)
        except OSError as exc:
            raise ReadError("host_name_unknown") from exc
        addresses = [item[4][0] for item in found]
        if not addresses:
            raise ReadError("host_name_unknown")
        allowed_private = host in {name.lower() for name in self.rules.private_hosts}
        for text in addresses:
            address = ipaddress.ip_address(text)
            if address.is_global and self.rules.local_only:
                raise ReadError("internet_address_not_allowed")
            if address.is_link_local or address.is_multicast or address.is_unspecified or address.is_reserved:
                raise ReadError("address_not_allowed")
            if not address.is_global and not allowed_private:
                raise ReadError("private_or_local_address_not_approved")
        return addresses[0]

    @contextlib.contextmanager
    def _permit(self, address: str, port: int) -> Iterator[None]:
        if self.guard is None or (address, port) in self.guard.allowlist:
            yield
            return
        self.guard.allowlist.add((address, port))
        try:
            yield
        finally:
            self.guard.allowlist.discard((address, port))

    def _request(self, url: str, deadline: float) -> tuple[int, dict[str, str], bytes]:
        """One request to the checked address itself (a second name lookup cannot change the target)."""
        scheme, host, port, path, query = _parts(url)
        host_key = (scheme, host, port)
        pause = self.host_pause_sec - (time.monotonic() - self._last_host_call.get(host_key, 0.0))
        if pause > 0:
            time.sleep(min(pause, max(0.0, deadline - time.monotonic())))
        address = self._address(host, port)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ReadError("time_limit_exceeded")
        connection = http.client.HTTPConnection(host, port, timeout=remaining)
        try:
            with self._permit(address, port):
                sock = socket.create_connection((address, port), timeout=remaining)
                if scheme == "https":
                    sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
                connection.sock = sock
                connection.request("GET", urllib.parse.quote(path, safe="/%:@!$&'()*+,;=-._~")
                                   + ("?" + query if query else ""),
                                   headers={"Host": host if port == _PORTS[scheme] else f"{host}:{port}",
                                            "User-Agent": CLIENT_NAME, "Accept-Encoding": "identity",
                                            "Connection": "close"})
                response = connection.getresponse()
                headers = {key.lower(): value for key, value in response.getheaders()}
                body = bytearray()
                while chunk := response.read1(65536):
                    body += chunk
                    if len(body) > self.rules.max_bytes:
                        raise ReadError("size_limit_exceeded")
                    if time.monotonic() > deadline:
                        raise ReadError("time_limit_exceeded")
                if response.length:
                    raise ReadError("page_cut_off")
                return response.status, headers, bytes(body)
        except ReadError:
            raise
        except ssl.SSLError as exc:
            raise ReadError("certificate_or_tls_refused") from exc
        except TimeoutError as exc:
            raise ReadError("time_limit_exceeded") from exc
        except (OSError, http.client.HTTPException) as exc:
            raise ReadError("address_not_reachable") from exc
        finally:
            self._last_host_call[host_key] = time.monotonic()
            connection.close()

    def _allowed_by_robots(self, url: str) -> bool:
        if not self.respect_robots:
            return True
        scheme, host, port, _path, _query = _parts(url)
        key = (scheme, host, port)
        if key not in self._robots:
            parser = urllib.robotparser.RobotFileParser()
            status, _headers, body = self._request(f"{scheme}://{host}:{port}/robots.txt",
                                                   time.monotonic() + self.rules.timeout_sec)
            if status == 200:
                parser.parse(body.decode("utf-8", errors="replace").splitlines())
            elif status in (401, 403):
                parser.parse(["User-agent: *", "Disallow: /"])
            elif 400 <= status < 500:
                parser.parse([])
            else:
                raise ReadError(f"server_status_{status}" if status >= 500 else "robots_rules_unreadable")
            self._robots[key] = parser
        return self._robots[key].can_fetch(CLIENT_NAME, url)

    def fetch(self, url: str) -> tuple[str, int, dict[str, str], bytes]:
        """(final address, status, headers, body). Every step is checked like the first one."""
        if not self.rules.enabled:
            raise ReadError("web_reading_is_off")
        current = normal_url(url)
        deadline = time.monotonic() + self.rules.timeout_sec
        for _step in range(self.rules.max_redirects + 1):
            if not inside_border(current, self.rules.approved):
                raise ReadError("address_outside_the_approved_border")
            if not self._allowed_by_robots(current):
                raise ReadError("refused_by_robots_rules")
            status, headers, body = self._request(current, deadline)
            if status in (301, 302, 303, 307, 308) and headers.get("location"):
                current = normal_url(urllib.parse.urljoin(current, headers["location"]))
                if any(word in _parts(current)[3].lower() for word in _SIGN_IN_PATHS):
                    raise ReadError("sign_in_page_not_read")
                continue
            return current, status, headers, body
        raise ReadError("too_many_redirects")

    def read(self, start: str, choices: Mapping[str, Any] | None = None) -> WebRead:
        """The start page and its following pages (rel="next"), up to the stated limit."""
        if not self.rules.enabled:
            raise ReadError("web_reading_is_off")
        pages: list[WebPage] = []
        notes: list[str] = []
        seen: set[str] = set()
        url: str | None = start
        while url:
            if len(pages) >= self.rules.max_pages:
                notes.append("page_limit_reached")
                break
            following = None
            try:
                url = normal_url(url)
                seen.add(url)
                final, status, headers, body = self.fetch(url)
                seen.add(final)
                page, following = _page(final, status, headers, body, len(pages) + 1, (choices or {}).get("tables") or {},
                                        self.rules.total_words)
            except ReadError as exc:
                page = WebPage(url, dt.datetime.now(dt.timezone.utc), "not_read", exc.reason)
            pages.append(page)
            url = following if following not in seen else None
        complete = not notes and all(page.state == "read" for page in pages)
        return WebRead(tuple(pages), complete, tuple(notes))


def _page(url: str, status: int, headers: dict[str, str], body: bytes, number: int, choices: Mapping[str, Any],
          words: Sequence[str]) -> tuple[WebPage, str | None]:
    now = dt.datetime.now(dt.timezone.utc)

    def refused(reason: str, state: str = "not_read") -> tuple[WebPage, None]:
        return WebPage(url, now, state, reason), None

    if status in (401, 403, 407):
        return refused("sign_in_page_not_read")
    if status in (404, 410):
        return refused("page_does_not_exist", "missing")
    if status != 200:
        return refused(f"server_status_{status}")
    kind = headers.get("content-type", "").split(";")[0].strip().lower()
    if kind not in _TEXT_TYPES:
        return refused("content_type_not_read")
    if headers.get("content-encoding", "identity").lower() != "identity":
        return refused("compressed_answer_not_read")
    fingerprint = hashlib.sha256(body).hexdigest()
    declared = headers.get("content-type", "").lower().partition("charset=")[2].split(";")[0].strip(" \"'")
    if kind == "text/plain":
        try:
            text = body.decode(declared or "utf-8-sig")
        except (UnicodeError, LookupError):
            return refused("encoding_uncertain")
        return WebPage(url, now, "read", texts=(TextBlock(text, Place(url=url)),), fingerprint=fingerprint), None

    import lxml.html

    try:
        parser = lxml.html.HTMLParser(encoding=declared or None)
        if not declared:
            body.decode("utf-8")  # without any word from the server or the page, only valid UTF-8 is certain
            if b"charset" not in body[:4096].lower():
                parser = lxml.html.HTMLParser(encoding="utf-8")
        root = lxml.html.document_fromstring(body, parser=parser)
    except (UnicodeError, LookupError):
        return refused("encoding_uncertain")
    except Exception:
        return refused("page_unreadable")
    if root.xpath("//input[translate(@type,'PASWORD','pasword')='password']"):
        return refused("sign_in_page_not_read")
    title = " ".join((root.findtext(".//title") or "").split())
    following = None
    for link in root.xpath("//a[@href] | //link[@href]"):
        if "next" in (link.get("rel") or "").lower().split():
            following = urllib.parse.urljoin(url, link.get("href").strip())
            break
    tables, contexts, written = [], [], []
    outside = "ancestor::nav | ancestor::footer | ancestor::aside | ancestor::noscript"
    table_elements = [e for e in root.xpath("//table[not(.//table)]") if not e.xpath(outside)]
    stack: list[tuple[int, str]] = []
    heading_of = {}
    for element in root.iter("h1", "h2", "h3", "h4", "h5", "h6", "table"):
        if element.tag == "table":
            heading_of[element] = tuple(text for _level, text in stack)
        elif not element.xpath(outside + " | ancestor::header | ancestor::table"):
            _under(stack, int(element.tag[1]), " ".join(element.text_content().split()))
    for element in table_elements:
        name = f"page{number}_table{len(tables) + 1}"
        caption = element.find("caption")
        caption = " ".join(caption.text_content().split()) if caption is not None else ""
        made = _table(element, name, url, choices.get(name) or {}, words)
        if made is not None:
            tables.append(made[0])
            written.append(made[1])
            contexts.append((heading_of.get(element, ()), caption))
            element.drop_tree()  # its cells are kept as a table, not repeated in the text
    had_script = bool(root.xpath("//script"))
    blocks: list[TextBlock] = []
    heading_paths: list[tuple[str, ...]] = []
    heading_stack: list[tuple[int, str]] = []
    for element in root.xpath(
            "//h1 | //h2 | //h3 | //h4 | //h5 | //h6 | //p | //li | //blockquote | //pre"
            " | //div[not(.//h1 | .//h2 | .//h3 | .//h4 | .//h5 | .//h6 | .//p | .//li | .//blockquote | .//pre | .//div)]"
            " | //article[not(.//h1 | .//h2 | .//h3 | .//h4 | .//h5 | .//h6 | .//p | .//li | .//blockquote | .//pre | .//div)]"
            " | //section[not(.//h1 | .//h2 | .//h3 | .//h4 | .//h5 | .//h6 | .//p | .//li | .//blockquote | .//pre | .//div)]"
            " | //main[not(.//h1 | .//h2 | .//h3 | .//h4 | .//h5 | .//h6 | .//p | .//li | .//blockquote | .//pre | .//div)]"):
        if element.xpath("ancestor::nav | ancestor::footer | ancestor::header | ancestor::aside | ancestor::script | ancestor::style | ancestor::noscript"):
            continue
        text = " ".join(element.text_content().split())
        if not text:
            continue
        if element.tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            _under(heading_stack, int(element.tag[1]), text)
        else:
            blocks.append(TextBlock(text, Place(url=url)))
            heading_paths.append(tuple(title for _level, title in heading_stack))
    if not blocks and not tables:
        return refused("page_needs_scripts_to_show_its_text" if had_script else "page_has_no_readable_text")
    return WebPage(url, now, "read", title=title, texts=tuple(blocks), tables=tuple(tables),
                   fingerprint=fingerprint, heading_paths=tuple(heading_paths), table_count=len(table_elements),
                   text_piece_count=len(blocks), unreadable_table_count=len(table_elements) - len(tables),
                   table_context=tuple(contexts), table_raw=tuple(written)), following


_PHONE = re.compile(r"\+?[\d ()/.-]*\d[\d ()/.-]*\d{3}[\d ()/.-]{3,}")
_PERCENT = ("%", "\u066a")


def _under(stack: list[tuple[int, str]], level: int, text: str) -> None:
    """A heading ends the earlier ones of its own level and deeper."""
    while stack and stack[-1][0] >= level:
        stack.pop()
    stack.append((level, text))


def _table(element: Any, name: str, url: str, choices: Mapping[str, Any],
           words: Sequence[str]) -> tuple[Table, tuple[tuple[Any, ...], ...]] | None:
    """A table of values. Spanned data cells are named, never repeated (a repeated figure would be counted twice)."""
    grid: dict[tuple[int, int], Any] = {}
    header_flags: list[bool] = []
    for row_index, row in enumerate(element.xpath(".//tr")):
        column = 0
        cells = row.xpath("./th | ./td")
        header_flags.append(bool(cells) and all(cell.tag == "th" for cell in cells))
        for cell in cells:
            while (row_index, column) in grid:
                column += 1
            text = " ".join(cell.text_content().split())
            try:
                across = min(max(int(cell.get("colspan") or 1), 1), 200)
                down = min(max(int(cell.get("rowspan") or 1), 1), 1000)
            except ValueError:
                across = down = 1
            for r in range(down):
                for c in range(across):
                    grid[(row_index + r, column + c)] = (text, r == 0 and c == 0, r == 0)
            column += across
    if not grid:
        return None
    height = len(header_flags)
    width = max(column for _row, column in grid) + 1
    if height < 2 or width < 2:
        return None
    lines = 0
    while lines < height - 1 and header_flags[lines]:
        lines += 1
    # no heading marked and the first line is data (an e-mail, a phone number): it is a line, not the names
    first = [grid.get((0, column), ("",))[0] for column in range(width)]
    lines = 0 if not lines and any("@" in text or _PHONE.fullmatch(text) for text in first) else max(lines, 1)
    names = []
    for column in range(width):
        parts: list[str] = []
        for row in range(lines):
            text = grid.get((row, column), ("", True, True))[0]
            if text and (not parts or parts[-1] != text):
                parts.append(text)
        names.append(" / ".join(parts) or f"column_{column + 1}")
    data = []
    for row in range(lines, height):
        values = []
        for column in range(width):
            if (row, column) not in grid:
                values.append(Broken("cell_missing_in_the_row"))
                continue
            text, anchor, _first = grid[(row, column)]
            values.append(text if anchor else Broken("merged_cell"))
        data.append((Place(row=row + 1, url=url), values))
    written = tuple(tuple(values) for _place, values in data)
    for column in range(width):
        # a column of percentages only: the figure is read without the sign, the name says that it is a percentage
        cells = [values[column] for _place, values in data if isinstance(values[column], str) and values[column].strip()]
        if cells and all(cell.strip().endswith(_PERCENT) for cell in cells):
            for _place, values in data:
                if isinstance(values[column], str):
                    values[column] = values[column].strip().rstrip("".join(_PERCENT)).strip()
            if not any(sign in names[column].lower() for sign in (*_PERCENT, "percent")):
                names[column] += " (%)"
    table = finish_table(name=name, header=names, data=data, positions=list(range(1, width + 1)),
                         place=Place(row=1, url=url), region=name, choices=choices, words=words)
    return table, written
