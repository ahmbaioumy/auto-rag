"""Read VBA text without executing macros or compiled p-code."""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Iterable

from autorag.engine.rule_redact import redact_text

_PROC = re.compile(r"(?i)^\s*(?:(?:Public|Private|Friend|Static)\s+)*(Sub|Function|Property\s+(?:Get|Let|Set))\s+([A-Za-z_]\w*)\b")
_END = re.compile(r"(?i)^\s*End\s+(?:Sub|Function|Property)\s*$")
_DECL = re.compile(r"(?i)^\s*(?:(?:Public|Private|Friend|Global|Static)\s+)*(Declare\b.*|(?:Const|Dim|Public|Private|Global)\b.*)$")
_ASSIGN = re.compile(r"(?i)^\s*(?:(?:Set|Let|Const)\s+)?([A-Za-z_]\w*)\s*=\s*(.*?)\s*$")
_TOKEN = re.compile(r'\s*("(?:[^"]|"")*"|[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*|\d+(?:\.\d+)?|&|[^\s])\s*')
_SQL = re.compile(r"(?i)\b(?:SELECT|WITH|INSERT\s+INTO|UPDATE|DELETE\s+FROM)\b")
_PARAM = re.compile(r"(?i)^\s*(?:ByVal\s+|ByRef\s+|Optional\s+|ParamArray\s+)*([A-Za-z_]\w*)\b")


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
class _Line:
    first: int
    last: int
    text: str


@dataclass(frozen=True)
class _Value:
    text: str
    holes: tuple[VBAHole, ...]
    first: int
    alternatives: tuple[VBAAlternative, ...] = ()
    in_loop: bool = False
    source_lines: tuple[int, ...] = ()


def _without_comment(line: str) -> tuple[str, str | None]:
    quoted = False
    index = 0
    while index < len(line):
        char = line[index]
        if char == '"':
            if quoted and index + 1 < len(line) and line[index + 1] == '"':
                index += 2
                continue
            quoted = not quoted
        elif not quoted and char == "'":
            return line[:index], line[index + 1:].strip()
        elif not quoted and (index == 0 or line[index - 1].isspace()) and line[index:index + 3].casefold() == "rem" and (index + 3 == len(line) or line[index + 3].isspace()):
            return line[:index], line[index + 3:].strip()
        index += 1
    return line, None


def _split_colons(text: str) -> tuple[str, ...]:
    parts = []
    quoted = False
    start = 0
    index = 0
    while index < len(text):
        char = text[index]
        if char == '"':
            if quoted and index + 1 < len(text) and text[index + 1] == '"':
                index += 2
                continue
            quoted = not quoted
        elif char == ":" and not quoted:
            parts.append(text[start:index].strip())
            start = index + 1
        index += 1
    parts.append(text[start:].strip())
    return tuple(part for part in parts if part)


def _source_lines(text: str) -> tuple[list[_Line], list[tuple[int, str]]]:
    physical = text.splitlines()
    logical: list[_Line] = []
    comments: list[tuple[int, str]] = []
    index = 0
    while index < len(physical):
        first = index + 1
        raw = physical[index]
        clean, comment = _without_comment(raw)
        if comment:
            comments.append((index + 1, comment))
        while clean.rstrip().endswith("_") and index + 1 < len(physical):
            raw_next = physical[index + 1]
            clean_next, comment = _without_comment(raw_next)
            if comment:
                comments.append((index + 2, comment))
            clean = clean.rstrip()[:-1] + clean_next.lstrip()
            index += 1
        last = index + 1
        for statement in _split_colons(clean):
            logical.append(_Line(first, last, statement))
        index += 1
    return logical, comments


def _tokens(expression: str) -> list[str] | None:
    result = []
    position = 0
    while position < len(expression):
        match = _TOKEN.match(expression, position)
        if not match:
            return None
        result.append(match.group(1))
        position = match.end()
    return result


