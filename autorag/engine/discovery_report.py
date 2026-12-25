"""Owner report for a structure scan (WO-G2-DISC S4): one self-contained HTML page, a JSON snapshot, versioned storage.

The page is plain static HTML with inline style only: no script, no external address, nothing to download. Every text
comes from strings.en.yaml, every value is escaped. Nothing sensitive is added here: the structure snapshot and the
relationship evidence are already free of sensitive values (S2, S3); this module masks again as a second guard.
Audit events carry file names and counts only. Earlier versions of a report are never overwritten.
"""

from __future__ import annotations

import html
import json
import os
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from autorag.engine.audit import AuditStore
from autorag.engine.config import ConfigError, ConfigService, EngineConfig
from autorag.engine.discovery import BlindSpot, ColumnInfo, Snapshot, TableInfo, scan
from autorag.engine.join_evidence import AMBIGUOUS, CORROBORATION, INFERRED, REJECTED, VERIFIED, Evidence, JoinEdge, JoinEvidence, propose_joins
from autorag.engine.sensitive import SensitivePolicy, build_policy
from autorag.engine.sql_connector import ReadOnlySqlConnector

_VERSION_FIELD = "{version}"


@dataclass(frozen=True)
class ReportFiles:
    """What one run wrote: the version number, both files and the counts shown in the summary."""

    version: int
    json_path: Path
    html_path: Path
    counts: dict[str, int]
    outside_protected_folder: bool = False  # the files name every column, also hidden ones: the caller must say so


def html_text(value: Any) -> str:
    """Escape any value for use inside the page (text and attribute values)."""
    return html.escape(str(value), quote=True)


def _el(name: str, inner: str = "", cls: str | None = None, **attrs: str) -> str:
    """One element. `inner` is already safe HTML; class and attribute values are escaped here."""
    parts = [] if cls is None else [("class", cls)]
    parts.extend(attrs.items())
    shown = "".join(f' {k}="{html_text(v)}"' for k, v in parts)
    return f"<{name}{shown}>{inner}</{name}>"


def _setting(svc: ConfigService, key: str) -> Any:
    return svc.engine_setting("discovery_report", key)


def _unfinished_route_search(e: JoinEdge) -> bool:
    """R24: a link whose two-route search stopped early is not auto-accepted and is asked about, whatever its label."""
    return "route_search_stopped" in e.corroboration_flags and not e.accepted


def question_edges(edges: Sequence[JoinEdge], svc: ConfigService) -> list[JoinEdge]:
    """The relationships that need an answer from the owner (config `question_labels`, first label first)."""
    labels = [str(x) for x in _setting(svc, "question_labels")]
    asked = [
        e for e in edges
        if not (e.dropped and "not_asked_no_name_evidence" in e.corroboration_flags)
        and (e.trust_level in labels or _unfinished_route_search(e))
    ]
    return sorted(asked, key=lambda e: (labels.index(e.trust_level) if e.trust_level in labels else len(labels), e.from_table, e.to_table, e.rel_id))


def listed_spots(snap: Snapshot, ev: JoinEvidence, svc: ConfigService) -> list[BlindSpot]:
    """Blind spots shown under "What I could not see": no per-relationship lines, no note that repeats another one."""
    skip = {str(x) for x in _setting(svc, "question_spot_reasons")}
    merged = {str(k): str(v) for k, v in _setting(svc, "merged_spot_reasons").items()}
    kept: list[BlindSpot] = [s for s in (*snap.blind_spots, *ev.blind_spots) if s.reason_id not in skip]
    have = {(s.reason_id, s.schema_name, s.table) for s in kept}
    return [s for s in kept if not (s.reason_id in merged and (merged[s.reason_id], s.schema_name, s.table) in have)]


