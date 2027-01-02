"""WO-G4 M1: the published knowledge becomes the answer model (`metric_guards.Model`). Only what is proven goes in.

Pure: reads no database and calls no model. Inputs: the items of one published generation, its structure snapshot, the per-column
classification, the pack and the admin's confirmations. No guess ever becomes a number: a column, link, pack binding or time
column without proof is left out of the model, and an admin-queue entry carries its evidence (names, counts and shares, never a
data value). Join proof comes from join_evidence (via the relationship items); grain and path logic stay in metric_guards.
"""

from __future__ import annotations

import dataclasses
import json
import re
from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Collection, Mapping, Sequence

from autorag.engine import discovery
from autorag.engine import generated_measures as gm
from autorag.engine import knowledge_model as km
from autorag.engine import metric_guards as mg
from autorag.engine import wording
from autorag.engine.config import ConfigService
from autorag.engine.join_evidence import DENSE_OVERLAP, NOT_ASKED, REJECTED, JoinEdge, JoinEvidence, found_needs_confirmation, relation_id
from autorag.engine.join_evidence import name_score as link_name_score
from autorag.tools.config_loader import one_reading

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
Q_OPENED = "opened_column"  # choice = the review tag before the admin opened the column ("-": none)
Q_CLOSED = "closed_column"  # subject = "table.column" shown once and closed since; choice = new at every closing
Q_WAY = "usual_way"  # subject = "from table>to table", choice = metric_guards.way_key of the stretch meant
Q_COMPLETENESS = "completeness"
Q_ENTITY = "stock_entity"  # n9 point 7: subject = table, choice = the entity columns joined by _FIELD_JOIN
R_ENTITY_UNPROVEN = "entity_not_proven"
R_HIDDEN_LINK = "hidden_column_link_only"
MSG_HIDDEN_LINK = "MSG-JOIN-HIDDEN-ONLY"  # {column}: asked of the administrator only
R_NOT_PROVEN, R_SHAPE, R_PARENT_KEY, R_COLUMN = "not_proven", "not_single_many_to_one", "parent_not_unique", "column_not_checked"
R_NO_PROOF, R_ADMIN_UNUSABLE, R_SEVERAL_DATES, R_NAME_CLASH = "binding_not_proven", "admin_choice_not_usable", "several_date_columns", "name_clash"
R_TYPE_MIXED = "mixed_values"
# R4: a measured proof that no longer fits the data, structure or pack it was measured on; an admin choice the measured rule
# now contradicts (asked again, refused until then); the proof's own reason when no assignment held
R_PROOF_OUTDATED, R_ADMIN_CONTRADICTED, R_NO_HOLDING = "proof_outdated", "admin_choice_contradicted", "no_holding_assignment"
_EDGE_EVIDENCE = ("trust_level", "inclusion", "orphan_rows", "checked_rows", "chance_p", "parent_key_origin")
EXACT_NAME = 100  # name_score of a column spelled exactly like the field (above any count of shared words)
_FIELD_JOIN = ","  # one doubt over several interchangeable fields names them in one subject


@dataclass(frozen=True)
class Confirmation:
    """One admin decision (until G9's screen and the admin items: passed in). kind "link": subject = relationship item id, choice
    accept | reject (a preferred path is the reject of the other link). kind "binding": subject = pack field id, table + column, an
    optional additivity / aggregate. kind "time_column": subject = table, column."""
    kind: str
    subject: str
    choice: str = ""
    table: str = ""
    column: str = ""
    additivity: str | None = None
    aggregate: str | None = None
    exceptions: tuple[str, ...] = ()
    # run-measures G7, kind "measure" (generated_measures): subject = "table.column", choice sum | avg | last | hidden | withdrawn
    name: str = ""
    words: tuple[str, ...] = ()
    time_column: str = ""
    column_kind: str = ""  # the column's base type when decided: another kind later = asked again, not used
    by: str = ""
    at: str = ""


@dataclass(frozen=True)
class AdminRecord:
    kind: str
    subject: str
    reason: str
    evidence: tuple[tuple[str, str], ...] = ()
    choices: tuple[str, ...] = ()


@dataclass(frozen=True)
class FoundLink:
    """A link in use without a declaration, for the admin's list: a "reject" confirmation on `subject` switches it off."""
    subject: str
    evidence: tuple[tuple[str, str], ...] = ()
    choices: tuple[str, ...] = (REJECT,)


# the one state of a link, exactly as this build uses it (the Confirm data page lists these, never a second calculation)
L_CONFIRMED, L_UNCONFIRMED, L_WAITING, L_REJECTED = "confirmed", "unconfirmed", "waiting", "rejected"
W_DECLARED, W_FOUND, W_CONFIRMED, W_REJECTED, W_HIDDEN = "declared", "found", "confirmed", "rejected", "hidden"
W_NOT_CHECKED = "not_checked"  # the match could not be measured (time, right): said so, never called proven or wrong
W_CHANCE, W_HIDDEN_WEAK = "chance", "hidden_weak"  # nothing but the values points there: listed folded, never recommended
WEAK = (W_CHANCE, W_HIDDEN_WEAK)
_STATE_ORDER = (L_CONFIRMED, L_UNCONFIRMED, L_REJECTED, L_WAITING)  # one link listed by two items: the first of these stands


@dataclass(frozen=True)
class LinkState:
    subject: str  # relationship item id: what a confirmation decides
    child: str  # plan table names; a column is "" where it is hidden and so never named
    child_column: str
    parent: str
    parent_column: str
    state: str  # L_*
    why: str  # W_* or the R_* reason it waits
    share: float | None = None  # share of the child rows that have a parent row, as measured
    can_accept: bool = False  # an admin "yes" would put it in use
    clear: bool = False  # waiting, and nothing speaks against it: one click may confirm it with the others
    proven: bool = False  # count31: the data itself proves it (`_proven`): in use for every figure, no Yes is asked


@dataclass(frozen=True)
class ModelBuild:
    model: mg.Model
    fingerprint: str  # sha256 of the model's canonical JSON: names and types only
    admin_records: tuple[AdminRecord, ...]
    bound: tuple[AdminRecord, ...] = ()  # evidence of each binding the data proved (rule id, rows checked, share, rivals)
    generated: tuple[gm.GeneratedSpec, ...] = ()  # run-measures: figures the Build made itself (READY answer, WAITING for the admin)
    proposals: tuple[gm.Proposal, ...] = ()  # run-measures: the admin page's list (generated_measures.list_proposals)
    found: tuple[FoundLink, ...] = ()  # links in use that the link search found by itself
    group_words: Mapping[str, tuple[str, ...]] = dataclasses.field(default_factory=dict)  # dimension id -> the admin's words
    kept_paths: tuple[tuple[str, str], ...] = ()  # (plan table, column) the admin keeps hidden
    waiting_groups: tuple[tuple[str, str], ...] = ()  # (plan table, column) a group or filter column that waits for "use"
    link_states: tuple[LinkState, ...] = ()  # every link this build uses, asks about or was told to leave
    entries: tuple[gm.Entry, ...] = ()  # the catalogue (generated_measures): tables, permitted columns, products
    marks: tuple[tuple[str, str], ...] = ()  # (table, "fingerprint|rows") now: what a Yes on "all data is there" binds to
    layer: tuple[gm.Entry, ...] = ()  # links, figures and value names (the knowledge layer beside `entries`)