def _evaluate(expression: str, values: dict[str, _Value], parameters: set[str], module: str, line: int, line_end: int | None = None) -> _Value:
    reference = expression.strip().casefold()
    source_lines = (() if reference in values else tuple(range(line, (line_end or line) + 1)))
    cell_access = re.fullmatch(r"(?is)\s*(?:Range|Cells)\s*\((.*?)\)\s*\.\s*Value\s*", expression)
    if cell_access:
        return _Value("", (VBAHole(cell_access.group(1).strip() or "cell", "cell", f"{module}:{line}"),), line,
                      source_lines=source_lines)
    tokens = _tokens(expression)
    if tokens is None:
        return _Value(expression.strip(), (VBAHole(expression.strip() or "expression", "function", f"{module}:{line}"),), line,
                      source_lines=source_lines)
    text_parts: list[str] = []
    holes: list[VBAHole] = []
    alternatives: tuple[VBAAlternative, ...] = ()
    in_loop = False
    used_lines = set(source_lines)
    first = line
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token == "&":
            index += 1
            continue
        if token.startswith('"'):
            text_parts.append(token[1:-1].replace('""', '"'))
        elif re.fullmatch(r"\d+(?:\.\d+)?", token) or token.casefold() in {"true", "false", "null", "empty"}:
            text_parts.append(token)
        elif token.casefold() in values:
            value = values[token.casefold()]
            text_parts.append(value.text)
            holes.extend(value.holes)
            first = min(first, value.first)
            alternatives = value.alternatives or alternatives
            in_loop = in_loop or value.in_loop
            used_lines.update(value.source_lines or (value.first,))
        elif token.casefold() in parameters:
            holes.append(VBAHole(token, "parameter", f"{module}:{line}"))
        elif token in "(),.+-*/=<>":
            text_parts.append(token)
        else:
            kind = "function" if index + 1 < len(tokens) and tokens[index + 1] == "(" else "variable"
            if token.casefold() in {"range", "cells", "worksheets", "sheets"}:
                kind = "cell"
            holes.append(VBAHole(token, kind, f"{module}:{line}"))
        index += 1
    return _Value("".join(text_parts), tuple(dict.fromkeys(holes)), first, alternatives, in_loop, tuple(sorted(used_lines)))


def _sink(line: str, project_names: set[str]) -> tuple[str, str] | None:
    command = re.match(r"(?i)^\s*(?:[A-Za-z_]\w*\.)*CommandText\s*=\s*(.+)$", line)
    if command:
        return command.group(1), "command_text"
    sink_call = re.match(r"(?i)^\s*(?:[\w.]+\.)?(Execute|Open|CopyFromRecordset)\s+(.+)$", line)
    if sink_call:
        argument = sink_call.group(2).strip()
        named_source = re.match(r"(?i)(?:Source|CommandText|SQL)\s*:=\s*(.+)$", argument)
        object_name = line.split(".", 1)[0].strip().casefold()
        if sink_call.group(1).casefold() == "open" and object_name in {"cn", "conn", "connection"}:
            kind = "open_connection"
        elif sink_call.group(1).casefold() == "open" and object_name in {"workbooks", "workbook"}:
            kind = "open_file"
        else:
            kind = sink_call.group(1).casefold()
        return (named_source.group(1) if named_source else argument.split(",", 1)[0].strip()), kind
    query_table = re.search(r"(?i)QueryTables\.Add\s*\(.*?Connection\s*:=\s*([^,)]+)", line)
    if query_table:
        return query_table.group(1).strip(), "query_table"
    call = re.match(r"(?i)^\s*(?:Call\s+)?([A-Za-z_]\w*)\s*\((.*)\)\s*$", line)
    if call:
        arguments = call.group(2).split(",")
        if arguments:
            return arguments[0].strip(), "procedure_argument"
    direct_call = re.match(r"(?i)^\s*(?:Call\s+)?([A-Za-z_]\w*)\s+(.+)$", line)
    if direct_call and (line.lstrip().casefold().startswith("call ") or direct_call.group(1).casefold() in project_names):
        return direct_call.group(2).strip(), "procedure_argument"
    return None


