"""WO-G3-KNOW S4 (D9): owner-readable static HTML report of the saved knowledge items.

Uses the G2 safe-HTML helpers (`html_text`, `_el`) and the G2 page style; every word comes from strings.en.yaml and every
structural choice from the `knowledge_report` section of g1_config.yaml. Hidden objects only ever appear as the opaque ids the
importer already put in the items, so no real hidden name can reach the page.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Callable, Sequence

from autorag.engine import knowledge_model as km
from autorag.engine.config import ConfigService, get_message
from autorag.engine.discovery_report import _el, html_text

__all__ = ["render_report", "write_report", "html_text", "_el"]

_SECTION = "knowledge_report"


class _Page:
    def __init__(self, items: Sequence[km.KnowledgeItem], svc: ConfigService) -> None:
        self.svc = svc
        self.items = list(items)
        self._words: dict[tuple[str, tuple[tuple[str, str], ...]], str] = {}
        self._settings: dict[str, object] = {}
        self.kinds = [str(k) for k in self.r("source_kinds")]

    def r(self, key: str) -> object:
        if key not in self._settings:
            self._settings[key] = self.svc.engine_setting(_SECTION, key)
        return self._settings[key]

    def t(self, message_id: str, **fields: object) -> str:
        return html_text(self.text(message_id, **fields))

    def text(self, message_id: str, **fields: object) -> str:
        key = (message_id, tuple(sorted((k, str(v)) for k, v in fields.items())))
        if key not in self._words:
            self._words[key] = self.svc.get_message(message_id, **fields)
        return self._words[key]

    # ---- one item, in plain words -------------------------------------------------------
    def status_key(self, item: km.KnowledgeItem) -> str:
        flags = {
            "admin_conflict": item.admin_conflict,
            "untraceable": not item.traceable,
            "not_usable": (not item.usable) or item.trust_level == str(self.r("not_usable_trust")),
        }
        for key in self.r("status_order"):
            if flags[str(key)]:
                return str(key)
        return str(self.r("status_current"))

    def source_words(self, item: km.KnowledgeItem) -> str:
        if item.source is None:
            return self.text("MSG-KRP-SRC-none")
        kind = item.source.kind
        if kind in self.kinds:
            return self.text(f"MSG-KRP-SRC-{kind}", locator=item.source.locator)
        return self.text(f"MSG-KRP-SRC-{self.r('other_source_kind')}", kind=kind, locator=item.source.locator)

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

    def status_words(self, item: km.KnowledgeItem) -> str:
        words = self.text(f"MSG-KRP-STATUS-{self.status_key(item)}")
        if item.content.get("row_ratio_average"):
            words += " (" + self.text("MSG-KRP-ROWRATIO") + ")"
        return words

    def row(self, item: km.KnowledgeItem) -> str:
        cells = (
            item.subject, self.source_words(item), self.scope_words(item), self.date_words(item), self.grain_words(item),
            self.text(f"MSG-KRP-AUTH-{item.authority}"), self.status_words(item),
        )
        return _el("tr", "".join(_el("td", html_text(c)) for c in cells), f"item item-{self.status_key(item)}")

    def table(self, items: Sequence[km.KnowledgeItem]) -> str:
        cols = ("subject", "source", "scope", "dates", "grain", "authority", "status")
        head = _el("tr", "".join(_el("th", self.t(f"MSG-KRP-COL-{c}")) for c in cols))
        return _el("table", head + "".join(self.row(i) for i in items))

    # ---- sections -----------------------------------------------------------------------
    def attention_items(self) -> list[km.KnowledgeItem]:
        current = str(self.r("status_current"))
        return [i for i in self.items if self.status_key(i) != current]

    def summary(self) -> str:
        attention = self.attention_items()
        usable = len(self.items) - len(attention)
        lines = (
            self.t("MSG-KRP-SUM-items", n=len(self.items)),
            self.t("MSG-KRP-SUM-usable", n=usable),
            self.t("MSG-KRP-SUM-attention", n=len(attention)),
        )
        return _el("ul", "".join(_el("li", line) for line in lines))

    def attention(self) -> str:
        listed = self.attention_items()
        if not listed:
            return _el("p", self.t("MSG-KRP-ATT-none"))
        return _el("p", self.t("MSG-KRP-ATT-intro")) + self.table(listed)

    def all_items(self) -> str:
        if not self.items:
            return _el("p", self.t("MSG-KRP-ITEMS-none"))
        return self.table(self.items)

    def page(self) -> str:
        builders: dict[str, Callable[[], str]] = {"summary": self.summary, "attention": self.attention, "items": self.all_items}
        order = [str(s) for s in self.r("sections")]
        nav = _el(
            "nav", self.t("MSG-KRP-NAV") + ": " + " ".join(_el("a", self.t(f"MSG-KRP-SEC-{s}"), href=f"#{s}") for s in order)
        )
        sections = "".join(_el("section", _el("h2", self.t(f"MSG-KRP-SEC-{s}")) + builders[s](), id=s) for s in order)
        title = self.t("MSG-KRP-TITLE")
        css = str(self.svc.engine_setting("discovery_report", "css"))
        head = _el("head", '<meta charset="utf-8">' + _el("title", title) + _el("style", css))
        body = _el("body", _el("main", _el("h1", title) + _el("p", self.t("MSG-KRP-INTRO")) + nav + sections))
        return "<!DOCTYPE html>\n" + _el("html", head + body, lang="en") + "\n"


def render_report(items: Sequence[km.KnowledgeItem], *, config_service: ConfigService | None = None) -> str:
    return _Page(items, config_service or ConfigService()).page()


def write_report(
    items: Sequence[km.KnowledgeItem], folder: Path | str, *, file_name: str | None = None, config_service: ConfigService | None = None
) -> Path:
    svc = config_service or ConfigService()
    name = file_name if file_name is not None else str(svc.load().get("knowledge.report_file_name"))
    if not name or Path(name).name != name or "\\" in name or "/" in name:
        raise ValueError(get_message("MSG-KRP-FILENAME", name=name))
    target = Path(folder) / name
    tmp = target.with_name(target.name + ".part")
    tmp.write_text(render_report(items, config_service=svc), encoding="utf-8", newline="\n")
    os.replace(tmp, target)
    return target