# --------------------------------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------------------------------
class _Renderer:
    def __init__(self, snap: Snapshot, ev: JoinEvidence, version: int, svc: ConfigService, cfg: EngineConfig) -> None:
        self.snap, self.ev, self.version, self.svc, self.cfg = snap, ev, version, svc, cfg
        self._tpl: dict[str, str] = {}
        self._settings: dict[str, Any] = {}
        self.policy: SensitivePolicy = build_policy(cfg, svc)
        self.mask_on = bool(cfg.get(str(svc.engine_setting("discovery_catalog", "mask_config_key"))))
        self.token = str(svc.engine_setting("discovery_catalog", "mask_token"))
        self.tables = sorted(snap.tables, key=lambda t: (t.schema_name, t.name))
        self.visible = {(t.schema_name, t.name) for t in snap.tables}
        self.multi_schema = len({t.schema_name for t in snap.tables}) > 1
        order = [str(x) for x in self.r("label_order")]
        self.edges = sorted(
            (
                e
                for e in ev.shown_edges()
                if (e.from_schema, e.from_table) in self.visible and (e.to_schema, e.to_table) in self.visible
            ),
            key=lambda e: (order.index(e.trust_level) if e.trust_level in order else len(order), e.from_table, e.to_table, e.rel_id),
        )
        self.spots = listed_spots(snap, ev, svc)
        self.asked = question_edges(self.edges, svc)
        self.cap = int(cfg.get("auto_build.max_exception_questions"))

    # ---- helpers -----------------------------------------------------------------------------
    def r(self, key: str) -> Any:
        if key not in self._settings:
            self._settings[key] = _setting(self.svc, key)
        return self._settings[key]

    def msg(self, mid: str, **fmt: Any) -> str:
        if mid not in self._tpl:
            self._tpl[mid] = self.svc.get_message(mid)
        return self._tpl[mid].format(**fmt) if fmt else self._tpl[mid]

    def t(self, mid: str, **fmt: Any) -> str:
        return html_text(self.msg(mid, **fmt))

    def family(self, type_name: str) -> str:
        base = re.sub(r"\(.*", "", str(type_name)).strip().lower()
        fams = self.svc.engine_setting("discovery_catalog", "type_families")
        for fam, names in fams.items():
            if base in [str(n).lower() for n in names]:
                return str(fam)
        return "other"

    def percent(self, part: float, whole: float) -> int:
        return round(100 * part / whole) if whole else 0

    def shown(self, value: Any) -> str:
        """One data value as text, masked again when masking is on."""
        if value is None:
            return self.msg("MSG-REP-EMPTY")
        if self.mask_on:
            if isinstance(value, str):
                return self.policy.mask_text(value)
            if self.policy.value_class(value):
                return self.token
        return str(value)

    def where(self, spot: BlindSpot) -> str:
        parts = [p for p in (spot.schema_name if self.multi_schema else None, spot.table, spot.column) if p]
        return ".".join(parts)

    # ---- sections ----------------------------------------------------------------------------
    def summary(self) -> str:
        cols = [c for t in self.tables for c in t.columns]
        unreadable = [c for c in cols if c.unreadable]
        private = [c for c in cols if c.sensitive and not c.unreadable]
        read = len(cols) - len([c for c in cols if c.sensitive or c.unreadable])
        with_samples = sum(1 for t in self.tables if t.samples)
        count = lambda label: sum(1 for e in self.edges if e.trust_level == label)  # noqa: E731
        lines = [
            self.t("MSG-REP-SUM-tables", n=len(self.tables)),
            self.t("MSG-REP-SUM-views", n=len(self.snap.views)),
            self.t("MSG-REP-SUM-procedures", n=len(self.snap.procedures)),
            self.t("MSG-REP-SUM-columns", n=len(cols)),
            self.t("MSG-REP-SUM-hidden", n=len(private)),
            self.t("MSG-REP-SUM-unreadable", n=len(unreadable)),
            self.t("MSG-REP-SUM-relationships", n=len(self.edges)),
            self.t("MSG-REP-SUM-proven", n=count(VERIFIED)),
            self.t("MSG-REP-SUM-blind_spots", n=len(self.spots)),
        ]
        items = "".join(_el("li", x) for x in lines)
        if self.asked:
            asked = self.t("MSG-REP-SUM-asked", n=len(self.asked), inferred=count(INFERRED), ambiguous=count(AMBIGUOUS))
        else:
            asked = self.t("MSG-REP-SUM-asked-none")
        sentence = asked + " " + self.t("MSG-REP-SUM-folded", weak=count(CORROBORATION), none=count(REJECTED))
        tail = "".join(
            _el("p", x)
            for x in (
                sentence,
                self.t("MSG-REP-SUM-coverage", read=read, total=len(cols), percent=self.percent(read, len(cols))),
                self.t("MSG-REP-SUM-samples", shown=with_samples, total=len(self.tables)),
                self.t("MSG-REP-SUM-queries", n=self.ev.queries_used or self.snap.queries_used),
            )
        )
        return _el("ul", items) + tail

    def key_marks(self, t: TableInfo, c: ColumnInfo) -> str:
        marks: list[str] = []
        if c.name in t.primary_key:
            marks.append(self.t("MSG-REP-KEY-primary"))
        if any(k == (c.name,) for k in t.unique_keys) and c.name not in t.primary_key:
            marks.append(self.t("MSG-REP-KEY-unique"))
        for fk in self.snap.foreign_keys:
            if (fk.schema_name, fk.table) == (t.schema_name, t.name) and c.name in fk.columns:
                if (fk.ref_schema, fk.ref_table) in self.visible:
                    marks.append(html_text(self.msg("MSG-REP-KEY-link", table=fk.ref_table)))
        return ", ".join(marks)

    def hidden_reason(self, c: ColumnInfo) -> str | None:
        if c.unreadable:
            return "unreadable"
        if c.sensitive and c.sensitive_reason == "binary_value":
            return "file"
        if c.sensitive:
            return "unchecked" if c.sensitive_reason in self.r("unchecked_reasons") else "sensitive"
        return None

    def column_row(self, t: TableInfo, c: ColumnInfo) -> str:
        why = self.hidden_reason(c)
        holds = self.t(f"MSG-REP-TYPE-{self.family(c.type_name)}")
        if why:
            holds += " " + _el("span", self.t(f"MSG-REP-HIDDEN-{why}"), "hidden")
        if c.not_comparable and why is None:
            holds += " " + _el("span", self.t("MSG-REP-NOTCOMP"), "hidden")
        open_col = why is None
        filled = "" if c.fill_rate is None or why == "unreadable" else f"{self.percent(c.fill_rate, 1)}%"
        distinct = "" if not open_col or c.distinct_count is None else str(c.distinct_count)
        rng = ""
        if open_col and c.min_value is not None and c.max_value is not None:
            rng = html_text(self.msg("MSG-REP-COL-range-value", low=self.shown(c.min_value), high=self.shown(c.max_value)))
        note = html_text(self.policy.mask_text(c.comment)) if c.comment else ""
        cells = [html_text(c.name), holds, self.key_marks(t, c), filled, distinct, rng, note]
        return _el("tr", "".join(_el("td", x) for x in cells))

    def table_block(self, t: TableInfo) -> str:
        rows = self.t("MSG-REP-TBL-rows", n=t.row_count) if t.row_count is not None else self.t("MSG-REP-TBL-rows-unknown")
        about = html_text(self.policy.mask_text(t.comment)) if t.comment else self.t("MSG-REP-TBL-nocomment")
        title = _el("span", html_text(t.name), "tname")
        if self.multi_schema:
            title += " " + _el("span", self.t("MSG-REP-TBL-where", schema=t.schema_name), "muted")
        head = _el("tr", "".join(_el("th", self.t(f"MSG-REP-COL-{k}")) for k in ("name", "holds", "keys", "filled", "distinct", "range", "note")))
        body = "".join(self.column_row(t, c) for c in t.columns)
        parts = [_el("h3", title), _el("p", f"{rows}. {about}", "muted"), _el("table", head + body)]
        parts.append(self.sample_block(t))
        return _el("div", "".join(parts), "box")

    def sample_block(self, t: TableInfo) -> str:
        cap = int(self.cfg.get("auto_build.sample_rows_shown"))
        closed = {c.name for c in t.columns if c.sensitive or c.unreadable}
        rows = t.samples[:cap]
        names = [n for n in (rows[0] if rows else {}) if n not in closed]
        if not rows or not names:
            return _el("p", self.t("MSG-REP-TBL-nosamples"), "muted")
        label = "MSG-REP-TBL-samples-masked" if self.mask_on else "MSG-REP-TBL-samples-plain"
        head = _el("tr", "".join(_el("th", html_text(n)) for n in names))
        body = "".join(_el("tr", "".join(_el("td", html_text(self.shown(r.get(n)))) for n in names)) for r in rows)
        return _el("h4", self.t(label)) + _el("table", head + body)

    def tables_section(self) -> str:
        blocks = [self.table_block(t) for t in self.tables] or [_el("p", self.t("MSG-REP-NONE"))]
        views = [
            _el(
                "li",
                _el("strong", html_text(v.name))
                + " "
                + (
                    html_text(self.msg("MSG-REP-VIEW-cols", cols=", ".join(v.columns)))
                    if v.columns
                    else _el("span", self.t("MSG-REP-VIEW-nocols"), "muted")
                ),
            )
            for v in sorted(self.snap.views, key=lambda v: (v.schema_name, v.name))
        ]
        procs = [_el("li", html_text(p.name)) for p in sorted(self.snap.procedures, key=lambda p: (p.schema_name, p.name))]
        out = "".join(blocks)
        out += _el("h3", self.t("MSG-REP-VIEW-heading")) + (_el("ul", "".join(views)) if views else _el("p", self.t("MSG-REP-NONE")))
        out += _el("h3", self.t("MSG-REP-PROC-heading")) + (_el("ul", "".join(procs)) if procs else _el("p", self.t("MSG-REP-NONE")))
        return out

    def edge_line(self, e: JoinEdge) -> str:
        return html_text(
            self.msg(
                "MSG-REP-REL-line",
                from_table=e.from_table,
                from_cols=", ".join(e.from_cols),
                to_table=e.to_table,
                to_cols=", ".join(e.to_cols),
            )
        )

    def evidence_line(self, ev: Evidence) -> str | None:
        n = ev.count if ev.count is not None else 0
        if ev.kind == "declared_fk":
            return self.safe_msg(f"MSG-REP-EV-declared_fk-{ev.detail}")
        if ev.kind == "inclusion":
            return self.safe_msg("MSG-REP-EV-inclusion", matched=n, total=ev.total or 0, percent=self.percent(ev.value or 0, 1))
        if ev.kind in ("key_domain", "chance_overlap"):
            return self.safe_msg(f"MSG-REP-EV-{ev.kind}-{'ok' if ev.ok else 'low'}", n=n)
        if ev.kind in ("view_sql", "orphan_share", "competing_path"):
            return self.safe_msg(f"MSG-REP-EV-{ev.kind}", n=n)
        return None

    def raw_msg(self, mid: str, **fmt: Any) -> str | None:
        try:
            return self.msg(mid, **fmt)
        except ConfigError:
            return None

    def safe_msg(self, mid: str, **fmt: Any) -> str | None:
        text = self.raw_msg(mid, **fmt)
        return None if text is None else html_text(text)

    def relationship_item(self, e: JoinEdge) -> str:
        label = self.t(f"MSG-REP-LABEL-{e.trust_level}")
        bits = [_el("div", _el("strong", self.edge_line(e)) + " " + _el("span", label, "tag"))]
        card = self.safe_msg(f"MSG-REP-CARD-{e.cardinality}")
        if card:
            bits.append(_el("div", card, "muted"))
        sources = ", ".join(x for x in (self.raw_msg(f"MSG-REP-SRC-{s}") for s in e.sources) if x)
        if sources:
            bits.append(_el("div", html_text(self.msg("MSG-REP-REL-based", sources=sources))))
        lines = [x for x in (self.evidence_line(v) for v in e.evidence) if x]
        if lines:
            bits.append(_el("div", self.t("MSG-REP-REL-because") + _el("ul", "".join(_el("li", x) for x in lines))))
        return _el("li", "".join(bits), f"rel rel-{e.trust_level}", id=f"rel-{e.rel_id}")

    def listed(self, pairs: list[tuple[str, str]]) -> str:
        """Items as a list; labels named in `collapsed_labels` go into their own closed fold-out with the count in the title."""
        folded = {str(x) for x in self.r("collapsed_labels")}
        visible = [item for label, item in pairs if label not in folded]
        out = _el("ul", "".join(visible)) if visible else ""
        for label in self.r("label_order"):
            fold = [item for lab, item in pairs if lab == label and label in folded]
            if fold:
                out += _el("details", _el("summary", self.t(f"MSG-REP-FOLD-{label}", n=len(fold))) + _el("ul", "".join(fold)))
        return out

    def relationships_section(self) -> str:
        if not self.edges:
            return _el("p", self.t("MSG-REP-REL-nothing"))
        return self.listed([(e.trust_level, self.relationship_item(e)) for e in self.edges])

    def question_reasons(self, e: JoinEdge) -> list[str]:
        """What the owner is asked for: the label's own action, and (R24) that the search stopped early, both when both are true."""
        reasons = [e.trust_level] if e.trust_level in {str(x) for x in self.r("question_labels")} else []
        if _unfinished_route_search(e):
            reasons.append("route_search_stopped")
        return reasons or [e.trust_level]

    def question_item(self, e: JoinEdge) -> str:
        body = (
            _el("div", _el("strong", self.edge_line(e)) + " " + _el("span", self.t(f"MSG-REP-LABEL-{e.trust_level}"), "tag"))
            + _el("div", html_text(e.status_text))
            + "".join(_el("div", self.t(f"MSG-REP-Q-action-{reason}"), "muted") for reason in self.question_reasons(e))
        )
        return _el("li", body, f"q q-{e.trust_level}")

    def questions_section(self) -> str:
        if not self.asked:
            return _el("p", self.t("MSG-REP-Q-none"))
        shown, more = self.asked[: self.cap], self.asked[self.cap :]
        out = _el("p", self.t("MSG-REP-Q-intro"))
        if shown:
            out += _el("ul", "".join(self.question_item(e) for e in shown))
        if more:
            out += _el(
                "details",
                _el("summary", self.t("MSG-REP-Q-more", n=len(more))) + _el("ul", "".join(self.question_item(e) for e in more)),
            )
        return out

    def blind_spots_section(self) -> str:
        todo_map = self.r("blind_spot_todo")
        items = []
        for s in self.spots:
            todo = todo_map.get(s.reason_id, self.r("blind_spot_todo_default"))
            bits = [_el("div", html_text(s.message))]
            where = self.where(s)
            if where:
                bits.append(_el("div", html_text(self.msg("MSG-REP-BS-where", where=where)), "muted"))
            bits.append(_el("div", self.t(f"MSG-REP-TODO-{todo}"), "muted"))
            items.append(_el("li", "".join(bits), f"bs bs-{s.reason_id}"))
        out = _el("p", self.t("MSG-REP-BS-intro")) + _el("ul", "".join(items))
        if self.asked:
            out += _el("p", self.t("MSG-REP-BS-qnote", n=len(self.asked)), "muted")
        return out

    def glossary_section(self) -> str:
        rows = "".join(
            _el("tr", _el("th", self.t(f"MSG-REP-GLT-{term}")) + _el("td", self.t(f"MSG-REP-GLD-{term}")))
            for term in self.r("glossary_terms")
        )
        return _el("table", rows)

    # ---- page --------------------------------------------------------------------------------
    def page(self) -> str:
        builders: dict[str, Callable[[], str]] = {
            "summary": self.summary,
            "tables": self.tables_section,
            "relationships": self.relationships_section,
            "questions": self.questions_section,
            "blind_spots": self.blind_spots_section,
            "glossary": self.glossary_section,
        }
        order = [str(s) for s in self.r("sections")]
        ident = {s: s.replace("_", "-") for s in order}
        nav = _el(
            "nav",
            self.t("MSG-REP-NAV") + ": " + " ".join(_el("a", self.t(f"MSG-REP-SEC-{s}"), href=f"#{ident[s]}") for s in order),
        )
        sections = "".join(
            _el("section", _el("h2", self.t(f"MSG-REP-SEC-{s}")) + builders[s](), id=ident[s]) for s in order
        )
        title = self.t("MSG-REP-TITLE", version=self.version)
        head = _el("head", '<meta charset="utf-8">' + _el("title", title) + _el("style", str(self.r("css"))))
        body = _el("body", _el("main", _el("h1", title) + _el("p", self.t("MSG-REP-INTRO")) + nav + sections))
        return "<!DOCTYPE html>\n" + _el("html", head + body, lang="en") + "\n"


