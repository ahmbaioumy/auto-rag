"""Remove sensitive values from source text while preserving every character position."""
from __future__ import annotations

from dataclasses import dataclass
import re

_ASSIGNMENT = re.compile(r"(?i)(\b(?:password|passwd|pwd|token|access[_-]?token|api[_-]?key|client[_-]?secret|secret)[A-Za-z_]*\b\s*[:=]\s*)(\"\"[^\"\n]*\"\"|\"[^\"\n]*\"|'[^'\"\n]*'|[^\s;,\"']+)")
_AUTH = re.compile(r"(?i)(\bAuthorization\s*:\s*(?:Bearer|Basic)\s+)([A-Za-z0-9_./+=-]+)")
_USER_ID = re.compile(r"(?i)(\b(?:user\s*id|uid|username)\s*[:=]\s*)(\"\"[^\"\n]*\"\"|\"[^\"\n]*\"|'[^'\"\n]*'|[^\s;,\"']+)")
_URL_CREDENTIAL = re.compile(r"(?i)([A-Za-z0-9._%+-]+):([^\s/@:]+)@([A-Za-z0-9.-]+(?::\d+)?)")
_EMAIL = re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b")
_PRIVATE_ADDRESS = re.compile(r"\b(?:10(?:\.\d{1,3}){3}|192\.168(?:\.\d{1,3}){2}|172\.(?:1[6-9]|2\d|3[01])(?:\.\d{1,3}){2})\b")
_RANDOM_VALUE = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z0-9_./+=-]+(?![A-Za-z0-9_])")
_STRING_LITERAL = re.compile(r'"(?:[^"]|"")*"|\'(?:[^\']|\'\')*\'')
_SPLIT_SECRET = re.compile(r'(?i)\b(?:password|passwd|pwd|token|api[_-]?key|client[_-]?secret|secret)\s*[:=][ \t]*\'?"(?=[ \t]*(?:_[ \t]*\r?\n[ \t]*)?&)')
_NEXT_LITERAL = re.compile(r'[ \t]*(?:_[ \t]*\r?\n[ \t]*)?&[ \t]*(?:_[ \t]*\r?\n[ \t]*)?("(?:[^"\n]|"")*")')
_OPEN_CALL = re.compile(r"(?i)\.Open\s*(?:\((.*)\)|(.+))$")


@dataclass(frozen=True)
class RedactionHole:
    name: str
    kind: str
    start: int
    end: int


@dataclass(frozen=True)
class RedactionResult:
    text: str
    removed_count: int
    positions: tuple[tuple[int, int], ...]
    holes: tuple[RedactionHole, ...]


@dataclass(frozen=True)
class RedactionSettings:
    minimum_entropy_candidate_length: int = 24
    recommended_minimum_entropy_candidate_length: int = 32
    minimum_entropy_candidate_length_range: tuple[int, int] = (16, 128)
    minimum_entropy_candidate_length_topic: str = "rules.redaction"
    def __post_init__(self):
        lower, upper = self.minimum_entropy_candidate_length_range
        if not lower <= self.minimum_entropy_candidate_length <= upper:
            raise ValueError("redaction_setting_out_of_range")
        if not lower <= self.recommended_minimum_entropy_candidate_length <= upper:
            raise ValueError("redaction_recommendation_out_of_range")
        if not self.minimum_entropy_candidate_length_topic:
            raise ValueError("redaction_setting_topic_required")


DEFAULT_REDACTION_SETTINGS = RedactionSettings()


def _value_span(match: re.Match[str], group: int, name: str, text: str) -> tuple[int, int, str] | None:
    start, end = match.span(group)
    value = match.group(group)
    if name != "authorization":
        if value.startswith(("@", "?")):
            return None
        # in code (not inside a text) a name or a call is not a value: pwd = userPwd, pwd = Range("B2").Value
        line_before = text[text.rfind("\n", 0, start) + 1:start]
        in_code = not _inside_text_or_comment(text, start) and ";" not in line_before
        if in_code and re.match(r"[^\W\d][\w.]*(?:\(|$)|\.", value):
            return None
        if value.startswith('"') and not value.startswith('""') and line_before.count('"') % 2 == 1:
            return None  # this quote closes the text around the key: nothing stands behind "="
    while end > start and text[start] in "\"'":
        start += 1
    while end > start and text[end - 1] in "\"'":
        end -= 1
    if start >= end:
        return None
    return start, end, name


