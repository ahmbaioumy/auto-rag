"""WO-G4 M1: the published knowledge becomes the answer model (`metric_guards.Model`). Only what is proven goes in.

Pure: reads no database and calls no model. Inputs: the items of one published generation, its structure snapshot, the per-column
classification, the pack and the admin's confirmations. No guess ever becomes a number: a column, link, pack binding or time
column without proof is left out of the model, and an admin-queue entry carries its evidence (names, counts and shares, never a
data value). Join proof comes from join_evidence (via the relationship items); grain and path logic stay in metric_guards.
"""

from __future__ import annotations

import dataclasses
import re
from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Collection, Mapping, Sequence

from autorag.engine import discovery
from autorag.engine import knowledge_model as km
from autorag.engine import metric_guards as mg
from autorag.engine.config import ConfigService
from autorag.engine.join_evidence import JoinEdge, JoinEvidence

if TYPE_CHECKING:
    from autorag.engine.binding_proof import ProofResult

_SECTION = "answer_model"
UNCHECKED = "unchecked"
_PUBLIC = "public"
_MODEL_CLASSES = frozenset({_PUBLIC, "restricted"})  # policy_gate tags that may enter; restricted is still checked per user
_ONE_PARENT = frozenset({"many_to_one", "one_to_one"})
_RELATION, _GRAIN = "relationship", "grain_candidate"
ACCEPT, REJECT = "accept", "reject"
_NON_ADDITIVE = "non_additive"
_COUNT = "count"
_WORDS = re.compile(r"\W+")
_TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# admin-queue kinds and reasons
Q_LINK, Q_BINDING, Q_TIME, Q_NAME, Q_TYPE = "link", "binding", "time_column", "name", "column_type"
R_NOT_PROVEN, R_SHAPE, R_PARENT_KEY, R_COLUMN = "not_proven", "not_single_many_to_one", "parent_not_unique", "column_not_checked"
R_NO_PROOF, R_ADMIN_UNUSABLE, R_SEVERAL_DATES, R_NAME_CLASH = "binding_not_proven", "admin_choice_not_usable", "several_date_columns", "name_clash"
R_TYPE_MIXED = "mixed_values"
R_AMBIGUOUS_TEXT_DATE = "ambiguous_text_date_order"
R_PARTIAL_DATE = "text_date_not_all_readable"
R_MIXED_DATE_ORDER = "contradicting_date_order"
R_APPROVAL_OUTDATED = "approved_date_order_no_longer_holds"
_COMPACT_UNSURE = "ambiguous_compact"  # eight digits that may be a date or a number (set by discovery)
_EDGE_EVIDENCE = ("trust_level", "inclusion", "orphan_rows", "checked_rows", "chance_p")
EXACT_NAME = 100  # name_score of a column spelled exactly like the field (above any count of shared words)
_FIELD_JOIN = ","  # one doubt over several interchangeable fields names them in one subject


@dataclass(frozen=True)
class Confirmation:
    """One admin decision (until G9's screen and the admin items: passed in). kind "link": subject = relationship item id, choice
    accept | reject (a preferred path is the reject of the other link). kind "binding": subject = pack field id, table + column, an
    optional additivity / aggregate. kind "time_column": subject = table, column; for a text date
    column choice = the approved order "dmy" | "mdy" | "ymd" (or a whole form name), "text" / "number" = no date."""
    kind: str
    subject: str
    choice: str = ""
    table: str = ""
    column: str = ""
    additivity: str | None = None
    aggregate: str | None = None


@dataclass(frozen=True)
class AdminRecord:
    kind: str
    subject: str
    reason: str
    evidence: tuple[tuple[str, str], ...] = ()
    choices: tuple[str, ...] = ()


@dataclass(frozen=True)
class ModelBuild:
    model: mg.Model
    fingerprint: str  # sha256 of the model's canonical JSON: names and types only
    admin_records: tuple[AdminRecord, ...]
    bound: tuple[AdminRecord, ...] = ()  # evidence of each binding the data proved (rule id, rows checked, share, rivals)


