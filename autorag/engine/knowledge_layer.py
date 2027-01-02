"""The stored knowledge layer (L1, LAYER-FORM.md): the finished catalogue of one generation, written once when the generation is
published (Build, republish, update, admin decision) and only read by the answers, the AI's list, the admin page and the update.

The layer is one file of the generation (`layer.json`) and no second store: it is calculated from that generation's own files, so
it is written under the same commit lock, listed in the same manifest and thrown away with the generation. It is a file and not
KnowledgeItem records because it must hold the whole answer model (tables, figures, links) exactly as calculated, and items are its
INPUT. Stored as items are only what can not be calculated again: AI suggestions and learned names (`suggestion_item`) and admin
decisions (`answer_model.Confirmation`).

The file carries the version of the program and a key over everything it was made from; a reader that finds another version or key
calculates in memory, so an older generation without a layer still works.
"""

from __future__ import annotations

import contextlib
import dataclasses
import functools
import gc
import json
import logging
from collections.abc import Callable, Collection, Mapping, Sequence
from decimal import Decimal
from pathlib import Path
from typing import Any

from autorag.engine import answer_model as am
from autorag.engine import generated_measures as gm
from autorag.engine import knowledge_model as km
from autorag.engine import metric_guards as mg
from autorag.engine.config import ConfigService

FILE = "layer.json"
DOCUMENTS_FILE = "layer_documents.json"  # what the PDF reading found about each selected file
FROM_FILE = "file"  # origin of a sentence written in the file itself (sheet title, PDF title and headings)
USED, NOT_READ, UNREADABLE = "used", "not_read", "unreadable"
SUGGESTION_KIND = "layer_suggestion"
AI, LEARNED = "ai", "learned"
DATABASE, CODE, ADMIN = "database", "code", "admin"  # origin, weakest last but one: database > code > ai > admin (admin wins)
SURE, DOUBTFUL, CONFIRMED, REJECTED = "sure", "doubtful", "confirmed", "rejected"
NAME_USE, NAME_REJECT = "use", "reject"
Q_MEANING, Q_ROW = "meaning", "one_row"  # Confirmation.kind: the admin's sentence (`name`); empty = taken back
_LOG = logging.getLogger(__name__)
_TYPES = {c.__name__: c for c in (am.ModelBuild, am.AdminRecord, am.FoundLink, am.LinkState, mg.Model, mg.Table, mg.Measure,
                                  mg.Dimension, mg.Link, gm.GeneratedSpec, gm.Proposal, gm.Entry)}


@functools.lru_cache(maxsize=1)
def program_version() -> str:
    """The program that makes a layer: a digest of its own code, shipped settings and texts (nothing to remember to raise)."""
    root = Path(__file__).resolve().parents[1]
    files = sorted((*root.glob("engine/*.py"), *root.glob("ui/*.yaml"), *root.glob("config/*.yaml")))
    return km.sha256_hex("".join(f"{p.name}:{km.sha256_hex(p.read_bytes().replace(b'\r', b''))};" for p in files))[:16]


# ------------------------------------------------------------------------------------------------ the file

def encode(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, list):
        return [encode(v) for v in value]
    if isinstance(value, tuple):
        return {"t": [encode(v) for v in value]}
    if isinstance(value, (set, frozenset)):
        return {"f": [encode(v) for v in sorted(value, key=repr)]}
    if isinstance(value, Mapping):
        return {"d": [[encode(k), encode(v)] for k, v in value.items()]}
    if isinstance(value, Decimal):
        return {"n": str(value)}
    if dataclasses.is_dataclass(value) and type(value).__name__ in _TYPES:
        return {"c": type(value).__name__,
                "v": {f.name: encode(getattr(value, f.name)) for f in dataclasses.fields(value) if f.init}}
    raise TypeError(type(value).__name__)


def decode(value: Any) -> Any:
    if isinstance(value, list):
        return [decode(v) for v in value]
    if not isinstance(value, dict):
        return value
    if "c" in value:
        return _TYPES[value["c"]](**{k: decode(v) for k, v in value["v"].items()})
    if "t" in value:
        return tuple(decode(v) for v in value["t"])
    if "f" in value:
        return frozenset(decode(v) for v in value["f"])
    if "n" in value:
        return Decimal(value["n"])
    return {decode(k): decode(v) for k, v in value["d"]}


