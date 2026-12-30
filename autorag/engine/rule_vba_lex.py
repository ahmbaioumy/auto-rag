"""Cut VBA text into statements and blocks. Nothing is run."""
from __future__ import annotations

from dataclasses import dataclass, field
import re

NAME = r"[^\W\d][\w\u0610-\u061a\u064b-\u065f\u0670]*"
_TOKEN = re.compile(
    r'\s*("(?:[^"]|"")*"?|#[^#"\n]*[/:\-][^#"\n]*#|&[HhOo][0-9A-Fa-f]+&?|' + NAME + r"[$%!#@]?"
    r"|\d+(?:\.\d+)?(?:[Ee][+-]?\d+)?[%&!#@]?|:=|<>|<=|>=|\S)"
)
_LABEL = re.compile(r"^\s*(" + NAME + r"|\d+)\s*:(?!=)")
_NO_LABEL = {"else", "do", "loop", "next", "wend", "rem", "stop", "end", "beep", "doevents", "randomize"}
_CONTINUED = re.compile(r"(?:^|\s)_\s*$")


@dataclass(frozen=True)
class Statement:
    first: int
    last: int
    text: str
    broken: bool = False
    label: bool = False


@dataclass
class Node:
    """One step of a procedure: a simple statement or a block with its branches."""
    kind: str
    statement: Statement
    branches: list[tuple[str, list["Node"]]] = field(default_factory=list)
    body: list["Node"] = field(default_factory=list)
    end_line: int = 0


def tokens(text: str) -> list[str]:
    found, position = [], 0
    while position < len(text):
        match = _TOKEN.match(text, position)
        if not match:
            break
        found.append(match.group(1))
        position = match.end()
    return found


def token_spans(text: str) -> list[tuple[str, int, int]]:
    found, position = [], 0
    while position < len(text):
        match = _TOKEN.match(text, position)
        if not match:
            break
        found.append((match.group(1), match.start(1), match.end(1)))
        position = match.end()
    return found


def is_name(token: str) -> bool:
    return bool(re.fullmatch(NAME + r"[$%!#@]?", token))


def bare_name(token: str) -> str:
    return token.rstrip("$%!#@").casefold()


def split_comment(line: str) -> tuple[str, str | None]:
    quoted = False
    for index, char in enumerate(line):
        if char == '"':
            quoted = not quoted
        elif not quoted and char == "'":
            return line[:index], line[index + 1:].strip()
        elif (not quoted and char in "Rr" and line[index:index + 3].casefold() == "rem"
              and (index + 3 == len(line) or line[index + 3].isspace())
              and (not line[:index].strip() or line[:index].rstrip().endswith(":"))):
            return line[:index], line[index + 3:].strip()
    return line, None


def split_statements(text: str) -> list[str]:
    """Split at ':' outside texts; ':=' belongs to a named argument."""
    parts, start = [], 0
    for token, first, _ in token_spans(text):
        if token == ":":
            parts.append(text[start:first])
            start = first + 1
    parts.append(text[start:])
    return [part.strip() for part in parts if part.strip()]


def is_single_line_if(text: str) -> bool:
    words = token_spans(text)
    if not words or words[0][0].casefold() != "if":
        return False
    for token, _, end in words:
        if token.casefold() == "then":
            return bool(text[end:].strip())
    return False


def statements(source: str) -> tuple[list[Statement], list[tuple[int, str]]]:
    physical = source.splitlines()
    found: list[Statement] = []
    comments: list[tuple[int, str]] = []
    index = 0
    while index < len(physical):
        first = index + 1
        code, comment = split_comment(physical[index])
        broken = False
        if comment is not None:
            comments.append((first, comment))
            # a comment ending in " _" swallows the next line too
            while comment is not None and _CONTINUED.search(comment) and index + 1 < len(physical):
                index += 1
                comment = physical[index].strip()
                comments.append((index + 1, comment))
        else:
            while _CONTINUED.search(code) and index + 1 < len(physical):
                broken = broken or code.count('"') % 2 == 1
                index += 1
                following, comment = split_comment(physical[index]) if code.count('"') % 2 == 0 else (physical[index], None)
                code = _CONTINUED.sub(" ", code) + following.lstrip()
                if comment is not None:
                    comments.append((index + 1, comment))
        last = index + 1
        index += 1
        label = _LABEL.match(code)
        if label and label.group(1).casefold() not in _NO_LABEL:
            found.append(Statement(first, last, label.group(1), label=True))
            code = code[label.end():]
        if not code.strip():
            continue
        if is_single_line_if(code.strip()):
            found.append(Statement(first, last, code.strip(), broken))
            continue
        parts = split_statements(code)
        for part in parts:
            found.append(Statement(first, last, part, broken))
    return found, comments


_OPENERS = (
    ("if", re.compile(r"(?i)^If\b.*\bThen$")),
    ("select", re.compile(r"(?i)^Select\s+Case\b")),
    ("loop", re.compile(r"(?i)^(?:For|Do|While)\b")),
    ("with", re.compile(r"(?i)^With\b")),
)
_CLOSERS = {
    "if": re.compile(r"(?i)^End\s*If$"),
    "select": re.compile(r"(?i)^End\s+Select$"),
    "loop": re.compile(r"(?i)^(?:Next\b|Loop\b|Wend$)"),
    "with": re.compile(r"(?i)^End\s+With$"),
}


def build_tree(items: list[Statement]) -> tuple[list[Node], bool]:
    """Return the block tree and whether every block was opened and closed in order."""
    root: list[Node] = []
    open_blocks: list[tuple[Node, list[Node]]] = []
    current = root
    balanced = True
    for item in items:
        text = item.text
        top = open_blocks[-1][0] if open_blocks else None
        if top is not None and top.kind == "if":
            branch = re.match(r"(?i)^ElseIf\b(.*)\bThen$", text)
            if branch or text.casefold() == "else":
                current = []
                top.branches.append((branch.group(1).strip() if branch else "Else", current))
                continue
        if top is not None and top.kind == "select" and re.match(r"(?i)^Case\b", text):
            current = []
            top.branches.append((text, current))
            continue
        closing = next((kind for kind, pattern in _CLOSERS.items() if pattern.match(text)), None)
        if closing:
            count = 1
            if closing == "loop" and re.match(r"(?i)^Next\b.*,", text):
                count = text.count(",") + 1
            for _ in range(count):
                if not open_blocks or open_blocks[-1][0].kind != closing:
                    balanced = False
                    break
                node, current = open_blocks.pop()
                node.end_line = item.last
                if closing == "loop":
                    node.branches = [(text, [])]
            continue
        opening = next((kind for kind, pattern in _OPENERS if pattern.match(text)), None)
        node = Node(opening or "statement", item, end_line=item.last)
        current.append(node)
        if opening:
            open_blocks.append((node, current))
            if opening == "if":
                current = []
                node.branches.append((re.sub(r"(?i)^If\s+|\s+Then$", "", text), current))
            elif opening == "select":
                current = node.body
            else:
                current = node.body
    return root, balanced and not open_blocks