@dataclass(frozen=True)
class _Settings:
    time_units: tuple[str, ...]
    time_types: frozenset[str]
    dimension_types: frozenset[str]
    proposals: int
    rule_share: float
    compact_years: tuple[int, int]

    @classmethod
    def read(cls, service: ConfigService) -> "_Settings":
        def get(key: str) -> Any:
            return service.engine_setting(_SECTION, key)

        return cls(tuple(str(u) for u in get("time_units")), frozenset(str(t).lower() for t in get("time_types")),
                   frozenset(str(t).lower() for t in get("dimension_types")), int(get("max_binding_proposals")),
                   float(service.load().get("auto_build.rule_match_share")),
                   (int(service.load().get("auto_build.date_text_min_year")), int(service.load().get("auto_build.date_text_max_year"))))


def classes_from_column_info(snapshot: discovery.Snapshot) -> dict[tuple[str, str, str], str]:
    """TEMPORARY class map, replaced by G5's per-column classification read function at the merge (PM ruling G5 step 2, addition to
    point 4). Checked, readable and not sensitive = "public"; sensitive, unreadable or never checked = "unchecked" (left out)."""
    return {(t.schema_name, t.name, c.name): _PUBLIC if c.checked and not c.sensitive and not c.unreadable else UNCHECKED
            for t in snapshot.tables for c in t.columns}


def physical_name(dialect: str, schema: str, table: str) -> str:
    """The name a plan reads a table by: bare in SQLite's main schema, else schema.table (discovery's allowed-table spelling)."""
    return table if dialect == "sqlite" and schema == "main" else f"{schema}.{table}"


def _norm(name: str) -> str:
    return _WORDS.sub("_", km.normalize_hidden_name(name)).strip("_")


def field_spellings(pack: Mapping[str, Any], field: str) -> set[str]:
    """The normalised names a pack field may carry: its id, its `field_name_hints`, and the term and English synonyms of a glossary
    entry that names the field (`field:`)."""
    spelled = {_norm(field), *(_norm(str(h)) for h in (pack.get("field_name_hints") or {}).get(field) or ())}
    for entry in pack.get("glossary") or ():
        if isinstance(entry, Mapping) and entry.get("field") == field:
            spelled |= {_norm(str(t)) for t in [entry.get("term", ""), *(entry.get("synonyms_en") or ())] if t}
    return spelled - {""}


def name_score(spelled: Collection[str], column: str) -> int:
    """How strongly a column name matches a field: `EXACT_NAME` for one of its spellings, else the number of shared words."""
    own = _norm(column)
    if own in spelled:
        return EXACT_NAME
    words = {w for n in spelled for w in n.split("_") if w}
    return len(words & set(own.split("_")))


def usable_columns(snapshot: discovery.Snapshot, classes: Mapping[tuple[str, str, str], str], hidden_names: Collection[str] = (),
                   ) -> tuple[dict[str, tuple[str, discovery.TableInfo]], dict[tuple[str, str], discovery.ColumnInfo]]:
    """Rule 1: ("schema.table" as items spell it -> (plan name, table)), ((plan name, column) -> a column that may enter the model:
    classified public or restricted and no hidden name)."""
    hidden = tuple(hidden_names)

    def is_hidden(name: str) -> bool:
        return bool(hidden) and km.redact_hidden(name, hidden) != name

    names: dict[str, tuple[str, discovery.TableInfo]] = {}
    usable: dict[tuple[str, str], discovery.ColumnInfo] = {}
    for table in snapshot.tables:
        if is_hidden(table.name):
            continue
        name = physical_name(snapshot.dialect, table.schema_name, table.name)
        names[f"{table.schema_name}.{table.name}"] = (name, table)
        for column in table.columns:
            tag = classes.get((table.schema_name, table.name, column.name), UNCHECKED)
            if tag in _MODEL_CLASSES and not is_hidden(column.name):
                usable[(name, column.name)] = column
    return names, usable