def _merge_values(key: str, choices: list[tuple[str, _Value | None]], baseline: dict[str, _Value], module: str, branch_line: int) -> _Value | None:
    distinct = []
    for condition, value in choices:
        if value is None:
            value = baseline.get(key)
        if value is None:
            value = _Value("", (VBAHole(key, "variable", f"{module}:{branch_line}"),), branch_line,
                           source_lines=(branch_line,))
        if all(value.text != prior.text or value.holes != prior.holes for _, prior in distinct):
            distinct.append((condition, value))
    if not distinct:
        return baseline.get(key)
    if len(distinct) == 1:
        return distinct[0][1]
    first = min(value.first for _, value in distinct)
    holes = tuple(dict.fromkeys(hole for _, value in distinct for hole in value.holes))
    alternatives = tuple(VBAAlternative(value.text, condition, value.holes) for condition, value in distinct)
    source_lines = tuple(sorted({line for _, value in distinct for line in (value.source_lines or (value.first,))}))
    return _Value(distinct[0][1].text, holes, first, alternatives, any(value.in_loop for _, value in distinct), source_lines)


def parse_vba_text(source: str, module: str, project_procedures: Iterable[str] = ()) -> VBAResult:
    redacted = redact_text(source)
    lines, comments = _source_lines(redacted.text)
    project_names = {name.casefold() for name in project_procedures}
    for line in lines:
        match = _PROC.match(line.text)
        if match:
            project_names.add(match.group(2).casefold())

    procedures: list[VBAProcedure] = []
    queries: list[VBAQuery] = []
    module_units: list[VBAUnit] = []
    calls: list[VBACall] = []
    module_values: dict[str, _Value] = {}
    active_name: str | None = None
    active_kind = "procedure"
    active_first = 0
    active_lines: list[_Line] = []
    parameters: set[str] = set()
    parameter_specs: tuple[tuple[str, str, bool, str | None], ...] = ()
    values: dict[str, _Value] = {}
    branch_stack: list[dict[str, object]] = []
    loop_depth = 0
    with_name: str | None = None
    control_uncertain = False
    procedure_spans: list[tuple[int, int]] = []

    def record_query(expression: str, line: _Line, call_kind: str, condition: str | None = None) -> None:
        evaluated = _evaluate(expression, values, parameters, module, line.first, line.last)
        looks_like_query = bool(_SQL.search(evaluated.text) or _SQL.search(expression)
                                or re.search(r"(?i)\b(?:sql|query|commandtext)\b", expression))
        if not looks_like_query and call_kind not in {"execute", "command_text", "query_table", "open"}:
            return
        if call_kind in {"open_connection", "open_file"} and not looks_like_query:
            return
        if call_kind == "open" and not looks_like_query and re.fullmatch(r'\s*(?:"(?:[^"]|"")*"|\'(?:[^\']|\'\')*\')\s*', expression):
            return
        holes = list(evaluated.holes)
        if loop_depth:
            holes.append(VBAHole("loop_iteration", "variable", f"{module}:{line.first}-{line.last}"))
        alternatives = evaluated.alternatives
        if alternatives:
            for alternative in alternatives:
                holes.extend(alternative.holes)
        for redaction_hole in redacted.holes:
            hole_line = redacted.text.count("\n", 0, redaction_hole.start) + 1
            if hole_line in evaluated.source_lines:
                holes.append(VBAHole(redaction_hole.name, "secret", f"{module}:{hole_line}"))
        if control_uncertain:
            holes.append(VBAHole("control_flow", "variable", f"{module}:{active_first}-{line.last}"))
        locator = f"{module}:{evaluated.first}-{line.last}"
        query_state = "resolved" if not holes and len(alternatives) <= 1 and not loop_depth and not evaluated.in_loop else "unresolved"
        queries.append(VBAQuery(active_name or "<module>", evaluated.text, query_state, locator,
                                None if query_state == "resolved" else "dynamic_or_conditional_query",
                                tuple(dict.fromkeys(holes)), alternatives, condition, call_kind))

    for line in lines:
        text = line.text.strip()
        if not text:
            continue
        procedure_match = _PROC.match(text)
        if procedure_match and active_name is None:
            active_name = procedure_match.group(2)
            active_kind = "property" if procedure_match.group(1).casefold().startswith("property") else "procedure"
            active_first = line.first
            active_lines = [line]
            signature = text[text.find("(") + 1:text.rfind(")")] if "(" in text and ")" in text else ""
            parsed_parameters = []
            for part in signature.split(","):
                match = _PARAM.match(part)
                if not match:
                    continue
                parameter_name = match.group(1)
                type_match = re.search(r"(?i)\bAs\s+(String|Byte|Integer|Long|LongLong|Single|Double|Currency|Decimal|Date|Boolean)\b", part)
                type_name = type_match.group(1).casefold() if type_match else "text"
                kind = "date" if type_name == "date" else "bool" if type_name == "boolean" else "int" if type_name in {"byte", "integer", "long", "longlong"} else "decimal" if type_name in {"single", "double", "currency", "decimal"} else "text"
                optional = bool(re.search(r"(?i)\bOptional\b", part))
                default_match = re.search(r"=\s*(.+?)\s*$", part)
                parsed_parameters.append((parameter_name, kind, not optional, default_match.group(1).strip() if default_match else None))
            parameter_specs = tuple(parsed_parameters)
            parameters = {name.casefold() for name, _, _, _ in parameter_specs}
            values = dict(module_values)
            continue
        if active_name is None:
            if procedure_match:
                continue
            if _DECL.match(text) or text.casefold().startswith(("option ", "attribute ")):
                kind = "declare" if re.search(r"(?i)\bdeclare\b", text) else "module"
                constant = re.match(r"(?i)^\s*(?:(?:Public|Private|Friend|Global)\s+)*Const\s+([A-Za-z_]\w*)\b[^=]*=\s*(.*?)\s*$", text)
                declaration_name = (constant.group(1) if constant else
                                    re.search(r"(?i)\b(?:Function|Sub|Property|Dim|Public|Private|Global)\s+([A-Za-z_]\w*)", text).group(1)
                                    if re.search(r"(?i)\b(?:Function|Sub|Property|Dim|Public|Private|Global)\s+([A-Za-z_]\w*)", text)
                                    else "module_text")
                state = "unsupported" if kind == "declare" else "unresolved"
                limitations = ("external_declaration_not_resolved",) if kind == "declare" else ("module_declaration_not_fully_interpreted",)
                if constant:
                    value = _evaluate(constant.group(2), module_values, set(), module, line.first, line.last)
                    module_values[constant.group(1).casefold()] = value
                    state = "resolved" if not value.holes else "unresolved"
                    limitations = () if state == "resolved" else ("constant_value_unresolved",)
                if text.casefold().startswith("option "):
                    state = "resolved"
                    limitations = ()
                module_units.append(VBAUnit(kind, declaration_name, module, text,
                                            f"{module}:{line.first}-{line.last}", state, limitations))
            continue

        active_lines.append(line)
        if _END.match(text):
            analysis_text = "\n".join(item.text for item in active_lines)
            procedure_text = "\n".join(redacted.text.splitlines()[active_first - 1:line.last])
            body_comments = tuple(comment for comment_line, comment in comments if active_first <= comment_line <= line.last)
            sheets = tuple(sorted(set(re.findall(r"(?i)(?:Worksheets|Sheets)\s*\(\s*['\"]([^'\"]+)", analysis_text))))
            named = tuple(sorted(set(re.findall(r"(?i)Range\s*\(\s*['\"]([^'\"]+)", analysis_text))))
            file_names = tuple(sorted(set(re.findall(r"(?i)\bOpen(?:\s+|\s*\()\s*['\"]([^'\"]+)", analysis_text))))
            procedures.append(VBAProcedure(active_name, module, active_first, line.last, procedure_text,
                                           tuple(sorted({call.name for call in calls if call.caller == active_name})),
                                           sheets, named, file_names, body_comments, tuple(sorted(parameters)), parameter_specs))
            procedure_spans.append((active_first, line.last))
            if active_kind == "property":
                module_units.append(VBAUnit("property", active_name, module, procedure_text,
                                            f"{module}:{active_first}-{line.last}", "unresolved",
                                            ("property_body_not_fully_interpreted",)))
            active_name = None
            active_lines = []
            values = {}
            parameters = set()
            parameter_specs = ()
            branch_stack = []
            loop_depth = 0
            with_name = None
            control_uncertain = False
            continue

        if re.match(r"(?i)^Select\s+Case\b", text):
            branch_stack.append({"mode": "select", "condition": text, "line": line.first, "baseline": dict(values), "cases": [], "current_condition": None})
            continue
        if re.match(r"(?i)^Case\b", text) and branch_stack and branch_stack[-1].get("mode") == "select":
            frame = branch_stack[-1]
            cases = frame["cases"]
            if frame["current_condition"] is not None:
                cases.append((str(frame["current_condition"]), dict(values)))
            values = dict(frame["baseline"])
            frame["current_condition"] = text
            continue
        if re.match(r"(?i)^End\s+Select\b", text) and branch_stack and branch_stack[-1].get("mode") == "select":
            frame = branch_stack.pop()
            cases = frame["cases"]
            if frame["current_condition"] is not None:
                cases.append((str(frame["current_condition"]), dict(values)))
            if not any(condition.casefold().startswith("case else") for condition, _ in cases):
                cases.append(("Case Else (not listed)", dict(frame["baseline"])))
            baseline = frame["baseline"]
            keys = set(baseline)
            for _, branch_values in cases:
                keys.update(branch_values)
            values = dict(baseline)
            for key in keys:
                merged = _merge_values(key, [(condition, branch.get(key)) for condition, branch in cases], baseline, module, int(frame["line"]))
                if merged is not None:
                    values[key] = merged
            continue
        if re.match(r"(?i)^If\b.*\bThen\s*$", text):
            condition = re.sub(r"(?i)^If\s+|\s+Then\s*$", "", text)
            branch_stack.append({"mode": "if", "line": line.first, "baseline": dict(values), "cases": [], "current_condition": condition})
            continue
        inline_if = re.match(r"(?i)^If\s+(.+?)\s+Then\s+(.+)$", text)
        if inline_if:
            inline_assignment = _ASSIGN.match(inline_if.group(2))
            control_uncertain = True
            if inline_assignment:
                key = inline_assignment.group(1).casefold()
                branch_value = _evaluate(inline_assignment.group(2), values, parameters, module, line.first, line.last)
                prior = values.get(key, _Value("", (VBAHole(key, "variable", f"{module}:{line.first}"),), line.first,
                                                source_lines=(line.first,)))
                alternatives = (VBAAlternative(branch_value.text, inline_if.group(1), branch_value.holes),
                                VBAAlternative(prior.text, "condition_false", prior.holes))
                values[key] = _Value(branch_value.text, branch_value.holes + prior.holes, min(branch_value.first, prior.first),
                                     alternatives, branch_value.in_loop or prior.in_loop,
                                     tuple(sorted(set(branch_value.source_lines) | set(prior.source_lines))))
            continue
        if re.match(r"(?i)^Else(?:If\b|\b)", text) and branch_stack and branch_stack[-1].get("mode") == "if":
            frame = branch_stack[-1]
            frame["cases"].append((str(frame["current_condition"]), dict(values)))
            values = dict(frame["baseline"])
            if re.match(r"(?i)^ElseIf\b", text):
                frame["current_condition"] = re.sub(r"(?i)^ElseIf\s+|\s+Then\s*$", "", text)
            else:
                frame["current_condition"] = "Else"
            continue
        if re.match(r"(?i)^End\s+If\b", text) and branch_stack:
            frame = branch_stack.pop()
            cases = frame["cases"]
            cases.append((str(frame["current_condition"]), dict(values)))
            if not any(condition == "Else" for condition, _ in cases):
                cases.append(("Else (not listed)", dict(frame["baseline"])))
            baseline = frame["baseline"]
            keys = set(baseline)
            for _, branch_values in cases:
                keys.update(branch_values)
            for key in keys:
                merged = _merge_values(key, [(condition, branch.get(key)) for condition, branch in cases], baseline, module, int(frame["line"]))
                if merged is not None:
                    values[key] = merged
            continue
        if re.match(r"(?i)^(For\b|Do\b|While\b)", text):
            loop_depth += 1
            loop_match = re.match(r"(?i)^(?:For\s+(?:Each\s+)?|While\s+)([A-Za-z_]\w*)", text)
            if loop_match:
                values[loop_match.group(1).casefold()] = _Value("", (VBAHole(loop_match.group(1), "variable", f"{module}:{line.first}"),), line.first,
                                                                in_loop=True, source_lines=(line.first,))
            continue
        if re.match(r"(?i)^(?:GoTo\b|Resume\b|On\s+Error\b|#If\b|#Else\b|#End\s+If\b)", text):
            control_uncertain = True
            continue
        if re.match(r"(?i)^(Next\b|Loop\b|Wend\b)", text):
            loop_depth = max(0, loop_depth - 1)
            continue
        with_match = re.match(r"(?i)^With\s+(.+)$", text)
        if with_match:
            with_name = with_match.group(1).strip()
            continue
        if text.casefold() == "end with":
            with_name = None
            continue

        call_match = re.match(r"(?i)^Application\.(Run|OnTime)\s+(.+)$", text)
        if call_match:
            argument = call_match.group(2).split(",")[-1].strip()
            literal = re.fullmatch(r'"((?:[^"]|"")*)"', argument)
            if literal:
                called = literal.group(1).replace('""', '"')
                calls.append(VBACall(called, "resolved", f"{module}:{line.first}-{line.last}", call_match.group(1).casefold(), active_name))
            else:
                calls.append(VBACall(argument, "unresolved", f"{module}:{line.first}-{line.last}", call_match.group(1).casefold(), active_name))
            continue

        explicit_call = re.match(r"(?i)^Call\s+([A-Za-z_]\w*)\b", text)
        implicit_call = re.match(r"(?i)^([A-Za-z_]\w*)\s*(?:\(|\s+\S)", text) if not _ASSIGN.match(text) else None
        bare_call = re.fullmatch(r"(?i)([A-Za-z_]\w*)", text)
        call_target = explicit_call or implicit_call or (bare_call if bare_call and bare_call.group(1).casefold() in project_names else None)
        if call_target and (explicit_call or call_target.group(1).casefold() in project_names):
            target_name = call_target.group(1)
            call_state = "resolved" if target_name.casefold() in project_names else "unresolved"
            calls.append(VBACall(target_name, call_state, f"{module}:{line.first}-{line.last}", "procedure", active_name))

        sink_text = (with_name + "." + text[1:] if with_name and text.startswith(".") else text)
        sink = _sink(sink_text, project_names)
        if sink:
            record_query(sink[0], line, sink[1], str(branch_stack[-1]["condition"]) if branch_stack else None)
            continue

        assignment = _ASSIGN.match(text)
        if assignment:
            key, expression = assignment.group(1).casefold(), assignment.group(2)
            value = _evaluate(expression, values, parameters, module, line.first, line.last)
            if loop_depth:
                value = _Value(value.text, value.holes, value.first, value.alternatives, True, value.source_lines)
            values[key] = value
            continue
        if re.search(r"(?i)\b(?:Execute|Open|CommandText|CopyFromRecordset)\b", text) and _SQL.search(text):
            value = _evaluate(text, values, parameters, module, line.first)
            queries.append(VBAQuery(active_name, value.text, "unresolved", f"{module}:{line.first}-{line.last}",
                                    "unsupported_sink_syntax", value.holes))

    if active_name:
        procedure_spans.append((active_first, active_lines[-1].last))
        module_units.append(VBAUnit("procedure", active_name, module,
                                    "\n".join(item.text for item in active_lines),
                                    f"{module}:{active_first}-{active_lines[-1].last}", "unresolved", ("unclosed_procedure",)))
    physical_lines = redacted.text.splitlines()
    module_evidence = "\n".join(source_line for line_number, source_line in enumerate(physical_lines, 1)
                                 if not any(first <= line_number <= last for first, last in procedure_spans))
    if module_evidence.strip():
        module_units.append(VBAUnit("module", "module_text", module, module_evidence,
                                    f"{module}:1-{len(redacted.text.splitlines())}", "unresolved",
                                    ("module_level_logic_not_fully_interpreted",)))
    for hole in redacted.holes:
        first_line = redacted.text.count("\n", 0, hole.start) + 1
        module_units.append(VBAUnit("module", "redacted_secret", module, "",
                                    f"{module}:{first_line}", "unresolved", ("secret_removed",)))
    limitations = ("unclosed_procedure",) if active_name else ()
    return VBAResult(tuple(procedures), tuple(queries), limitations, redacted.removed_count,
                     tuple(module_units), tuple(calls), redacted.positions)


