"""WO-G3-KNOW S4 (D9): owner-readable static HTML report of the saved knowledge items.

Uses the G2 safe-HTML helpers (`html_text`, `_el`) and the G2 page style; every word comes from strings.en.yaml. Which sections
show and which statuses count as "needs attention" are the admin settings `knowledge.report_sections` and
`knowledge.report_attention_statuses`. Each item's status is decided by `knowledge_resolve.item_statuses`, i.e. by the same rules
as `resolve()`. The items keep the real text; every cell goes through `knowledge_model.redact_hidden` with the hidden names the
caller passes (`hidden_names`, required; an empty collection means none), so no hidden name reaches the page.
"""

from __future__ import annotations

import datetime as _dt
import os
from pathlib import Path
from typing import Callable, Collection, Sequence

from autorag.engine import knowledge_model as km
from autorag.engine import knowledge_resolve as kr
from autorag.engine.config import ConfigError, ConfigService
from autorag.engine.discovery_report import _el, html_text

_MSG_FILENAME = "MSG-KRP-FILENAME"
_MSG_FAILED = "MSG-KRP-FAILED"
_MSG_WRITE_FAILED = "MSG-KRP-WRITE-FAILED"

__all__ = ["render_report", "write_report", "html_text", "_el"]

# Report format constants (not admin settings, OWN-10 n/a): each is a lookup key into strings.en.yaml or the name of a section
# builder below; test_g3_report proves that every key has its words and that the section names match the schema's allowed list.
_SOURCE_KINDS = ("pack", "snapshot", "relationship", "fixture", "admin_edit", "model_draft")
_OTHER_SOURCE_KIND = "other"
_SECTION_NAMES = ("summary", "attention", "items")
_COLUMNS = ("subject", "what", "source", "scope", "dates", "grain", "additivity", "authority", "status")
_SEMI = "semi_additive"
_NON = "non_additive"