def build_answer_model(items: Sequence[km.KnowledgeItem], snapshot: discovery.Snapshot, classes: Mapping[tuple[str, str, str], str],
                       pack: Mapping[str, Any], confirmations: Sequence[Confirmation] = (), *, config_service: ConfigService,
                       hidden_names: Collection[str] = (), evidence: JoinEvidence | None = None,
                       rule_shares: Mapping[str, float] | None = None, proof: ProofResult | None = None) -> ModelBuild:
    """`classes`: (schema, table, column) -> tag; a missing column is "unchecked". `proof`: the measured binding proof of the same
    data (binding_proof.prove_bindings, rule 7c); `rule_shares` (rule id -> measured share) is the older, name-exact form of it.
    `evidence`: the join evidence of the same scan, only to show the admin why a link is unproven."""
    settings = _Settings.read(config_service)
    chosen = {(c.kind, c.subject): c for c in confirmations}
    admin_items: list[AdminRecord] = list(proof.doubts) if proof is not None else []  # one question per doubt, with its measured shares
    names, usable = usable_columns(snapshot, classes, hidden_names)
    for (table, column), info in usable.items():
        if info.type_inference_mixed:
            shares = tuple((family, f"{share:.4f}") for family, share in sorted(info.type_inference_shares.items()))
            admin_items.append(AdminRecord(Q_TYPE, f"{table}.{column}", R_TYPE_MIXED, shares))
    keys: dict[str, list[tuple[str, ...]]] = {}  # plan name -> proven keys (declared primary key first, then unique keys)
    for item in items:
        if item.kind == _GRAIN and item.usable and not item.admin_conflict and item.subject in names:
            keys.setdefault(names[item.subject][0], []).append(tuple(item.content.get("keys") or ()))
    links, joined = _links(items, names, usable, keys, chosen, evidence, admin_items)
    proven = {p.subject: (dict(p.evidence)["table"], dict(p.evidence)["column"]) for p in (proof.bound if proof is not None else ())}
    doubted = {f for d in (proof.doubts if proof is not None else ()) for f in d.subject.split(_FIELD_JOIN)}
    measures = _bindings(pack, usable, chosen, rule_shares or {}, settings, admin_items, proven=proven, doubted=doubted)
    taken = {_norm(str(f)) for f in pack.get("standard_fields") or {}}
    taken |= {_norm(str(k.get("id"))) for k in pack.get("kpis") or () if isinstance(k, Mapping)}
    keyed = joined | {(t, c) for t, sets in keys.items() for k in sets for c in k} | {(m.table, m.column) for m in measures}
    dimensions = _dimensions(names, usable, keyed, taken, settings, admin_items)
    tables = tuple(_table(name, info, keys, usable, chosen, settings, admin_items) for name, info in names.values())
    model = mg.Model(tables=tables, measures=tuple(measures), dimensions=dimensions, links=tuple(links), time_units=settings.time_units)
    fingerprint = km.sha256_hex(km.canonical_json(dataclasses.asdict(model)))
    bound = tuple(p for p in (proof.bound if proof is not None else ()) if any(m.id == p.subject for m in measures))
    return ModelBuild(model, fingerprint, tuple(sorted(admin_items, key=lambda e: (e.kind, e.subject, e.reason))), bound)