class _Staged:
    """A generation that is being published, read like a committed one (the store holds the commit lock meanwhile)."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def gen_dir(self, _generation: int) -> Path:
        return self.folder

    def reader_for(self, _generation: int) -> Any:
        from autorag.engine import knowledge_store as ks

        return contextlib.nullcontext(ks.Reader(self, _generation))  # type: ignore[arg-type]


def _effective_pack(pack: Mapping[str, Any] | None, snapshot: Any, service: ConfigService) -> Mapping[str, Any]:
    fits = am.pack_fits(pack or {}, snapshot, float(service.engine_setting("generated_measures", "pack_min_fit")))
    return (pack or {}) if fits else {}


def _key(files: Mapping[str, str], source_id: str, pack: Mapping[str, Any], hidden: Sequence[str], service: ConfigService,
         confirm_groups: bool) -> str:
    settings = json.loads(json.dumps(service.load().to_dict(), default=str))
    # A published layer is a source of its own and names the file of the generation in use: another path after every
    # publish, although nothing changed. What is in that file stands in `files`, so the path is left out of the key.
    own = getattr(service, "_ident", None)  # `layer_publish.LayerSettings` only
    if own:
        for connection in settings["sources"]["sql_connections"]:
            if connection.get("id") == own:
                connection["database"] = ""
    return km.sha256_hex(km.canonical_json({
        "version": program_version(), "files": {n: s for n, s in files.items() if n != FILE}, "source": source_id,
        "pack": km.sha256_hex(km.canonical_json(json.loads(json.dumps(pack, default=str)))), "hidden": sorted(set(hidden)),
        "settings": km.sha256_hex(km.canonical_json(settings)),
        "groups": bool(confirm_groups)}))


def confirm_groups_setting(service: ConfigService) -> bool:
    return bool(service.engine_setting("generated_measures", "confirm_groups"))


def document_entries(folder: Path, config_service: ConfigService, hidden: Collection[str] = ()) -> tuple[Any, ...]:
    """The PDF files of a generation as entries of the layer: name, pages, reading time, right, state and content hash, and a
    meaning only from the file's own title and headings. Never a figure, sum, link or name out of its text."""
    path = folder / DOCUMENTS_FILE
    if not path.exists():
        return ()
    facts = json.loads(path.read_text(encoding="utf-8"))
    say = lambda key, **values: str(config_service.get_message(key, **values))  # noqa: E731
    clean = lambda text: km.redact_hidden(text, tuple(hidden)) if hidden and text else text  # noqa: E731
    out = []
    for doc in facts.get("files") or ():
        name, pages = clean(str(doc["name"])), int(doc.get("pages") or 0)
        written = [clean(str(t).strip()) for t in (doc.get("title"), *(doc.get("headings") or ())) if str(t or "").strip()]
        meaning = " | ".join(dict.fromkeys(written)) or (
            say("LAYER-DOC-NOT-READ") if not pages else say("LAYER-DOC-PAGES-ONE" if pages == 1 else "LAYER-DOC-PAGES", pages=pages))
        out.append(gm.Entry(f"document:{name}", gm.DOCUMENT, str(facts.get("resource") or ""), "", name, meaning, gm.R_DOCUMENT, (),
                            names=((name, FROM_FILE, SURE),), origin=CODE, state=SURE, evidence=clean(str(facts.get("label") or "")),
                            meaning_from=FROM_FILE if written else CODE, version=program_version(),
                            fingerprint=str(doc.get("sha256") or ""), source=(name, "", str(doc.get("read_at") or "")),
                            pages=pages, unread=tuple(int(p) for p in doc.get("unread") or ()),
                            doc_state=str(doc.get("state") or NOT_READ)))
    return tuple(out)


def compute(store: Any, generation: int, source_id: str, *, config_service: ConfigService, pack: Mapping[str, Any],
            hidden: Sequence[str], confirm_groups: bool, confirmations: Sequence[Any] = (),
            workbook: Mapping[str, Any] | None = None) -> Any:
    """THE one derivation of the answer model of a generation (`am.ModelBuild`); None = no readable structure."""
    from autorag.engine import knowledge_build as kb
    from autorag.engine import knowledge_refresh as kref
    from autorag.engine import source_review as sr

    snapshot = kb.read_structure(store, generation, source_id)
    if snapshot is None:
        return None
    with store.reader_for(generation) as reader:
        items = reader.read_items()
    accepted = sr.accepted(items, source_id)
    review = sr.read_reviews(store, generation).get(source_id) or {}
    if (store.gen_dir(generation) / kref._STRUCTURE_SNAPSHOTS_NAME).exists():  # noqa: SLF001 - the one stored name
        classes = sr.classes(store, generation, source_id, snapshot, accepted.get("columns"),
                             new=frozenset(review.get(sr.NEW_KEY) or ()))
    else:
        classes = am.classes_from_column_info(snapshot)  # older generation without a G5 structure
    stored = (*sr.confirmations(accepted), *kb.confirmations_from_items(items))  # admin items win over passed-in ones
    build = am.build_answer_model(items, snapshot, classes, _effective_pack(pack, snapshot, config_service),
                                  (*confirmations, *stored), config_service=config_service, hidden_names=tuple(hidden),
                                  proof=kb.read_proof(store, generation), confirm_groups=confirm_groups)
    if workbook:
        build = from_workbook(build, snapshot, workbook, config_service=config_service, hidden=hidden)
    documents = document_entries(store.gen_dir(generation), config_service, hidden)
    return dataclasses.replace(build, layer=(*build.layer, *documents)) if documents else build