@dataclass(frozen=True)
class _Settings:
    time_units: tuple[str, ...]
    time_types: frozenset[str]
    row_version_types: frozenset[str]
    dimension_types: frozenset[str]
    proposals: int
    rule_share: float

    @classmethod
    def read(cls, service: ConfigService) -> "_Settings":
        def get(key: str) -> Any:
            return service.engine_setting(_SECTION, key)

        return cls(tuple(str(u) for u in get("time_units")), frozenset(str(t).lower() for t in get("time_types")),
                   frozenset(str(t).lower() for t in get("row_version_types")),
                   frozenset(str(t).lower() for t in get("dimension_types")), int(get("max_binding_proposals")),
                   float(service.load().get("auto_build.rule_match_share")))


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


def pack_fits(pack: Mapping[str, Any], snapshot: discovery.Snapshot, share: float) -> bool:
    """Whether the database names enough of the pack's fields: below `share` the pack is about something else and is not used."""
    fields = pack.get("standard_fields") or {}
    if not fields:
        return True
    names = {_norm(c.name) for t in snapshot.tables for c in t.columns}
    named = sum(1 for field in fields if field_spellings(pack, str(field)) & names)
    return named >= share * len(fields)


def doubtful_bindings(pack: Mapping[str, Any], snapshot: discovery.Snapshot, bindings: Mapping[str, str]) -> set[str]:
    """Fields whose proposed column ("table.column") lacks one of the three kinds of evidence: its NAME is a spelling of the
    field, its TYPE fits, and its VALUES were checked, are of one kind and are not all the same. Never accepted in one click."""
    columns = {f"{physical_name(snapshot.dialect, t.schema_name, t.name)}.{c.name}": c for t in snapshot.tables for c in t.columns}
    out = set()
    for field, place in bindings.items():
        info = columns.get(place)
        meta = (pack.get("standard_fields") or {}).get(field)
        sure = (info is not None and _norm(info.name) in field_spellings(pack, field)
                and _type_fits(meta if isinstance(meta, Mapping) else {}, info.type_name)
                and info.checked and not info.type_inference_mixed
                and (info.distinct_count is None or info.distinct_count > 1))
        if not sure:
            out.add(field)
    return out


def name_score(spelled: Collection[str], column: str) -> int:
    """How strongly a column name matches a field: `EXACT_NAME` for one of its spellings, else the number of shared words."""
    own = _norm(column)
    if own in spelled:
        return EXACT_NAME
    words = {w for n in spelled for w in n.split("_") if w}
    return len(words & set(own.split("_")))


def kept_hidden_columns(decisions: Sequence[Any]) -> frozenset[tuple[str, str]]:
    """(plan table, column) of every column the administrator keeps hidden."""
    return frozenset((d.table, d.column) for d in decisions if d.kind == gm.Q_MEASURE and d.choice == gm.HIDDEN)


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


def pack_identity(pack: Mapping[str, Any]) -> str:
    """sha256 of the pack parts a binding proof depends on: its id and version, standard fields, validation rules, field name
    hints and the glossary entries that name a field. Another value = the proof was measured for another pack."""
    head = pack.get("pack") or {}
    doc = {"pack": [str(head.get("id", "")), str(head.get("version", ""))] if isinstance(head, Mapping) else [],
           "fields": pack.get("standard_fields") or {}, "rules": list(pack.get("validation_rules") or ()),
           "hints": pack.get("field_name_hints") or {},
           "glossary": [e for e in pack.get("glossary") or () if isinstance(e, Mapping) and e.get("field")]}
    return km.sha256_hex(json.dumps(doc, sort_keys=True, ensure_ascii=False, default=str))


def table_identities(snapshot: discovery.Snapshot) -> dict[str, dict[str, str]]:
    """Per table as plans spell it: "structure" (schema, name, column names and types) and "content" (the whole scanned table:
    counts, keys, column statistics). Only sha256 digests, never a value. The stored structure snapshot has no min/max, so its
    "content" differs from the scan's; compare "content" only between two scans."""
    out = {}
    for table in snapshot.tables:
        shape = [table.schema_name, table.name, [[c.name, str(c.type_name)] for c in table.columns]]
        whole = table.model_dump(mode="json")
        out[physical_name(snapshot.dialect, table.schema_name, table.name)] = {
            "structure": km.sha256_hex(json.dumps(shape, ensure_ascii=False)),
            "content": km.sha256_hex(json.dumps(whole, sort_keys=True, ensure_ascii=False, default=str))}
    return out


def proof_current_tables(proof: ProofResult | None, snapshot: discovery.Snapshot, pack: Mapping[str, Any]) -> frozenset[str]:
    """The tables whose measured proof still fits: measured for this pack, and the table's structure unchanged. A proof without
    its measuring record (older generation) fits nothing: no automatic binding on it (fail closed). Data changes are judged by
    the refresh, which measures again or withdraws the entries (knowledge_refresh)."""
    measured = getattr(proof, "measured_on", None)
    if not isinstance(measured, Mapping) or measured.get("pack") != pack_identity(pack):
        return frozenset()
    now = table_identities(snapshot)
    tables = measured.get("tables") or {}
    return frozenset(t for t, ident in tables.items() if isinstance(ident, Mapping) and t in now
                     and ident.get("structure") == now[t]["structure"])


def _contradicted(proof: ProofResult | None, current: Collection[str], chosen: Mapping[tuple[str, str], Confirmation],
                  share: float) -> set[str]:
    """Pack fields whose admin binding a CURRENT measured proof contradicts: the proof binds the field to another column, or the
    proof measured the admin's column for that field and no assignment held (rule fails)."""
    if proof is None or not current:
        return set()
    out = set()
    for entry in proof.bound:
        place = (dict(entry.evidence).get("table"), dict(entry.evidence).get("column"))
        decision = chosen.get((Q_BINDING, entry.subject))
        if decision is not None and place[0] in current and place != (decision.table, decision.column):
            out.add(entry.subject)
    for doubt in proof.doubts:
        if doubt.reason != R_NO_HOLDING:
            continue
        fields = doubt.subject.split(_FIELD_JOIN)
        for key, value in doubt.evidence:
            table, sep, columns = str(key).partition(":")
            if not sep or table not in current:
                continue
            cols = columns.split(",")
            try:
                failed = float(value) < share
            except ValueError:
                continue
            for index, field in enumerate(fields):
                decision = chosen.get((Q_BINDING, field))
                if failed and decision is not None and index < len(cols) and (decision.table, decision.column) == (table, cols[index]):
                    out.add(field)
    return out


_FIXED_WIDTH = frozenset({"char", "nchar"})  # stored padded with spaces to the column's width