def _links(items: Sequence[km.KnowledgeItem], names: Mapping[str, tuple[str, discovery.TableInfo]],
           usable: Mapping[tuple[str, str], discovery.ColumnInfo], keys: Mapping[str, list[tuple[str, ...]]],
           chosen: Mapping[tuple[str, str], Confirmation], evidence: JoinEvidence | None,
           admin_items: list[AdminRecord]) -> tuple[list[mg.Link], set[tuple[str, str]]]:
    """Rules 2 and 3: automatic only for an eligible, usable, accepted, single-column link to one parent row over a proven parent key.
    An admin "accept" lifts only the missing proof, never the shape or the key (that would multiply rows); "reject" drops the link."""
    edges = {e.rel_id: e for e in (evidence.edges if evidence is not None else ())}
    out: list[mg.Link] = []
    joined: set[tuple[str, str]] = set()
    for item in items:
        content = item.content
        if item.kind != _RELATION or content.get("hidden_refs") or content.get("from") not in names or content.get("to") not in names:
            continue  # a link over a hidden object is never named nor used
        child, parent = names[content["from"]][0], names[content["to"]][0]
        child_cols, parent_cols = tuple(content.get("from_cols") or ()), tuple(content.get("to_cols") or ())
        decision = chosen.get((Q_LINK, item.item_id))
        if decision is not None and decision.choice == REJECT:
            continue
        if content.get("cardinality") not in _ONE_PARENT or len(child_cols) != 1 or len(parent_cols) != 1:
            reason = R_SHAPE
        elif parent_cols not in keys.get(parent, ()):
            reason = R_PARENT_KEY
        elif (child, child_cols[0]) not in usable or (parent, parent_cols[0]) not in usable:
            reason = R_COLUMN
        elif (item.eligible and content.get("accepted") is True) or (decision is not None and decision.choice == ACCEPT
                                                                     and not item.admin_conflict):
            out.append(mg.Link(child, child_cols[0], parent, parent_cols[0], accepted=True))
            joined.update({(child, c) for c in child_cols} | {(parent, c) for c in parent_cols})
            continue
        else:
            reason = R_NOT_PROVEN
        admin_items.append(AdminRecord(Q_LINK, item.item_id, reason, _link_evidence(item, edges.get(str(content.get("rel_id"))))))
    return out, joined


def _link_evidence(item: km.KnowledgeItem, edge: JoinEdge | None) -> tuple[tuple[str, str], ...]:
    content = item.content
    shown = [("from", f"{content['from']}({', '.join(content.get('from_cols') or ())})"),
             ("to", f"{content['to']}({', '.join(content.get('to_cols') or ())})"), ("cardinality", str(content.get("cardinality")))]
    if edge is not None:  # counts and shares only: never a value of the data
        shown += [(key, str(getattr(edge, key))) for key in _EDGE_EVIDENCE if getattr(edge, key) is not None]
    return tuple(shown)


def _type_fits(meta: Mapping[str, Any], declared: str) -> bool:
    kind = meta.get("type") or meta.get("unit")
    return mg.is_integer_type(declared) if kind == _COUNT else mg.is_numeric_type(declared)


def _bindings(pack: Mapping[str, Any], usable: Mapping[tuple[str, str], discovery.ColumnInfo],
              chosen: Mapping[tuple[str, str], Confirmation], shares: Mapping[str, float], settings: _Settings,
              admin_items: list[AdminRecord], *, proven: Mapping[str, tuple[str, str]], doubted: Collection[str]) -> list[mg.Measure]:
    """Rules 6 and 7: a pack field -> one physical column. Automatic when the measured proof bound it (`proven`), or when (a) exactly
    one usable column is named like the field or one of its hints, (b) its type fits, and (c) a validation rule over bound fields
    holds at `auto_build.rule_match_share`.
    Else ranked proposals for the admin. Additivity is always written: the binding's, else the pack's, else non_additive."""
    fields = {str(k): v if isinstance(v, Mapping) else {} for k, v in (pack.get("standard_fields") or {}).items()}
    by_name: dict[str, list[tuple[str, str]]] = {}
    for place in usable:
        by_name.setdefault(_norm(place[1]), []).append(place)
    spelled = {f: field_spellings(pack, f) for f in fields}
    found: dict[str, tuple[str, str]] = {}
    for field, meta in fields.items():
        hits = list(dict.fromkeys(p for n in spelled[field] for p in by_name.get(n, ())))
        if len(hits) == 1 and _type_fits(meta, usable[hits[0]].type_name):
            found[field] = hits[0]
    measures: list[mg.Measure] = []
    for field, meta in fields.items():
        decision = chosen.get((Q_BINDING, field))
        measured = proven.get(field)
        by_proof = decision is None and measured in usable and _type_fits(meta, usable[measured].type_name)
        place = (decision.table, decision.column) if decision is not None else (measured if by_proof else found.get(field))
        if decision is not None and (place not in usable or not _type_fits(meta, usable[place].type_name)):
            admin_items.append(AdminRecord(Q_BINDING, field, R_ADMIN_UNUSABLE))
            continue
        if field in doubted and decision is None:
            continue  # its one question is already in the administrator review list, with the measured shares
        if place is None or (decision is None and not by_proof
                             and not _rule_holds(field, found, fields, pack, shares, settings.rule_share)):
            admin_items.append(AdminRecord(Q_BINDING, field, R_NO_PROOF, choices=_proposals(spelled[field], meta, usable, settings)))
            continue
        additivity = (decision.additivity if decision is not None else None) or meta.get("additivity") or _NON_ADDITIVE
        measures.append(mg.Measure(field, place[0], place[1], additivity=str(additivity),
                                   aggregate=decision.aggregate if decision is not None else None, column_type=usable[place].type_name))
    return measures


