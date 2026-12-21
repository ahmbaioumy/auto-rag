"""WO-G3-KNOW S6 (amendment 3): hidden-name scan of evidence files, independent of the importer and of the S5b redaction.

The forbidden identifiers are enumerated from independent inputs (fixture declarations, the G2 answer key, the raw snapshot JSON), never
only through the importer's own helper. Every file is looked at in several representations: its relative name, its raw text, the text
with character references and escapes decoded, the decoded text and attribute values of an HTML page, and the decoded strings and keys
of a JSON document. Each text is folded (compatibility forms, case, marks and invisible characters removed) before the search, and the
S5b redaction is used as a second, separate detector. The scan never returns a matched identifier, a snippet or a path: only counts and
file numbers. `selftest` plants a leak in each representation and must find every one; a scan that finds nothing in a planted leak is a
failed scan.
"""

from __future__ import annotations

import html
import json
import re
import unicodedata
from html.parser import HTMLParser
from typing import Any, Iterable, Sequence

from autorag.engine import knowledge_model as km

REPRESENTATIONS = ("filename", "raw", "decoded", "html_text", "json_strings", "s5b")
_DROP = ("Mn", "Mc", "Me", "Cf", "Cn", "Cc")
_UNICODE_ESCAPE = re.compile(r"\\u([0-9a-fA-F]{4})")
_PROBE = "zq_probe_name"  # a synthetic name used only by the self-test


def fold(text: str) -> str:
    """Compatibility forms, case, marks, format and control characters removed: the form in which a name is searched."""
    flat = unicodedata.normalize("NFKD", text)
    kept = "".join(char for char in flat if unicodedata.category(char) not in _DROP)
    return unicodedata.normalize("NFKC", kept).casefold()


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.parts.append(tag)
        for key, value in attrs:
            self.parts.append(key)
            if value:
                self.parts.append(value)


def _walk(node: Any, out: list[str]) -> None:
    if isinstance(node, str):
        out.append(node)
    elif isinstance(node, dict):
        for key, value in node.items():
            out.append(str(key))
            _walk(value, out)
    elif isinstance(node, list):
        for value in node:
            _walk(value, out)


def _decode(raw: str) -> str:
    unescaped = _UNICODE_ESCAPE.sub(lambda m: bytes.fromhex(m.group(1)).decode("utf-16-be"), raw)
    return html.unescape(unescaped)


def representations(rel_name: str, data: bytes) -> dict[str, str]:
    raw = data.decode("utf-8", errors="replace")
    out = {"filename": rel_name.replace("\\", "/"), "raw": raw, "decoded": _decode(raw)}
    lowered = rel_name.lower()
    if lowered.endswith((".html", ".htm")):
        parser = _Text()
        parser.feed(raw)
        parser.close()
        out["html_text"] = "\n".join(parser.parts)
    if lowered.endswith(".json"):
        try:
            strings: list[str] = []
            _walk(json.loads(raw), strings)
            out["json_strings"] = "\n".join(strings)
        except ValueError:
            out["json_strings"] = ""
    return out


def scan_one(rel_name: str, data: bytes, names: Iterable[str], *, filename_names: Iterable[str] | None = None) -> dict[str, int]:
    """Hits per representation for one file (0 everywhere = clean)."""
    named = [n for n in names if n]
    folded = [fold(n) for n in named]
    fn_folded = [fold(n) for n in filename_names if n] if filename_names is not None else folded
    hits = {key: 0 for key in REPRESENTATIONS}
    reps = representations(rel_name, data)
    for key, text in reps.items():
        flat = fold(text)
        target = fn_folded if key == "filename" else folded
        if any(name in flat for name in target):
            hits[key] += 1
    detail = reps.get("html_text") or reps.get("json_strings") or reps["raw"]
    if km.redact_hidden(detail, named) != detail:
        hits["s5b"] += 1
    return hits


def scan_files(files: Sequence[tuple[str, bytes]], names: Iterable[str], *, filename_names: Iterable[str] | None = None) -> dict[str, Any]:
    """Counts only. `first_hit_file` is the 1-based number of the first file with a hit (never its name)."""
    names = list(names)
    fn_names = list(filename_names) if filename_names is not None else None
    per_rep = {key: 0 for key in REPRESENTATIONS}
    first: int | None = None
    dirty = 0
    for number, (rel, data) in enumerate(files, start=1):
        hits = scan_one(rel, data, names, filename_names=fn_names)
        if any(hits.values()):
            dirty += 1
            first = first or number
        for key, value in hits.items():
            per_rep[key] += value
    return {
        "files_scanned": len(files),
        "names_checked": len(names),
        "files_with_hits": dirty,
        "hits_by_representation": per_rep,
        "first_hit_file": first,
        "clean": dirty == 0,
    }