def _server_texts(snapshot: discovery.Snapshot, types: Collection[str]) -> tuple[tuple[str, str, str], ...]:
    """(table, column, "var" or "fixed") of every text column of a SQL Server source (metric_guards: a text means its bytes)."""
    if snapshot.dialect == "sqlite":
        return ()
    found = []
    for table in snapshot.tables:
        name = physical_name(snapshot.dialect, table.schema_name, table.name)
        for column in table.columns:
            base = mg._base_type(column.type_name)  # noqa: SLF001
            if base in types or base in ("char", "varchar", "nchar", "nvarchar", "text", "ntext", "sysname"):
                found.append((name, column.name, "fixed" if base in _FIXED_WIDTH else "var"))
    return tuple(found)


@one_reading()
def build_answer_model(items: Sequence[km.KnowledgeItem], snapshot: discovery.Snapshot, classes: Mapping[tuple[str, str, str], str],
                       pack: Mapping[str, Any], confirmations: Sequence[Confirmation] = (), *, config_service: ConfigService,
                       hidden_names: Collection[str] = (), evidence: JoinEvidence | None = None,
                       rule_shares: Mapping[str, float] | None = None, proof: ProofResult | None = None,
                       confirm_groups: bool = False) -> ModelBuild:
    """`classes`: (schema, table, column) -> tag; a missing column is "unchecked". `proof`: the measured binding proof of the same
    data (binding_proof.prove_bindings, rule 7c); `rule_shares` (rule id -> measured share) is the older, name-exact form of it.
    `evidence`: the join evidence of the same scan, only to show the admin why a link is unproven."""
    from autorag.engine import layer_changes as lc  # late import: it imports this module

    settings = _Settings.read(config_service)
    names, usable = usable_columns(snapshot, classes, hidden_names)
    confirmations = lc.hold(confirmations, items)  # run-layer L6: what a change made stale is not used until confirmed again
    confirmations = gm.expand_names(confirmations, names, gm.Settings.read(config_service))
    chosen = {(c.kind, c.subject): c for c in confirmations}
    admin_items: list[AdminRecord] = list(proof.doubts) if proof is not None else []  # one question per doubt, with its measured shares
    if snapshot.dialect != "sqlite":  # there a "timestamp" is a row version, not a date: neither date nor number nor measure
        usable = {place: info for place, info in usable.items() if mg._base_type(info.type_name) not in settings.row_version_types}  # noqa: SLF001
    raised = {i.subject for i in items if i.kind == "layer_suggestion" and i.content.get("personal")}  # AI: only ever more
    usable = {place: info.model_copy(update={"person": "ai"}) if f"{place[0]}.{place[1]}" in raised else info
              for place, info in usable.items()}
    listable = usable  # what the admin page lists, kept-hidden columns included
    kept = gm.kept_hidden(confirmations)
    usable = {place: info for place, info in usable.items() if place not in kept}  # enters nothing: no figure, group, link
    for (table, column), info in usable.items():
        if info.type_inference_mixed:
            shares = tuple((family, f"{share:.4f}") for family, share in sorted(info.type_inference_shares.items()))
            admin_items.append(AdminRecord(Q_TYPE, f"{table}.{column}", R_TYPE_MIXED, shares))
    keys: dict[str, list[tuple[str, ...]]] = {}  # plan name -> proven keys (declared primary key first, then unique keys)
    for item in items:
        if item.kind == _GRAIN and item.usable and not item.admin_conflict and item.subject in names:
            plan, key = names[item.subject][0], tuple(item.content.get("keys") or ())
            if not any((plan, column) in kept for column in key):
                keys.setdefault(plan, []).append(key)
    found_links: list[FoundLink] = []
    link_states: list[LinkState] = []
    links, joined = _links(items, names, usable, keys, chosen, evidence, admin_items, found_links,
                           wait=found_needs_confirmation(config_service), service=config_service, states=link_states,
                           join_only=_join_only(names, classes, hidden_names, kept))
    links = [*links, *_through_link_tables(links, names, settings)]
    composites = _composite_links(items, names, usable, keys, chosen, evidence)
    current = proof_current_tables(proof, snapshot, pack) if proof is not None else frozenset()
    entries = proof.bound if proof is not None else ()
    proven = {p.subject: (dict(p.evidence)["table"], dict(p.evidence)["column"]) for p in entries if dict(p.evidence).get("table") in current}
    outdated = {p.subject for p in entries if p.subject not in proven}  # measured on other data, structure or pack: never used
    doubted = {f for d in (proof.doubts if proof is not None else ()) for f in d.subject.split(_FIELD_JOIN)}
    contradicted = _contradicted(proof, current, chosen, settings.rule_share)
    measures = _bindings(pack, usable, chosen, rule_shares or {}, settings, admin_items, proven=proven, doubted=doubted,
                         outdated=outdated, contradicted=contradicted)
    taken = {_norm(str(f)) for f in pack.get("standard_fields") or {}}
    taken |= {_norm(str(k.get("id"))) for k in pack.get("kpis") or () if isinstance(k, Mapping)}
    keyed = joined | {(t, c) for t, sets in keys.items() for k in sets for c in k} | {(m.table, m.column) for m in measures}
    confirmed, measure_settings = gm.used_columns(confirmations), gm.Settings.read(config_service)
    dimensions = _dimensions(names, usable, keyed, taken, settings, admin_items, measure_settings, links)
    # A group or filter column answers at once (it makes no number); a personal or doubtful one waits for the admin's "use", and
    # with `confirm_groups` every one does. "Keep hidden" removed its columns above, whatever this says.
    waiting = tuple(d for d in dimensions if (d.table, d.column) not in confirmed
                    and (confirm_groups or gm.is_personal(d.column, measure_settings, d.table,
                                                         usable[(d.table, d.column)].about_a_person,
                                                         usable[(d.table, d.column)].cleared)))
    dimensions = tuple(d for d in dimensions if d not in waiting)
    person_keys = {plan: (info.primary_key[0] if len(info.primary_key) == 1 else "*") for plan, info in names.values()}
    dimensions = tuple(dataclasses.replace(d, persons=person_keys[d.table]) if usable[(d.table, d.column)].crowd else d for d in dimensions)
    # run-measures G1: the Build's own figures over the same usable columns, keys and links; a pack term wins on a clash
    picks = {s: c.column for (k, s), c in chosen.items() if k == Q_TIME}
    made = gm.generate(names, listable, keys, links, confirmations, taken | _pack_words(pack), picks, config_service=config_service,
                       hidden_names=hidden_names)
    clash = {m.id for m in measures} | {d.id for d in dimensions}
    measures = [*measures, *(m for m in made.measures if m.id not in clash)]
    for table, column in made.time_choices.items():  # G5: a date column the admin chose in a measure decision
        chosen.setdefault((Q_TIME, table), Confirmation(Q_TIME, table, column=column))
    declared_completeness = pack.get("table_completeness") if isinstance(pack.get("table_completeness"), Mapping) else {}
    source_confirmation = chosen.get((Q_COMPLETENESS, "source"))
    row_drop = _row_drop(config_service)
    stock_tables = frozenset(m.table for m in measures if (m.additivity or "").startswith(mg._SEMI_PREFIX))  # noqa: SLF001
    tables = tuple(_table(name, info, keys, usable, chosen, settings, admin_items, declared_completeness, measure_settings,
                          source_confirmation, row_drop=row_drop,
                          stock_tables=stock_tables)
                   for name, info in names.values())
    unknown_tables = tuple(table.name for table in tables if table.completeness == "unknown")
    if unknown_tables and source_confirmation is None:
        admin_items.append(AdminRecord(Q_COMPLETENESS, "source", "not_confirmed",
                                       tuple(("table", table) for table in unknown_tables),
                                       ("complete_all", *unknown_tables)))
    model = mg.Model(tables=tables, measures=tuple(measures), dimensions=dimensions, links=tuple(links), time_units=settings.time_units,
                     composites=composites, usual_ways=tuple(sorted((*c.subject.split(">", 1), c.choice) for c in confirmations
                                             if c.kind == Q_WAY and c.choice and ">" in c.subject)))
    fingerprint = km.sha256_hex(km.canonical_json(mg.model_record(model)))
    model = dataclasses.replace(model, text_columns=_server_texts(snapshot, settings.dimension_types))
    bound = tuple(p for p in entries if p.subject in proven and any(m.id == p.subject for m in measures))
    built = {m.id for m in measures}
    generated = tuple(s for s in made.specs if s.state == gm.WAITING or gm._formula_names(s.formula) <= built)  # noqa: SLF001
    said = {(c.table, c.column): tuple(w for w in (c.name, *c.words) if w) for c in confirmations
            if c.kind == gm.Q_MEASURE and c.choice == gm.USE}
    group_words = {d.id: said[(d.table, d.column)] for d in dimensions if said.get((d.table, d.column))}
    from autorag.engine import knowledge_layer as kl  # late import: it imports this module

    result = ModelBuild(model, fingerprint, tuple(sorted(admin_items, key=lambda e: (e.kind, e.subject, e.reason))), bound,
                      generated, made.proposals, tuple(sorted(found_links, key=lambda e: e.subject)), group_words, tuple(sorted(kept)),
                      tuple(sorted((d.table, d.column) for d in waiting)), _one_state_each(link_states), entries=made.entries,
                      marks=tuple((name, table_mark(info)) for name, info in names.values()))
    return kl.enrich(result, snapshot, items, confirmations, config_service=config_service, hidden=tuple(hidden_names))