def _rule_holds(field: str, found: Mapping[str, tuple[str, str]], fields: Collection[str], pack: Mapping[str, Any],
                shares: Mapping[str, float], share: float) -> bool:
    for rule in pack.get("validation_rules") or ():
        if not isinstance(rule, Mapping):
            continue
        used = {t for t in _TOKEN.findall(str(rule.get("rule", ""))) if t in fields}
        measured = shares.get(str(rule.get("id")))
        if field in used and used <= found.keys() and measured is not None and float(measured) >= share:
            return True
    return False


def _proposals(spelled: set[str], meta: Mapping[str, Any], usable: Mapping[tuple[str, str], discovery.ColumnInfo],
               settings: _Settings) -> tuple[str, ...]:
    """Up to `max_binding_proposals` columns of a fitting type: the field's own spelling first, then the most shared words."""
    ranked = []
    for (table, column), info in usable.items():
        score = name_score(spelled, column)
        if score and _type_fits(meta, info.type_name):
            ranked.append((-score, table, column))
    return tuple(f"{t}.{c}" for _, t, c in sorted(ranked)[: settings.proposals])


def _dimensions(names: Mapping[str, tuple[str, discovery.TableInfo]], usable: Mapping[tuple[str, str], discovery.ColumnInfo],
                keyed: set[tuple[str, str]], taken: set[str], settings: _Settings, admin_items: list[AdminRecord]) -> tuple[mg.Dimension, ...]:
    """Text columns that are no key, link or measure column. Id = the column name; a name two tables share gets the table name in
    front; a clash that is left (or with a measure or KPI id) is dropped and named to the admin."""
    bare = {name: info.name for name, info in names.values()}
    found = [(t, c, i) for (t, c), i in usable.items() if mg._base_type(i.type_name) in settings.dimension_types  # noqa: SLF001
             and (i.date_text_form in (None, _COMPACT_UNSURE) or i.date_text_unreadable or _mixed(i)) and not i.not_comparable and (t, c) not in keyed]
    shared = Counter(_norm(c) for _, c, _ in found)
    ids = [(_norm(c) if shared[_norm(c)] == 1 else _norm(f"{bare[t]}_{c}"), t, c, i) for t, c, i in found]
    clash = Counter(ident for ident, *_ in ids)
    out: list[mg.Dimension] = []
    for ident, table, column, info in ids:
        if not ident or clash[ident] > 1 or ident in taken:
            admin_items.append(AdminRecord(Q_NAME, f"{table}.{column}", R_NAME_CLASH))
            continue
        out.append(mg.Dimension(ident, table, column, column_type=info.type_name))
    return tuple(out)


def _mixed(column: discovery.ColumnInfo) -> bool:
    """A text column whose values contradict each other on the day / month order (set by discovery)."""
    return str(column.date_text_form or "").startswith("mixed_")


def _readings(column: discovery.ColumnInfo) -> tuple[str, str]:
    """The two readings an admin chooses between for a column whose text form is not proven."""
    if column.date_text_form == _COMPACT_UNSURE:
        return f"{column.name}:yyyymmdd", f"{column.name}:number"
    return f"{column.name} as day/month/year", f"{column.name} as month/day/year"


