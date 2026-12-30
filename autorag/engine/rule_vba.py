"""Read VBA text without executing macros or compiled p-code.

The reader follows the steps of a procedure and keeps, for every text variable, all texts it can hold.
A query is "resolved" only when exactly one text is possible and every part of it is written in the code.
Everything else keeps a visible mark such as {{cell:B2}} at the place where something is missing."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
import re
from typing import Iterable

from autorag.engine.rule_redact import redact_text
from autorag.engine.rule_vba_lex import (
    NAME, Node, Statement, bare_name, build_tree, is_name, is_single_line_if, split_statements,
    statements, tokens, token_spans,
)

_PROC = re.compile(r"(?i)^\s*(?:(?:Public|Private|Friend|Static)\s+)*(Sub|Function|Property\s+(?:Get|Let|Set))\s+(" + NAME + r")")
_END = re.compile(r"(?i)^\s*End\s+(?:Sub|Function|Property)\s*$")
_DECL = re.compile(r"(?i)^\s*(?:(?:Public|Private|Friend|Global|Static)\s+)*(?:Declare|Const|Dim|Public|Private|Global|Type|Enum)\b")
_PARAM = re.compile(r"(?i)^\s*(?:(?:ByVal|ByRef|Optional|ParamArray)\s+)*(" + NAME + r")")
_SQL = re.compile(r"(?is)^[\s(]*(?:SELECT|WITH|INSERT\s+INTO|UPDATE|DELETE\s+FROM|EXEC(?:UTE)?)\b|\bSELECT\b.+\bFROM\b")
_A1 = re.compile(r"(?i)^\$?[A-Z]{1,3}\$?\d+(?::\$?[A-Z]{1,3}\$?\d+)?$")
_CONSTANTS = {"vbcrlf": "\r\n", "vbnewline": "\r\n", "vbcr": "\r", "vblf": "\n", "vbtab": "\t",
              "vbnullstring": "", "true": "True", "false": "False"}
_OPERATORS = {"+", "-", "*", "/", "\\", "^", "=", "<>", "<", ">", "<=", ">=", "mod", "and", "or", "not",
              "xor", "like", "is", "eqv", "imp"}
_SENDING = {"execute", "open", "openrecordset", "runsql", "commandtext", "copyfromrecordset", "querytables", "run",
            "ontime"}
# VBA's own functions: they change neither their arguments nor a variable
_BUILT_IN = frozenset("""abs array asc cbool cdate cdbl chr cint clng createobject cstr date dateadd datediff dateserial
datevalue day dir environ fix format getobject hex iif inputbox instr instrrev int isarray isdate isempty isnull
isnumeric join lbound lcase left len ltrim mid month monthname msgbox now nz replace right rnd round rtrim space split
sqr str strcomp string strreverse time timer timevalue timeserial hour minute second freefile trim typename ubound ucase val vartype weekday year range cells sheets
worksheets""".split())
_KEYWORDS = _OPERATORS | {"if", "then", "else", "to", "step", "in", "new", "case", "until", "while"}
_READ_ONLY_CALLS = {"msgbox", "debug", "len", "instr", "left", "right", "mid", "trim", "ucase", "lcase",
                    "format", "cstr", "clng", "replace", "split", "join", "isempty", "val"}


@dataclass(frozen=True)
class VBASettings:
    maximum_texts_per_variable: int = 8
    recommended_maximum_texts_per_variable: int = 8
    maximum_texts_per_variable_range: tuple[int, int] = (2, 64)
    maximum_texts_per_variable_topic: str = "rules.reading"

    def __post_init__(self):
        lower, upper = self.maximum_texts_per_variable_range
        if not lower <= self.maximum_texts_per_variable <= upper:
            raise ValueError("vba_setting_out_of_range")


DEFAULT_VBA_SETTINGS = VBASettings()


@dataclass(frozen=True)
class VBAHole:
    name: str
    kind: str
    locator: str


@dataclass(frozen=True)
class VBAAlternative:
    text: str
    condition: str
    holes: tuple[VBAHole, ...] = ()


@dataclass(frozen=True)
class VBAUnit:
    kind: str
    name: str
    module: str
    text: str
    locator: str
    state: str
    limitations: tuple[str, ...] = ()


@dataclass(frozen=True)
class VBACall:
    name: str
    state: str
    locator: str
    kind: str = "procedure"
    caller: str = ""


@dataclass(frozen=True)
class VBAProcedure:
    name: str
    module: str
    start_line: int
    end_line: int
    text: str
    calls: tuple[str, ...]
    sheets: tuple[str, ...]
    named_ranges: tuple[str, ...]
    files: tuple[str, ...]
    comments: tuple[str, ...]
    parameters: tuple[str, ...] = ()
    typed_parameters: tuple[tuple[str, str, bool, str | None], ...] = ()
    steps: tuple[tuple[int, str], ...] = ()


@dataclass(frozen=True)
class VBAQuery:
    procedure: str
    text: str
    state: str
    locator: str
    reason: str | None = None
    holes: tuple[VBAHole, ...] = ()
    alternatives: tuple[VBAAlternative, ...] = ()
    condition: str | None = None
    sink_kind: str = "query"


@dataclass(frozen=True)
class VBAResult:
    procedures: tuple[VBAProcedure, ...]
    queries: tuple[VBAQuery, ...]
    limitations: tuple[str, ...]
    removed_secret_count: int
    module_units: tuple[VBAUnit, ...] = ()
    calls: tuple[VBACall, ...] = ()
    redacted_positions: tuple[tuple[int, int], ...] = ()


@dataclass(frozen=True)
class _Option:
    text: str
    holes: tuple[VBAHole, ...] = ()
    condition: str = ""


@dataclass(frozen=True)
class _Value:
    options: tuple[_Option, ...]
    lines: frozenset[int] = frozenset()


@dataclass
class _State:
    values: dict[str, _Value]
    written: set[str] = field(default_factory=set)
    unsure: str = ""

    def copy(self) -> "_State":
        return _State(dict(self.values), set(), self.unsure)


def _mark(kind: str, name: str) -> str:
    return "{{" + f"{kind}:{name}" + "}}"


def _closing(words: list[str], start: int) -> int:
    depth = 0
    for index in range(start, len(words)):
        if words[index] == "(":
            depth += 1
        elif words[index] == ")":
            depth -= 1
            if depth == 0:
                return index
    return len(words) - 1


def _split_top(words: list[str], separator: str) -> list[list[str]]:
    parts: list[list[str]] = [[]]
    depth = 0
    for word in words:
        depth += (word == "(") - (word == ")")
        if depth == 0 and word == separator:
            parts.append([])
        else:
            parts[-1].append(word)
    return parts


def _column_name(number: int) -> str:
    name = ""
    while number > 0:
        number, rest = divmod(number - 1, 26)
        name = chr(65 + rest) + name
    return name


def _cell_reference(words: list[str]) -> str | None:
    """Range("B2").Value, Sheets("x").Cells(2, 3), [B2] -> "B2", "x!B2"."""
    if len(words) >= 3 and words[0] == "[" and words[-1] == "]":
        return "".join(words[1:-1])
    sheet, index, found = "", 0, None
    while index < len(words):
        word = bare_name(words[index])
        called = index + 1 < len(words) and words[index + 1] == "("
        if word in {"worksheets", "sheets"} and called:
            end = _closing(words, index + 1)
            sheet = "".join(words[index + 2:end]).strip('"')
            index = end + 1
        elif word == "range" and called:
            end = _closing(words, index + 1)
            found = "".join(words[index + 2:end]).replace('"', "")
            index = end + 1
        elif word == "cells" and called:
            end = _closing(words, index + 1)
            places = _split_top(words[index + 2:end], ",")
            if len(places) == 2 and all(len(part) == 1 and part[0].isdigit() for part in places):
                found = f"{_column_name(int(places[1][0]))}{places[0][0]}"
            else:
                found = f"Cells({''.join(words[index + 2:end])})"
            index = end + 1
        elif word in {"value", "value2", "text", "thisworkbook", "activeworkbook", "activesheet", "."}:
            index += 1
        elif index + 1 < len(words) and words[index + 1] == "." and found is None:
            sheet = sheet or words[index]
            index += 1
        else:
            return None
    if found is None:
        return None
    return f"{sheet}!{found}" if sheet else found


class _Reader:
    def __init__(self, module: str, project: set[str], settings: VBASettings, secrets):
        self.module = module
        self.project = project
        self.settings = settings
        self.secrets = secrets
        self.constants: dict[str, _Value] = {}
        self.module_names: set[str] = set()
        self.queries: list[VBAQuery] = []
        self.calls: list[VBACall] = []

    def start_procedure(self, name: str, parameters: set[str], first: int, module_unsure: str) -> None:
        self.name = name
        self.first = first
        self.parameters = parameters
        self.locals: set[str] = set(parameters)
        self.with_stack: list[str] = []
        self.conditions: list[str] = []
        self.loop_depth = 0
        self.nesting = 0
        self.jumps = module_unsure
        self.steps: list[tuple[int, str]] = []
        self.files: list[str] = []

    # ----- values -----

    def place(self, first: int, last: int | None = None) -> str:
        return f"{self.module}:{first}" if last in (None, first) else f"{self.module}:{first}-{last}"

    def hole(self, kind: str, name: str, line: int) -> _Value:
        option = _Option(_mark(kind, name), (VBAHole(name, kind, f"{self.module}:{line}"),))
        return _Value((option,), frozenset((line,)))

    def join(self, left: _Value, right: _Value, line: int) -> _Value:
        lines = left.lines | right.lines
        combined: dict[tuple, _Option] = {}
        for first in left.options:
            for second in right.options:
                condition = " and ".join(part for part in (first.condition, second.condition) if part)
                option = _Option(first.text + second.text, tuple(dict.fromkeys(first.holes + second.holes)), condition)
                combined.setdefault((option.text, option.holes), option)
        if len(combined) > self.settings.maximum_texts_per_variable:
            return replace(self.hole("variable", "too_many_possible_texts", line), lines=lines)
        return _Value(tuple(combined.values()), lines)

    def expression(self, words: list[str], state: _State, line: int) -> _Value:
        """Only '&' between written texts and known values is followed; every other part is one hole."""
        if not words:
            return self.hole("variable", "empty_expression", line)
        result = _Value((_Option(""),), frozenset())
        for part in _split_top(words, "&"):
            result = self.join(result, self.operand(part, state, line), line)
        return result

    def operand(self, words: list[str], state: _State, line: int) -> _Value:
        if not words:
            return self.hole("function", "expression", line)
        if words[0] == "(" and _closing(words, 0) == len(words) - 1:
            return self.expression(words[1:-1], state, line)
        here = frozenset((line,))
        if len(words) == 1:
            word = words[0]
            if word.startswith('"'):
                if word.count('"') % 2:
                    return self.hole("function", "broken_text", line)
                return _Value((_Option(word[1:-1].replace('""', '"')),), here)
            if re.fullmatch(r"\d{1,15}", word):
                return _Value((_Option(str(int(word))),), here)
            if is_name(word):
                name = bare_name(word)
                if name in state.values:
                    return state.values[name]
                if name in self.constants and name not in self.locals:
                    return self.constants[name]
                if name in _CONSTANTS:
                    return _Value((_Option(_CONSTANTS[name]),), here)
                if name in self.parameters:
                    return self.hole("parameter", word, line)
                return self.hole("function" if name in self.project else "variable", word, line)
            return self.hole("function", "expression", line)
        depth = 0
        for word in words:
            depth += (word == "(") - (word == ")")
            if depth == 0 and word.casefold() in _OPERATORS:
                return self.hole("function", "expression", line)
        cell = _cell_reference(self.with_prefix(words))
        if cell is not None:
            return self.hole("cell", cell, line)
        if is_name(words[0]):
            if words[1] == "(":
                replaced = self.replaced(words, state, line)
                return replaced or self.hole("function", words[0], line)
            return self.hole("variable", "".join(words), line)
        return self.hole("function", "expression", line)

    def replaced(self, words: list[str], state: _State, line: int) -> _Value | None:
        """Replace(template, "written search", value) on a template that is fully written in the code."""
        if bare_name(words[0]) != "replace" or "replace" in self.project or _closing(words, 1) != len(words) - 1:
            return None
        arguments = _split_top(words[2:-1], ",")
        if len(arguments) != 3 or not self.binary_compare:
            return None
        template, search, value = (self.expression(part, state, line) for part in arguments)
        if len(search.options) != 1 or search.options[0].holes or not search.options[0].text:
            return None
        if any(option.holes for option in template.options):
            return None
        options: dict[tuple, _Option] = {}
        for first in template.options:
            pieces = first.text.split(search.options[0].text)
            for second in value.options:
                used = len(pieces) > 1
                condition = " and ".join(part for part in (first.condition, second.condition if used else "") if part)
                option = _Option(second.text.join(pieces), second.holes if used else (), condition)
                options.setdefault((option.text, option.holes), option)
        if len(options) > self.settings.maximum_texts_per_variable:
            return None
        return _Value(tuple(options.values()), template.lines | search.lines | value.lines | {line})

    def joined_array(self, words: list[str]) -> list[str]:
        """Excel joins the parts of CommandText = Array(...) without anything between them."""
        if (len(words) < 3 or bare_name(words[0]) != "array" or "array" in self.project or words[1] != "("
                or _closing(words, 1) != len(words) - 1):
            return words
        joined: list[str] = []
        for part in _split_top(words[2:-1], ","):
            joined += (["&"] if joined else []) + ["(", *part, ")"]
        return joined or words

    def with_prefix(self, words: list[str]) -> list[str]:
        if words and words[0] == "." and self.with_stack:
            return tokens(self.with_stack[-1]) + words
        return words

    def assign(self, name: str, value: _Value, state: _State) -> None:
        state.values[name] = value
        state.written.add(name)

    def forget(self, name: str, state: _State, line: int, shown: str | None = None) -> None:
        self.assign(name, self.hole("variable", shown or name, line), state)

    def side_effects(self, words: list[str], state: _State, line: int, procedure_call: bool) -> None:
        """A call into the project may change its arguments (ByRef) and every module variable."""
        called = []
        for index, word in enumerate(words):
            if not is_name(word) or (index + 1 < len(words) and words[index + 1] in ("=", ":=")):
                continue
            name = bare_name(word)
            if index >= 2 and words[index - 1] == "." and bare_name(words[index - 2]) in {"application", "debug", "err"}:
                continue
            # a function of another module that is not among the given files looks like any other call
            elsewhere = (index + 1 < len(words) and words[index + 1] == "(" and (index == 0 or words[index - 1] != ".")
                         and name not in _BUILT_IN and name not in self.locals and name not in state.values
                         and name not in _KEYWORDS)
            if name in self.project or elsewhere:
                called.append((word, index))
        if not called and not procedure_call:
            return
        first = called[0][1] if called else 0
        for index in range(first + 1, len(words)):
            word = words[index]
            name = bare_name(word) if is_name(word) else ""
            alone = words[index - 1] != "." and (index + 1 >= len(words) or words[index + 1] != ".")
            if name in state.values and alone:
                self.forget(name, state, line, word)
        for name in [item for item in state.values if item not in self.locals]:
            self.forget(name, state, line)
        for word, _ in called:
            if not any(call.name == word and call.locator == self.place(line) and call.caller == self.name for call in self.calls):
                state_of_call = "resolved" if bare_name(word) in self.project else "unresolved"
                self.calls.append(VBACall(word, state_of_call, self.place(line), "procedure", self.name))
                self.steps.append((line, f"calls {word}"))

    # ----- queries -----

    def record(self, words: list[str], state: _State, statement: Statement, kind: str, subject: str = "") -> None:
        if kind in {"command_text", "query_table"}:
            words = self.joined_array(words)
        value = self.expression(words, state, statement.first)
        if statement.broken:
            value = self.hole("function", "broken_text", statement.first)
        bare = len(words) == 1 and is_name(words[0]) and bare_name(words[0]) in state.values
        # the line that sets CommandText belongs to the query; a line that only sends it does not
        bare = bare and kind != "command_text"
        lines = value.lines if bare else value.lines | frozenset(range(statement.first, statement.last + 1))
        lines = lines or frozenset((statement.first,))
        looks = any(_SQL.search(option.text) for option in value.options)
        named = any(re.search(r"(?i)sql|query|qry", word) for word in words if is_name(word))
        if not looks:
            if kind in {"open_file", "copyfromrecordset"}:
                return
            if kind == "open" and not (named or subject.startswith(("rs", "rec"))):
                return
            if kind == "procedure_argument" and not named:
                return
        holes = [hole for option in value.options for hole in option.holes]
        if any("█" in option.text for option in value.options):
            for secret in self.secrets:
                if secret[0] in lines:
                    holes.append(VBAHole(secret[1], "secret", f"{self.module}:{secret[0]}"))
            if not any(hole.kind == "secret" for hole in holes):
                holes.append(VBAHole("secret", "secret", self.place(statement.first)))
        if self.loop_depth:
            holes.append(VBAHole("loop_iteration", "variable", self.place(statement.first, statement.last)))
        unsure = self.jumps or state.unsure
        if unsure:
            holes.append(VBAHole(unsure, "variable", self.place(self.first, statement.last)))
        alternatives = ()
        if len(value.options) > 1:
            alternatives = tuple(VBAAlternative(option.text, option.condition or "not stated", option.holes)
                                 for option in value.options)
        text = value.options[0].text
        resolved = not holes and not alternatives and bool(text.strip())
        query = VBAQuery(self.name, text, "resolved" if resolved else "unresolved",
                         self.place(min(lines), max(lines)), None if resolved else "dynamic_or_conditional_query",
                         tuple(dict.fromkeys(holes)), alternatives,
                         self.conditions[-1] if self.conditions else None, kind)
        self.queries.append(query)
        self.steps.append((statement.first, f"sends query {len(self.queries)} ({kind})"))

    def find_sinks(self, words: list[str], state: _State, statement: Statement) -> bool:
        found = False
        for index, word in enumerate(words):
            method = bare_name(word) if is_name(word) else ""
            if method not in {"execute", "open", "openrecordset", "runsql", "copyfromrecordset", "add"}:
                continue
            chain = [bare_name(item) for item in self.with_prefix(words[:index]) if is_name(item)]
            if method == "add" and "querytables" not in chain:
                continue
            if index == 0 or words[index - 1] != ".":
                continue
            rest = words[index + 1:]
            if rest and rest[0] == "(":
                rest = rest[1:_closing(rest, 0)]
            arguments = [part for part in _split_top(rest, ",") if part]
            if not arguments:
                continue
            chosen = None
            for argument in arguments:
                if len(argument) > 2 and argument[1] == ":=" and bare_name(argument[0]) in {"source", "commandtext", "sql", "query"}:
                    chosen = argument[2:]
            if method == "add":
                if chosen is None and len(arguments) > 2:
                    chosen = arguments[2]
                if chosen is None:
                    continue
                kind = "query_table"
            else:
                chosen = chosen or (arguments[0][2:] if len(arguments[0]) > 2 and arguments[0][1] == ":=" else arguments[0])
                kind = method
            subject = chain[-1] if chain else ""
            if method == "open" and ("workbooks" in chain or "documents" in chain):
                self.note_file(chosen, state, statement, "opens")
                found = True
                continue
            found = True
            self.record(chosen, state, statement, kind, subject)
        return found

    def note_file(self, words: list[str], state: _State, statement: Statement, verb: str) -> None:
        value = self.expression(words, state, statement.first)
        text = value.options[0].text + (" (and other names)" if len(value.options) > 1 else "")
        self.files.append(text)
        self.steps.append((statement.first, f"{verb} file {text}"))

    def find_files(self, words: list[str], state: _State, statement: Statement) -> None:
        if words and bare_name(words[0]) == "open" and "for" in [word.casefold() for word in words]:
            end = [word.casefold() for word in words].index("for")
            self.note_file(words[1:end], state, statement, "opens")
        for index, word in enumerate(words):
            verb = {"saveas": "saves", "savecopyas": "saves", "exportasfixedformat": "exports", "kill": "deletes",
                    "filecopy": "copies", "transferspreadsheet": "exchanges"}.get(bare_name(word) if is_name(word) else "")
            if not verb:
                continue
            rest = words[index + 1:]
            if rest and rest[0] == "(":
                rest = rest[1:_closing(rest, 0)]
            arguments = [part for part in _split_top(rest, ",") if part]
            if not arguments:
                continue
            chosen = next((part[2:] for part in arguments if len(part) > 2 and part[1] == ":=" and bare_name(part[0]) == "filename"),
                          arguments[0])
            self.note_file(chosen, state, statement, verb)

    # ----- statements -----

    def declare(self, words: list[str], state: _State, statement: Statement) -> None:
        keyword = words[0].casefold()
        rest = words[1:]
        if rest and rest[0].casefold() == "const":
            keyword, rest = "const", rest[1:]
        for item in _split_top(rest, ","):
            if not item or not is_name(item[0]):
                continue
            name = bare_name(item[0])
            self.locals.add(name)
            kind = next((bare_name(item[i + 1]) for i, word in enumerate(item[:-1]) if word.casefold() == "as"), "")
            if keyword == "const" and "=" in item and not statement.broken:
                self.assign(name, self.expression(item[item.index("=") + 1:], state, statement.first), state)
            elif keyword == "dim" and "(" not in item and (kind in {"string", "variant"} or (not kind and item[0][-1] not in "%&!#@")):
                self.assign(name, _Value((_Option(""),), frozenset()), state)
                if self.loop_depth:
                    state.written.discard(name)
            else:
                self.forget(name, state, statement.first, item[0])

    def statement(self, statement: Statement, state: _State) -> None:
        text = statement.text
        line = statement.first
        if statement.label:
            state.unsure = state.unsure or "jump_label"
            return
        if is_single_line_if(text):
            self.single_line_if(statement, state)
            return
        words = tokens(text)
        if not words:
            return
        head = words[0].casefold()
        if head == "on" and len(words) > 2 and words[1].casefold() == "error":
            if words[2].casefold() == "resume":
                state.unsure = "errors_are_skipped"
                self.steps.append((line, "continues after errors"))
            return
        if head in {"goto", "gosub", "resume", "on", "return"}:
            state.unsure = state.unsure or "jump"
            return
        if head == "exit":
            if not self.nesting and len(words) > 1 and words[1].casefold() in {"sub", "function", "property"}:
                state.unsure = state.unsure or "after_exit"
            return
        if head in {"dim", "const", "static", "redim"}:
            self.declare(words, state, statement)
            return
        if head in {"mid", "lset", "rset", "input", "line", "get", "erase"} and len(words) > 1 and words[1] != "=":
            for word in words[1:]:
                if is_name(word) and bare_name(word) in state.values:
                    self.forget(bare_name(word), state, line, word)
            return
        if head in {"set", "let"}:
            words = words[1:]
        application = self.with_prefix(words)
        if len(application) > 2 and bare_name(application[0]) == "application" and bare_name(application[2]) in {"run", "ontime"}:
            self.application_call(application, state, statement)
            return
        self.find_files(words, state, statement)

        equals = self.assignment_place(words)
        if equals is not None:
            target, source = words[:equals], words[equals + 1:]
            if self.find_sinks(source, state, statement):
                self.side_effects(source, state, line, False)
                if len(target) == 1 and is_name(target[0]):
                    self.forget(bare_name(target[0]), state, line, target[0])
                return
            self.side_effects(source, state, line, False)
            full = self.with_prefix(target)
            if bare_name(full[-1]) == "commandtext":
                self.record(source, state, statement, "command_text")
                return
            if len(target) == 1 and is_name(target[0]):
                name = bare_name(target[0])
                value = self.expression(source, state, line)
                if statement.broken:
                    value = self.hole("function", "broken_text", line)
                lines = value.lines
                if not (len(source) == 1 and is_name(source[0]) and bare_name(source[0]) in state.values):
                    lines = lines | frozenset(range(statement.first, statement.last + 1))
                self.assign(name, _Value(value.options, lines), state)
                if name in self.project and name != self.name.casefold():
                    self.side_effects([target[0]], state, line, True)
                cell = _cell_reference(self.with_prefix(source))
                self.steps.append((line, f"reads cell {cell} into {target[0]}" if cell else f"sets {target[0]}"))
                return
            if is_name(target[0]) and len(target) > 1 and target[1] == "(" and bare_name(target[0]) in self.locals:
                self.forget(bare_name(target[0]), state, line, target[0])
            cell = _cell_reference(full)
            if cell:
                self.steps.append((line, f"writes cell {cell}"))
            return

        sink = self.find_sinks(words, state, statement)
        head = bare_name(words[0]) if is_name(words[0]) else ""
        if head == "call" and len(words) > 1:
            words, head = words[1:], bare_name(words[1])
        if head in self.project and (len(words) == 1 or words[1] != "."):
            arguments = words[1:]
            if arguments and arguments[0] == "(" and _closing(arguments, 0) == len(arguments) - 1:
                arguments = arguments[1:-1]
            for argument in _split_top(arguments, ","):
                if argument and head not in self.silent:
                    before = len(self.queries)
                    self.record(argument, state, statement, "procedure_argument")
                    if len(self.queries) > before:
                        break
            self.side_effects(words, state, line, True)
            return
        self.side_effects(words, state, line, False)
        if sink or head in _READ_ONLY_CALLS:
            return
        # any other statement: what it names may be different afterwards, and so may the module's variables
        for index, word in enumerate(words[1:], 1):
            name = bare_name(word) if is_name(word) else ""
            alone = words[index - 1] != "." and (index + 1 >= len(words) or words[index + 1] != ".")
            if name in state.values and alone:
                self.forget(name, state, line, word)
        member_call = len(words) > 1 and words[1] == "."
        for name in [item for item in state.values if item not in self.locals
                     and (item in self.module_names or not member_call)]:
            self.forget(name, state, line)

    @staticmethod
    def assignment_place(words: list[str]) -> int | None:
        """Position of '=' when the statement is `target = value`."""
        index = 1 if words and words[0] == "." else 0
        while index < len(words):
            if words[index] == "(":
                index = _closing(words, index) + 1
            elif is_name(words[index]):
                index += 1
            else:
                return None
            if index >= len(words):
                return None
            if words[index] == "=":
                return index
            if words[index] == ".":
                index += 1
            elif words[index] != "(":
                return None
        return None

    def application_call(self, words: list[str], state: _State, statement: Statement) -> None:
        method = bare_name(words[2])
        rest = words[3:]
        if rest and rest[0] == "(":
            rest = rest[1:_closing(rest, 0)]
        arguments = _split_top(rest, ",")
        position = 1 if method == "ontime" else 0
        argument = arguments[position] if len(arguments) > position else []
        if len(argument) > 2 and argument[1] == ":=":
            argument = argument[2:]
        literal = len(argument) == 1 and argument[0].startswith('"')
        called = argument[0].strip('"').split("!")[-1].split(".")[-1] if literal else "".join(argument) or "unknown"
        known = literal and called.casefold() in self.project
        self.calls.append(VBACall(called, "resolved" if literal else "unresolved",
                                  self.place(statement.first, statement.last), method, self.name))
        self.steps.append((statement.first, f"calls {called}" if literal else f"calls a procedure named by {called}"))
        if known or not literal:
            self.side_effects(words, state, statement.first, True)

    def single_line_if(self, statement: Statement, state: _State) -> None:
        spans = token_spans(statement.text)
        thens = [item for item in spans if item[0].casefold() == "then"]
        condition_end, body_start = thens[0][1], thens[0][2]
        condition = statement.text[2:condition_end].strip()
        body = statement.text[body_start:]
        if len(thens) > 1:
            state.unsure = state.unsure or "nested_one_line_if"
            for word in tokens(body):
                if is_name(word) and bare_name(word) in state.values:
                    self.forget(bare_name(word), state, statement.first, word)
        other = None
        for word, first, end in token_spans(body):
            if word.casefold() == "else":
                body, other = body[:first], body[end:]
                break
        branches = [(condition, self.one_line_nodes(body, statement))]
        if other is not None:
            branches.append(("Else", self.one_line_nodes(other, statement)))
        self.branch(branches, state, statement)

    @staticmethod
    def one_line_nodes(text: str, statement: Statement) -> list[Node]:
        return [Node("statement", replace(statement, text=part)) for part in split_statements(text)]

    # ----- blocks -----

    def branch(self, branches: list[tuple[str, list[Node]]], state: _State, statement: Statement) -> None:
        for condition, _ in branches:
            self.side_effects(tokens(condition), state, statement.first, False)
        results = []
        for condition, body in branches:
            inner = state.copy()
            self.conditions.append(condition)
            self.nesting += 1
            self.steps.append((statement.first, "otherwise" if condition == "Else" else f"when {condition}"))
            self.run(body, inner)
            self.nesting -= 1
            self.conditions.pop()
            results.append((condition, inner))
        if not any(condition == "Else" or condition.casefold().startswith("case else") for condition, _ in branches):
            results.append(("no branch taken", state.copy()))
        written = set().union(*(inner.written for _, inner in results))
        state.unsure = next((inner.unsure for _, inner in results if inner.unsure), state.unsure)
        for name in written:
            options: dict[tuple, _Option] = {}
            lines: frozenset[int] = frozenset()
            for condition, inner in results:
                value = inner.values.get(name) or self.hole("variable", name, statement.first)
                lines |= value.lines
                for option in value.options:
                    options.setdefault((option.text, option.holes), replace(option, condition=condition))
            if len(options) > self.settings.maximum_texts_per_variable:
                self.forget(name, state, statement.first, "too_many_possible_texts")
                continue
            merged = tuple(options.values())
            if len(merged) == 1:
                merged = (replace(merged[0], condition=""),)
            self.assign(name, _Value(merged, lines), state)

    def loop(self, node: Node, state: _State) -> None:
        statement = node.statement
        words = tokens(statement.text)
        ending = node.branches[0][0] if node.branches else ""
        self.side_effects(words, state, statement.first, False)
        inner = state.copy()
        counter = None
        if len(words) > 1 and words[0].casefold() == "for":
            position = 2 if words[1].casefold() == "each" else 1
            if len(words) > position and is_name(words[position]):
                counter = words[position]
                self.locals.add(bare_name(counter))
                self.forget(bare_name(counter), inner, statement.first, counter)
        label = statement.text if words[0].casefold() != "do" or len(words) > 1 else ending
        self.steps.append((statement.first, f"repeats: {label}"))
        self.loop_depth += 1
        self.nesting += 1
        self.conditions.append(label)
        self.run(node.body, inner)
        self.conditions.pop()
        self.nesting -= 1
        self.loop_depth -= 1
        state.unsure = inner.unsure
        for name in inner.written:
            if counter and name == bare_name(counter):
                self.forget(name, state, statement.first, counter)
                continue
            value = inner.values[name]
            mark = self.hole("variable", f"{name} (built in a loop)", statement.first)
            options = tuple(_Option(option.text + mark.options[0].text,
                                    tuple(dict.fromkeys(option.holes + mark.options[0].holes)), option.condition)
                            for option in value.options)
            self.assign(name, _Value(options, value.lines), state)

    def run(self, nodes: list[Node], state: _State) -> None:
        for node in nodes:
            if node.kind == "statement":
                self.statement(node.statement, state)
            elif node.kind == "if":
                self.branch(node.branches, state, node.statement)
            elif node.kind == "select":
                # statements between "Select Case" and the first "Case" are not valid VBA
                self.branch(node.branches, state, node.statement)
            elif node.kind == "loop":
                self.loop(node, state)
            elif node.kind == "with":
                subject = node.statement.text[4:].strip()
                if subject.startswith(".") and self.with_stack:
                    subject = self.with_stack[-1] + subject
                self.side_effects(tokens(subject), state, node.statement.first, False)
                self.find_sinks(tokens(subject), state, node.statement)
                self.with_stack.append(subject)
                self.run(node.body, state)
                self.with_stack.pop()


def _parameters(header: str) -> tuple[tuple[str, str, bool, str | None], ...]:
    words = tokens(header)
    if "(" not in words:
        return ()
    start = words.index("(")
    inside = words[start + 1:_closing(words, start)]
    found = []
    for part in _split_top(inside, ","):
        text = " ".join(part)
        match = _PARAM.match(text)
        if not match:
            continue
        type_match = re.search(r"(?i)\bAs\s+(String|Byte|Integer|Long|LongLong|Single|Double|Currency|Decimal|Date|Boolean)\b", text)
        type_name = type_match.group(1).casefold() if type_match else "text"
        kind = {"date": "date", "boolean": "bool", "byte": "int", "integer": "int", "long": "int", "longlong": "int",
                "single": "decimal", "double": "decimal", "currency": "decimal", "decimal": "decimal"}.get(type_name, "text")
        default = "".join(part[part.index("=") + 1:]) if "=" in part else None
        optional = any(word.casefold() == "optional" for word in part)
        found.append((match.group(1), kind, not optional, default))
    return tuple(found)


def _secret_lines(redacted) -> list[tuple[int, str]]:
    return [(redacted.text.count("\n", 0, hole.start) + 1, hole.name) for hole in redacted.holes]


def procedure_names(source: str) -> set[str]:
    return {match.group(2) for item in statements(source)[0] if (match := _PROC.match(item.text))}


def silent_procedures(source: str, project: set[str]) -> set[str]:
    """Procedures that send nothing and call nothing of the project: a text given to them is not a query yet."""
    found, name, sends = set(), "", False
    for item in statements(source)[0]:
        match = _PROC.match(item.text)
        if match and not name:
            name, sends = match.group(2).casefold(), False
        elif name and _END.match(item.text):
            if not sends:
                found.add(name)
            name = ""
        elif name:
            words = [bare_name(word) for word in tokens(item.text) if is_name(word)]
            sends = sends or any(word in project or word in _SENDING for word in words)
    return found


def parse_vba_text(source: str, module: str, project_procedures: Iterable[str] = (),
                   settings: VBASettings = DEFAULT_VBA_SETTINGS, project_silent: Iterable[str] = ()) -> VBAResult:
    redacted = redact_text(source)
    items, comments = statements(redacted.text)
    project = {name.casefold() for name in project_procedures}
    project.update(match.group(2).casefold() for item in items if (match := _PROC.match(item.text)))
    module_unsure = "conditional_compilation" if any(item.text.startswith("#") for item in items) else ""
    reader = _Reader(module, project, settings, _secret_lines(redacted))
    reader.binary_compare = not any(re.match(r"(?i)^\s*Option\s+Compare\s+(?!Binary\b)", item.text) for item in items)
    reader.silent = {name.casefold() for name in project_silent} | silent_procedures(redacted.text, project)
    physical = redacted.text.splitlines()

    blocks: list[tuple[re.Match, list[Statement], bool]] = []
    outside: list[Statement] = []
    current: list[Statement] | None = None
    header = None
    for item in items:
        match = _PROC.match(item.text)
        if current is None and match:
            header, current = match, [item]
        elif current is None:
            outside.append(item)
        elif _END.match(item.text):
            current.append(item)
            blocks.append((header, current, True))
            current = None
        else:
            current.append(item)
    if current is not None:
        blocks.append((header, current, False))

    module_units: list[VBAUnit] = []
    empty = _State({})
    reader.start_procedure("<module>", set(), 1, module_unsure)
    for item in outside:
        text = item.text
        words = tokens(text)
        option = text.casefold().startswith(("option ", "attribute "))
        if not option and not _DECL.match(text):
            continue
        constant = re.match(r"(?i)^(?:(?:Public|Private|Friend|Global)\s+)*Const\s+(" + NAME + ")", text)
        declared = re.search(r"(?i)\b(?:Function|Sub|Const|Dim|Public|Private|Global|Type|Enum)\s+(?:PtrSafe\s+)?(" + NAME + ")", text)
        name = constant.group(1) if constant else declared.group(1) if declared else "module_text"
        kind, state, limitations = "module", "unresolved", ("module_declaration_not_fully_interpreted",)
        if re.search(r"(?i)\bDeclare\b", text):
            kind, state, limitations = "declare", "unsupported", ("external_declaration_not_resolved",)
        elif constant and "=" in words and not item.broken:
            start = words.index("=") + 1
            value = reader.expression(_split_top(words[start:], ",")[0], empty, item.first)
            reader.constants[constant.group(1).casefold()] = value
            known = len(value.options) == 1 and not value.options[0].holes and not module_unsure
            state, limitations = ("resolved", ()) if known else ("unresolved", ("constant_value_unresolved",))
        elif option:
            state, limitations = "resolved", ()
        else:
            reader.module_names.update(bare_name(part[0]) for part in _split_top(words[1:], ",") if part and is_name(part[0]))
            reader.module_names.add(name.casefold())
        module_units.append(VBAUnit(kind, name, module, text, reader.place(item.first, item.last) if item.first != item.last
                                    else f"{module}:{item.first}-{item.last}", state, limitations))

    procedures: list[VBAProcedure] = []
    spans: list[tuple[int, int]] = []
    for match, body, closed in blocks:
        name = match.group(2)
        first, last = body[0].first, body[-1].last
        spans.append((first, last))
        parameters = _parameters(body[0].text)
        inner = body[1:-1] if closed else body[1:]
        tree, balanced = build_tree(inner)
        reader.start_procedure(name, {item[0].casefold() for item in parameters}, first, module_unsure)
        state = _State({})
        if not balanced or not closed:
            reader.jumps = "block_structure_not_read"
        elif any(re.search(r"(?i)\b(?:GoTo|GoSub)\s+(?!0\b)|^Resume\b", re.sub(r'"[^"]*"', '""', item.text))
                 and not re.match(r"(?i)^On\s+Error\s+GoTo\b", item.text) for item in inner):
            reader.jumps = "jump"
        calls_before = len(reader.calls)
        reader.run(tree, state)
        code = "\n".join(item.text for item in body)
        procedure_text = "\n".join(physical[first - 1:last])
        sheets = tuple(sorted(set(re.findall(r'(?i)(?:Worksheets|Sheets)\s*\(\s*"([^"]+)"', code))))
        ranges = set(re.findall(r'(?i)Range\s*\(\s*"([^"]+)"', code))
        procedures.append(VBAProcedure(
            name, module, first, last, procedure_text,
            tuple(sorted({call.name for call in reader.calls[calls_before:]})), sheets,
            tuple(sorted(item for item in ranges if not _A1.match(item))), tuple(dict.fromkeys(reader.files)),
            tuple(comment for line, comment in comments if first <= line <= last),
            tuple(sorted(item[0].casefold() for item in parameters)), parameters, tuple(reader.steps),
        ))
        if match.group(1).casefold().startswith("property"):
            module_units.append(VBAUnit("property", name, module, procedure_text, f"{module}:{first}-{last}",
                                        "unresolved", ("property_body_not_fully_interpreted",)))
        if not closed:
            module_units.append(VBAUnit("procedure", name, module, procedure_text, f"{module}:{first}-{last}",
                                        "unresolved", ("unclosed_procedure",)))

    evidence = "\n".join(line for number, line in enumerate(physical, 1)
                         if not any(first <= number <= last for first, last in spans))
    if evidence.strip():
        module_units.append(VBAUnit("module", "module_text", module, evidence, f"{module}:1-{len(physical)}",
                                    "unresolved", ("module_level_logic_not_fully_interpreted",)))
    for line, _ in _secret_lines(redacted):
        module_units.append(VBAUnit("module", "redacted_secret", module, "", f"{module}:{line}",
                                    "unresolved", ("secret_removed",)))
    limitations = ("unclosed_procedure",) if any(not closed for _, _, closed in blocks) else ()
    return VBAResult(tuple(procedures), tuple(reader.queries), limitations, redacted.removed_count,
                     tuple(module_units), tuple(reader.calls), redacted.positions)


def extract_vba(path: str | bytes, source_name: str | None = None) -> VBAResult:
    """Macros of a workbook file (xlsm, xlsb, xls); see rule_vba_file."""
    from autorag.engine.rule_vba_file import extract_vba as read_file
    return read_file(path, source_name)