def _pack_words(pack: Mapping[str, Any]) -> set[str]:
    """Every name and word of the pack (KPI ids and names, glossary terms and synonyms): a generated figure never takes one."""
    words = set()
    for kpi in pack.get("kpis") or ():
        if isinstance(kpi, Mapping):
            words |= {_norm(str(kpi.get("id", ""))), _norm(re.sub(r"\s*\([^)]*\)", "", str(kpi.get("name", ""))))}
    for entry in pack.get("glossary") or ():
        if isinstance(entry, Mapping):
            words |= {_norm(str(t)) for t in [entry.get("term", ""), *(entry.get("synonyms_en") or ())] if t}
    return words - {""}


def _join_only(names: Mapping[str, tuple[str, discovery.TableInfo]], classes: Mapping[tuple[str, str, str], str],
               hidden_names: Collection[str], kept: Collection[tuple[str, str]]) -> set[tuple[str, str]]:
    """Columns that are never shown, asked or listed but may still serve a key the database declares: hidden for how their values
    look, or only because a column of the same NAME is hidden in another table. A column kept hidden by the admin serves nothing."""
    hidden = tuple(hidden_names)
    return {(plan, column.name) for plan, table in names.values() for column in table.columns
            if not column.unreadable and not column.not_comparable and (plan, column.name) not in kept
            and (column.sensitive or (classes.get((table.schema_name, table.name, column.name), UNCHECKED) in _MODEL_CLASSES
                                      and bool(hidden) and km.redact_hidden(column.name, hidden) != column.name))}


def _only_values_point_there(edge: JoinEdge | None) -> bool:
    """A pair that was never asked because no name points to it, although every value of the column is found in a column that
    never repeats. A database without declared keys and with other names on the two sides has nothing else. It is only LISTED,
    so that the administrator can say yes; it is no link and no open question for an answer, and no one-click choice takes it."""
    return bool(
        edge is not None and NOT_ASKED in edge.corroboration_flags and edge.orphan_rows == 0
        and edge.cardinality != "one_to_one" and edge.unique_parent_key and edge.parent_key_origin in {"declared", "measured"}
        and not any(found.kind == "type_match" and not found.ok for found in edge.evidence)
    )


def _composite_links(items: Sequence[km.KnowledgeItem], names: Mapping[str, tuple[str, discovery.TableInfo]],
                     usable: Mapping[tuple[str, str], discovery.ColumnInfo], keys: Mapping[str, list[tuple[str, ...]]],
                     chosen: Mapping[tuple[str, str], Confirmation], evidence: JoinEvidence | None) -> tuple[mg.Link, ...]:
    """Links over two or more columns that the DATABASE declares onto a declared key, all columns open to use. That no row is
    left without its parent and the key still does not repeat is checked with every figure that follows them."""
    edges = {e.rel_id: e for e in (evidence.edges if evidence is not None else ())}
    out: list[mg.Link] = []
    for item in items:
        content = item.content
        if item.kind != _RELATION or content.get("from") not in names or content.get("to") not in names \
                or content.get("hidden_refs"):
            continue
        decision = chosen.get((Q_LINK, item.item_id))
        if decision is not None and decision.choice == REJECT:
            continue
        child, parent = names[content["from"]][0], names[content["to"]][0]
        edge = edges.get(str(content.get("rel_id"))) or _published_edge(content)
        child_cols = tuple(content.get("from_cols") or (edge.from_cols if edge is not None else ()))
        parent_cols = tuple(content.get("to_cols") or (edge.to_cols if edge is not None else ()))
        declared = "declared_fk" in (content.get("sources") or (edge.sources if edge is not None else ()))
        if len(child_cols) < 2 or len(child_cols) != len(parent_cols) or not declared or child == parent \
                or not any(set(parent_cols) == set(key) for key in keys.get(parent, ())) \
                or any((child, c) not in usable or "," in c for c in child_cols) \
                or any((parent, c) not in usable or "," in c for c in parent_cols):
            continue
        out.append(mg.Link(child, child_cols[0], parent, parent_cols[0], accepted=True, coverage=True, evidenced=True,
                           parent_key_origin="measured", more=tuple(zip(child_cols[1:], parent_cols[1:]))))
    return tuple(dict.fromkeys(out))