class _TextSpanParser(HTMLParser):
    """Collect visible HTML text node spans `(start, end, decoded_text)` with exact character offsets in `raw`."""

    def __init__(self, raw: str, hidden_tags: frozenset[str]) -> None:
        super().__init__(convert_charrefs=True)
        self._raw = raw
        self._hidden_tags = hidden_tags
        self._line_starts = [0]
        for line in raw.splitlines(keepends=True):
            self._line_starts.append(self._line_starts[-1] + len(line))
        self._tag_stack: list[str] = []
        self._pending_start: int | None = None
        self._pending_chunks: list[str] = []
        self.spans: list[tuple[int, int, str]] = []

    def _pos(self) -> int:
        lineno, offset = self.getpos()
        return self._line_starts[lineno - 1] + offset

    def _flush(self, end: int | None = None) -> None:
        if self._pending_start is not None:
            stop = self._pos() if end is None else end
            self.spans.append((self._pending_start, stop, "".join(self._pending_chunks)))
            self._pending_start = None
            self._pending_chunks = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._flush()
        self._tag_stack.append(tag.lower())

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._flush()

    def handle_endtag(self, tag: str) -> None:
        self._flush()
        lowered = tag.lower()
        for idx in range(len(self._tag_stack) - 1, -1, -1):
            if self._tag_stack[idx] == lowered:
                del self._tag_stack[idx:]
                break

    def handle_comment(self, data: str) -> None:
        self._flush()

    def handle_decl(self, decl: str) -> None:
        self._flush()

    def handle_pi(self, data: str) -> None:
        self._flush()

    def handle_data(self, data: str) -> None:
        if any(tag in self._hidden_tags for tag in self._tag_stack):
            self._flush()
            return
        if self._pending_start is None:
            self._pending_start = self._pos()
        self._pending_chunks.append(data)

    def close(self) -> None:
        super().close()
        self._flush(len(self._raw))


def _has_qualified_hit(flat_text: str, name: str) -> bool:
    return bool(re.search(rf"(?<=[.\[\]]){re.escape(name)}|{re.escape(name)}(?=[.\[\]])", flat_text))


def scan_exempt_html_one(
    rel_name: str,
    data: bytes,
    all_names: Iterable[str],
    fixture_names_set: Iterable[str],
    allowed_text_nodes: set[str],
    hidden_tags: Iterable[str],
) -> dict[str, int]:
    """Scan an exempt HTML report against the FULL forbidden set with every detector.

    A hit is allowed ONLY when it occurs inside a visible HTML text node (never an attribute, comment, or hidden tag),
    is not a fixture-hidden name, is not a dot/bracket-qualified form, and the exact folded text node is an
    independently established definition string from the pack's definition inputs.
    """
    all_list = [fold(n) for n in all_names if n]
    fix_list = [fold(n) for n in fixture_names_set if n]
    live_only_list = [n for n in all_list if n not in set(fix_list)]
    hits = scan_one(rel_name, data, all_list, filename_names=all_list)
    if hits["filename"] or not any(hits.values()):
        return hits

    raw = data.decode("utf-8", errors="replace")
    parser = _TextSpanParser(raw, frozenset(t.lower() for t in hidden_tags))
    parser.feed(raw)
    parser.close()

    allowed_spans: list[tuple[int, int]] = []
    for start, end, text in parser.spans:
        flat = fold(text)
        decoded_flat = fold(_decode(text))
        if not any(n in flat or n in decoded_flat for n in all_list) and km.redact_hidden(text, all_list) == text:
            continue
        if any(n in flat or n in decoded_flat for n in fix_list) or km.redact_hidden(text, fix_list) != text:
            continue
        if flat not in allowed_text_nodes:
            continue
        if any(_has_qualified_hit(flat, n) for n in live_only_list if n in flat):
            continue
        allowed_spans.append((start, end))

    if not allowed_spans:
        return hits

    chunks: list[str] = []
    cursor = 0
    for start, end in allowed_spans:
        chunks.append(raw[cursor:start])
        chunks.append(" ")
        cursor = end
    chunks.append(raw[cursor:])
    masked_raw = "".join(chunks)
    return scan_one(rel_name, masked_raw.encode("utf-8"), all_list, filename_names=all_list)