def from_workbook(build: Any, snapshot: Any, workbook: Mapping[str, Any], *, config_service: ConfigService,
                  hidden: Collection[str] = ()) -> Any:
    """A sheet is a table like any other; its entries also say the file, the sheet and the reading time, and a title written
    above the header is the table's meaning unless the admin or the database says something."""
    from autorag.engine.sensitive import build_policy

    file_name, read_at = str(workbook.get("file_name") or ""), str(workbook.get("read_at") or "")
    if not file_name:
        return build
    sheets = {str(k).casefold(): v for k, v in (workbook.get("tables") or {}).items()}
    policy = build_policy(config_service.load(), config_service)
    found = {am.physical_name(snapshot.dialect, t.schema_name, t.name): sheets.get(t.name.casefold()) or {"sheet": t.name}
             for t in snapshot.tables}

    def stamp(entry: Any) -> Any:
        sheet = found.get(entry.table)
        if sheet is None:
            return entry
        entry = dataclasses.replace(entry, source=(file_name, str(sheet.get("sheet") or ""), read_at))
        title = policy.mask_text(str(sheet.get("title") or "")).strip()
        if hidden and title:
            title = km.redact_hidden(title, tuple(hidden))
        if entry.kind == gm.TABLE and title and entry.meaning_from not in (ADMIN, DATABASE):
            entry = dataclasses.replace(entry, meaning=title, meaning_from=FROM_FILE)
        return entry

    return dataclasses.replace(build, entries=tuple(stamp(e) for e in build.entries), layer=tuple(stamp(e) for e in build.layer))


# The one layer last read from its file, ready to use: ((file, time, size, source, key), model). A page asks for the same
# model many times and reading it takes about a second. `key` holds what `_key` holds (the generation's files with its saved
# decisions, the settings, the hidden names, the program); the file part names the generation.
_KEPT: list[tuple[tuple[Any, ...], Any]] = []


def read(store: Any, generation: int, source_id: str, *, config_service: ConfigService, pack: Mapping[str, Any],
         hidden: Sequence[str], confirm_groups: bool) -> Any:
    """The stored model of a generation, or None (none stored, other program, other inputs, damaged)."""
    from autorag.engine import knowledge_build as kb
    from autorag.engine import knowledge_store as ks

    try:
        folder = store.gen_dir(generation)
        if not (folder / FILE).exists():
            return None
        snapshot = kb.read_structure(store, generation, source_id)
        if snapshot is None:
            return None
        files = json.loads((folder / ks.MANIFEST_NAME).read_text(encoding="utf-8"))["files"]
        key = _key(files, source_id, _effective_pack(pack, snapshot, config_service), hidden, config_service, confirm_groups)
        written = (folder / FILE).stat()
        mark = (str(folder / FILE), written.st_mtime_ns, written.st_size, source_id, key)
        kept = _KEPT[:]  # one look: another thread may replace it
        if kept and kept[0][0] == mark:
            return kept[0][1]
        found = json.loads((folder / FILE).read_text(encoding="utf-8"))["sources"].get(source_id)
        if found is None or found["key"] != key:
            return None
        build = decode(found["build"])
        _KEPT[:] = [(mark, build)]
        return build
    except Exception:  # noqa: BLE001 - a stored layer is never needed to answer: it is calculated again
        _LOG.warning("layer_not_read", exc_info=True)
        return None


@contextlib.contextmanager
def collector_resting():
    """Reading or calculating a layer makes a great many objects that all stay; Python's cycle collector would look through
    them again and again and free nothing. It rests for that piece of work only; nothing else changes."""
    was = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if was:  # two threads: only one that found it working starts it again, so it never stays off
            gc.enable()


@collector_resting()
def current(store: Any, generation: int, source_id: str, *, config_service: ConfigService, pack: Mapping[str, Any] | None = None,
            hidden_names: Sequence[str] = (), confirm_groups: bool | None = None) -> Any:
    """The one reader: the stored layer of the generation, calculated in memory when it does not fit."""
    from autorag.engine import knowledge_build as kb

    hidden = tuple(sorted({*hidden_names, *kb.read_hidden_names(store, generation)}))
    groups = confirm_groups_setting(config_service) if confirm_groups is None else confirm_groups
    found = read(store, generation, source_id, config_service=config_service, pack=pack or {}, hidden=hidden,
                 confirm_groups=groups)
    if found is not None:
        return found
    return compute(store, generation, source_id, config_service=config_service, pack=pack or {}, hidden=hidden,
                   confirm_groups=groups)