def _links(items: Sequence[km.KnowledgeItem], names: Mapping[str, tuple[str, discovery.TableInfo]],
           usable: Mapping[tuple[str, str], discovery.ColumnInfo], keys: Mapping[str, list[tuple[str, ...]]],
           chosen: Mapping[tuple[str, str], Confirmation], evidence: JoinEvidence | None,
           admin_items: list[AdminRecord], found_links: list[FoundLink], *, wait: bool, service: ConfigService,
           states: list[LinkState], join_only: Collection[tuple[str, str]]) -> tuple[list[mg.Link], set[tuple[str, str]]]:
    """Rules 2 and 3: automatic only for an eligible, usable, accepted, single-column link to one parent row over a proven parent key.
    An admin "accept" lifts only the missing proof, never the shape or the key (that would multiply rows); "reject" drops the link.
    A key that was only measured as unique counts as a key; every query over it checks again that it still is."""
    edges = {e.rel_id: e for e in (evidence.edges if evidence is not None else ())}
    edges.update({km.sha256_hex(f"hidden-edge:{e.rel_id}"): e for e in list(edges.values())})
    out: list[mg.Link] = []
    open_links: list[mg.Link] = []  # asked, not yet confirmed: never joined over
    asked: list[tuple[mg.Link, LinkState]] = []  # what the page says of each open link that stays open
    values_only: list[tuple[tuple[str, str], LinkState]] = []  # no name points there: on the page for a yes, nothing else
    joined: set[tuple[str, str]] = set()
    hidden_edges: dict[tuple[str, str], dict[str, tuple[str, str, str]]] = {}  # per table pair, worked out once
    for item in items:
        content = item.content
        if item.kind != _RELATION or content.get("from") not in names or content.get("to") not in names:
            continue  # a link over a hidden object is never named nor used
        child, parent = names[content["from"]][0], names[content["to"]][0]
        edge = edges.get(str(content.get("rel_id") or content.get("hidden_edge"))) or _published_edge(content)
        child_cols = tuple(content.get("from_cols") or (edge.from_cols if edge is not None else ()))
        parent_cols = tuple(content.get("to_cols") or (edge.to_cols if edge is not None else ()))
        hidden_declared_proof = bool(
            edge is not None and edge.accepted and "declared_fk" in edge.sources and edge.orphan_rows == 0
            and all((child, c) in usable or (child, c) in join_only for c in child_cols)
            and all((parent, c) in usable or (parent, c) in join_only for c in parent_cols)
        )
        if content.get("hidden_refs") and content.get("link_only") and not hidden_declared_proof:
            decision = chosen.get((Q_LINK, item.item_id))
            link = _hidden_link(item, names, keys, decision, admin_items, service, hidden_edges)
            if link is None:
                if decision is not None and decision.choice == REJECT:
                    states.append(LinkState(item.item_id, child, "", parent, "", L_REJECTED, W_REJECTED, can_accept=True))
            elif link.accepted:
                out.append(link)
                states.append(LinkState(item.item_id, child, "", parent, "", L_CONFIRMED, W_CONFIRMED))
            else:
                open_links.append(link)
                declared = "declared_fk" in (content.get("sources") or ())
                asked.append((link, LinkState(item.item_id, child, "", parent, "", L_WAITING, W_HIDDEN if declared else W_HIDDEN_WEAK,
                                              can_accept=link.parent_key_origin is not None or (link.parent_column,) in keys.get(parent, ()))))
            continue
        if content.get("hidden_refs") and not hidden_declared_proof:
            continue  # hidden objects stay out (and are never asked); a measured declared key may still join internally
        decision = chosen.get((Q_LINK, item.item_id))
        named = not hidden_declared_proof or all((t, c) in usable for t, cols in ((child, child_cols), (parent, parent_cols)) for c in cols)
        ends = (child, ",".join(child_cols) if named else "", parent, ",".join(parent_cols) if named else "")
        share = _share(item, edge)
        if decision is not None and decision.choice == REJECT:
            states.append(LinkState(item.item_id, *ends, L_REJECTED, W_REJECTED, share, can_accept=True))
            continue
        declared_key = parent_cols in keys.get(parent, ())
        # a key that never repeats in the data is a key the administrator may say yes to, also while nothing else proves the link
        unrepeated = bool(edge is not None and edge.unique_parent_key and edge.parent_key_origin in {"declared", "measured"})
        usable_key = declared_key or (unrepeated and (edge.accepted or (decision is not None and decision.choice == ACCEPT)))
        if content.get("cardinality") not in _ONE_PARENT or len(child_cols) != 1 or len(parent_cols) != 1:
            reason = R_SHAPE
        elif not declared_key and not unrepeated:
            reason = R_PARENT_KEY
        elif ((child, child_cols[0]) not in usable or (parent, parent_cols[0]) not in usable) and not hidden_declared_proof:
            reason = R_COLUMN
        elif usable_key and (not (wait and _found(content)) and ((item.eligible and content.get("accepted") is True) or (
            edge is not None and edge.accepted and edge.unique_parent_key
            and (edge.orphan_rows == 0 or "orphans_tolerated" in edge.corroboration_flags)
        ))) or (decision is not None and decision.choice == ACCEPT and not item.admin_conflict):
            tolerated = edge is not None and "orphans_tolerated" in edge.corroboration_flags
            found = _found(content) and not (decision is not None and decision.choice == ACCEPT)
            if found and not hidden_declared_proof:
                found_links.append(FoundLink(item.item_id, _link_evidence(item, edge)))
            out.append(mg.Link(
                child, child_cols[0], parent, parent_cols[0], accepted=True,
                orphans=tolerated,
                noted=edge is not None and bool(edge.orphan_rows) and not tolerated,
                coverage=True,
                evidenced=_evidenced(content, edge),
                found=found,
                private=hidden_declared_proof and not ((child, child_cols[0]) in usable and (parent, parent_cols[0]) in usable),
                parent_key_origin=edge.parent_key_origin if edge is not None else "declared",
                rel_id=(
                    edge.rel_id
                    if edge is not None and (edge.parent_key_origin == "measured" or hidden_declared_proof)
                    else None
                ),
            ))
            yes = decision is not None and decision.choice == ACCEPT
            why = W_CONFIRMED if yes else W_FOUND if _found(content) else W_DECLARED
            # a found link is in use for the company's figures only: the page asks for its yes (answer_engine._model_for)
            states.append(LinkState(item.item_id, *ends, L_CONFIRMED if yes else L_UNCONFIRMED, why, share, can_accept=found))
            joined.update({(child, c) for c in child_cols} | {(parent, c) for c in parent_cols})
            continue
        elif (usable_key and decision is None and edge is not None and "declared_fk" in edge.sources and edge.unique_parent_key
              and share is not None and share >= float(service.engine_setting("answer_model", "declared_link_min_share"))):
            # declared by the database and nearly every row has its partner: in use, the rows left out are named
            out.append(mg.Link(child, child_cols[0], parent, parent_cols[0], accepted=True, noted=True, coverage=True,
                               evidenced=_evidenced(content, edge), parent_key_origin=edge.parent_key_origin or "declared"))
            states.append(LinkState(item.item_id, *ends, L_UNCONFIRMED, W_DECLARED, share))
            joined.update({(child, c) for c in child_cols} | {(parent, c) for c in parent_cols})
            continue
        else:
            reason = R_NOT_PROVEN
        admin_items.append(AdminRecord(Q_LINK, item.item_id, reason, _link_evidence(item, edge)))
        # every open link reaches the planner, also as a step of a longer route: never joined over, never overlooked
        rejected = bool(content.get("ruled_out")) or (edge is not None and (edge.dropped or edge.trust_level == REJECTED))
        if content.get("cardinality") in _ONE_PARENT and child_cols and parent_cols and not rejected:
            open_links.append(mg.Link(child, child_cols[0], parent, parent_cols[0], accepted=False,
                                      evidenced=_evidenced(content, edge),
                                      chance=edge is not None and DENSE_OVERLAP in edge.corroboration_flags))
            link = open_links[-1]
            liftable = reason == R_NOT_PROVEN
            clear = (liftable and link.evidenced and not link.chance and edge is not None and not edge.orphan_rows
                     and (declared_key or edge.accepted) and edge.unique_parent_key and edge.parent_key_origin in {"declared", "measured"} and not item.admin_conflict)
            why = W_CHANCE if liftable and not link.evidenced else reason  # found by numbers only: folded, not asked
            if liftable and "not_checked" in edge.corroboration_flags:
                why, clear = W_NOT_CHECKED, False
            asked.append((link, LinkState(item.item_id, *ends, L_WAITING, why, share, can_accept=liftable, clear=clear)))
        elif reason == R_NOT_PROVEN and not item.admin_conflict and _only_values_point_there(edge):
            why = W_CHANCE if DENSE_OVERLAP in edge.corroboration_flags else reason
            values_only.append(((child, child_cols[0]), LinkState(item.item_id, *ends, L_WAITING, why, share, can_accept=True)))
    out, states[:] = _proven(out, states, edges, items, names, service)
    used = {(k.child_table, k.child_column) for k in out}
    states.extend(state for column, state in values_only if column not in used)
    still = _still_open(open_links, out)
    out.extend(still)
    kept_open = {id(link) for link in still}
    rivals = Counter((k.child_table, k.child_column) for k in still)
    for link, state in asked:
        if id(link) in kept_open:  # a second target for the same column is a doubt: never confirmed with the clear ones
            states.append(dataclasses.replace(state, clear=state.clear and rivals[(link.child_table, link.child_column)] == 1))
    return out, joined