def render_html(
    snapshot: Snapshot,
    evidence: JoinEvidence,
    *,
    version: int,
    config_service: ConfigService | None = None,
    config: EngineConfig | None = None,
) -> str:
    """The whole report page for one structure snapshot and its relationship evidence."""
    svc = config_service or ConfigService()
    cfg = config or svc.load()
    return _Renderer(snapshot, evidence, int(version), svc, cfg).page()


def build_document(snapshot: Snapshot, evidence: JoinEvidence, *, version: int) -> str:
    """The JSON snapshot that sits next to the page (same content, machine readable)."""
    doc = {
        "version": int(version),
        "structure": snapshot.model_dump(mode="json"),
        "relationships": evidence.model_dump(mode="json"),
    }
    return json.dumps(doc, ensure_ascii=False, separators=(",", ":")) + "\n"


# --------------------------------------------------------------------------------------------------
# Storage and versions
# --------------------------------------------------------------------------------------------------
def _templates(svc: ConfigService) -> tuple[str, str]:
    return str(_setting(svc, "snapshot_filename_template")), str(_setting(svc, "report_filename_template"))


def _version_re(template: str) -> re.Pattern[str]:
    head, tail = template.split(_VERSION_FIELD)
    return re.compile("^" + re.escape(head) + r"(\d+)" + re.escape(tail) + "$")