class _Page:
    def __init__(
        self, items: Sequence[km.KnowledgeItem], svc: ConfigService, as_of: _dt.date, generation: int | None, hidden_names: Collection[str]
    ) -> None:
        self.svc = svc
        self.hidden_names = frozenset(hidden_names)
        self.as_of = as_of
        cfg = svc.load()
        self.sections = list(dict.fromkeys(str(s) for s in cfg.get("knowledge.report_sections")))
        self.attention_statuses = {str(s) for s in cfg.get("knowledge.report_attention_statuses")}
        self.items = list(items)
        versions = {item.version for item in self.items}
        self.generation = generation if generation is not None else (next(iter(versions)) if len(versions) == 1 else None)
        self.statuses = kr.item_statuses(self.items, as_of, kr.ResolveSettings.from_config(svc))
        self.rows = list(zip(self.items, self.statuses))
        self._words: dict[tuple[str, tuple[tuple[str, str], ...]], str] = {}

    def t(self, message_id: str, **fields: object) -> str:
        return html_text(self.text(message_id, **fields))

    def text(self, message_id: str, **fields: object) -> str:
        key = (message_id, tuple(sorted((k, str(v)) for k, v in fields.items())))
        if key not in self._words:
            self._words[key] = self.svc.get_message(message_id, **fields)
        return self._words[key]

    # ---- one item, in plain words -------------------------------------------------------
    def source_words(self, item: km.KnowledgeItem) -> str:
        if item.source is None:
            return self.text("MSG-KRP-SRC-none")
        kind = item.source.kind
        if kind in _SOURCE_KINDS:
            return self.text(f"MSG-KRP-SRC-{kind}", locator=item.source.locator)
        return self.text(f"MSG-KRP-SRC-{_OTHER_SOURCE_KIND}", kind=kind, locator=item.source.locator)

    def scope_words(self, item: km.KnowledgeItem) -> str:
        if not item.scope:
            return self.text("MSG-KRP-SCOPE-all")
        return "; ".join(self.text("MSG-KRP-SCOPE-part", key=k, value=v) for k, v in sorted(item.scope.items()))

    def date_words(self, item: km.KnowledgeItem) -> str:
        start, end = item.effective_from, item.effective_to
        if start is None and end is None:
            return self.text("MSG-KRP-DATES-none")
        if start is None and end is not None:
            return self.text("MSG-KNW-02-UNTIL", end=end.isoformat())
        if start is not None and end is not None:
            return self.text("MSG-KNW-02-RANGE", start=start.isoformat(), end=end.isoformat())
        return self.text("MSG-KNW-02-OPEN", start=start.isoformat() if start else "")

    def grain_words(self, item: km.KnowledgeItem) -> str:
        bits = []
        if item.grain.keys:
            bits.append(self.text("MSG-KRP-GRAIN-keys", keys=", ".join(item.grain.keys)))
        if item.grain.time_grain:
            bits.append(self.text("MSG-KRP-GRAIN-time", time_grain=item.grain.time_grain))
        return "; ".join(bits) if bits else self.text("MSG-KRP-GRAIN-none")

    def additivity_words(self, item: km.KnowledgeItem) -> str:
        form, detail = km.additivity_parts(item.additivity)
        if form is None:
            return self.text("MSG-KRP-ADD-none")
        if form == _SEMI and detail:
            return self.text("MSG-KRP-ADD-semi_additive", how=self.text(f"MSG-KRP-ADD-semi-{detail}"))
        if form == _NON and detail:
            return self.text("MSG-KRP-ADD-non_additive_why", why=detail)
        return self.text(f"MSG-KRP-ADD-{form}")

    def what_cell(self, item: km.KnowledgeItem) -> str:
        """The whole definition (`km.render_definition`), then the readable formula line (if any), each REDACTED on its raw values
        before it is encoded (`hidden_names`), then escaped line by line, then the short definition ID (never redacted)."""
        word = self.text("MSG-KRP-HIDDEN-FIELD")
        lines = km.render_definition(item, self.hidden_names, word).split("\n")
        formula_label = self.text("MSG-KRP-DEF-c-formula_hash") + ": "
        ratio_label = self.text("MSG-KRP-DEF-c-row_ratio_average") + ": "
        for index, line in enumerate(lines):
            if line.startswith(formula_label):
                code = line[len(formula_label):]
                lines[index] = self.text("MSG-KRP-FORMULA-CODE", code=code[:8])
            elif line.startswith(ratio_label):
                value = line[len(ratio_label):]
                lines[index] = self.text("MSG-KRP-ROWRATIO-yes" if value.lower() == "true" else "MSG-KRP-ROWRATIO-no")
        reading = km.render_reading_line(item, self.hidden_names, word)
        if reading:
            lines.append(reading)
        lines.append(km.definition_id_words(item))
        return "<br>".join(html_text(line) for line in lines)

    def status_words(self, item: km.KnowledgeItem, status: str) -> str:
        words = self.text(f"MSG-KRP-STATUS-{status}")
        return words

    def row(self, item: km.KnowledgeItem, status: str) -> str:
        before = (item.subject,)
        after = (
            self.source_words(item), self.scope_words(item), self.date_words(item), self.grain_words(item),
            self.additivity_words(item), self.text(f"MSG-KRP-AUTH-{item.authority}"), self.status_words(item, status),
        )
        hidden_word = self.text("MSG-KRP-HIDDEN-FIELD")
        cells = [html_text(km.redact_hidden(c, self.hidden_names, hidden_word)) for c in before]
        cells.append(self.what_cell(item))
        cells.extend(html_text(km.redact_hidden(c, self.hidden_names, hidden_word)) for c in after)
        return _el("tr", "".join(_el("td", c) for c in cells), f"item item-{status}")

    def table(self, rows: Sequence[tuple[km.KnowledgeItem, str]]) -> str:
        head = _el("tr", "".join(_el("th", self.t(f"MSG-KRP-COL-{c}")) for c in _COLUMNS))
        return _el("table", head + "".join(self.row(i, s) for i, s in rows))

    # ---- sections -----------------------------------------------------------------------
    def attention_rows(self) -> list[tuple[km.KnowledgeItem, str]]:
        return [(i, s) for i, s in self.rows if s in self.attention_statuses]

    def summary(self) -> str:
        current = sum(1 for s in self.statuses if s == kr.ITEM_CURRENT)
        lines = (
            self.t("MSG-KRP-SUM-items", n=len(self.items)),
            self.t("MSG-KRP-SUM-usable", n=current),
            self.t("MSG-KRP-SUM-attention", n=len(self.attention_rows())),
        )
        return _el("ul", "".join(_el("li", line) for line in lines))

    def attention(self) -> str:
        listed = self.attention_rows()
        if not listed:
            return _el("p", self.t("MSG-KRP-ATT-none"))
        return _el("p", self.t("MSG-KRP-ATT-intro")) + self.table(listed)

    def all_items(self) -> str:
        if not self.items:
            return _el("p", self.t("MSG-KRP-ITEMS-none"))
        return self.table(self.rows)

    def page(self) -> str:
        builders: dict[str, Callable[[], str]] = {"summary": self.summary, "attention": self.attention, "items": self.all_items}
        order = self.sections
        nav = _el(
            "nav", self.t("MSG-KRP-NAV") + ": " + " ".join(_el("a", self.t(f"MSG-KRP-SEC-{s}"), href=f"#{s}") for s in order)
        )
        sections = "".join(_el("section", _el("h2", self.t(f"MSG-KRP-SEC-{s}")) + builders[s](), id=s) for s in order)
        title = self.t("MSG-KRP-TITLE")
        context = self.t("MSG-KRP-ASOF", date=self.as_of.isoformat())
        if self.generation is not None:
            context += " · " + self.t("MSG-KRP-GENERATION", generation=self.generation)
        css = str(self.svc.engine_setting("discovery_report", "css"))
        head = _el("head", '<meta charset="utf-8">' + _el("title", title) + _el("style", css))
        body = _el("body", _el("main", _el("h1", title) + _el("p", self.t("MSG-KRP-INTRO")) + _el("p", context) + nav + sections))
        return "<!DOCTYPE html>\n" + _el("html", head + body, lang="en") + "\n"