def _names_it(column: str, table: str, key: str, forms: tuple[Any, Any]) -> int:
    """How exactly a column name names a target: 2 = the table (alone, or with its key), 1 = only a key of several words,
    0 = neither. Whole words only: "item ref" or "old product id" name no "product"."""
    split = lambda name: [w.casefold() for w in gm.words_of(name)]  # noqa: E731
    child, target, own = split(column), split(table.split(".")[-1]), split(key)
    if not child or not target:
        return 0
    one = [*target[:-1], wording.one(target[-1], *forms).casefold()]
    for said in (target, one):
        if child in (said, [*said, *own]) or child == own and own[:len(said)] == said:
            return 2
    return 1 if child == own and len(own) > 1 else 0


def _proven(links: list[mg.Link], states: list[LinkState], edges: Mapping[str, JoinEdge], items: Sequence[km.KnowledgeItem],
            names: Mapping[str, tuple[str, discovery.TableInfo]], service: ConfigService
            ) -> tuple[list[mg.Link], list[LinkState]]:
    """count31: a link the search found needs no Yes only when the column names the target table or its key, every value
    exists there, the key never repeats, and no other table is named as well."""
    forms = wording.words(service)
    unique = [(plan, c.name) for plan, info in names.values() for c in info.columns
              if tuple(info.primary_key) == (c.name,) or info.row_count and c.distinct_count == info.row_count]
    sure = set()
    for s in states:
        if s.state != L_UNCONFIRMED or s.why != W_FOUND or s.share != 1:
            continue
        item = next((i for i in items if i.item_id == s.subject), None)
        edge = None if item is None else edges.get(str(item.content.get("rel_id"))) or _published_edge(item.content)
        named = _names_it(s.child_column, s.parent, s.parent_column, forms)
        if (named and edge is not None and edge.accepted and edge.unique_parent_key and edge.orphan_rows == 0
                and edge.cardinality in _ONE_PARENT
                and not any(_names_it(s.child_column, plan, key, forms) >= named
                            for plan, key in unique if plan not in (s.child, s.parent))):
            sure.add((s.child, s.child_column, s.parent, s.parent_column))
    return ([dataclasses.replace(k, proven=True) if k.found and (k.child_table, k.child_column, k.parent_table, k.parent_column)
             in sure else k for k in links],
            [dataclasses.replace(s, proven=True) if (s.child, s.child_column, s.parent, s.parent_column) in sure else s
             for s in states])


def _through_link_tables(links: Sequence[mg.Link], names: Mapping[str, tuple[str, discovery.TableInfo]],
                         settings: Any) -> list[mg.Link]:
    """A pure link table (two links, else only dates of bookkeeping) whose column of one side has a row at most once: from
    that side the other is reached through it. The planner checks the single row again at every query, as for a measured key."""
    out = []
    for plan, info in names.values():
        own = [k for k in links if k.accepted and not k.private and k.child_table == plan and k.parent_table != plan]
        columns = {k.child_column for k in own}
        if len(own) != 2 or len(columns) != 2 or info.row_count is None or any(
                c.name not in columns and mg._base_type(c.type_name) not in settings.time_types for c in info.columns):  # noqa: SLF001
            continue
        for link in own:
            column = next(c for c in info.columns if c.name == link.child_column)
            if column.distinct_count == info.row_count:
                out.append(mg.Link(link.parent_table, link.parent_column, plan, link.child_column, accepted=True, coverage=True,
                                   evidenced=True, parent_key_origin="measured",
                                   rel_id=km.sha256_hex(f"link-table:{plan}.{link.child_column}")))
    return out


def is_asked(state: LinkState) -> bool:
    """A Yes is asked for only where it can be given and something beside the values points there: without it the link is
    simply not used, which is safe."""
    return state.can_accept and state.state in (L_WAITING, L_UNCONFIRMED) and state.why not in WEAK and not state.proven


def recommended_links(states: Sequence[LinkState]) -> tuple[LinkState, ...]:
    """The links one click may confirm: those nothing speaks against, and every declared one whose values all have a parent."""
    return tuple(s for s in states if s.clear or (s.state == L_UNCONFIRMED and s.why == W_DECLARED and s.share == 1))  # never a proven one: in use already


def listed_links(states: Sequence[LinkState]) -> tuple[LinkState, ...]:
    """"Probably right" on the Confirm data page, accepted by its own button after the admin saw the list: the clear waiting
    links, and a link the search found by itself only when every row matches AND the column carries the same name on both sides
    AND that name names the parent table (never "id" to "id")."""
    def fits(s: LinkState) -> bool:
        column = s.child_column.casefold()
        return column == s.parent_column.casefold() and s.parent.split(".")[-1].casefold().rstrip("s") in column

    return tuple(s for s in states if (s.clear and s.state == L_WAITING)
                 or (s.state == L_UNCONFIRMED and s.can_accept and not s.proven and s.share == 1 and fits(s)))


def accept_recommended(store: Any, build: Any, *, by: str, also: Sequence[Confirmation] = ()) -> int:
    """The link half of "use the recommended choices": the links, then the usual way wherever one declared way is the shortest.
    `build()`: the answer model as it is now. `also`: decisions of the same click, saved in the same one publish as the links.
    Returns how many links were confirmed."""
    from autorag.engine import knowledge_build as kb  # late import: the build module imports this one

    links = [Confirmation(Q_LINK, s.subject, ACCEPT, by=by) for s in recommended_links(build().link_states)]
    if also or links:
        kb.save_confirmations(store, [*also, *links])
    ways = [Confirmation(Q_WAY, subject, key, by=by) for subject, key in mg.recommended_ways(build().model)]
    if ways:
        kb.save_confirmations(store, ways)
    return len(links)