def extract_vba(path: str | bytes, source_name: str | None = None) -> VBAResult:
    """Extract source modules using olevba with p-code disabled."""
    try:
        from oletools.olevba import VBA_Parser
    except ImportError as exc:
        raise RuntimeError("oletools_olevba_unavailable") from exc
    try:
        label = source_name or (path if isinstance(path, str) else "workbook.xlsm")
        parser = VBA_Parser(label, data=path if isinstance(path, bytes) else None, disable_pcode=True)
    except Exception:
        label = source_name or (path if isinstance(path, str) else "workbook.xlsm")
        return VBAResult((), (), ("project_unreadable",), 0,
                         (VBAUnit("module", "project", label, "", f"{label}:1", "unresolved", ("project_unreadable",)),))
    try:
        if not parser.detect_vba_macros():
            label = source_name or (path if isinstance(path, str) else "workbook.xlsm")
            return VBAResult((), (), ("no_readable_vba",), 0,
                             (VBAUnit("module", "project", label, "", f"{label}:1", "unsupported", ("no_readable_vba",)),))
        extracted = [(filename or stream_path or "module", code) for _, stream_path, filename, code in parser.extract_macros()]
        project_names = {match.group(2) for _, code in extracted for line in _source_lines(code)[0]
                         if (match := _PROC.match(line.text))}
        results = [parse_vba_text(code, filename, project_names) for filename, code in extracted]
        return VBAResult(tuple(procedure for result in results for procedure in result.procedures),
                         tuple(query for result in results for query in result.queries),
                         tuple(item for result in results for item in result.limitations),
                         sum(result.removed_secret_count for result in results),
                         tuple(unit for result in results for unit in result.module_units),
                         tuple(call for result in results for call in result.calls),
                         tuple(position for result in results for position in result.redacted_positions))
    except Exception:
        label = source_name or (path if isinstance(path, str) else "workbook.xlsm")
        return VBAResult((), (), ("project_unreadable",), 0,
                         (VBAUnit("module", "project", label, "", f"{label}:1", "unresolved", ("project_unreadable",)),))
    finally:
        parser.close()