# ------------------------------------------------------------------------------------------------ writing it, once per publish

@dataclasses.dataclass
class _Source:
    service: ConfigService
    pack: Mapping[str, Any]
    hidden: Callable[[], Collection[str]]
    confirm_groups: bool
    workbook: Callable[[], Mapping[str, Any]] = dict  # an Excel source: what was read from which file and when


def attach(store: Any, source_id: str, config_service: ConfigService, pack: Mapping[str, Any] | None, *,
           hidden: Callable[[], Collection[str]] = lambda: (), confirm_groups: bool | None = None,
           workbook: Callable[[], Mapping[str, Any]] = dict) -> None:
    """From now on every publish of `store` writes the layer of this source into the new generation."""
    sources = getattr(store, "layer_sources", None)
    if not isinstance(sources, dict):  # no real store (a stand-in in a test): nothing is ever published
        return
    sources[source_id] = _Source(config_service, pack or {}, hidden,
                                 confirm_groups_setting(config_service) if confirm_groups is None else confirm_groups,
                                 workbook)
    store.derive = functools.partial(_derive, sources)


def _derive(sources: Mapping[str, _Source], folder: Path, generation: int, files: Mapping[str, str]) -> dict[str, bytes]:
    from autorag.engine import knowledge_build as kb

    staged, out = _Staged(folder), {}
    for source_id, how in sources.items():
        hidden = tuple(sorted({*how.hidden(), *kb.read_hidden_names(staged, generation)}))
        build = compute(staged, generation, source_id, config_service=how.service, pack=how.pack, hidden=hidden,
                        confirm_groups=how.confirm_groups, workbook=how.workbook())
        if build is not None:
            snapshot = kb.read_structure(staged, generation, source_id)
            key = _key(files, source_id, _effective_pack(how.pack, snapshot, how.service), hidden, how.service, how.confirm_groups)
            out[source_id] = {"key": key, "build": encode(build)}
    if not out:
        return {}
    return {FILE: km.canonical_json({"version": program_version(), "sources": out}).encode("utf-8")}


def refresh(store: Any) -> bool:
    """Before the first question: the active generation has no layer of THIS program = it is published again with one."""
    from autorag.engine import knowledge_build as kb

    generation = store.active_generation()
    if generation is None or store.derive is None or not isinstance(getattr(store, "layer_sources", None), dict):
        return False
    try:
        path = store.gen_dir(generation) / FILE
        if path.exists() and json.loads(path.read_text(encoding="utf-8")).get("version") == program_version():
            return False
        if all(kb.read_structure(store, generation, s) is None for s in store.layer_sources):
            return False
        kb.republish(store, generation)
        return True
    except Exception:  # noqa: BLE001 - without it the model is calculated at the first question, as before
        _LOG.warning("layer_not_made", exc_info=True)
        return False


# ------------------------------------------------------------------------------------------------ suggestions and names

def askable(share: float | None, *, evidenced: bool, keyed: bool, chance: bool, enough: float) -> bool:
    """Whether a doubtful link the database does not declare is worth a question: nearly every row has its partner AND a
    name or a key on the column's side says it, and the values are not just small numbers that always fit."""
    return share is not None and share >= enough and (evidenced or keyed) and not chance


def suggestion_item(subject: str, *, names: Sequence[str] = (), meaning: str = "", one: str = "", origin: str = AI,
                    personal: bool = False, role: str = "", learned_from: str = "",
                    verbs: Sequence[str] = ()) -> Any:
    """An AI suggestion or learned name about one entry (`subject` = its id; "table.column=value" for a value). It is stored as
    an item of the generation and is never more than doubtful."""
    if origin not in (AI, LEARNED):
        raise ValueError(origin)
    content = {"names": [n.strip() for n in names if n and n.strip()], "meaning": meaning.strip(), "one": one.strip(),
               "origin": origin}
    if verbs:  # what people say happened; only ever offered as a choice
        content["verbs"] = list(verbs)
    if personal:  # an AI may only raise protection, never lower it
        content["personal"] = True
    content.update({k: v for k, v in (("role", role), ("learned_from", learned_from)) if v})  # role: only ever shown
    key = km.sha256_hex(km.canonical_json([subject, origin]))[:16]
    return km.build_item(item_id=f"layer-{key}", kind=SUGGESTION_KIND, subject=subject, scope={SUGGESTION_KIND: origin},
                         effective_from=None, effective_to=None, grain=km.Grain(), additivity=None, authority="model_draft",
                         owner="system", trust_level=None, source=km.ItemSource(kind="layer", locator=subject), inputs=(),
                         content=content)