def _share(item: km.KnowledgeItem, edge: JoinEdge | None) -> float | None:
    value = item.content.get("inclusion")
    if value is None and edge is not None:
        value = edge.inclusion
    return float(value) if isinstance(value, (int, float)) else None


def _one_state_each(states: Sequence[LinkState]) -> tuple[LinkState, ...]:
    best: dict[tuple[str, ...], LinkState] = {}
    for state in states:
        ends = (state.child, state.child_column, state.parent, state.parent_column)
        key = ends if state.child_column else (state.subject,)
        if key not in best or _STATE_ORDER.index(state.state) < _STATE_ORDER.index(best[key].state):
            best[key] = state
    return tuple(sorted(best.values(), key=lambda s: (s.child, s.child_column, s.parent, s.parent_column, s.subject)))


def _still_open(open_links: Sequence[mg.Link], live: Sequence[mg.Link]) -> list[mg.Link]:
    """The open links that are still a question: not already in use, and not another target for a column whose link to that very
    table is DECIDED (declared by the database or confirmed by the administrator). A link the search found by itself decides
    nothing: its siblings stay open."""
    used = {(k.child_table, k.child_column, k.parent_table, k.parent_column) for k in live}
    decided = {(k.child_table, k.child_column, k.parent_table) for k in live if not k.found}
    return [k for k in open_links if (k.child_table, k.child_column, k.parent_table, k.parent_column) not in used
            and (k.child_table, k.child_column, k.parent_table) not in decided]


def _hidden_link(item: km.KnowledgeItem, names: Mapping[str, tuple[str, discovery.TableInfo]],
                 keys: Mapping[str, list[tuple[str, ...]]], decision: Confirmation | None, admin_items: list[AdminRecord],
                 service: ConfigService, seen: dict[tuple[str, str], dict[str, tuple[str, str, str]]]) -> mg.Link | None:
    """A link over a column hidden for how its values look. No name is published with it: the columns are found again in the
    structure by the link's own id. It waits for the administrator; after "yes" it serves the join only (`private`: the column
    is never asked, listed or shown, and no refusal names it). Until then no other way round it is taken."""
    content = item.content
    if decision is not None and decision.choice == REJECT:
        return None
    (child, source), (parent, target) = names[content["from"]], names[content["to"]]
    pair = seen.get((content["from"], content["to"]))
    if pair is None:  # many links point between the same two tables: every pair of columns is named once, not per link
        length = int(service.engine_setting("join_evidence", "id_length"))
        pair = seen[content["from"], content["to"]] = {}
        for column in source.columns:
            for key in target.columns:
                ident = relation_id((source.schema_name, source.name, (column.name,), target.schema_name, target.name,
                                     (key.name,)), length)
                pair.setdefault(km.sha256_hex(f"hidden-edge:{ident}"), (column.name, key.name, ident))
    found = pair.get(content.get("hidden_edge"))
    if found is None:
        return None
    column, key, ident = found
    origin = "declared" if (key,) in keys.get(parent, ()) else content.get("parent_key_origin")
    yes = decision is not None and decision.choice == ACCEPT and not item.admin_conflict and origin in {"declared", "measured"}
    if not yes:
        place = f"{child}.{column}"
        admin_items.append(AdminRecord(Q_LINK, item.item_id, R_HIDDEN_LINK, (
            ("from", f"{child}({column})"), ("to", f"{parent}({key})"),
            ("question", service.get_message(MSG_HIDDEN_LINK, column=place)))))
    return mg.Link(child, column, parent, key, accepted=yes, coverage=yes, evidenced=True, private=True,
                   parent_key_origin=origin if yes else None, rel_id=ident if yes else None)


def _published_edge(content: Mapping[str, Any]) -> JoinEdge | None:
    """The link search's measurements as published with the item (None: published without them, or over a hidden column)."""
    facts = content.get("edge")
    return JoinEdge.model_validate({**facts, "status_text": ""}) if facts else None


def _found(content: Mapping[str, Any]) -> bool:
    """A link the database does not declare: whatever made it live, the search found it."""
    sources = content.get("sources") or ()
    return bool(sources) and "declared_fk" not in sources


def _evidenced(content: Mapping[str, Any], edge: JoinEdge | None) -> bool:
    """Name, view or declared evidence points this way (equal numbers alone are none)."""
    if {"declared_fk", "view_sql"} & set(content.get("sources") or ()):
        return True
    return edge is not None and len(edge.from_cols) == 1 and link_name_score(edge.from_cols[0], edge.to_table, edge.to_cols[0]) is not None


def group_confirmations(group: Mapping[str, Any], items: Sequence[km.KnowledgeItem], *, to_table: str | None = None,
                        removed: Collection[str] = ()) -> tuple[Confirmation, ...]:
    """One admin answer for a whole question group of the link search. Every link of the group to the chosen table is accepted
    (`to_table` must be named when the group offers several); each link in `removed` (rel ids), and every other suggestion for a
    column answered this way, is rejected. A column with no link to the chosen table stays open."""
    targets = {link["to_table"] for link in group["links"]}
    if to_table is None and len(targets) == 1:
        to_table = next(iter(targets))
    ids = {str(i.content.get("rel_id")): i.item_id for i in items if i.kind == _RELATION}
    covered = {(link["from_table"], tuple(link["from_columns"])) for link in group["links"] if link["to_table"] == to_table}
    out = []
    for link in group["links"]:
        if (link["from_table"], tuple(link["from_columns"])) in covered and link["rel_id"] in ids:
            keep = link["to_table"] == to_table and link["rel_id"] not in removed
            out.append(Confirmation(Q_LINK, ids[link["rel_id"]], ACCEPT if keep else REJECT))
    return tuple(out)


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
              admin_items: list[AdminRecord], *, proven: Mapping[str, tuple[str, str]], doubted: Collection[str],
              outdated: Collection[str] = (), contradicted: Collection[str] = ()) -> list[mg.Measure]:
    """Rules 6 and 7: a pack field -> one physical column. Automatic when the measured proof bound it (`proven`), or when (a) exactly
    one usable column is named like the field or one of its hints, (b) its type fits, and (c) a validation rule over bound fields
    holds at `auto_build.rule_match_share`.
    Else ranked proposals for the admin. Additivity is always written: the binding's, else the pack's, else non_additive.
    R4: a field whose proof is `outdated` waits for the admin (no automatic binding); an admin choice stays valid while its column
    exists with a fitting type, unless a current measured proof `contradicted` it: then it is asked again and not bound."""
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
        if decision is not None and field in contradicted:
            admin_items.append(AdminRecord(Q_BINDING, field, R_ADMIN_CONTRADICTED))
            continue
        if field in outdated and decision is None:
            admin_items.append(AdminRecord(Q_BINDING, field, R_PROOF_OUTDATED))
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
                keyed: set[tuple[str, str]], taken: set[str], settings: _Settings, admin_items: list[AdminRecord],
                measure_settings: gm.Settings, links: Sequence[mg.Link]) -> tuple[mg.Dimension, ...]:
    """Text columns that are no key, link or measure column. Id = the column name; a name two tables share gets the table name in
    front; a clash that is left (or with a measure or KPI id) is dropped and named to the admin."""
    bare = {name: info.name for name, info in names.values()}
    from autorag.engine import table_judgment as tj

    readable_keys, rating_groups = set(), set()
    for table, info in names.values():
        judgment = getattr(info, "table_judgment", None) or {}
        facts = getattr(info, "table_facts", None) or {}
        if judgment and facts:
            projection = tj.derive_columns(judgment, facts, settings=measure_settings)
            readable_keys.update((table, column) for column, item in projection.items() if item.get("readable_key"))
            rating_groups.update((table, column) for column, item in projection.items() if item.get("rating_group"))
    # a key that a readable column of another table points at says the same: one group, not two the user has to choose between
    readable_keys -= {(k.parent_table, k.parent_column) for k in links if k.accepted and not k.private
                      and (k.child_table, k.child_column) in readable_keys and k.child_table != k.parent_table}
    found = [(t, c, i) for (t, c), i in usable.items() if mg._base_type(i.type_name) in settings.dimension_types  # noqa: SLF001
             and not i.not_comparable and ((t, c) not in keyed or (t, c) in readable_keys)]
    found += [(t, c, i) for (t, c), i in usable.items() if (t, c) in rating_groups and not i.not_comparable
              and (t, c) not in keyed and not any((t, c) == (row[0], row[1]) for row in found)]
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