class _ReportFailed(km.KnowledgeRefusedError, ValueError):
    """The report's own refusal: a ValueError with a fixed strings message (the original error, if any, chained for logs only)."""


def _report_boundary(func: Callable[..., object]) -> Callable[..., object]:
    return km.owner_boundary(_ReportFailed, _MSG_FAILED)(func)


@_report_boundary
def render_report(
    items: Sequence[km.KnowledgeItem], *, hidden_names: Collection[str], as_of: _dt.date | None = None,
    config_service: ConfigService | None = None, generation: int | None = None,
) -> str:
    return _Page(items, config_service or ConfigService(), as_of or _dt.date.today(), generation, hidden_names).page()


@_report_boundary
def write_report(
    items: Sequence[km.KnowledgeItem],
    folder: Path | str,
    *,
    hidden_names: Collection[str],
    file_name: str | None = None,
    as_of: _dt.date | None = None,
    config_service: ConfigService | None = None,
    generation: int | None = None,
) -> Path:
    svc = config_service or ConfigService()
    name = file_name if file_name is not None else str(svc.load().get("knowledge.report_file_name"))
    shown = km.redact_hidden(name, hidden_names)
    if not name or Path(name).name != name or "\\" in name or "/" in name:
        raise _ReportFailed(_MSG_FILENAME, name=shown)
    if file_name is not None:
        values = svc.load().to_dict()
        values["knowledge"]["report_file_name"] = name
        try:
            svc._validate_and_build(values)
        except ConfigError:
            raise _ReportFailed(_MSG_FILENAME, name=shown) from None
    target = Path(folder) / name
    tmp = target.with_name(target.name + ".part")
    page = render_report(items, hidden_names=hidden_names, as_of=as_of, config_service=svc, generation=generation)
    try:
        tmp.write_text(page, encoding="utf-8", newline="\n")
        os.replace(tmp, target)
    except OSError as exc:
        tmp.unlink(missing_ok=True)
        raise _ReportFailed(_MSG_WRITE_FAILED, name=shown) from exc
    return target