def _order(form: str) -> str:
    """The order a text date form reads in: "dmy", "mdy" or "ymd"."""
    return form.split("_", 1)[0]


def _approved_form(column: discovery.ColumnInfo, choice: str) -> str | None:
    """The form a text column is read in under the admin's approval `choice` (the order, or a whole form name); None when what
    discovery sees now does not carry that order."""
    form, approved = str(column.date_text_form), _order(choice)
    if form.startswith("ambiguous_"):
        readings = {"ymd"} if form == _COMPACT_UNSURE else {"dmy", "mdy"}
        return f"{approved}_{form.removeprefix('ambiguous_')}" if approved in readings else None
    return form if _order(form) == approved else None


def _table(name: str, info: discovery.TableInfo, keys: Mapping[str, list[tuple[str, ...]]],
           usable: Mapping[tuple[str, str], discovery.ColumnInfo], chosen: Mapping[tuple[str, str], Confirmation],
           settings: _Settings, admin_items: list[AdminRecord]) -> mg.Table:
    """Rules 4 and 5: grain = the first proven key, () without one (such a table is never a parent: rule 2 needs the key). Exactly one
    usable date column is the time column; several wait for the admin's choice, so a period question is refused until then."""
    dated = [c for c in info.columns if (name, c.name) in usable and
             (mg._base_type(c.type_name) in settings.time_types or c.date_text_form)]  # noqa: SLF001
    pick = chosen.get((Q_TIME, name))
    for c in [c for c in dated if _mixed(c)]:  # never a date column: the only admin answer is "leave as text"
        dated.remove(c)
        if pick is None or (pick.column == c.name and pick.choice != "text"):
            admin_items.append(AdminRecord(Q_TIME, name, R_MIXED_DATE_ORDER, choices=(f"{c.name}:text",)))
    if pick is not None and pick.choice in {"number", "text"}:  # the admin says that column holds no date
        dated = [c for c in dated if c.name != pick.column]
        pick = None
    ambiguous = [c for c in dated if c.date_text_form and c.date_text_form.startswith("ambiguous_")]
    partial = [c for c in dated if c.date_text_unreadable]  # not every value is a date: only the admin takes such a column
    time, time_form, outdated = None, None, False
    if pick is not None:
        # an approval holds for one column read in one order; when the data no longer says that, nothing takes its place
        selected = next((c for c in dated if c.name == pick.column), None)
        time_form = _approved_form(selected, pick.choice) if selected is not None and selected.date_text_form else None
        outdated = selected is None or (bool(selected.date_text_form) and time_form is None)
        time = None if outdated else selected.name
    elif len(dated) == 1 and not ambiguous and not partial:
        time, time_form = dated[0].name, dated[0].date_text_form
    if time is None and (ambiguous or partial or outdated):  # one question per table, with the number and examples left out
        choices = tuple(choice for col in dated for choice in (
            _readings(col) if col in ambiguous
            else (f"{col.name}:{_order(col.date_text_form)}", f"{col.name}:text") if col.date_text_form and (col in partial or outdated)
            else (col.name,)))
        evidence = tuple(pair for col in partial for pair in (
            (f"{col.name}.unreadable", str(col.date_text_unreadable)),
            *((f"{col.name}.example", value) for value in col.date_text_examples)))
        reason = R_APPROVAL_OUTDATED if outdated else R_AMBIGUOUS_TEXT_DATE if ambiguous else R_PARTIAL_DATE
        admin_items.append(AdminRecord(Q_TIME, name, reason, evidence=evidence, choices=choices))
    elif time is None and len(dated) > 1:
        admin_items.append(AdminRecord(Q_TIME, name, R_SEVERAL_DATES, choices=tuple(c.name for c in dated)))
    grain = keys.get(name, [()])[0]
    years = settings.compact_years if time_form == "ymd_compact" else None
    return mg.Table(name, grain, time_column=time, time_unit=settings.time_units[0] if time else None, time_text_form=time_form,
                    time_years=years, label=info.name)