def table_mark(info: discovery.TableInfo) -> str:
    """What the admin's Yes about one table is bound to: its columns (names and types) and its row count."""
    columns = sorted([c.name, mg._base_type(c.type_name)] for c in info.columns)  # noqa: SLF001
    rows = "" if info.row_count is None else str(info.row_count)
    return "{}|{}".format(km.sha256_hex(km.canonical_json(columns))[:16], rows)


def bound_tables(confirmation: Confirmation) -> dict[str, str]:
    """{table: mark} of one "all data is there" (kept in `words`, one "table|fingerprint|rows" each)."""
    return {name: f"{mark}|{rows}" for name, mark, rows in (word.rsplit("|", 2) for word in confirmation.words
                                                           if word.count("|") >= 2)}


def _row_drop(config_service: Any) -> int:
    from autorag.engine.ai_path import admin_choice  # late import: the AI path imports the engine

    return int(admin_choice(config_service, "complete_row_drop_percent"))


def _covered(confirmation: Confirmation, name: str, info: discovery.TableInfo, row_drop: int) -> bool:
    """The Yes counts for what was seen: this table, with the same columns, and not clearly fewer rows than then. A Yes
    without a list (made before the list was kept) counts for every table."""
    if not confirmation.words:
        return True
    seen = bound_tables(confirmation).get(name)
    if seen is None:
        return False
    fingerprint, rows = seen.split("|")
    now, count = table_mark(info).split("|")
    if fingerprint != now:
        return False
    return not (rows and count) or int(count) >= int(rows) or (int(rows) - int(count)) * 100 < int(rows) * row_drop


def _table(name: str, info: discovery.TableInfo, keys: Mapping[str, list[tuple[str, ...]]],
           usable: Mapping[tuple[str, str], discovery.ColumnInfo], chosen: Mapping[tuple[str, str], Confirmation],
           settings: _Settings, admin_items: list[AdminRecord], declared_completeness: Mapping[str, Any], measure_settings: gm.Settings,
           source_confirmation: Confirmation | None = None, *, row_drop: int = 0,
           stock_tables: Collection[str] = ()) -> mg.Table:
    """Rules 4 and 5: grain = the first proven key, () without one (such a table is never a parent: rule 2 needs the key). The time
    column is the admin's choice, else the date the table judgment names; several without one wait for the admin."""
    dated = [c.name for c in info.columns if (name, c.name) in usable and mg._base_type(c.type_name) in settings.time_types  # noqa: SLF001
             and not usable[(name, c.name)].person]  # a birthday never dates the rows
    pick = chosen.get((Q_TIME, name))
    judgment = getattr(info, "table_judgment", None) or {}
    judged = judgment.get("usual_date") or (judgment.get("named_date") or {}).get("column")
    time = pick.column if pick is not None and pick.column in dated else judged if judged in dated else (
        dated[0] if len(dated) == 1 else None)
    if time is None and len(dated) > 1:
        admin_items.append(AdminRecord(Q_TIME, name, R_SEVERAL_DATES, choices=tuple(dated)))
    via, unit = None, settings.time_units[0] if time else None
    months = [] if dated else [c for c in info.columns if (name, c.name) in usable and c.date_form in gm.MONTH_FORMS]
    if len(months) == 1:  # no date column, one column of months: the table is dated by it, month by month
        time, via, unit = mg.ROW_DATE, (months[0].name, "", "", months[0].date_form), settings.time_units[-1]
    grain = keys.get(name, [()])[0]
    confirmation = chosen.get((Q_COMPLETENESS, name))
    if confirmation and confirmation.choice in ("complete", "sample"):
        completeness = confirmation.choice
    elif source_confirmation and source_confirmation.choice == "complete_all" and _covered(source_confirmation, name, info, row_drop):
        completeness = "sample" if name in source_confirmation.exceptions else "complete"
    else:
        completeness = declared_completeness.get(name)
    if completeness not in ("complete", "sample"):
        completeness = "unknown"
    return mg.Table(name, grain, time_column=time, time_unit=unit, date_via=via,
                    label=info.name, completeness=completeness,
                    entity_columns=_entity_columns(name, time, keys, chosen, admin_items, name in stock_tables))


def _entity_columns(name: str, time: str | None, keys: Mapping[str, list[tuple[str, ...]]],
                    chosen: Mapping[tuple[str, str], Confirmation], admin_items: list[AdminRecord], stock: bool) -> tuple[str, ...]:
    """n9 point 7: the entity of a level-at-a-time (stock) measure is the SMALLEST proven key that holds the time column, without
    the time column. One entity column is used; several only when they are together a proven key of another table or the admin
    chose them; two different smallest keys wait for the admin. () = not proven: a stock measure on this table is refused."""
    if not time:
        return ()
    own = [key for key in keys.get(name, ()) if time in key]
    if not own:
        return ()
    size = min(len(key) for key in own)
    candidates = list(dict.fromkeys(tuple(column for column in key if column != time) for key in own if len(key) == size))
    picked = chosen.get((Q_ENTITY, name))
    if picked is not None:
        choice = tuple(column for column in picked.choice.split(_FIELD_JOIN) if column)
        if choice in candidates:
            return choice
    if candidates == [()]:
        return ()
    if len(candidates) == 1:
        entity = candidates[0]
        other_keys = {frozenset(key) for table, sets in keys.items() if table != name for key in sets}
        if len(entity) == 1 or frozenset(entity) in other_keys:
            return entity
    if stock:
        admin_items.append(AdminRecord(Q_ENTITY, name, R_ENTITY_UNPROVEN, choices=tuple(_FIELD_JOIN.join(c) for c in candidates)))
    return ()