def name_decision(subject: str, word: str, choice: str, *, by: str = "") -> Any:
    """The admin's word on one name of one entry: use (typed or confirmed) or reject (it never comes back by itself)."""
    if choice not in (NAME_USE, NAME_REJECT):
        raise ValueError(choice)
    return am.Confirmation(am.Q_NAME, f"{subject}|{word.strip().casefold()}", choice, name=word.strip(), by=by)


# ------------------------------------------------------------------------------------------------ the fields of the form

def _digest(*parts: Any) -> str:
    return km.sha256_hex(km.canonical_json(list(parts)))[:16]


class _Names:
    """The names of one entry, one line per word; a later, stronger word replaces an earlier one."""

    def __init__(self, hidden: Sequence[str]) -> None:
        self.found: dict[str, tuple[str, str, str]] = {}
        self.hidden = tuple(hidden)

    def add(self, word: str, origin: str, state: str) -> None:
        word = str(word or "").strip()
        if word and not (self.hidden and km.redact_hidden(word, self.hidden) != word):
            self.found[word.casefold()] = (word, origin, state)

    def weak(self, word: str, origin: str, state: str) -> None:
        if str(word or "").strip().casefold() not in self.found:
            self.add(word, origin, state)


def enrich(build: Any, snapshot: Any, items: Sequence[Any], decisions: Sequence[Any], *, config_service: ConfigService,
           hidden: Collection[str] = ()) -> Any:
    """Every entry of the catalogue with all fields of the form, and the links, figures and values beside them (`build.layer`).
    Nothing here changes what can be calculated."""
    if snapshot is None or not build.entries:
        return build
    say = lambda key, **values: str(config_service.get_message(key, **values))  # noqa: E731
    hidden, version = tuple(hidden), program_version()
    settings = gm.Settings.read(config_service)
    tables = {am.physical_name(snapshot.dialect, t.schema_name, t.name): t for t in snapshot.tables}
    columns = {(plan, c.name): c for plan, t in tables.items() for c in t.columns}
    measure = {d.subject: d for d in decisions if getattr(d, "kind", "") == gm.Q_MEASURE and d.choice not in ("", gm.WITHDRAWN, gm.WAITS)}
    named = {d.subject: d for d in decisions if getattr(d, "kind", "") == am.Q_NAME and "|" in d.subject}
    said_text = {(d.kind, d.subject): str(d.name).strip() for d in decisions
                 if getattr(d, "kind", "") in (Q_MEANING, Q_ROW) and str(d.name).strip()}
    suggested: dict[str, list[Any]] = {}
    for item in sorted((i for i in items if i.kind == SUGGESTION_KIND and i.owner == "system"), key=lambda i: i.item_id):
        suggested.setdefault(item.subject, []).append(item.content)
    dated = {t.name: (t.date_via[0] if t.date_via else t.time_column or "") for t in build.model.tables}
    links = {(k.child_table, k.child_column): k for k in build.model.links if k.accepted and not k.private}
    keys = {(plan, c) for plan, t in tables.items() for c in (*t.primary_key, *(x for u in t.unique_keys for x in u))}
    alone = {(plan, k[0]) for plan, t in tables.items() for k in (t.primary_key, *t.unique_keys) if len(k) == 1}

    def clean(text: str) -> str:
        return km.redact_hidden(text, hidden) if hidden and text else text

    def names_of(subject: str, base: Sequence[tuple[str, str, str]], personal: bool = False) -> tuple[tuple[str, str, str], ...]:
        words = _Names(hidden)
        for word, origin, state in base:
            words.weak(word, origin, state)
        if not personal:  # nothing an AI or a use said ever touches a personal column
            for content in suggested.get(subject, ()):
                for word in content.get("names") or ():
                    words.weak(word, content.get("origin", AI), DOUBTFUL)
        said = measure.get(subject)
        for word in ((said.name, *said.words) if said is not None else ()):
            words.add(word, ADMIN, CONFIRMED)
        for key, d in sorted(named.items()):
            if key.rsplit("|", 1)[0] == subject:
                words.add(d.name, ADMIN, CONFIRMED if d.choice == NAME_USE else REJECTED)
        return tuple(words.found.values())

    def verbs_of(subject: str, personal: bool = False) -> tuple[str, ...]:
        refused = {d.name.casefold() for key, d in named.items()
                   if key.rsplit("|", 1)[0] == subject and d.choice != NAME_USE}
        return () if personal else tuple(dict.fromkeys(
            v for content in suggested.get(subject, ()) for v in content.get("verbs") or ()
            if v.casefold() not in refused and clean(v) == v))

    def meaning_of(subject: str, comment: str | None, fallback: str, personal: bool = False) -> tuple[str, str]:
        """(sentence, its origin): the admin's, else the database's own description, else the AI's, else from the name."""
        if (Q_MEANING, subject) in said_text:
            return clean(said_text[(Q_MEANING, subject)]), ADMIN
        if comment and not personal:
            return clean(comment.strip()), DATABASE
        for content in () if personal else suggested.get(subject, ()):
            if content.get("meaning"):
                return clean(content["meaning"]), content.get("origin", AI)
        return fallback, CODE

    from autorag.engine import layer_changes as lc  # late import: it imports the answer model

    changes = lc.of(items)
    stale = {s[1]: c["on"] for c in changes.values() for s in c.get("stale") or () if s[0] == gm.Q_MEASURE}
    standing = {d.subject for d in decisions if getattr(d, "kind", "") == gm.Q_MEASURE
                and d.choice not in ("", gm.WITHDRAWN, gm.WAITS)}
    waits = {place: c for place, c in changes.items() if c.get("open") and place not in standing}

    def finish(entry: Any, **fields: Any) -> Any:
        places = [f"{entry.table}.{entry.column}"] if entry.kind == gm.COLUMN else [f"{entry.table}.{c}" for c, _ in entry.parts]
        on = next((waits[p]["on"] for p in places if p in waits), stale.get(entry.id, ""))
        if on and entry.kind in (gm.COLUMN, gm.PRODUCT) and entry.role != gm.R_PERSONAL:
            why = next((waits[p]["why"] for p in places if p in waits), lc.DATE)
            fields.update(changed=on, state=DOUBTFUL, evidence=say("LAYER-EV-CHANGED-" + why.upper(), date=on))
        return dataclasses.replace(entry, version=version, **fields)

    def column(entry: Any) -> Any:
        info = columns[(entry.table, entry.column)]
        place, decision = (entry.table, entry.column), measure.get(entry.id)
        personal = entry.role == gm.R_PERSONAL
        link = links.get(place)
        declared = info.declared_type_name or info.type_name
        counted = "" if info.distinct_count is None else say("LAYER-EV-COUNT", count=info.distinct_count)
        if decision is not None:
            origin, state, why = ADMIN, CONFIRMED, say("LAYER-EV-ADMIN")
        elif personal:
            origin, state = CODE, SURE if info.address_values else DOUBTFUL
            why = say("LAYER-EV-PERSON" if info.person else "LAYER-EV-VALUES" if info.address_values else "LAYER-EV-NAME",
                      column=entry.column)
        elif entry.role == gm.R_ID and (link is not None or place in keys):
            origin, state = (DATABASE, SURE) if place in keys or not link.found else (CODE, SURE)
            why = say("LAYER-EV-KEY") if place in keys else say("LAYER-EV-LINK", parent=link.parent_table)
        elif info.date_form:  # text that holds months, or days whose day and month order nobody has said
            origin = CODE
            state = SURE if info.date_form in gm.MONTH_FORMS else DOUBTFUL
            why = say("LAYER-EV-MONTHS" if info.date_form in gm.MONTH_FORMS else "LAYER-EV-DAY-ORDER", column=entry.column)
        elif info.looks == "number_text":
            origin, state, why = CODE, DOUBTFUL, say("LAYER-EV-NUMBER-TEXT", column=entry.column)
        elif (entry.role == gm.R_GROUP and info.unclear) or (entry.role == gm.R_NAME and info.unclear == "values"):
            origin, state, why = CODE, DOUBTFUL, say("LAYER-EV-NOT-GROUP", column=entry.column)
        elif entry.role in (gm.R_DATE, gm.R_YESNO, gm.R_GROUP, gm.R_NAME, gm.R_TEXT):
            read_as_date = entry.role == gm.R_DATE and gm.base_type(declared) not in settings.time_types
            origin, state = (CODE if read_as_date else DATABASE), SURE
            why = say("LAYER-EV-MEASURED" if read_as_date else "LAYER-EV-TYPE", type=declared)
        elif entry.basis == "declared":
            origin, state, why = DATABASE, SURE, say("LAYER-EV-TYPE", type=declared)
        else:  # the role rests on the name, on the values alone or on nothing: never sure
            origin, state = CODE, DOUBTFUL
            why = say({"both": "LAYER-EV-BOTH-AMOUNT" if entry.role == gm.R_AMOUNT else "LAYER-EV-BOTH",
                       "facts": "LAYER-EV-DECIMALS"}.get(
                entry.basis, "LAYER-EV-UNKNOWN" if entry.role == gm.R_UNKNOWN else "LAYER-EV-NAME"), column=entry.column)
            if entry.basis == "name":  # which facts the data does not confirm
                missing = gm.missing_facts(info, settings, tables[entry.table].row_count,
                                           int(config_service.load().get("auto_build.min_value_check_rows")), entry.role)
                why = "; ".join([why, *(say(key) for key in missing)])
        meaning, meaning_from = meaning_of(entry.id, info.comment, entry.meaning, personal)
        guessed = next((c["role"] for c in suggested.get(entry.id, ()) if c.get("role")), "")
        if guessed and entry.role == gm.R_UNKNOWN and state != CONFIRMED:  # it opens no calculation
            why = f"{why}. {say('LAYER-EV-AI-ROLE', role=guessed)}"
        ops = dict(entry.operations)
        money = entry.role in (gm.R_AMOUNT, gm.R_PRICE)
        currency = next((c.name for c in tables[entry.table].columns if money and gm._has(c.name, settings.currency_words)  # noqa: SLF001
                         and (entry.table, c.name) in columns), "")
        base = [(gm.spoken(entry.column), DATABASE, SURE), (entry.name, CODE, SURE)]
        return finish(entry, meaning=meaning, meaning_from=meaning_from, origin=origin, state=state, evidence=f"{why} {counted}".strip(),
                      names=names_of(entry.id, base, personal), depends_on=(entry.table,), verbs=verbs_of(entry.id, personal),
                      fingerprint=_digest(info.type_name, declared, info.comment, place in keys,
                                          link.parent_table if link is not None else ""),
                      unit=clean(say("LAYER-UNIT-PER-ROW", column=currency)) if currency else "",
                      over_things=gm.OP_SUM in ops or gm.OP_LAST in ops, over_time=gm.OP_SUM in ops and entry.role != gm.R_STOCK,
                      date=f"{entry.table}.{dated[entry.table]}" if dated.get(entry.table) in
                      {c.name for c in tables[entry.table].columns} else "")

    def table(entry: Any) -> Any:
        info = tables[entry.table]
        meaning, meaning_from = meaning_of(entry.id, info.comment, entry.meaning)
        short = int(config_service.engine_setting("understood", "row_words_max"))
        row, row_from = next(((c["one"], c.get("origin", AI)) for c in suggested.get(entry.id, ())
                              if c.get("one") and len(c["one"].split()) <= short and not set(".,;:") & set(c["one"])),
                             (entry.one, CODE))
        if row_from in (AI, LEARNED):  # "a product": the sentences bring their own article
            head, _, rest = row.partition(" ")
            row = rest if rest and head.casefold() in ("a", "an", "the", "one") else row
        own_row = said_text.get((Q_ROW, entry.id))
        if own_row:
            row, row_from = own_row, ADMIN
        date = dated.get(entry.table, "")
        outgoing = any(k[0] == entry.table for k in links)
        small = info.row_count is not None and info.row_count < int(config_service.load().get("auto_build.min_value_check_rows"))
        shape = "event" if (getattr(info, "table_judgment", None) or {}).get("kind") == "event" or date else ("list_of_values" if small and not outgoing else "thing")
        key = ", ".join(info.primary_key)
        base = [(gm.spoken(info.name), DATABASE, SURE),
                *((form, CODE, SURE) for form in gm.table_forms(info.name, settings))]
        return finish(entry, meaning=meaning, meaning_from=meaning_from, row=clean(row), row_from=row_from, shape=shape,
                      origin=ADMIN if own_row else DATABASE if key else CODE,
                      state=CONFIRMED if own_row else SURE if key else DOUBTFUL, names=names_of(entry.id, base),
                      verbs=verbs_of(entry.id),
                      evidence=say("LAYER-EV-TABLE-KEY", column=clean(key)) if key else say("LAYER-EV-NO-KEY"),
                      fingerprint=_digest([(c.name, c.type_name) for c in info.columns], info.primary_key, info.comment),
                      date=f"{entry.table}.{date}" if date in {c.name for c in info.columns} else "")

    def product(entry: Any) -> Any:
        decision = measure.get(entry.id)
        state = DOUBTFUL if decision is None else (REJECTED if decision.choice == gm.HIDDEN else CONFIRMED)
        date = dated.get(entry.table, "")
        return finish(entry, origin=CODE if decision is None else ADMIN, state=state,
                      evidence=say("LAYER-EV-PRODUCT" if decision is None else "LAYER-EV-ADMIN"),
                      names=names_of(entry.id, [(entry.name, CODE, DOUBTFUL)]),
                      depends_on=tuple(f"{entry.table}.{c}" for c, _ in entry.parts),
                      fingerprint=_digest(entry.parts), over_things=True, over_time=True,
                      date=f"{entry.table}.{date}" if date else "")

    make = {gm.TABLE: table, gm.COLUMN: column, gm.PRODUCT: product}
    entries = tuple(make[e.kind](e) for e in build.entries)
    listed = {e.id for e in entries}

    more: list[Any] = []
    usual = {(start, goal) for start, goal, _ in build.model.usual_ways}
    said_so = {(k.child_table, k.child_column, k.parent_table): k for k in build.model.links}
    enough = float(config_service.engine_setting("answer_model", "declared_link_min_share"))
    roles = {e.id: e.role for e in entries}
    for s in build.link_states:
        if not s.child_column or not s.parent_column or s.why in am.WEAK:
            continue
        child, parent = f"{s.child}.{s.child_column}", f"{s.parent}.{s.parent_column}"
        if child not in listed or parent not in listed:
            continue
        origin = DATABASE if s.why == am.W_DECLARED else CODE
        if s.state == am.L_CONFIRMED:
            state = CONFIRMED if s.why == am.W_CONFIRMED else SURE
        elif s.state == am.L_UNCONFIRMED and s.why == am.W_DECLARED and s.share == 1:  # declared, every row has its partner
            state = SURE
        else:
            state = REJECTED if s.state == am.L_REJECTED else DOUBTFUL
        if s.state == am.L_REJECTED or s.why == am.W_CONFIRMED:
            origin = ADMIN
        if origin == CODE and state != CONFIRMED and gm.R_PERSONAL in (roles[child], roles[parent]):
            continue  # nothing personal is ever offered as a link
        found = said_so.get((s.child, s.child_column, s.parent))
        unlikely = origin == CODE and state == DOUBTFUL and not askable(
            s.share, evidenced=found is not None and found.evidenced, keyed=(s.child, s.child_column) in keys,
            chance=s.why == am.W_CHANCE or (found is not None and found.chance), enough=enough)
        count = "one-to-one" if (s.child, s.child_column) in alone else "many-to-one"
        why = say("LAYER-EV-SHARE", percent=int(s.share * 100)) if s.share is not None else say("LAYER-EV-LINK", parent=s.parent)
        name = f"{s.child} > {s.parent}"
        more.append(gm.Entry(f"link:{child}>{parent}", gm.LINK, s.child, s.child_column, name,
                             say("LAYER-LINK", child=s.child, parent=s.parent), gm.R_LINK, (), origin=origin, state=state,
                             evidence=why, depends_on=(child, parent), to=parent,
                             names=names_of(f"link:{child}>{parent}", [(name, CODE, state if state == REJECTED else SURE)]), count=count, usual=(s.child, s.parent) in usual,
                             fingerprint=_digest(s.state, s.why, count), version=version, unlikely=unlikely))

    groups = tuple(f"{d.table}.{d.column}" for d in build.model.dimensions)
    for spec in build.generated:
        needs = f"{spec.table}.{spec.column}"
        if needs not in listed:
            continue
        ready = spec.state == gm.READY
        reach = {spec.table, *(k.parent_table for k in links.values() if k.child_table == spec.table)}
        source = next(e for e in entries if e.id == needs)
        date = dated.get(spec.table, "")
        base = [(spec.name, CODE, SURE if ready else DOUBTFUL), *((a, CODE, SURE if ready else DOUBTFUL) for a in spec.aliases)]
        more.append(gm.Entry(spec.metric_id, gm.FIGURE, spec.table, spec.column, spec.name, spec.definition, gm.R_FIGURE, (),
                             origin=ADMIN if source.state == CONFIRMED else CODE,
                             state=source.state if source.state in (CONFIRMED, REJECTED) else (SURE if ready else DOUBTFUL),
                             evidence=source.evidence, depends_on=(needs,), names=names_of(spec.metric_id, base),
                             formula=spec.formula, per=tuple(g for g in groups if g.rsplit(".", 1)[0] in reach),
                             date=f"{spec.table}.{date}" if date else "", fingerprint=_digest(spec.formula, source.fingerprint),
                             version=version))

    dimensions = {(d.table, d.column) for d in build.model.dimensions}
    for subject in sorted(set(suggested) | {k.rsplit("|", 1)[0] for k in named}):
        owner, _, value = subject.partition("=")
        source = next((e for e in entries if e.id == owner and e.kind == gm.COLUMN
                       and (e.role == gm.R_GROUP or (e.table, e.column) in dimensions)), None)
        if value and source is not None:  # only the names of a value of a group column; the values stay in the value store
            words = names_of(subject, [])
            if words:
                state = CONFIRMED if any(w[2] == CONFIRMED for w in words) else DOUBTFUL
                more.append(gm.Entry(subject, gm.VALUE, source.table, source.column, value, "", gm.R_VALUE, (),
                                     names=words, origin=words[0][1], state=state, depends_on=(owner,), version=version,
                                     fingerprint=source.fingerprint))
    return dataclasses.replace(build, entries=entries, layer=tuple(more))