def _inside_text_or_comment(text: str, position: int) -> bool:
    before = text[text.rfind("\n", 0, position) + 1:position]
    return before.count('"') % 2 == 1 or "'" in re.sub(r'"[^"]*"', "", before)


def _looks_random(value: str, settings: "RedactionSettings") -> bool:
    """Long keys change between letters and digits many times; table and file names do not."""
    if len(value) < settings.minimum_entropy_candidate_length:
        return False
    changes = len(re.findall(r"(?<=[A-Za-z])(?=\d)|(?<=\d)(?=[A-Za-z])", value))
    return changes >= 3 and not value.startswith("//")


def redact_text(text: str, settings: RedactionSettings = DEFAULT_REDACTION_SETTINGS) -> RedactionResult:
    if not isinstance(text, str):
        raise TypeError("text_required")
    found: list[tuple[int, int, str]] = []
    for pattern in (_ASSIGNMENT, _AUTH, _USER_ID):
        for match in pattern.finditer(text):
            group = 2
            name = "authorization" if pattern is _AUTH else match.group(1).split("=", 1)[0].split(":", 1)[0].strip().casefold()
            candidate = _value_span(match, group, name, text)
            if candidate:
                found.append(candidate)
    for match in _URL_CREDENTIAL.finditer(text):
        found.append((match.start(1), match.end(3), "url_credentials"))
    for pattern, name in ((_EMAIL, "private_address"), (_PRIVATE_ADDRESS, "private_address")):
        found.extend((match.start(), match.end(), name) for match in pattern.finditer(text))
    for match in _RANDOM_VALUE.finditer(text):
        if _looks_random(match.group(0), settings) and _inside_text_or_comment(text, match.start()):
            found.append((match.start(), match.end(), "high_entropy_value"))

    for line_start, line in _line_spans(text):
        open_call = _OPEN_CALL.search(line)
        if not open_call:
            continue
        arguments = open_call.group(1) if open_call.group(1) is not None else open_call.group(2)
        arguments_start = line_start + open_call.start(1 if open_call.group(1) is not None else 2)
        quoted = False
        comma_positions = []
        position = 0
        while position < len(arguments):
            if arguments[position] == '"':
                if quoted and position + 1 < len(arguments) and arguments[position + 1] == '"':
                    position += 2
                    continue
                quoted = not quoted
            elif arguments[position] == "," and not quoted:
                comma_positions.append(position)
            position += 1
        if comma_positions:
            first_option = comma_positions[0]
            for literal in _STRING_LITERAL.finditer(arguments, first_option + 1):
                start, end = literal.span()
                if start < first_option + 1 or end - start <= 2:
                    continue
                found.append((arguments_start + start + 1, arguments_start + end - 1, "open_password_argument"))

    # A secret may follow a password marker in a literal split by VBA's concatenation operator:
    # "Password=" & "abc" & "def"
    for marker in _SPLIT_SECRET.finditer(text):
        position = marker.end()
        while True:
            literal = _NEXT_LITERAL.match(text, position)
            if not literal:
                break
            start, end = literal.span(1)
            found.append((start + 1, end - 1, "credential_value"))
            position = end

    found.sort(key=lambda item: (item[0], item[1]))
    merged: list[tuple[int, int, str]] = []
    for start, end, name in found:
        if start >= end:
            continue
        if merged and start < merged[-1][1]:
            prior_start, prior_end, prior_name = merged[-1]
            merged[-1] = (prior_start, max(prior_end, end), prior_name)
        else:
            merged.append((start, end, name))
    output = list(text)
    holes = []
    for start, end, name in merged:
        for index in range(start, end):
            if not output[index].isspace():
                output[index] = "█"
        holes.append(RedactionHole(name, "secret", start, end))
    return RedactionResult("".join(output), len(holes), tuple((start, end) for start, end, _ in merged), tuple(holes))


def _line_spans(text: str):
    offset = 0
    for line in text.splitlines(keepends=True):
        yield offset, line
        offset += len(line)
    if not text:
        return