def scan_exempt_html_files(
    files: Sequence[tuple[str, bytes]],
    all_names: Iterable[str],
    fixture_names_set: Iterable[str],
    allowed_text_nodes: set[str],
    hidden_tags: Iterable[str],
) -> dict[str, Any]:
    """Counts only, mirroring `scan_files` for exact-named exempt HTML reports."""
    all_list = list(all_names)
    fix_list = list(fixture_names_set)
    per_rep = {key: 0 for key in REPRESENTATIONS}
    first: int | None = None
    dirty = 0
    for number, (rel, data) in enumerate(files, start=1):
        hits = scan_exempt_html_one(rel, data, all_list, fix_list, allowed_text_nodes, hidden_tags)
        if any(hits.values()):
            dirty += 1
            first = first or number
        for key, value in hits.items():
            per_rep[key] += value
    return {
        "files_scanned": len(files),
        "names_checked": len(all_list),
        "files_with_hits": dirty,
        "hits_by_representation": per_rep,
        "first_hit_file": first,
        "clean": dirty == 0,
    }


def selftest() -> dict[str, Any]:
    """Plant the probe name in every representation: each must be detected; a clean control must not be."""
    name = _PROBE
    spaced = "zq\u200b_probe_name"
    planted: dict[str, tuple[str, bytes]] = {
        "filename": (f"dir/{name}.txt", b"clean"),
        "raw": ("a.txt", f"x {name} y".encode()),
        "zero_width": ("a.txt", spaced.encode()),
        "combining_mark": ("a.txt", "zq_prob\u0301e_name".encode()),
        "case_and_width": ("a.txt", "ZQ_PROBE_NAME".encode()),
        "full_width": ("a.txt", "\uff5a\uff51\uff3f\uff50\uff52\uff4f\uff42\uff45\uff3f\uff4e\uff41\uff4d\uff45".encode()),
        "html_entity": ("a.html", "<p>zq&#95;probe_name</p>".encode()),
        "html_attribute": ("a.html", '<a title="zq&#95;probe&#x5f;name">x</a>'.encode()),
        "json_escape": ("a.json", b'{"k": "zq\\u005fprobe_name"}'),
        "json_key": ("a.json", f'{{"{name}": 1}}'.encode()),
        "markdown": ("a.md", f"| {name} |".encode()),
    }
    found = {key: any(scan_one(rel, data, [name]).values()) for key, (rel, data) in planted.items()}
    clean = scan_one("a.html", b"<p>zq probe name</p>", [name])
    return {"planted": found, "all_planted_found": all(found.values()), "clean_control_hits": sum(clean.values()), "planted_kinds": len(found)}


def _norm(value: str) -> str:
    return fold(str(value))


def snapshot_sensitive_names(structure: dict[str, Any]) -> set[str]:
    """Names of every column the raw snapshot JSON itself flags as sensitive."""
    return {_norm(col["name"]) for table in structure.get("tables", []) for col in table.get("columns", []) if col.get("sensitive")}


def fixture_names(structure: dict[str, Any], hidden_tables: Iterable[str], hidden_table_columns: Iterable[str]) -> set[str]:
    """Fixture declarations: the declared hidden tables, the columns of those tables (read from the database itself), the snapshot's sensitive columns."""
    return {_norm(n) for n in hidden_tables} | {_norm(n) for n in hidden_table_columns} | snapshot_sensitive_names(structure)


def live_names(structure: dict[str, Any], key: dict[str, Any]) -> set[str]:
    """The G2 answer key (authored independently of the importer) plus the sensitive flags of the raw live snapshot."""
    named = {_norm(n) for n in key.get("excluded_tables", [])} | {_norm(key["users_table"])}
    named |= {_norm(row["column"]) for row in key.get("sensitive_set", [])}
    return named | snapshot_sensitive_names(structure)


def live_hidden_table_columns(key: dict[str, Any]) -> set[str]:
    """Columns of the hidden tables named by the G2 key: the importer never sees them (a hidden table is not in the snapshot)."""
    hidden = {_norm(n) for n in key.get("excluded_tables", [])} | {_norm(key["users_table"])}
    return {_norm(row["column"]) for row in key.get("sensitive_set", []) if _norm(row["table"]) in hidden}


def reconcile(independent: set[str], importer: Iterable[str], explained: Iterable[str] = ()) -> dict[str, Any]:
    """The importer's set against the independent one. Names only the independent set has must all be explained (columns of hidden tables)."""
    theirs = {_norm(n) for n in importer}
    only = independent - theirs
    return {
        "independent": len(independent), "importer": len(theirs),
        "importer_only": len(theirs - independent), "independent_only": len(only),
        "independent_only_unexplained": len(only - {_norm(n) for n in explained}),
        "importer_subset_of_independent": theirs <= independent,
    }