def next_version(folder: Path | str, *, config_service: ConfigService | None = None) -> int:
    """Highest version already in the folder plus one (the first version when there is none)."""
    svc = config_service or ConfigService()
    first = int(_setting(svc, "first_version"))
    base = Path(folder)
    if not base.is_dir():
        return first
    patterns = [_version_re(t) for t in _templates(svc)]
    found = [int(m.group(1)) for p in base.iterdir() for pat in patterns if (m := pat.match(p.name))]
    return max(found) + 1 if found else first


def _write_new(path: Path, text: str) -> None:
    """Create the file and fail if it already exists: an earlier version is never overwritten."""
    with open(path, "x", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def write_versioned(
    folder: Path | str,
    *,
    make_json: Callable[[int], str],
    make_html: Callable[[int], str],
    config_service: ConfigService | None = None,
) -> tuple[int, Path, Path]:
    """Write the next version of both files. If the number is taken meanwhile, the next free one is used."""
    svc = config_service or ConfigService()
    base = Path(folder)
    base.mkdir(parents=True, exist_ok=True)
    json_tpl, html_tpl = _templates(svc)
    tried = 0
    while True:
        version = max(next_version(base, config_service=svc), tried + 1)
        tried = version
        json_path = base / json_tpl.format(version=version)
        html_path = base / html_tpl.format(version=version)
        json_text, html_page = make_json(version), make_html(version)  # both are built before any file is created
        try:
            _write_new(json_path, json_text)
        except FileExistsError:
            continue
        try:
            _write_new(html_path, html_page)
        except FileExistsError:
            json_path.unlink()
            continue
        return version, json_path, html_path


# --------------------------------------------------------------------------------------------------
# One run: scan, relationships, report, audit
# --------------------------------------------------------------------------------------------------
def protected_folder(svc: ConfigService) -> Path:
    """The app's own data folder: under the user's application data (else the home folder)."""
    base = os.environ.get(str(_setting(svc, "default_base_env")))
    return (Path(base) if base else Path.home()).joinpath(*[str(p) for p in _setting(svc, "default_subfolder")])


def _audit(
    store: AuditStore | None, svc: ConfigService, cfg: EngineConfig, dialect: str, kind: str, details: dict[str, Any]
) -> None:
    if store is None:
        return
    store.record_event(
        kind=kind,
        rule_id=str(_setting(svc, "audit_rule_id")),
        pid=os.getpid(),
        protocol="SQLITE" if dialect == "sqlite" else "TDS",
        remote_ip=str(cfg.get("network.engine_host")),
        remote_port=int(svc.engine_setting("audit", "sentinel_no_port")),
        details=details,
    )


def discover_and_report(
    catalog_connector: ReadOnlySqlConnector,
    *,
    data_connector_factory: Callable[[Sequence[str]], ReadOnlySqlConnector],
    output_dir: Path | str | None = None,
    config_service: ConfigService | None = None,
    config: EngineConfig | None = None,
    audit_store: AuditStore | None = None,
) -> ReportFiles:
    """Scan, check the relationships, then write the next report version. Read-only toward the source."""
    svc = config_service or ConfigService()
    cfg = config or svc.load()
    target = output_dir or cfg.get("discovery.output_dir")
    if not target:
        raise ConfigError(svc.get_message("MSG-REP-ERR-no-folder"))
    dialect = catalog_connector.dialect
    _audit(audit_store, svc, cfg, dialect, "discovery_started", {})
    # The scan must not write its own single-file copy: this module writes the versioned files.
    quiet = cfg.model_copy(update={"discovery": cfg.discovery.model_copy(update={"output_dir": None})})
    snap = scan(
        catalog_connector,
        data_connector_factory=data_connector_factory,
        config_service=svc,
        config=quiet,
        audit_store=audit_store,
    )
    ev = propose_joins(
        snap, data_connector_factory=data_connector_factory, config_service=svc, config=quiet, audit_store=audit_store
    )
    counts = {
        "tables": len(snap.tables),
        "views": len(snap.views),
        "procedures": len(snap.procedures),
        "relationships": len(ev.edges),
        "blind_spots": len(listed_spots(snap, ev, svc)),
        "questions": len(question_edges(ev.edges, svc)),
        "queries": ev.queries_used,
    }
    _audit(audit_store, svc, cfg, dialect, "discovery_completed", dict(counts))
    version, json_path, html_path = write_versioned(
        Path(str(target)),
        make_json=lambda v: build_document(snap, ev, version=v),
        make_html=lambda v: render_html(snap, ev, version=v, config_service=svc, config=cfg),
        config_service=svc,
    )
    _audit(
        audit_store,
        svc,
        cfg,
        dialect,
        "report_written",
        {"snapshot_file": json_path.name, "report_file": html_path.name, "version": version},
    )
    return ReportFiles(
        version=version, json_path=json_path, html_path=html_path, counts=counts,
        outside_protected_folder=not json_path.resolve().is_relative_to(protected_folder(svc).resolve()),
    )
