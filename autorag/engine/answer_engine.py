"""G4 answer engine: authorize, retrieve / query, verify, recheck, release. Every result is audited.

G5 SEAM: the `AnswerEntrypoint` (generation pin, watermarks, freshness) is consumed through the G5 types only; its
implementation is wired after the G5 merge. Refusals carry catalogue ids; admin records name things and types, never values.
The period and the filters a question states are read from the question text itself (the real app passes nothing else).

Release (WO app2 point 5): every SQL result row of this engine goes through ONE function, `release_result` (G9 `classify_result` +
`audit.release_rows`), with the aggregate origins read from the built query (`plan_origins`), never from a model. It runs right after
the query, BEFORE the rows reach claims, the model draft, the answer text, the answer cache, the audit row or an export.
"""

from __future__ import annotations

import collections
import datetime as _dt
from decimal import Decimal
import difflib
import hashlib
import inspect
import json
import os
import re
import threading
import time
from dataclasses import dataclass, field, replace
from numbers import Number
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Collection, Mapping, Sequence

import sqlglot
from sqlglot import expressions as exp

from autorag.engine import ai_reasons
from autorag.engine import result_wording as rw
from autorag.engine import shown_units
from autorag.engine import answer_router as ar
from autorag.engine import ask_back
from autorag.engine import answer_verifier as av
from autorag.engine import knowledge_model as km
from autorag.engine import formula_ast as fa
from autorag.engine import catalogue as cg
from autorag.engine import generated_measures as gm
from autorag.engine import plan_rules
from autorag.engine import knowledge_resolve as kr
from autorag.engine import knowledge_model as km
from autorag.engine import language
from autorag.engine import meanings
from autorag.engine import metric_builder as mb
from autorag.engine import metric_guards as mg
from autorag.engine import policy_gate as pg
from autorag.engine import confirm_way, dialog_way, plan_way
from autorag.engine import refresh_contract as rc
from autorag.engine import shapes
from autorag.engine import text_route as tr
from autorag.engine.sql_connector import QueryTooSlow
from autorag.engine import value_store as vs
from autorag.engine.live_contract import LiveRefusal
from autorag.engine.live_contract import refusal as live_refusal
from autorag.engine import waiting_count
from autorag.engine.audit import AuditStore, release_rows
from autorag.engine.periods import included_days
from autorag.engine.config import ConfigService, EngineConfig, get_message
from autorag.engine.egress_guard import EgressBlockedError, EgressGuard
from autorag.engine.knowledge_store import KnowledgeStore
from autorag.engine.sensitive import SensitivePolicy, build_policy
from autorag.engine.sql_connector import ReadOnlySqlConnector
from autorag.engine.value_kind import is_amount

MSG_NOTHING_FOUND = "MSG-SEM-31"
_MSG_ACL_DENIED = "MSG-ACL-01"  # the question needs data this person has no right to: said so, naming nothing
MSG_MEASURE_SUGGESTIONS = "MSG-SEM-30"
MSG_TODAY_EMPTY = "MSG-SEM-29"  # no data today; the note beside it names the latest day
MSG_UNKNOWN_WORD = "MSG-SEM-09"  # {words}
MSG_NO_ACCESS = "UI-ASK-NO-ACCESS"  # the person has no right to any data
MSG_LAST_UPDATE = "MSG-SEM-LAST-UPDATE"  # {time}
MSG_SHARED_NAME = "MSG-SEM-94"  # {name}: two or more figures the user may see carry the name the question uses
MSG_BREAKDOWN = "MSG-SEM-10"
MSG_VALUE_NOT_IN_LAYER = "PLAN-SAY-NOT-IN-LAYER"
MSG_VALUE_AMBIGUOUS = "PLAN-SAY-VALUE-AMBIGUOUS"
MSG_FILTER_ELSEWHERE = "PLAN-SAY-FILTER-ELSEWHERE"  # {column} {table} {value}: a filter on another table than the counted one
MSG_NO_DATA = "MSG-SEM-15"
# texts in ui/strings.proposal.yaml (40-44; 32-36 are reserved for the number repairs)
MSG_OR, MSG_WHOSE_FILTER, MSG_AVERAGE_OF_AVERAGES, MSG_FILLED_IN = "MSG-SEM-41", "MSG-SEM-42", "MSG-SEM-43", "MSG-SEM-44"
_PROPOSED = Path(__file__).resolve().parent.parent / "ui" / "strings.proposal.yaml"
MSG_NO_LATEST = "MSG-SEM-40"  # a latest/now question and no period applied: no number
MSG_COMPARE_PERIODS = "MSG-SEM-27"
MSG_WHICH_DATE = "SAY-WHICH-DATE"
MSG_WHY_UNSUPPORTED = "MSG-SEM-28"
MSG_NOT_UNDERSTOOD = "MSG-SEM-66"  # {words}: a wording that is not read yet (a part of a month, a left-out member)
MSG_NO_YEAR = "MSG-SEM-67"  # {words}: a day written without its year
MSG_QUERY_TOO_SLOW = "MSG-SQL-SLOW"
MSG_KEY_SPELLING = "MSG-SQL-SPELLING"  # the database took longer than the set limit: the true reason, no number
MSG_DB_UNREACHABLE = "MSG-SEM-64"  # the database can not be reached: the true reason, no number, path or name
# answer notes (n9); texts the kit does not carry are in the app's own strings file
MSG_LATEST_AVAILABLE = "MSG-SEM-26"  # {requested_day} {latest_day}
MSG_ROWS_AFTER_TODAY = "MSG-SEM-32"  # {today}
MSG_NOT_CHECKABLE = "MSG-SEM-33"
MSG_LATEST_UNCLEAR = "MSG-SEM-34"
MSG_STOCK_MISSING = "MSG-SEM-35"  # {missing} {entities} {day}
MSG_SEVERAL_MEMBERS = "MSG-SEM-97"  # onecore O2: several members of one dimension are not added up yet (true reason)
MSG_MEMBER_NOT_PLANNED = "MSG-SEM-96"  # {member}: onecore O3, the question names a member the AI plan does not apply
MSG_STOCK_BY_DATE = "MSG-SEM-46"  # a stock grouped by a date column: refused (n12 F3)
MSG_STOCK_DAYS_DIFFER = "MSG-SEM-45"  # {first} {last}: stock sources whose own days differ are not added up (n12 F2)
MSG_ASK_PREVIOUS_DAY = "MSG-SEM-36"  # {day}
MSG_RANGE_NOT_CHECKED = "MSG-SEM-37"
MSG_NOTE_UNKNOWN = "MSG-SEM-38"
MSG_PERIOD_OPEN = "MSG-SEM-50"  # {start} {end} {last_day}: the period is not over, counted up to the last day with data
MSG_PERIOD_FUTURE = "MSG-SEM-51"  # {start}: the period has not started, no number
MSG_INPUT_EMPTY = "MSG-SEM-52"  # {empty} {total}: entries of an input column that are empty and not counted
MSG_STOCK_DAY = "MSG-SEM-53"  # {day}: the day the balances of a period answer belong to
MSG_STATE_DAY = "MSG-SEM-132"  # {day}: the date of a list of states whose rows the number reads
MSG_STATE_AVERAGE = "MSG-SEM-133"  # {days}
MSG_STATE_AVERAGES = "MSG-SEM-134"  # {days}: the same, one average per group
MSG_STATE_HIGHEST = "MSG-SEM-135"  # {days} {day}
MSG_STATE_LOWEST = "MSG-SEM-136"  # {days} {day}
MSG_STATE_TIE = "MSG-SEM-137"  # {count}
MSG_STATE_GAPS = "MSG-SEM-138"  # {missing} {entities} {days}: thing-days without a line, over several days
MSG_STATE_COUNTED = "MSG-SEM-139"  # {days}
MSG_STATE_PART = "MSG-SEM-140"  # {part} {text}: a remark of one month or year of a split
MSG_STATE_NEEDS_DAY = "MSG-SEM-141"
MSG_STATE_LINES = "MSG-SEM-142"
_STATE_KINDS = frozenset({"state_day", "state_average", "state_averages", "state_highest", "state_lowest", "state_tie",
                          "state_gaps", "state_counted", "stock_entities_missing"})
MSG_MEASURE_GROUP = "MSG-SEM-54"  # {measure} {group}: the label of one number when several measures share a breakdown
MSG_RANGE_PART = "MSG-SEM-55"  # {part} {start} {end}: the range of ONE part of the formula when the parts differ
MSG_PARTIAL_GROUPS = "MSG-SEM-56"  # {groups}: shown groups whose data does not cover the whole period
MSG_AND_MORE = "MSG-SEM-57"  # {names} {count}: a list of names in a note, cut
MSG_UNDATED_PART = "MSG-SEM-58"  # {part}: a part without a date column, read in full
MSG_NO_DATE_ALL, MSG_DATE_OF = "CAT-NOTE-ALL-ROWS", "CAT-NOTE-DATE-OF"  # {table}: a list without a date of its own
MSG_GROUPS_UNCHECKED = "MSG-SEM-59"  # the range could not be checked for every shown group
MSG_OLD_DAY = "MSG-SEM-62"  # {day}: a "latest / now / current" number whose newest day is older than today
MSG_ROWS_WITHOUT_PARENT = "MSG-SEM-104"  # {n} {parent}: rows of a link that name no parent, or one that is not there
MSG_KEY_REPEATS = "MSG-SEM-130"  # a measured key repeats now: the link stops
MSG_JOIN_NOT_WHOLE = "MSG-SEM-131"  # {link}: a joined query relies on a link that not every row follows any more
MSG_FOUND_LINK = "MSG-SEM-105"  # {link}: a connection the app found by itself, used by this answer
MSG_GROUPS_OVERLAP = "CAT-NOTE-OVERLAP"  # a thing in several groups is counted in each
MSG_SPELLINGS = "CAT-NOTE-SPELLINGS"  # {stored} {folded}: the count with and without capitals and blanks
MSG_DATA_UPDATED = "PLAN-SAY-DATA-UPDATED"
MSG_FOUND_ALONE = "CAT-NOTE-AUTO"  # {name}: usable at once, not yet confirmed by the admin
MSG_USUAL_WAY = "MSG-SEM-110"  # {start} {way}: the way between two tables the administrator chose as the usual one
# note kind -> its text
MSG_SHARE_TOTAL, MSG_SHARE_ROUNDED = "CAT-NOTE-SHARE-TOTAL", "CAT-NOTE-SHARE-ROUNDED"
_WHOLE_TOLERANCE = Decimal("1e-9")  # technical constant: the exact shares of one whole add up to 100 but for this
_SOURCE_NOTES = {"source_refreshing": "UI-SOURCE-EXCEL-REFRESHING", "source_missing": "UI-SOURCE-EXCEL-MISSING",
                 "source_locked": "UI-SOURCE-EXCEL-LOCKED",
                 "source_structure_changed": "UI-SOURCE-EXCEL-STRUCTURE-CHANGED",
                 "source_path_refused": "UI-SOURCE-EXCEL-PATH-REFUSED",
                 "source_changed_during_read": "UI-SOURCE-EXCEL-CHANGED-DURING-READ",
                 "source_unavailable": "UI-SOURCE-EXCEL-UNAVAILABLE"}
_NOTE_IDS = {
    "claim": "FIG-CLAIM", "claim_result": "FIG-CLAIM-RESULT", "claim_verdict": "FIG-VERDICT-SAID", "days_with_data": "FIG-DAYS",  # what each figure of a typed choice says of itself
    "gap_empty": "GAP-NOTE-EMPTY", "gap_negative": "GAP-NOTE-NEGATIVE", "gap_left_out": "GAP-NOTE-LEFT-OUT",
    "share_negative": "CAT-NOTE-SHARE-NEGATIVE", "share_no_total": "CAT-NOTE-SHARE-NO-TOTAL",
    "share_total": "CAT-NOTE-SHARE-TOTAL", "share_rounded": "CAT-NOTE-SHARE-ROUNDED",
    "filter_elsewhere": MSG_FILTER_ELSEWHERE,
    "latest_available_day": MSG_LATEST_AVAILABLE, "partial_data_range": "MSG-SEM-19", "ratio_empty_rows": "MSG-SEM-20",
    "ratio_empty_rows_not_measured": "MSG-SEM-21", "completeness_unconfirmed": "MSG-SEM-22",
    "group_member_unknown": "MSG-SEM-24", "group_rows_limited": "MSG-SEM-25", "rows_after_today": MSG_ROWS_AFTER_TODAY,
    "check_not_possible": MSG_NOT_CHECKABLE, "latest_day_unclear": MSG_LATEST_UNCLEAR,
    "stock_entities_missing": MSG_STOCK_MISSING, "ask_previous_day": MSG_ASK_PREVIOUS_DAY, "stock_days_differ": MSG_STOCK_DAYS_DIFFER,
    "partial_range_not_checked": MSG_RANGE_NOT_CHECKED,
    "period_not_over": MSG_PERIOD_OPEN, "period_in_future": MSG_PERIOD_FUTURE, "input_empty_rows": MSG_INPUT_EMPTY,
    "persons_too_few": "CAT-NOTE-TOO-FEW", "tie": "CAT-NOTE-TIE",
    "found_automatically": MSG_FOUND_ALONE, "groups_overlap": MSG_GROUPS_OVERLAP, "spellings": MSG_SPELLINGS,
    "stock_day": MSG_STOCK_DAY, "state_day": MSG_STATE_DAY, "state_tie": MSG_STATE_TIE, "state_gaps": MSG_STATE_GAPS,
    "state_counted": MSG_STATE_COUNTED,
    "state_average": MSG_STATE_AVERAGE, "state_averages": MSG_STATE_AVERAGES, "state_highest": MSG_STATE_HIGHEST,
    "state_lowest": MSG_STATE_LOWEST, "state_part": MSG_STATE_PART, "partial_data_range_part": MSG_RANGE_PART, "partial_groups": MSG_PARTIAL_GROUPS,
    "no_date": MSG_NO_DATE_ALL, "date_of": MSG_DATE_OF,
    "undated_part": MSG_UNDATED_PART, "partial_groups_unchecked": MSG_GROUPS_UNCHECKED,
    mg.REASON_WITHOUT_PARTNER: MSG_ROWS_WITHOUT_PARENT, mg.REASON_WITHOUT_VALUE: MSG_ROWS_WITHOUT_PARENT,
    mg.REASON_LINK_FOUND: MSG_FOUND_LINK, mg.REASON_USUAL_WAY: MSG_USUAL_WAY,
    # OWN-28: what the app understood or was told, part of the released answer (beside the number, in history, after reload)
    "confirmed": ask_back.NOTE_CONFIRMED, "read_as": ask_back.NOTE_READ_AS, "year_taken": ask_back.NOTE_YEAR_TAKEN,
    "read_live": "CAT-NOTE-READ-LIVE", "read_live_moving": "CAT-NOTE-READ-LIVE-MOVING",
    "read_layer": "CAT-NOTE-READ-LAYER", "read_layer_only": "CAT-NOTE-READ-LAYER-ONLY",
    "definition": "MEA-DEF-NOTE",  # run-measures G2: the definition in words of a figure the Build made itself
    **_SOURCE_NOTES,  # the workbook could not be read now: the number is from the last reading, and why
    "stock_by_date_refused": MSG_STOCK_BY_DATE,  # AI loop: the split was refused, the answer says so
    **ai_reasons.NOTE_IDS,  # ai-wire W1: the AI was not used, and why (one line)
}
# outcomes of a probe over the rows of the certified plan (n9 point 6): kept strictly apart, only _NO_ROWS may say "no data"
_ROWS, _NO_ROWS, _NOT_CHECKABLE, _FOUND, _UNCLEAR = "rows", "no_rows", "not_checkable", "found", "unclear"
MSG_UNCONFIRMED = "MSG-KNW-04"  # {subject}: "... nobody has confirmed it. Ask your admin to confirm it." (nearest kit text)
_SCOPE, _NO_FILTERS, _ALL_DATES, _DEFAULT_PERIOD = "MSG-SEM-11", "MSG-SEM-12", "MSG-SEM-13", "MSG-SEM-14"
_ROW_LIMITED = "MSG-SEM-16"
# point G: one readable line per measure. PROPOSED id, not yet in the kit catalogue (kit step postponed): until the kit carries it, the
# line is given as structured fields only (`Answer.source_lines`) and `Answer.source_text` stays "" (no text in code, OWN-10).
# Proposed text: "{measure}: source {source}, tables {tables}, period {period}, filters {filters}, read at {read_at}."
MSG_SOURCE_LINE = "MSG-SEM-18"
_ADMIN_PARAMETER = "MSG-SEM-07-ADMIN"
_ADMIN_TYPE = "MSG-SEM-08-ADMIN"
# M1 rule 8: two accepted ways = refusal plus this admin record. The kit text is only proposed (M1 report); until the kit step adds it,
# the admin message is the id and its fields (`_admin_text`), never a crash.
_ADMIN_PATH = "MSG-GRD-10-ADMIN"
# aggregate functions of a built query (sqlglot names); a value made only by them may keep its exact number (G9 `_origin_class`)
_COUNT_FN = "COUNT"
_ADDITIVE_FNS = frozenset({_COUNT_FN, "SUM", "AVG"})
_STRICT_FN = "SUM"  # COUNT mixed with SUM/AVG: stated as SUM, so EVERY column read must be plain (the stricter rule)
_HIDDEN_LABEL = "MSG-KRP-HIDDEN-FIELD"
_PLAN_ROUTE = ar.METRIC  # route kind of a plan: a number from the data
_GROUP_ORIGIN = "GROUP"  # origin of a group label column: no aggregate, the class of its company column decides
_STAND_IN = "-"  # the resource of the one rights read when the catalogue has no waiting measure and no source (never allowed)
_ADMIN_KEY = "message_id"
# refusal ids whose catalogue text takes no field
_PLAIN = frozenset({"MSG-ACC-01", "MSG-ACC-02", "MSG-SEM-01", "MSG-SEM-02", "MSG-SEM-05", "MSG-SEM-07", "MSG-SEM-08", MSG_BREAKDOWN,
                    MSG_NO_DATA, MSG_COMPARE_PERIODS, MSG_WHY_UNSUPPORTED})
_RELEASED, _REFUSED, _FAILED = "answer_released", "answer_refused", "answer_failed"
_AUDIT_RULE = "CORE-MIX-01"
_AUDIT_PROTOCOL = "SQLITE"
_GROUP_LABELS = {"MSG-SEM-23": "MSG-SEM-60", "MSG-SEM-24": "MSG-SEM-61"}  # J6: id of the plan -> row label
_ISO_DAY = re.compile(r"(?<![\d-])(\d{4})-(\d{2})-(\d{2})(?![\d-])")
# a year-month ("2026-12") and a bare year ("2026"): not glued to a word, not part of a slash/dot/colon date or a longer number
_YEAR_MONTH = re.compile(r"(?<![\w./:-])(\d{4})-(\d{2})(?![\w/:]|[.-]\d)")
_BARE_YEAR = re.compile(r"(?<![\w./:-])(\d{4})(?![\w/:]|[.-]\d)")
# Q26b: the words that ask for the newest data, and the grouping words, come from the one language file (language.py).


@dataclass(frozen=True)
class Catalogue:
    metrics: tuple[mb.MetricSpec, ...]
    model: mg.Model
    parameters: Mapping[str, object]
    pack_id: str
    pack_version: str
    source_id: str
    dimension_values: tuple[str, ...] = ()  # known member names, so an unapplied filter in a question is noticed
    glossary_terms: tuple[str, ...] = ()  # pack glossary terms and their English synonyms: words the question may use
    hidden_names: tuple[str, ...] = ()
    confirmable: frozenset[frozenset[str]] = frozenset()  # table pairs with a link that waits for the admin's Yes
    kept_paths: tuple[str, ...] = ()  # ACL paths of the columns the administrator keeps hidden
    members: tuple[tuple[str, str], ...] = ()  # (dimension id, member value): a member named in the question is that filter
    # the members ONE principal may see (row rule applied, hidden columns never read); when set it replaces `members`, per answer,
    # so a member list is never shared between users with different rights (answer_factory.list_members)
    member_reader: Callable[[str], tuple[tuple[str, str], ...]] | None = None
    dimension_words: tuple[str, ...] = ()  # pack terms and synonyms (English) that name a dimension: "by team" is a breakdown
    dimension_aliases: Mapping[str, tuple[str, ...]] = field(default_factory=dict)  # dimension id -> pack terms/synonyms
    read_at: str = ""  # when the source was last read for this generation (ISO); told with an unknown word
    admin_notices: tuple[str, ...] = ()  # admin messages about the measure list (no pack list, an unknown id); written to the audit row
    protected: tuple[tuple[str, str, tuple[str, ...]], ...] = ()  # (table, column, everyday names) of the protected columns
    person_amounts: tuple[tuple[str, str, str], ...] = ()  # (table, column, key of the person): opened by the admin, groups only
    model_fingerprint: str = ""  # M1: sha256 of the answer model; part of the answer cache key
    # (word, measure name, ACL paths of every table of the proposed binding) of measures that wait for the admin's source review
    # (WO-APP5 2): asked by a user with rights on all those tables = MSG-KNW-04; anybody else = the unknown-word reply; never a number
    pending_terms: tuple[tuple[str, str, tuple[str, ...]], ...] = ()
    # B5: when the binding proof of this generation was measured ("at" of measured_on); "" = no measured proof
    proof_checked_at: str = ""
    entries: tuple[gm.Entry, ...] = ()  # run-catalog: tables, permitted columns and proposed products (engine.catalogue)
    # (table, column) of the source's columns a value of a question is never looked up in (protected, waiting)
    closed_columns: tuple[tuple[str, str], ...] = ()
    absent_tables: tuple[str, ...] = ()  # tables of the source that no entry of the layer stands for
    layer: tuple[gm.Entry, ...] = ()  # the knowledge layer beside them: links, figures, value names (`catalogue.layer`)
    topic: Any = None  # a published topic table (`topic_answers.TopicFacts`): what is proven, and the decimals of columns


@dataclass(frozen=True)
class Calculation:
    """What `AnswerEngine.calculate` gives: the released answer (or the refusal with its reason) and the numbers as rows of
    (group labels in the order of the plan's split, value)."""
    answer: Answer
    rows: tuple[tuple[tuple[str, ...], Any], ...] = ()
    read_at: str = ""
    who: "tuple[_Thing, ...]" = ()  # between calculations only: which thing each row is about; never in a result


@dataclass(frozen=True)
class _Thing:
    """The thing one row of a plan is about, by its real key values: parts of several calculations are matched by this, never
    by the shown name. `said`: the shown names; `opens`: per key column of equal names its number when it may be shown."""
    ident: tuple[str, ...]
    said: tuple[str, ...]
    opens: tuple[str | None, ...] = ()
    time: str | None = None  # the year or month of a split over time, shown at `place`
    place: int = 0

    @property
    def match(self) -> tuple[str, ...]:
        return self.ident if self.time is None else (*self.ident[:self.place], self.time, *self.ident[self.place:])


def _labels(who: Sequence[_Thing]) -> list[tuple[str, ...]]:
    """The labels of the rows of one whole answer: the mark that tells equal names apart is given here, once."""
    alike: dict[tuple[str, ...], list[tuple[str, ...]]] = {}
    for thing in who:
        things = alike.setdefault(thing.said, [])
        if thing.ident not in things:
            things.append(thing.ident)
    out = []
    for thing in who:
        labels = list(thing.said)
        if thing.time is not None:
            labels.insert(thing.place, thing.time)
        things = alike[thing.said]
        if len(things) > 1:
            labels += [get_message("CAT-SAME-NAME", number=number or things.index(thing.ident) + 1) for number in thing.opens]
        out.append(tuple(labels))
    return out


@dataclass(frozen=True)
class AnswerNote:
    kind: str
    values: tuple[tuple[str, object], ...]
    message_id: str


@dataclass(frozen=True)
class CheckedFigure:
    """The calculator's released display and unit, for an admin's private known-number check."""

    label: str
    displayed: str
    unit: str


@dataclass(frozen=True)
class _Newest:
    """The newest day the asked measures have data for (n9 points 2 and 4), with the notes the answer has to show."""
    status: str
    day: _dt.date | None = None
    notes: tuple[AnswerNote, ...] = ()


@dataclass(frozen=True)
class Answer:
    kind: str
    text: str = ""
    message_id: str | None = None
    message: str = ""  # the catalogue text shown to the user
    evidence: tuple[str, ...] = ()
    labels: tuple[str, ...] = ()
    admin_record: Mapping[str, str] = field(default_factory=dict)
    admin_message: str = ""  # the catalogue text of the admin record
    filters: tuple[tuple[str, str], ...] | None = None  # set on every released data answer: the filters the query applied
    period: tuple[str, str] | None = None  # the half-open period the query applied (None = all dates)
    period_default: bool = False  # the app chose that period itself (a default), the user did not ask for it
    scope: str = ""  # the catalogue sentence that states them
    data_range: tuple[str, str] | None = None  # inclusive first and last visible data days when a requested period is partial
    refused_words: tuple[str, ...] = ()  # the words MSG-SEM-09 names (already cleaned of hidden names and contact values)
    row_limited: bool = False  # the number counts only the rows this user may see (ACL row rule)
    source_lines: tuple[SourceLine, ...] = ()  # point G: where each number came from (released data answers only)
    source_text: str = ""  # the catalogue text of those lines (MSG-SEM-18), "" while the kit has no text for it
    resources: tuple[str, ...] = ()  # ACL paths the answer was released on; an old answer is shown again only if they still pass
    # the handoff a released answer was made under (rights, pinned generation, cache identity): the app compares it with the
    # identity in force before every display (app_main.Answers.can_release); None for a refusal
    handoff: Any = field(default=None, compare=False, repr=False)
    release_id: str = ""  # set by the app for every answer it hands to the page: the key of its release record
    # B5 (PM ruling): the time the binding proof was last measured. The proof shows WHICH column is meant, not that every row
    # read later is right; it is renewed at every refresh. Shown under "How I got this"; no measuring per question.
    checked_at: str = ""
    amount_labels: tuple[str, ...] = ()  # names of the values that are amounts (value_kind); any other value is shown as written
    exact_values: tuple[str, ...] = ()  # "name: exact value" of the figures shown rounded; in the details only
    unit: str = ""  # the confirmed unit of the figures, written beside them when shown (`shown_units`); "" = none
    answer_notes: tuple[AnswerNote, ...] = ()
    note_texts: tuple[str, ...] = ()  # the notes as finished sentences (`note_sentences`), for numbers and refusals
    read_note: str = ""  # follow-up: the full reading and what was kept, shown above the number
    read_plain: str = ""  # its first line in plain words ("" = the reading alone)
    day_notice: str = ""  # MSG_OLD_DAY as a finished sentence, shown at the number itself; "" = no such warning
    choices: tuple[ask_back.Choice, ...] = ()  # OWN-28: the buttons of a question back (label shown, value sent)
    # ai-wire W3: for the ASKING user's page only (closed fold-out "not checked"); never in the audit record, the cache or a
    # release text. `thoughts_note` = the one sentence when the hidden-name check left the thoughts out.
    thoughts: str = field(default="", compare=False, repr=False)
    thoughts_note: str = ""
    ai_steps: int = 0  # how many steps the AI took ("How I got this"); 0 = the calculated path answered
    ai_model: str = ""  # the model that led, by name ("How I got this"); "" = no AI, or a company server
    worded_text: str = field(default="", compare=False, repr=False)
    # the text that may follow: (the released figures, the settings, the question); the app words it after the answer is shown
    wording: Any = field(default=None, compare=False, repr=False)
    checked_figures: tuple[CheckedFigure, ...] = field(default=(), compare=False, repr=False)


@dataclass(frozen=True)
class SourceLine:
    """Where one number came from. Only names the user may already see: the measure's pack name, the source id, the tables the
    plan read (all of them passed the ACL check, hidden names cleaned), the period and filters the query applied, the reading time."""
    measure: str
    source: str
    tables: tuple[str, ...]
    period: str
    filters: str
    read_at: str
    rows: int | None = None  # rows the executed calculation read for this figure (None: not countable)
    said: str = ""  # the filters in plain words


def _source_refresh_notes(connector: Any) -> tuple[AnswerNote, ...]:
    consume = getattr(connector, "consume_refresh_notice", None)
    state = consume() if callable(consume) else ""
    if state:
        kind = "source_" + str(state)
        kind = kind if kind in _SOURCE_NOTES else "source_unavailable"
        return (AnswerNote(kind, (), _SOURCE_NOTES[kind]),)
    return ()


def _excel_source_details(service: ConfigService, source_id: str,
                          table_names: Sequence[str]) -> tuple[str, tuple[str, ...], str] | None:
    """Resolve a managed spreadsheet source to its private workbook metadata for answer citations."""
    try:
        configured = service.load().get("sources.sql_connections") or ()
        entry = next((item for item in configured if isinstance(item, Mapping) and
                      str(item.get("id") or item.get("name") or item.get("database") or "") == source_id), None)
        if entry is None or str(entry.get("dialect") or "") != "sqlite":
            return None
        database = Path(str(entry.get("database") or ""))
        metadata = json.loads(database.with_suffix(".source.json").read_text(encoding="utf-8"))
        if not isinstance(metadata, dict) or not metadata.get("file_name"):
            return None
        choices = metadata.get("choices") or {}
        structure = metadata.get("structure") or {}
        output_to_sheet: dict[str, str] = {}
        for table in structure.get("tables", ()):
            key = str(table.get("name") or "")
            choice = choices.get(key) or {}
            output_to_sheet[str(choice.get("name") or key)] = str(table.get("sheet") or key)
        sheets = tuple(dict.fromkeys(output_to_sheet[name] for name in table_names if name in output_to_sheet))
        return str(metadata["file_name"]), sheets, str(metadata.get("read_at") or "")
    except (AttributeError, OSError, TypeError, ValueError, StopIteration):
        return None


def _filters_text(out: Answer) -> str:
    said = (*(f"{sign} " for op, sign in cg.COMPARISONS.items() if op != "="), cg.shown("", cg.FILLED))  # never "stock = > 100"
    return ", ".join(f"{k} {v}" if str(v).startswith(said) else f"{k} = {v}" for k, v in (out.filters or ())) or get_message(_NO_FILTERS)


def _plain_filters(out: Answer, clean: Callable[[str], str]) -> str:
    """The applied filters for a person: the column's own words, "is" for equals; "" when the query applied none."""
    parts = []
    for key, value in out.filters or ():
        name = clean(str(key).rpartition(".")[2].replace("_", " "))
        value = str(value)
        signs = tuple(f"{sign} " for op, sign in cg.COMPARISONS.items() if op != "=")
        parts.append(f"{name} {clean(value)}" if value.startswith(signs) else
                     get_message("UI-SOURCE-FILTER-IS", name=name, value=clean(value)))
    return ", ".join(parts)


def _period_text(out: Answer) -> str:
    if out.period:
        first, last = included_days(*out.period)
        period = f"{first} - {last}"
        if out.period_default:  # never say "all dates" or hide that the app chose the period
            period = get_message(_DEFAULT_PERIOD, period=period)
        return period
    return get_message(_ALL_DATES)


def _as_a_file_orders(rows: Sequence[Mapping[str, Any]], columns: Sequence[str]) -> list[Mapping[str, Any]]:
    """Group rows in the order a database file returns them: empty first, then numbers by value, then text by its characters
    (a capital before a small letter). A database server promises no order at all."""
    def key(row: Mapping[str, Any]) -> list[tuple[int, Any]]:
        out: list[tuple[int, Any]] = []
        for name in columns:
            value = row.get(name)
            if value is None:
                out.append((0, 0))
            elif isinstance(value, (int, float, Decimal)):
                out.append((1, value))
            else:
                out.append((2, str(value)))
        return out

    return sorted(rows, key=key)


def _group_label(label: str) -> str:
    """J6: the words for the groups without a name and the groups not known when the app was set up."""
    return get_message(_GROUP_LABELS[label]) if label in _GROUP_LABELS else label


def _shown_value(value: object) -> object:
    """A note value as a user reads it: an ISO day with the month's name, everything else unchanged."""
    if isinstance(value, str) and _ISO_DAY.fullmatch(value):
        day = _dt.date.fromisoformat(value)
        return f"{day.day} {language.load().months[day.month - 1].capitalize()} {day.year}"
    return value


def note_sentences(notes: Sequence[AnswerNote]) -> tuple[str, ...]:
    """The one place that words the notes of an answer. A text uses only the values it names (never an id); a note of an unknown
    kind, or one whose text cannot be filled, still gives the general "please check" sentence, never silence."""
    out: list[str] = []
    for note in notes:
        sentence = ""
        if _NOTE_IDS.get(note.kind) == note.message_id:
            try:
                sentence = get_message(note.message_id, **{key: _shown_value(value) for key, value in note.values})
            except Exception:  # no text, or a value missing: the general sentence below
                sentence = ""
        sentence = sentence or get_message(MSG_NOTE_UNKNOWN)
        if sentence not in out:
            out.append(sentence)
    return tuple(out)


def _noted(out: Answer, note: AnswerNote) -> Answer:
    notes = (*out.answer_notes, note)
    return replace(out, answer_notes=notes, note_texts=note_sentences(notes))


def _link_answer_notes(builds: Sequence[tuple[mb.MetricSpec, mb.Built]]) -> list[AnswerNote]:
    """What the planner and the result checks noted about links, as notes of the answer. A link the user may not see is not
    named; a note without a row number says nothing (no row of this answer lacks a partner)."""
    out: list[AnswerNote] = []
    for _, built in builds:
        private = {f"{c.link.child_table}.{c.link.child_column}" for c in built.decision.checks if c.link.private}
        for note in built.decision.notes:
            kind, _, rest = note.partition(":")
            child, arrow, parent = rest.partition("->")
            parent, _, count = parent.partition(":")
            if not arrow or child in private:
                continue
            if kind == mg.REASON_USUAL_WAY:
                out.append(AnswerNote(kind, (("start", child), ("way", parent)), MSG_USUAL_WAY))
            elif kind == mg.REASON_LINK_FOUND:
                out.append(AnswerNote(kind, (("link", f"{child} -> {parent}"),), MSG_FOUND_LINK))
            elif kind in (mg.REASON_WITHOUT_PARTNER, mg.REASON_WITHOUT_VALUE) and count:
                out.append(AnswerNote(kind, (("n", int(count)), ("parent", parent)), MSG_ROWS_WITHOUT_PARENT))
    return out


def _source_text(lines: Sequence[SourceLine]) -> str:
    try:
        return "\n".join(get_message(MSG_SOURCE_LINE, measure=l.measure, source=l.source, tables=", ".join(l.tables), period=l.period,
                                      filters=l.filters, read_at=l.read_at) for l in lines)
    except Exception:  # the id is not in the catalogue yet: structured lines only
        return ""


def _scope(out: Answer) -> str:
    """Every data answer states the filters and the period it used, and says when row permissions limited the number."""
    sentence = get_message(_SCOPE, filters=_filters_text(out), period=_period_text(out))
    return f"{sentence} {get_message(_ROW_LIMITED)}" if out.row_limited else sentence


def _fieldless_text(message_id: str) -> str:
    """The catalogue text of an id when it needs no field; "" for an id that is not in the catalogue or needs fields."""
    try:
        text = get_message(message_id)
    except Exception:  # not in the kit's catalogue: the proposal file, else no text (the id itself is still returned and audited)
        try:
            text = str(ConfigService._read_yaml_dict(_PROPOSED, "strings").get(message_id) or "")  # noqa: SLF001
        except Exception:
            return ""
    return "" if "{" in text else text


_IDENTIFIER = re.compile(r"[A-Za-z_]\w*")


def cg_top(rows: list[Any], top: int, value: Callable[[Any], Any], low: bool = False) -> list[Any]:
    """The `top` rows with the largest values, ties at the last place included (never one of two equals silently). 0 = all."""
    if not top:
        return rows
    ordered = sorted((r for r in rows if value(r) is not None), key=value, reverse=not low)
    if not ordered:
        return []
    last = value(ordered[min(top, len(ordered)) - 1])
    return [r for r in ordered if (value(r) <= last if low else value(r) >= last)]


class _Stop(Exception):
    def __init__(self, answer: Answer) -> None:
        super().__init__(answer.message_id)
        self.answer = answer


class _LeftOut(_Stop):
    """The question leaves something out: no other plan of the AI loop can answer it, so the loop ends with this refusal."""


class _NotDefined(_Stop):
    """AI loop only: rows are there but the division has nothing to divide by (not the same as no data)."""


class _Moved(Exception):
    """The generation pinned by the entrypoint is not the one the answer model was built for."""

    def __init__(self, generation: int | None) -> None:
        super().__init__(generation)
        self.generation = generation


class _Items:
    def __init__(self, items: Sequence[Any]) -> None:
        self._items = list(items)

    def read_items(self) -> list[Any]:
        return list(self._items)


@dataclass
class _Call:
    """What one answer call learned along the way and must still audit, whatever the result."""

    left_out: int = 0
    resources: tuple[str, ...] = ()  # n10 point H (from app-join): the tables a waiting measure depends on
    checked: tuple[str, ...] = ()  # n12 F1: every table AND column path the rights check passed (mb.dependency_paths)
    group_members: tuple[tuple[str, str, tuple[str, ...]], ...] = ()  # n10 point C: the grouping the plans use
    shown_groups: set[str] = field(default_factory=set)  # n10 point C: the group labels this answer shows (released)
    shown_keys: list[Any] = field(default_factory=list)  # n11 K3: their keys as the plan returned them (only a probe filter)
    keys_known: bool = True  # n11 K3: False when a key can not be matched to its shown row
    members: tuple[tuple[str, str], ...] = ()  # the member values this principal may see, read once per answer
    who: list[_Thing] = field(default_factory=list)  # beside `rows` of a plan: the thing each row is about
    group_by: tuple[str, ...] = ()
    today_requested: bool = False
    latest_day: str | None = None
    group_notes: list[AnswerNote] = field(default_factory=list)
    probe_notes: list[AnswerNote] = field(default_factory=list)  # n9: notes of the newest-day and stock checks
    # the parts of the question that were recognised, by position (parameter values, names, the period, period phrases, members):
    # everything outside them must be a filler word or sign, else the question is refused (the rest rule, `_rest`)
    consumed: list[tuple[int, int]] = field(default_factory=list)
    # named days and quarters that `_period_in` turned into the period: the later qualifier check must not read their words again
    read_periods: list[tuple[int, int]] = field(default_factory=list)
    masked: list[tuple[str, str]] = field(default_factory=list)  # (measure label, released text) of values the release masked
    # run-measures G2/G8: (label, day, certificate) of the earliest / latest date the Build's figure read
    dated: list[tuple[str, str, str]] = field(default_factory=list)
    # B1: ACL paths of every table the measures of this call depend on (mb.dependencies), once known; a refusal made after that
    # carries them as its resources, so it is checked at every display like an answer
    resources: tuple[str, ...] = ()
    plan: cg.Prepared | None = None  # run-catalog: a plan instead of a question
    rows: list[tuple[tuple[str, ...], Any]] = field(default_factory=list)  # the released rows of a plan
    date_range: tuple[_dt.date, _dt.date] | None = None  # first and last day with data (a split by year or month)
    days: Any = None  # a confirmed figure's days with data: (days with values, first, last, lines without) or {day: lines}
    restricted_names: tuple[str, ...] = ()
    # onecore O1: a call of the AI loop's tools: the plan comes from the tool (the question's words are not parsed again, but every
    # guard that reads the question gets the user's ORIGINAL question); `latest_forced` = the tool asked for the newest day
    loop: bool = False
    latest_forced: bool = False
    principal: str = ""  # who asks, for the rights check of a column that was not searched
    claims: list[av.ClaimRecord] = field(default_factory=list)  # the released figures of the core (for the loop's cells)
    additive: set[str] = field(default_factory=set)  # measures whose groups add up (a share may be said)
    summable: set[str] = field(default_factory=set)  # measures of which "total" may be said
    live: str = ""  # the admin's switch for this calculation (live_switch: live, layer, layer_only); "" = none
    live_filters: tuple[mg.Filter, ...] = ()
    live_period: tuple[_dt.date, _dt.date] | None = None
    live_at: _dt.datetime | None = None  # when the source was read
    live_snapshot: bool = True  # the figures are all of one moment


Draft = Callable[[str, Sequence[av.ClaimRecord], Sequence[tr.Passage]], str]


def _unusable(item: Any) -> bool:
    """BL-G5-14: an item the gate emptied or marked unusable (MSG-PRV-01) is left out of every answer."""
    return getattr(item, "usable", True) is False or bool(getattr(item, "unusable_reason", None))


def _flag(condition: exp.Expression) -> exp.Expression:
    """1 for a row that meets the condition, else 0 (summed by the probes)."""
    return exp.If(this=condition, true=exp.Literal.number(1), false=exp.Literal.number(0))


def _filled(ref: exp.Expression | None) -> list[exp.Expression]:
    """The condition "this measure has a value in the row" (none for a part without a measure column)."""
    return [] if ref is None else [exp.Not(this=exp.Is(this=ref.copy(), expression=exp.Null()))]


def _on_day(time: exp.Expression, day: _dt.date) -> list[exp.Expression]:
    return [exp.GTE(this=time.copy(), expression=mg._day(day)),
            exp.LT(this=time.copy(), expression=mg._day(day + _dt.timedelta(days=1)))]


def _key_literal(value: Any) -> exp.Expression | None:
    """n11 K3: a group key as a literal of a probe filter (None: a type that can not be written as one)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float, Decimal)):
        return exp.Literal.number(str(value))
    return exp.Literal.string(value) if isinstance(value, str) else None


def _names_outside_count(node: Any) -> list[str]:
    """n11 K5: the measure names a formula reads outside COUNT (a COUNT skips empty entries, 0 is a right answer there)."""
    if isinstance(node, dict):
        if node.get("t") == "fn" and node.get("n") == "COUNT":
            return []
        own = [node["n"]] if node.get("t") == "col" else []
        return own + [name for value in node.values() for name in _names_outside_count(value)]
    if isinstance(node, list):
        return [name for value in node for name in _names_outside_count(value)]
    return []


def _asks_why(text: str) -> bool:
    """n10 point I: a why word anywhere as a whole word ("Please tell me why ...") makes a why question, like a leading one."""
    lang = language.load()
    return re.search(rf"(?<!\w)(?:{lang.alternatives(lang.why_question_words)})(?!\w)", text, re.IGNORECASE) is not None


def _as_day(value: Any) -> _dt.date | None:
    return None if value is None else _dt.date.fromisoformat(str(value)[:10])


def _count(value: Any) -> int:
    return 0 if value is None else int(value)


def _is_number(value: Any) -> bool:
    return value is None or (isinstance(value, Number) and not isinstance(value, bool))


def plan_origins(decision: mg.Decision, policy: SensitivePolicy) -> dict[str, dict[str, Any]]:
    """The origin of a built query's value column, read from the plan itself (never from a model): the aggregate functions the plan
    applies anywhere, and the release class of every column any SELECT list of the plan reads (by the column's name, the G9 floor:
    `SensitivePolicy.release_class`). A plan without an aggregate, or without a plan, gives an empty origin: G9 hides it (secret).
    Group columns get no origin entry: their own name and values decide."""
    plan = decision.plan
    if plan is None:
        return {mg.VALUE_COLUMN: {}}
    if decision.checks:  # what the check columns count and read is not in the value
        plan = plan.copy()
        hidden = {check.column for check in decision.checks}
        plan.set("expressions", [item for item in plan.expressions if item.alias_or_name not in hidden])
    kinds = {node.sql_name().upper() for node in plan.find_all(exp.AggFunc)}
    if not kinds:
        return {mg.VALUE_COLUMN: {}}
    if kinds == {_COUNT_FN}:
        function = _COUNT_FN
    elif kinds <= _ADDITIVE_FNS:
        function = _STRICT_FN
    else:
        function = sorted(kinds - _ADDITIVE_FNS)[0]
    read = {column.name for select in plan.find_all(exp.Select) for projection in select.expressions
            for column in projection.find_all(exp.Column)}
    return {mg.VALUE_COLUMN: {"function": function, "source_classes": {name: policy.release_class(name, ()) for name in sorted(read)}}}


def release_result(rows: Sequence[Mapping[str, Any]], origins: Mapping[str, Mapping[str, Any]], *, policy: SensitivePolicy,
                   audit: AuditStore | None, config_service: ConfigService | None = None) -> list[dict[str, Any]]:
    """THE release of SQL result rows (WO app2 point 5): G9 `classify_result` (aggregate origins from the built query) and G9
    `release_rows` (secret never released; contact data masked while privacy.mask_customer_data is on; registered hidden values
    always). The mask setting is read now, so a saved change applies to the next answer. Every caller: see the module text."""
    copied = [dict(row) for row in rows]
    classes = policy.classify_result(copied, origins)
    service = config_service or ConfigService()
    config = service.load()
    if audit is not None:
        return audit.release_rows(copied, classes, config=config, config_service=service)
    return release_rows(copied, classes, config=config, config_service=service)


def _admin_text(message_id: str, fields: Mapping[str, str]) -> str:
    """The catalogue text of an admin record; an id the kit does not have yet gives the id and its fields (no text in code)."""
    try:
        return get_message(message_id, **fields)
    except Exception:
        return " ".join([message_id, *(f"{key}={value}" for key, value in fields.items())])


def _model_for(spec: mb.MetricSpec, model: mg.Model) -> mg.Model:
    """A figure the Build made itself and a link the search found itself are two guesses: the planner then treats that link as
    one that waits for the administrator (refused with the true reason; confirmed = used). The company's figures are unchanged."""
    if not spec.built_by_app or not any(link.found and not link.proven for link in model.links):
        return model
    return replace(model, links=tuple(replace(link, accepted=False) if link.found and not link.proven else link
                                      for link in model.links))


_CARD_LINE = re.compile(r"(.{1,120}?): (-?\d[\d,]*(?:\.\d+)?%?)")


_SCALE = re.compile(r"\(\s*\d+\s*,\s*(\d+)\s*\)")  # DECIMAL(p,s): the decimals the column itself states


def _places(formula: str, dialect: str, column_types: Sequence[str], settings: av.VerifierSettings, *,
            outer: str = "") -> int | None:
    """The decimals a figure of these columns is written with; None: the general setting. An average or a ratio may need more
    places than its column, never fewer than the general setting. `outer`: the second step of a two-step figure, which is the
    figure shown: it is calculated whatever the inner sum is."""
    if outer == "count":
        return 0  # a number of things
    scales = [int(found[1]) for found in (_SCALE.search(str(kind or "")) for kind in column_types) if found]
    if not scales:
        return None
    tree = sqlglot.parse_one(formula, dialect=dialect)
    calculated = bool(outer) or tree.find(exp.Avg, exp.Div, exp.Mul, exp.Sub, exp.Add) is not None
    return max(*scales, settings.display_decimals) if calculated else max(scales)


def _exact(label: str, shown: str, value: object, percent: bool = False) -> str:
    """"label: exact value" for the details when the figure was rounded, else ""."""
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return ""
    exact = Decimal(str(value)) * (100 if percent else 1)
    return f"{label}: {value}" if exact.is_finite() and Decimal(shown.removesuffix("%")) != exact else ""


def _may_total(formula: str, dialect: str, additivity: Sequence[str], *, operation: str = "", outer: str = "",
               overlap: bool = False, measures: int = 1) -> bool:
    """May this SHOWN figure be totalled over the groups or shared? Only an outer sum or count of rows of one measure; every
    other way a figure comes into being is no (the default). `operation`: the catalogue operation; `outer`: the second step of a
    two-step figure, which is the figure shown; the inner sum says nothing about it."""
    if measures != 1:
        return False
    if outer:
        if cg._SECOND_STEPS.get(outer) not in (exp.Sum, exp.Count):  # noqa: SLF001
            return False
    elif operation and operation not in (gm.ROWS, gm.OP_SUM):
        return False
    return _addable(formula, dialect, additivity, overlap)


def _addable(formula: str, dialect: str, additivity: Sequence[str], overlap: bool = False) -> bool:
    """May the groups' figures be added to one total: a sum or a count of rows, the planner's own additivity rule says the
    measures are additive (a stock over time is not), and no thing is counted in two groups."""
    tree = sqlglot.parse_one(formula, dialect=dialect)
    if overlap or not (isinstance(tree, exp.Sum) or (isinstance(tree, exp.Count) and not tree.find(exp.Distinct))):
        return False
    world = SimpleNamespace(measures={n: SimpleNamespace(additivity=kind) for n, kind in enumerate(additivity)})
    return mg._metric_additivity(SimpleNamespace(additivity=""), world, range(len(additivity))) == "additive"  # noqa: SLF001


def _unfinished(kinds: Any) -> bool:
    """Some period of the result is not complete: no rise or fall is said."""
    return any(kind.startswith("partial") or kind in ("period_not_over", "completeness_unconfirmed") for kind in kinds)


def _by_date(groups: Sequence[str], dimensions: Sequence[Any], tables: Sequence[Any]) -> bool:
    """One grouping, and its column is a date by the catalogue."""
    times = {(t.name, t.time_column) for t in tables if t.time_column}
    return len(groups) == 1 and any(d.id == groups[0] and ((d.table, d.column) in times or "date" in (d.column_type or "").lower())
                                    for d in dimensions)


class AnswerEngine:
    def __init__(self, *, gate: pg.PolicyGate, cache: pg.AnswerCache, entrypoint: rc.AnswerEntrypoint, store: KnowledgeStore,
                 connector: ReadOnlySqlConnector, egress: EgressGuard, audit: AuditStore, config: EngineConfig,
                 catalogue: Catalogue, router: ar.RouterSettings | None = None, search_ignore_words: Collection[str] | None = None,
                 today: Callable[[], _dt.date] = _dt.date.today, clock: Callable[[], float] = time.monotonic,
                 catalogue_for: Callable[[int], Catalogue] | None = None, config_service: ConfigService | None = None,
                 wall_clock: Callable[[], _dt.datetime] = lambda: _dt.datetime.now().astimezone(),
                 hidden_names_reader: Callable[[], Collection[str]] | None = None) -> None:
        """`catalogue_for` (M1 wiring): the catalogue of one published generation; `catalogue` is then the empty fallback.
        `hidden_names_reader`: the hidden names in force now, read for every answer (B3; added to the catalogue's)."""
        self._hidden_reader = hidden_names_reader
        self._member_verdicts: tuple[tuple[str, ...], dict[str, bool]] = ((), {})
        self._gate, self._cache, self._entry = gate, cache, entrypoint
        self._store, self._connector, self._egress, self._audit = store, connector, egress, audit
        self._tls = threading.local()  # the catalogue of the generation THIS answer runs on (answers may run in parallel)
        self._config, self._catalogue = config, catalogue
        self._catalogue_for = catalogue_for
        # step C: an entrypoint that takes `source_ids` (the G5 coordinator) is told the sources of the tables the plan reads
        self._scoped_prepare = "source_ids" in inspect.signature(entrypoint.prepare).parameters
        # an entrypoint that takes `resource_ids` authorizes exactly the tables the plan reads (table-only rights work)
        self._resource_prepare = "resource_ids" in inspect.signature(entrypoint.prepare).parameters
        self._generation_prepare = "generation" in inspect.signature(entrypoint.prepare).parameters
        # the entrypoint's fresh recomputation of the cache identity at release (all fields compared); None = strict rebuild
        self._current_identity = getattr(entrypoint, "release_identity", None)
        self._router = router or ar.RouterSettings.from_config(config)
        self._ignore = tuple(config.get("answer.search_ignore_words") if search_ignore_words is None else search_ignore_words)
        self._today, self._clock, self._wall = today, clock, wall_clock
        service = config_service or ConfigService()
        self._service = service
        self._sensitive = build_policy(config, service)
        self._resolve = kr.ResolveSettings.from_config(service)
        self._port = int(service.engine_setting("audit", "sentinel_no_port"))
        language.load()  # start check: a missing or broken language file stops here with a clear message, never an empty list
        self._ask_back = ask_back.AskBack(self)
        self._plan_way = plan_way.PlanWay(self)
        root = getattr(store, "root", None)  # the saved meanings lie beside the knowledge store and outlive every Build
        self._meanings = meanings.Store(Path(root) / meanings.FILE_NAME) if root is not None else None
        self._dialog_way = dialog_way.DialogWay(self, self._plan_way)  # dialog31: switch, default off
        self._confirm_way = confirm_way.ConfirmWay(self, self._plan_way)  # core3: switch, default on

    @property
    def _catalogue(self) -> Catalogue:
        return getattr(self._tls, "catalogue", None) or self._base_catalogue

    @_catalogue.setter
    def _catalogue(self, value: Catalogue) -> None:
        self._base_catalogue = value

    # ---- values the catalogue knows ----------------------------------------------------------------------------------------

    def _values(self, call: _Call) -> tuple[str, ...]:
        return tuple(dict.fromkeys([*self._catalogue.dimension_values, *(value for _, value in call.members)]))

    def _hidden(self) -> tuple[str, ...]:
        """B3: the hidden names in force NOW (the generation's catalogue, read per answer, plus the engine's live reader); never
        those of the app start alone. A reader that fails raises: the answer fails and is recorded, nothing is shown."""
        live = tuple(str(n) for n in self._hidden_reader()) if self._hidden_reader is not None else ()
        return tuple(dict.fromkeys([*self._catalogue.hidden_names, *live]))

    def _hidden_now_pass(self, out: Answer) -> Answer:
        """B3, the ONE place for every refusal text: whatever step wrote it, its message, admin text and refused words are cleaned
        with the hidden names in force now before the answer leaves the engine."""
        if not out.message_id:
            return out
        hidden = self._hidden()
        typed = getattr(self._tls, "typed", "")
        if typed:  # a name the person typed himself is not hidden from them; every other one is
            hidden = tuple(name for name in hidden if km.redact_hidden(typed, (name,)) == typed)
        if not hidden:
            return out
        return replace(out, message=km.redact_hidden(out.message, hidden) if out.message else out.message,
                       admin_message=km.redact_hidden(out.admin_message, hidden) if out.admin_message else out.admin_message,
                       note_texts=tuple(km.redact_hidden(n, hidden) for n in out.note_texts),
                       refused_words=tuple(map(self._echo, out.refused_words)) if out.refused_words else ())

    def _unknown_words_message(self, shown: str) -> str:
        """The refusal that names unknown words, with the time of the last update (a name added since is found only when
        typed exactly)."""
        message = get_message(MSG_UNKNOWN_WORD, words=shown)
        read_at = self._catalogue.read_at
        if not read_at:
            return message
        moment = _dt.datetime.fromisoformat(read_at).astimezone()
        date = f"{moment.day} {get_message('UI-MONTHS').split()[moment.month - 1]} {moment.year}"
        when = get_message("UI-DATE-TIME", date=date, time=moment.strftime(get_message("UI-TIME")))
        return f"{message} {get_message(MSG_LAST_UPDATE, time=when)}"

    def _echo(self, text: str) -> str:
        """Words the person typed, shown back to that person: never replaced by the hidden label, which would tell them that
        their guess is a hidden name. Contact values are masked as for any word. Anything not typed: `_clean`."""
        typed = getattr(self._tls, "typed", "")
        if text and re.search(rf"(?<![^\W_]){re.escape(text)}(?![^\W_])", typed, re.IGNORECASE):
            return self._sensitive.mask_text(text)
        return self._clean(text)

    def _clean(self, text: str) -> str:
        return self._cleaner()(text)

    def _cleaner(self) -> Callable[[str], str]:
        """`_clean` for many words at once: the hidden names are read ONCE (a read per member value made a question on a database
        with thousands of members take minutes)."""
        hidden = self._hidden()
        words = {w.casefold() for name in hidden for w in re.split(r"[\W_]+", str(name)) if w}
        redact = pg.PolicyGate.redactor(hidden)
        return lambda text: self._clean_with(text, words, redact)

    def _member_check(self) -> Callable[[str], bool]:
        """Whether a member value passes `_clean` unchanged. Remembered per value while the hidden names stay the same (the
        verdict depends on nothing about the user), so thousands of values are not judged again for every question."""
        hidden = self._hidden()
        if self._member_verdicts[0] != hidden:
            self._member_verdicts = (hidden, {})
        verdicts = self._member_verdicts[1]
        clean: list[Callable[[str], str]] = []

        def unchanged(value: str) -> bool:
            found = verdicts.get(value)
            if found is None:
                if not clean:
                    clean.append(self._cleaner())
                found = verdicts[value] = clean[0](value) == value
            return found

        return unchanged

    def _clean_with(self, text: str, words: set[str], redact: Callable[[str], str]) -> str:
        """A word or name typed by the user, for a refusal text or the audit log: contact values masked, and the whole text replaced
        by the hidden label when it holds a hidden name or any word of one (over-hiding is accepted)."""
        masked = self._sensitive.mask_text(text)
        if any(part.casefold() in words for part in re.split(r"[\W_]+", masked) if part) or redact(masked) != masked:
            return get_message(_HIDDEN_LABEL)
        return masked

    # ---- entry -------------------------------------------------------------------------------------------------------------

    def _asks_protected(self, question: str, principal_id: str, built: bool = False,
                        named_by: "set[str] | None" = None) -> bool:
        """Whether the question names a protected column (its stored name, its words, a slip of the pen), by a person who may
        see its table. Words that also name something open do not count, unless the protected table stands beside them.
        `built`: the text is a button this server wrote; words in it that are exactly the name of an open column or table
        are that name, never a protected one. Never for typed text."""
        if self._catalogue_for is not None:
            generation = self._store.active_generation()
            self._tls.catalogue = self._catalogue_for(generation) if generation is not None else None
        cat = self._catalogue
        if not cat.protected:
            self._tls.catalogue = None
            return False
        split = lambda name: [w.casefold() for w in gm.words_of(name)]  # noqa: E731
        lang = language.load()
        known = [item for name in vars(lang) if isinstance(getattr(lang, name), tuple)
                 for item in getattr(lang, name) if isinstance(item, str)]
        open_ = [e for e in cat.entries  # an OPENED name is open: "first name of customer" is not the closed employee one
                 if e.role != gm.R_PERSONAL or any(ready for _, ready in e.operations)]
        known += [e.column for e in open_] + [e.name for e in open_]
        known += [t.name.split(".")[-1] for t in cat.model.tables] + [t for m in cat.metrics for t in (m.name, *m.aliases)]
        known = {w for text in (*known, *cat.dimension_values) for w in split(text)}
        said = [w.casefold() for w in re.findall(r"[^\W_]+", question)]
        least = float(self._service.engine_setting("generated_measures", "protected_word_similarity"))
        source = cat.source_id

        def alike(text: str, target: str) -> bool:
            return text == target or (len(target) >= 5 and difflib.SequenceMatcher(None, text, target).ratio() >= least)

        def whole(word: str, target: str) -> bool:  # the whole word: "driven" is no "driver", "dates" no "birth_date"
            return word == target or (len(target) >= 5 and word == target + "s")

        hit = False
        for table, column, everyday in cat.protected:
            named = self._open_name_places(said, open_, cat, principal_id, table=table)
            words = split(column)
            things = set(split(table.split(".")[-1]))
            things |= {w.rstrip("s") for w in things}
            found = False
            for name in (column, *everyday):  # the whole name, as stored or as people say it
                parts = split(name)
                target = "".join(parts)
                for size in {1, len(parts)}:
                    for at in range(len(said) - size + 1):
                        window = said[at:at + size]
                        beside = {w.rstrip("s") for w in said[:at] + said[at + size:]} & things
                        fits_open = set(window) <= known and not beside
                        here = set(range(at, at + size))
                        if here & named:  # the button's own open name, alone or with a small word before or after it
                            fits_open = here <= named or "".join(window) != target and {said[i] for i in here - named} <= known
                        joined = "".join(window)
                        same = alike(joined, target) if len(parts) > 1 else whole(joined, target)
                        found = found or (not fits_open and same)
                        if named_by is not None and not fits_open and same:
                            named_by.update(window)
            # one word of the name ("phone"): only when no open column, table or value fits that word
            single = {word for part in words if len(part) >= 3 for at, word in enumerate(said)
                      if whole(word, part) and word not in known and at not in named}
            found = found or bool(single)
            if found and self._may_see_column(principal_id, table, column, source):
                if cat.member_reader is not None:  # a word that is a value this person may see is that value
                    values = {w for _, value in cat.member_reader(principal_id) for w in split(str(value))}
                    if values & {w for w in said if w not in known} and not {w for w in said if w not in known} - values:
                        continue
                if named_by is None:
                    return True
                hit = True
                named_by.update(single)
        return hit

    def _open_name_places(self, said: list[str], open_: list[Any], cat: Any, principal_id: str,
                          table: str = "") -> set[int]:
        """The places in `said` covered by the exact name of an open column or table this person may see (singular or plural
        of its last word)."""
        closed = {(table.casefold(), column.casefold()) for table, column, _ in cat.protected}
        names: set[tuple[str, ...]] = set()
        for entry in open_:
            if table and entry.table.casefold() != table.casefold():
                continue
            if entry.kind == gm.TABLE:
                seen = self._gate.check(principal_id, mb.table_paths((entry.table,), cat.source_id),
                                        surface=pg.Surface.RESULT_TABLE).allowed
            else:
                seen = (entry.table.casefold(), entry.column.casefold()) not in closed \
                    and self._may_see_column(principal_id, entry.table, entry.column, cat.source_id)
            if not seen:
                continue
            # a table's entry has its own name in place of a column
            for text in (entry.column, entry.name, entry.table.split(".")[-1]):
                parts = tuple(w.casefold() for w in gm.words_of(text))
                if parts:
                    stem = parts[-1].rstrip("s")
                    names |= {parts, ("".join(parts),), (*parts[:-1], stem), (*parts[:-1], f"{stem}s")}
        return {place for parts in names for at in range(len(said) - len(parts) + 1)
                if tuple(said[at:at + len(parts)]) == parts for place in range(at, at + len(parts))}

    def _may_see_column(self, principal_id: str, table: str, column: str, source: str) -> bool:
        """The right to this one column (personal columns are released in result tables only, so that surface is asked).
        Without it the column is a word like any invented one."""
        paths = tuple(f"{path}/{column}" for path in mb.table_paths((table,), source))
        return self._gate.check(principal_id, paths, surface=pg.Surface.RESULT_TABLE).allowed

    def _click_refuses(self, button: str, principal_id: str) -> bool:
        """For a card: whether pressing this button would be refused as protected (`answer` asks this first, of the button's
        text). The catalogue the card is being made from stays in place."""
        held = getattr(self._tls, "catalogue", None)
        try:
            return self._asks_protected(button, principal_id, built=True)
        finally:
            self._tls.catalogue = held

    def no_access(self, principal_id: str) -> Answer | None:
        """A person with no right to any data: one fixed refusal before anything is read, the same for every question."""
        if self._gate.has_any_grant(principal_id):
            return None
        out = Answer(ar.REFUSAL, message_id=MSG_NO_ACCESS, message=get_message(MSG_NO_ACCESS))
        self._record(principal_id, out, _Call())
        return out

    def answer(self, question: str, principal_id: str, *, period: tuple[_dt.date, _dt.date] | None = None,
               filters: tuple[mg.Filter, ...] = (), draft: Draft | None = None, default_period: bool = False,
               conversation_id: str = "", ai: Any = None, without_ai: bool = False, thinking: str | None = None,
               learn: bool = True, generation: int | None = None) -> Answer:
        """`default_period`: the period was chosen by the app, not asked for; the answer says so. `conversation_id`: where the
        questions back of this user are remembered (OWN-28). `ai` (ai-wire): the app's `ai_path.AiRunner`; when it has a ready
        model and the switch is On the AI loop answers on THIS engine, else (and when the loop gives no safe answer) the
        calculated path below answers with one note why. Either way the answer leaves through the same exits and one record.
        `without_ai`: the user chose "Answer without AI". `thinking`: the user's own level (counts only when allowed)."""

        self._tls.call = None
        self._tls.generation = generation
        self._tls.made = self._tls.asked = None
        confirming = self._confirm_way.on()
        closed: set[str] = set()
        if confirming:  # a button of the way with confirmation is the app's own sentence, never typed text
            pressed = self._confirm_answer(question, principal_id, conversation_id, None)
            if pressed is not None:
                return pressed
        if self._asks_protected(question, principal_id, built=self._plan_way.is_button(question, principal_id,
                                                                                       conversation_id),
                                named_by=closed if confirming else None):
            if confirming and ai is not None and not without_ai and self._plan_way.model_leads(ai):
                # the COLUMN the plan uses decides, not a word: the way with confirmation gives the figure or refuses
                self._tls.planner, self._tls.thinking = ai, thinking
                shown = self._confirm_answer(question, principal_id, conversation_id, ai, tuple(closed))
                if shown is not None:
                    return shown
            out = Answer(ar.REFUSAL, message_id=cg.PROTECTED, message=get_message(cg.PROTECTED))
            self._record(principal_id, out, _Call())
            return out
        if not self._dialog_way.on():  # greeting and the like: the app's own reply, also while the AI is getting ready
            friendly = self._dialog_way.friendly(question, principal_id, ai)
            if friendly is not None:
                self._record(principal_id, friendly, _Call())
                return friendly
        # run-ask-plan V2: with the plan maker ready, the model reads the question into a plan for a click (below), not the loop
        planner = ai if ai is not None and not without_ai and self._plan_way.model_leads(ai) else None
        reader = planner  # the way with confirmation reads cards, not the list: it does not wait for the list to be read
        getting_ready = planner is not None and not self._plan_way.ready(principal_id, planner)
        if getting_ready:  # a question never waits for the model to read: this one goes the way with the AI off
            planner = ai = None
        if planner is not None and self._dialog_way.on():  # dialog31: the AI leads; this way is its own
            self._tls.planner, self._tls.thinking = ai, thinking
            return self._dialog_answer(question, principal_id, conversation_id, ai, thinking, learn)
        self._tls.planner = planner
        self._tls.thinking = thinking
        self._tls.code_after = None
        if self._confirm_way.on() and not self._plan_way.is_button(question, principal_id, conversation_id):
            if reader is not None:  # what the app's own reading proves stands at once; the AI's reading is a button
                proven = self._code_proven(question, principal_id, conversation_id, reader, period, filters, draft,
                                           default_period)
                if proven is not None:
                    return proven
            after = self._tls.code_after
            if after:  # where the AI's statement cannot be calculated, the app's own reading may still be offered
                self._tls.instead = lambda: self._offer_reading(question, principal_id, conversation_id, after)
            if reader is not None:  # the AI says nothing: the app's own reading, without asking the AI a second time
                self._tls.silent = lambda: self._offer_reading(question, principal_id, conversation_id, after or "",
                                                               silent=True)
            try:
                shown = self._confirm_answer(question, principal_id, conversation_id, reader)
            finally:
                self._tls.instead = self._tls.silent = None
            if shown is not None:
                return shown
        last = self._plan_way.take_confirmed(principal_id, conversation_id)
        confirmed = self._plan_way.clicked(question, principal_id, conversation_id, learn=learn)  # run-ask-plan: a pressed reading
        if confirmed is None:
            confirmed = self._plan_way.follow(question, principal_id, conversation_id, last)
        self._tls.stale_meaning = ""
        if confirmed is None:
            confirmed = self._plan_way.known(question, principal_id, conversation_id)
        if confirmed is not None:
            if confirming and conversation_id:  # the next words continue this turn, not an older reading of the AI
                self._confirm_way.forget(principal_id, conversation_id)
                self._confirm_way.answered_without((principal_id, conversation_id), self._tls.asked or question)
            return confirmed if without_ai else self._word_calculated(confirmed, ai, self._tls.asked or question)
        vs.QUESTION.set(question)  # run-speed: the member reader looks the words of this question up
        vs.GROUPED.set(())
        vs.CUT.set(())
        self._tls.typed = question
        not_used: list[str] = []  # onecore O4: why the AI did not lead; the note is added AFTER ask back (a note stops ask back)

        def run(asked: str) -> tuple[Answer, _Call]:
            not_used.clear()
            if ai is None or planner is not None:
                return self._once(asked, principal_id, period, filters, draft, default_period)
            why = ai_reasons.WHY_WITHOUT if without_ai else ""
            if not why:
                call = self._tls.call = _Call()
                led, why = ai.try_answer(self, asked, principal_id, conversation_id, call, user_level=thinking)
                if led is not None:
                    shown = self._ai_exits(asked, led)
                    if not shown.message_id or shown.choices:
                        return shown, call
                    why = ai_reasons.WHY_NO_SAFE
            not_used.append(why)
            return self._once(asked, principal_id, period, filters, draft, default_period)

        try:
            try:
                with fa.one_context():  # one question, many formula checks (ask back): the settings files are read once
                    out, call, extra = self._ask_back.respond(question, principal_id, conversation_id, run)
            except Exception as error:
                last = getattr(self._tls, "call", None) or _Call()
                self._record_failure(principal_id, error, last)  # written down, then still raised
                if isinstance(error, QueryTooSlow):
                    return self._worded(Answer(ar.REFUSAL, message_id=MSG_QUERY_TOO_SLOW))
                if isinstance(error, EgressBlockedError) or not self._database_gone():
                    raise
                return self._worded(Answer(ar.REFUSAL, message_id=MSG_DB_UNREACHABLE))
            if not_used and not out.choices:  # the calculated path answered: one line why, once ask back has decided
                out = self._ai_not_used(out, not_used[-1])
            if self._plan_way.applies(out, question, principal_id) or self._plan_way.applies_by_column(out, question, principal_id):  # run-ask-plan: no exact answer - our own reading, for a click
                reading = self._plan_way.offer(question, principal_id, conversation_id, out.message_id)
                if reading is not None and (reading.choices or not out.choices):  # a bare reason never takes buttons away
                    out, extra = reading, {**extra, "plan_shown": bool(reading.choices), "word_reader": out.message_id}
            if not out.choices and not without_ai:
                try:
                    out = self._word_result(out, call, ai, question)
                except Exception as error:
                    self._record_failure(principal_id, error, call or _Call())
                    raise
            if getting_ready:
                out = self._ai_not_used(out, ai_reasons.WHY_GETTING_READY)
            if self._tls.stale_meaning:  # a saved word a Build made unfit is not used, and that is said
                said = get_message("MEAN-NOTE-UNFIT", words=self._clean(self._tls.stale_meaning))
                out = replace(out, note_texts=(*out.note_texts, said))
            led = {"ai_led": True} if out.ai_steps else {}  # ai-wire: which path answered; the thoughts are never recorded
            self._record(principal_id, out, call or _Call(), {**extra, **led})
            if conversation_id and call is not None and call.claims and not out.message_id and not out.choices:
                self._plan_way.answered(question, principal_id, conversation_id, [c.raw_value for c in call.claims])
            return out
        finally:
            self._tls.catalogue = None
            self._tls.typed = ""
            self._tls.planner = None
            self._tls.thinking = None
            self._tls.generation = None

    def _code_proven(self, question: str, principal_id: str, conversation_id: str, ai: Any,
                     period: tuple[_dt.date, _dt.date] | None, filters: tuple[mg.Filter, ...], draft: Draft | None,
                     default_period: bool) -> Answer | None:
        """A number without a click only where the app's own reading of the words, without the AI, gives it exactly. None:
        anything else (no number, a question back, a name not used, a follow-up of an AI reading) goes the way with
        confirmation."""
        key = (principal_id, conversation_id)
        if self._confirm_way.follows(key):
            return None
        vs.QUESTION.set(question)
        vs.GROUPED.set(())
        self._tls.typed = question
        try:
            with fa.one_context():
                out, call, extra = self._ask_back.respond(
                    question, principal_id, conversation_id,
                    lambda asked: self._once(asked, principal_id, period, filters, draft, default_period))
            if out.message_id and (self._plan_way.applies(out, question, principal_id)
                                   or self._plan_way.applies_by_column(out, question, principal_id)):
                self._tls.code_after = out.message_id
            if out.message_id or out.choices or call is None or not call.claims \
                    or self._plan_way.applies(out, question, principal_id) \
                    or self._plan_way.applies_by_column(out, question, principal_id):
                self._ask_back.forget(key)  # the question it may have asked back was never shown
                return None
            out = self._word_result(out, call, ai, question)
        except EgressBlockedError:
            raise
        except Exception as error:  # the way with confirmation still answers; the fault is written down
            self._record_failure(principal_id, error, getattr(self._tls, "call", None) or _Call())
            self._ask_back.forget(key)
            return None
        finally:
            self._tls.catalogue = None
            self._tls.typed = ""
        self._record(principal_id, out, call, extra)
        if conversation_id:
            self._plan_way.answered(question, principal_id, conversation_id, [c.raw_value for c in call.claims])
            self._confirm_way.answered_without(key, question)
        return out

    def _offer_reading(self, question: str, principal_id: str, conversation_id: str, after: str,
                       silent: bool = False) -> Answer | None:
        """The app's own reading of the question as buttons; never a figure without a click. `silent`: the AI gave nothing
        for this question, so it is not asked again."""
        self._tls.catalogue = None
        planner = getattr(self._tls, "planner", None)
        if silent:
            self._tls.planner = None
        try:
            reading = self._plan_way.offer(question, principal_id, conversation_id, after)
        finally:
            self._tls.planner = planner
        if reading is None or not reading.choices:
            return None
        self._confirm_way.forget(principal_id, conversation_id)
        self._record(principal_id, reading, _Call(), {"plan_shown": True, "word_reader": after})
        return reading

    def _dialog_answer(self, question: str, principal_id: str, conversation_id: str, ai: Any,
                       thinking: str | None, learn: bool = True) -> Answer:
        """dialog31: the dialogue way. Today's own reply stands where it needs no model (it records itself); a pressed button
        is calculated by the same path as ever."""
        pinned = getattr(self._tls, "generation", None)

        def code() -> Answer:
            try:
                return self.answer(question, principal_id, conversation_id=conversation_id, without_ai=True, learn=learn,
                                   generation=pinned)
            finally:
                self._tls.generation = pinned  # the pair of the outer question holds for what follows

        try:
            try:
                out, made = self._dialog_way.answer(question, principal_id, conversation_id, ai, code, learn=learn)
            except Exception as error:
                self._record_failure(principal_id, error, _Call())
                if isinstance(error, EgressBlockedError) or not self._database_gone():
                    raise
                return self._worded(Answer(ar.REFUSAL, message_id=MSG_DB_UNREACHABLE))
            if made == "click":
                return self._word_calculated(out, ai, self._tls.asked or question)
            if made == "ai":
                self._record(principal_id, out, _Call(), {"dialog": True, "plan_shown": bool(out.choices)})
            return out
        finally:
            self._tls.catalogue = None
            self._tls.planner = None
            self._tls.thinking = None

    def _confirm_answer(self, question: str, principal_id: str, conversation_id: str, ai: Any,
                        closed: tuple[str, ...] = ()) -> Answer | None:
        """core3: the chat on top of the layer, with confirmation. None: the way below answers."""
        try:
            try:
                out = self._confirm_way.clicked(question, principal_id, conversation_id)
                if out is None and ai is not None:
                    out = self._confirm_way.answer(question, principal_id, conversation_id, ai, closed)
            except Exception as error:
                self._record_failure(principal_id, error, _Call())
                if isinstance(error, EgressBlockedError) or not self._database_gone():
                    raise
                return self._worded(Answer(ar.REFUSAL, message_id=MSG_DB_UNREACHABLE))
            return out
        finally:
            self._tls.catalogue = None

    def _ai_exits(self, question: str, led: Any) -> Answer:
        """ai-wire W2: the loop's answer through the exits of `_once` (latest guard, wording, hidden names now), its own question
        back as ask-back buttons, and the thoughts checked once more against the hidden names in force now (W3)."""
        result = led.result
        out = result.answer
        if result.clarification_choices:
            out = replace(out, choices=tuple(ask_back.Choice(c, c) for c in result.clarification_choices))
        out = self._hidden_now_pass(self._worded(self._latest_guard(question, out)))
        thoughts, left_out = led.thoughts, led.thoughts_left_out
        hidden = self._hidden()
        if thoughts and (km.find_restricted(thoughts, hidden) or self._gate.mask_output(thoughts, hidden_names=hidden) != thoughts):
            thoughts, left_out = "", True
        return replace(out, thoughts=thoughts, ai_steps=int(result.steps), ai_model=led.model,
                       thoughts_note=get_message(ai_reasons.THOUGHTS_LEFT_OUT) if left_out else "")

    @staticmethod
    def _ai_not_used(out: Answer, why: str) -> Answer:
        """ai-wire W1: one line saying the AI was not used and why (no line when the admin switched it off)."""
        kind = ai_reasons.KIND_OF.get(why)
        if kind is None:
            return out
        notes = (*out.answer_notes, AnswerNote(kind, (), why))
        return replace(out, answer_notes=notes, note_texts=note_sentences(notes))

    def _word_result(self, out: Answer, call: _Call | None, ai: Any, question: str = "") -> Answer:
        """A one-number result gets its sentence from code at once; a longer one carries what the app needs to word it later."""
        if ai is None or call is None or out.message_id or not out.text or not call.claims:
            return out
        if any(claim.raw_value is None or claim.raw_value == 0 for claim in call.claims):
            return out
        return self._worded_by(out, lambda: self._wording_input(out, call), ai, question)

    def _worded_by(self, out: Answer, make: Any, ai: Any, question: str) -> Answer:
        try:
            from autorag.engine import ai_path

            def chosen(key: str) -> Any:
                return ai_path.admin_choice(self._service, "words_results" + key)

            if not chosen(""):
                return out
            item = make()
            if item is None:
                return out
            if len(item.rows) < 2 or not item.groups:
                sentence = rw.code_sentence(item)
                return replace(out, worded_text=sentence) if sentence else out
            settings = rw.WordingSettings(
                enabled=True, timeout_ms=int(chosen("_timeout_ms")), max_sentences=int(chosen("_max_sentences")),
                retry_limit=int(chosen("_retry_limit")), fact_limit=int(chosen("_fact_limit")),
                even_ratio=float(chosen("_even_ratio")), wide_ratio=float(chosen("_wide_ratio")),
                opening_words=str(ai_path.setting(self._service, "words_results_opening_words")),
                connecting_words=str(ai_path.setting(self._service, "words_results_connecting_words")))
            return replace(out, wording=(item, settings, question))
        except EgressBlockedError:
            raise
        except Exception:
            return out

    def _wording_input(self, out: Answer, call: _Call) -> rw.ResultInput:
        """Only what the released answer already shows: its figures, names, period and filters."""
        verifier_settings = av.VerifierSettings.from_config(self._config)
        claims = tuple(call.claims)
        rows = tuple({"label": claim.label or claim.metric_id, "value": av._shown(claim, verifier_settings),  # noqa: SLF001
                      "raw_value": claim.raw_value, "unit": claim.unit, "metric": claim.metric_id,
                      "additive": claim.metric_id in call.additive, "summable": claim.metric_id in call.summable,
                      "grouped": self._card_groups(out, claim.label or claim.metric_id)}
                     for claim in claims)
        periods = []
        for span in {claim.period for claim in claims if claim.period is not None}:
            start, end = (_dt.date.fromisoformat(day) for day in span)
            month = av._calendar_month(span)  # noqa: SLF001
            if month:
                periods.append(f"{month.capitalize()} {start.year}")
            if start.month == 1 and start.day == 1 and end == _dt.date(start.year + 1, 1, 1):
                periods.append(str(start.year))
        kinds = {note.kind for note in out.answer_notes}
        line = out.source_lines[0] if out.source_lines else None
        return rw.ResultInput(
            rows=rows, period=line.period if line else "", source=line.source if line else "",
            verifier_settings=verifier_settings, periods=tuple(periods),
            measures=tuple(dict.fromkeys(entry.measure for entry in out.source_lines)),
            filters=tuple(str(value) for _, value in (out.filters or ())), groups=tuple(call.group_by),
            row_limited=out.row_limited, cut="group_rows_limited" in kinds or bool(call.masked), partial=_unfinished(kinds),
            dated=len(call.group_by) == 1 and _by_date(tuple(call.group_by), self._catalogue.model.dimensions,
                                                       self._catalogue.model.tables))

    @staticmethod
    def _card_groups(out: Answer, label: str) -> bool:
        """Does the answer card write this line's figure with thousands separators (ui: an amount, or a breakdown of one figure)."""
        names = {line.measure for line in out.source_lines}
        labels = [m[1] for m in (_CARD_LINE.fullmatch(line) for line in out.text.split("\n")) if m]
        return label in out.amount_labels or (len(names) == 1 and len(labels) > 1 and not names & set(labels))

    def _word_calculated(self, out: Answer, ai: Any, question: str) -> Answer:
        """The words for a calculation of the catalogue (a pressed reading or its follow-up)."""
        made = getattr(self._tls, "made", None)
        if ai is None or made is None or out.message_id or not out.text:
            return out
        return self._worded_by(out, lambda: self._calculated_input(out, *made), ai, question)

    def _calculated_input(self, out: Answer, prepared: cg.Prepared, rows: Sequence[tuple[tuple[str, ...], Any]],
                          cut: bool) -> rw.ResultInput | None:
        """The figures as the card shows them, line by line; the values behind them decide what is true."""
        lines = [_CARD_LINE.fullmatch(line) for line in out.text.split("\n")]
        plan = prepared.plan
        if (plan.operation == gm.SHARE or prepared.edge or prepared.text or len(lines) != len(rows) or not all(lines)
                or any(not _is_number(value) or value == 0 for _, value in rows)):
            return None
        addable = _may_total(prepared.spec.formula, self._connector.dialect, [m.additivity for m in prepared.measures],
                             operation=plan.operation, outer=plan.second, overlap=prepared.overlap)
        keys = {gm.ROWS: "ROWS", gm.DIFFERENT: "DIFFERENT", gm.OP_SUM: "SUM", gm.OP_AVG: "AVG", gm.OP_MIN: "MIN",
                gm.OP_MAX: "MAX", gm.OP_LAST: "LAST"}
        # a two-step figure carries its own full name; any other is named with its operation
        name = prepared.name if plan.per else rw.figure_name(keys.get(prepared.operation, ""), prepared.name)
        data = tuple({"label": line[1] if plan.split else name, "value": line[2], "raw_value": value, "unit": "",
                      "metric": name,
                      "additive": addable, "summable": addable, "grouped": self._card_groups(out, line[1])}
                     for line, (_, value) in zip(lines, rows))
        entries = {e.id: e for e in self.catalogue_now().entries}
        groups = tuple(entries[name].name if name in entries else name for name in plan.split)
        dated = len(plan.split) == 1 and (bool(plan.time_split) or getattr(entries.get(plan.split[0]), "role", "") == gm.R_DATE)
        line = out.source_lines[0] if out.source_lines else None
        return rw.ResultInput(
            rows=data, period=line.period if line else "", source=line.source if line else "",
            verifier_settings=av.VerifierSettings.from_config(self._config),
            periods=(str(plan.year),) if plan.year else (), measures=(name,),
            filters=tuple(value for _, value in prepared.shown_filters), groups=groups, row_limited=out.row_limited,
            cut=cut or bool(plan.top), partial=_unfinished({note.kind for note in out.answer_notes}), dated=dated)

    # ---- a calculation from the catalogue (run-catalog) ----------------------------------------------------------------------

    live: Any = None  # the app's `live_switch.LiveSwitch`; None = the engine reads its own connector only

    def catalogue_now(self) -> Catalogue:
        """The catalogue of the active generation."""
        generation = self._store.active_generation() if self._catalogue_for is not None else None
        return self._catalogue_for(generation) if generation is not None else self._base_catalogue

    def forget_conversation(self, principal_id: str, conversation_id: str) -> None:
        """Nothing said before in this conversation is continued (it used information closed since)."""
        self._plan_way.forget_conversation(principal_id, conversation_id)
        self._confirm_way.forget(principal_id, conversation_id)

    def calculate(self, plan: Mapping[str, Any], principal_id: str,
                  whole: Sequence[tuple[str, str, str, str]] = ()) -> Calculation:
        """One plan {operation, column, filters, split, year, month, top} through the SAME guarded path as a question. What the
        catalogue does not allow is refused with the true reason; a person without the right learns nothing about a column.
        A result of several calculations comes from one state of the data: when an update arrives between two of them the
        whole is calculated once again, and when that one is met too, no number is given. `whole`: the links a joined
        query notation relied on (`sql_notation.Translation.joins`): no number when a row of one lacks its parent now."""
        for _again in (False, True):
            self._tls.states = states = []
            try:
                result = self._calculate_plan(plan, principal_id, whole)
            finally:
                self._tls.states = None
            if self._one_state(states):
                return replace(result, who=())
        self._tls.made = None
        out = Answer(ar.REFUSAL, message_id=MSG_DATA_UPDATED, message=get_message(MSG_DATA_UPDATED))
        self._record(principal_id, out, _Call())
        return Calculation(out)

    def _one_state(self, states: Sequence[tuple[int, Any]]) -> bool:
        """(data generation, time marks) of every part: equal, or apart by learned words only."""
        if len({marks for _, marks in states}) > 1:
            return False
        generations = [generation for generation, _ in states]
        return not generations or self._store.only_words_since(min(generations), max(generations))

    def _whole_links(self, catalogue: Catalogue, whole: Sequence[tuple[str, str, str, str]], principal_id: str) -> None:
        for child, child_column, parent, parent_column in whole:
            link = (child, child_column, parent, parent_column)
            paths = [f"{path}/{column}" for table, columns in ((child, child_column), (parent, parent_column))
                     for column in columns.split(",") for path in mb.table_paths((table,), catalogue.source_id)]
            accepted = any(k.accepted and not k.private
                           and (k.child_table, ",".join(c for c, _ in k.pairs()), k.parent_table,
                                ",".join(p for _, p in k.pairs())) == link
                           for k in (*catalogue.model.links, *catalogue.model.composites))
            if not accepted or not self._gate.check(principal_id, tuple(paths)).allowed:
                raise cg.Refused(cg.UNKNOWN, name=child_column)
            decision = mb.rows_without_parent(*link)
            rows = self._release(self._connector.execute_query(decision.sql(self._connector.dialect)), decision)
            if not rows or next(iter(rows[0].values())) != 0:
                raise cg.Refused(MSG_JOIN_NOT_WHOLE, link=f"{child}.{child_column} -> {parent}.{parent_column}")

    def _calculate_plan(self, plan: Mapping[str, Any], principal_id: str,
                        whole: Sequence[tuple[str, str, str, str]] = ()) -> Calculation:
        try:
            asked = cg.read_plan(plan)
            catalogue = self.catalogue_now()
            self._plan_rights(catalogue, asked, principal_id)
            if catalogue.topic is not None:
                catalogue.topic.refuse_private(asked)
            prepared = cg.prepare(catalogue, asked, operation_words=asked.operation)
            self._whole_links(catalogue, whole, principal_id)
            shapes.proven(self, catalogue, prepared, principal_id)
            if catalogue.topic is not None:
                catalogue.topic.require(prepared, self._ending_today(asked.period()))
            self._tls.asked_for, self._tls.made, self._tls.cut = prepared, None, False
            if asked.operation == gm.SHARE or asked.time_split:  # several calculations, one result
                access = self._ask_back._access(principal_id)  # noqa: SLF001
                self._tls.part_resources = []
                result = self._share(prepared, principal_id) if asked.operation == gm.SHARE \
                    else self._over_time(prepared, principal_id)
                released = self._one_release(result, access, principal_id, tuple(dict.fromkeys(self._tls.part_resources)))
                return self._united(released, catalogue, prepared)
            if prepared.edge:
                return self._edge_day(prepared, principal_id, asked.period())
            out, call = self._calculate_one(prepared, principal_id, asked.period())
            if prepared.text and not prepared.groups and out.message_id is None:
                out = self._both_numbers(out, call.rows, prepared, principal_id, asked.period())
            note = self._date_note(prepared)
            if note is not None and not out.message_id:
                out = _noted(out, note)
            return self._united(self._calculation(out, call.rows), catalogue, prepared)
        except cg.Refused as refused:
            return self._calculation(self._refusal(refused, principal_id), [])

    @staticmethod
    def _united(result: Calculation, catalogue: Catalogue, prepared: cg.Prepared) -> Calculation:
        """The answer with the confirmed unit of its figures; the figures and the text stay as they are."""
        if result.answer.message_id or catalogue.topic is None:
            return result
        unit = shown_units.of_plan(catalogue, prepared)
        return replace(result, answer=replace(result.answer, unit=unit)) if unit else result

    def few_persons(self, column: str, value: str, principal_id: str) -> bool:
        """refuse36: `value` of `column` ("table.column") is held by fewer persons than the calculation shows this person
        (`_enough_persons` with his row rules, tried alone; what cannot be tried counts as too few). Such a value is never
        offered or named unless the person typed it in full. A column without persons: never."""
        if column not in self._crowd_columns():
            return False
        return self._try_persons(column, [{"column": column, "value": value}], [], principal_id).message_id is not None

    def members_for_model(self, members: Sequence[tuple[str, str]], question: str, principal_id: str
                          ) -> tuple[tuple[tuple[str, str], ...], tuple[str, ...]]:
        """refuse37: (the members a model may be given, the values kept from it). The source of every value in a prompt: one
        grouped trial per column of persons through `_enough_persons`, the rule of `few_persons`. A value the person typed
        in full stays: the question holds it."""
        crowd = self._crowd_columns()
        columns = {d.id: f"{d.table}.{d.column}" for d in self.catalogue_now().model.dimensions}
        enough: dict[str, set[str]] = {}
        for dimension in dict.fromkeys(d for d, _ in members):
            column = columns.get(dimension, dimension)
            if column in crowd:
                enough[dimension] = set()
                self._try_persons(column, [], [column], principal_id, found=enough[dimension])
        kept, few = [], []
        for dimension, value in members:
            if dimension not in enough or value in enough[dimension] or language.phrase_spans(question, [value]):
                kept.append((dimension, value))
            else:
                few.append(value)
        return tuple(kept), tuple(dict.fromkeys(few))

    def _crowd_columns(self) -> set[str]:
        """The columns ("table.column") that group and filter persons."""
        catalogue = self.catalogue_now()
        return {f"{d.table}.{d.column}" for d in catalogue.model.dimensions if d.persons} \
            | {f"{t}.{c}" for t, c, _ in catalogue.person_amounts}

    def _try_persons(self, column: str, filters: list[dict[str, str]], split: list[str], principal_id: str,
                     found: "set[str] | None" = None) -> Answer:
        """The count of persons of a column's table, tried on the guarded path: nothing is shown or recorded. `found`: gets
        the groups with enough persons."""
        saved = dict(self._tls.__dict__)  # a question in work is not disturbed by the trial
        marker = vs.QUESTION.set(vs.QUESTION.get())
        self._tls.trial = self._tls.count_persons = True
        self._tls.persons_found = found
        try:
            form = {"operation": gm.ROWS, "column": column.rpartition(".")[0], "filters": filters, "split": split,
                    "year": 0, "month": 0, "top": 0}
            return self.calculate(form, principal_id).answer
        finally:
            vs.QUESTION.reset(marker)
            self._tls.__dict__.clear()
            self._tls.__dict__.update(saved)

    def newest_day(self, plan: Mapping[str, Any], principal_id: str) -> _dt.date | None:
        """The newest day with data of a plan's figure and filters, in any period, through the guarded path."""
        try:
            asked = cg.read_plan({**plan, "year": 0, "month": 0, "split": [], "top": 0})
            catalogue = self.catalogue_now()
            self._plan_rights(catalogue, asked, principal_id)
            prepared = cg.prepare(catalogue, asked, operation_words=asked.operation)
        except cg.Refused:
            return None
        _, call = self._calculate_one(replace(prepared, range_only=True), principal_id, None)
        return call.date_range[1] if call.date_range else None

    def _one_release(self, result: Calculation, access: object, principal_id: str,
                     resources: tuple[str, ...]) -> Calculation:
        """A result of several calculations is released once, as a whole: the same access identity as at the start, and the
        right on everything any part read."""
        if result.answer.message_id:
            return result
        if access == self._ask_back._access(principal_id) and (  # noqa: SLF001
                not resources or self._gate.check(principal_id, resources).allowed):
            return result
        out = Answer(ar.REFUSAL, message_id="PLAN-SAY-CHANGED", message=get_message("PLAN-SAY-CHANGED"))
        self._record(principal_id, out, _Call())
        return Calculation(out)

    def _edge_day(self, prepared: cg.Prepared, principal_id: str,
                  period: tuple[_dt.date, _dt.date] | None) -> Calculation:
        """The first or last day of a date column, days after today included."""
        probe, call = self._calculate_one(replace(prepared, range_only=True), principal_id, period)
        if call.date_range is None:
            return Calculation(probe)
        day = call.date_range[0 if prepared.edge == gm.OP_MIN else 1].isoformat()
        out = replace(probe, text=f"{prepared.name}: {day}", message_id=None, message="")
        return self._calculation(out, [((), day)])

    def _both_numbers(self, out: Answer, rows: Sequence[tuple[tuple[str, ...], Any]], prepared: cg.Prepared, principal_id: str,
                      period: tuple[_dt.date, _dt.date] | None) -> Answer:
        """Counted as the database stores it; values that differ only by capitals or outer blanks are never merged silently."""
        other, folded = self._calculate_one(prepared.folded(), principal_id, period)
        if other.message_id or not rows or not folded.rows or rows[0][1] == folded.rows[0][1]:
            return out
        notes = (*out.answer_notes, AnswerNote("spellings", (("stored", rows[0][1]), ("folded", folded.rows[0][1])),
                                               MSG_SPELLINGS))
        return replace(out, answer_notes=notes, note_texts=note_sentences(notes))

    def _refusal(self, refused: cg.Refused, principal_id: str) -> Answer:
        fields = dict(refused.fields)
        if "reason" in fields:
            fields["reason"] = get_message(fields["reason"], date=fields.get("date", ""))
        out = Answer(ar.REFUSAL, message_id=refused.message_id,
                     message=get_message(refused.message_id, **{
                         # "why" is the app's own sentences about the approved columns of a topic the person may see
                         k: self._sensitive.mask_text(v) if k == "why" else self._clean(v) for k, v in fields.items()}))
        self._record(principal_id, out, _Call())
        return out

    def _plan_rights(self, catalogue: Catalogue, plan: cg.Plan, principal_id: str) -> None:
        """Rights on everything the plan names, before any reason is given: else the reply to a name that does not exist."""
        columns = cg.named_columns(catalogue, plan)
        source = catalogue.source_id
        paths = [path + (f"/{column}" if column else "") for table, column in columns for path in mb.table_paths((table,), source)]
        if not self._gate.check(principal_id, tuple(paths)).allowed:
            raise cg.Refused(cg.UNKNOWN, name=plan.column)

    def _calculation(self, out: Answer, rows: Sequence[tuple[tuple[str, ...], Any]],
                     who: Sequence[_Thing] = ()) -> Calculation:
        if out.message_id:
            return Calculation(out)
        read_at = out.source_lines[0].read_at if out.source_lines else self._wall().replace(microsecond=0).isoformat()
        asked = getattr(self._tls, "asked_for", None)
        if asked is not None:
            self._tls.made = (asked, tuple(rows), self._tls.cut or out.row_limited)
        return Calculation(out, tuple(rows), read_at, tuple(who))

    def _calculate_one(self, prepared: cg.Prepared, principal_id: str,
                 period: tuple[_dt.date, _dt.date] | None) -> tuple[Answer, _Call]:
        """`answer` for a plan: the same generation pin, rights, checks, release and audit record; no words are read."""
        self._tls.call = None
        asked = (*(value for _, value in prepared.filters), *getattr(prepared, "asked", ()))
        vs.QUESTION.set(" ".join(asked))  # the member reader looks the asked values up
        try:
            try:
                out, call = self._once("", principal_id, period, (), None, False, prepared)
            except Exception as error:
                self._record_failure(principal_id, error, getattr(self._tls, "call", None) or _Call())
                if isinstance(error, QueryTooSlow):
                    return self._worded(Answer(ar.REFUSAL, message_id=MSG_QUERY_TOO_SLOW)), _Call()
                if isinstance(error, EgressBlockedError) or not self._database_gone():
                    raise
                return self._worded(Answer(ar.REFUSAL, message_id=MSG_DB_UNREACHABLE)), _Call()
            if prepared.overlap and out.message_id is None:
                notes = (*out.answer_notes, AnswerNote("groups_overlap", (), MSG_GROUPS_OVERLAP))
                out = replace(out, answer_notes=notes, note_texts=note_sentences(notes))
            if prepared.unnamed and out.message_id is None:
                notes = (*out.answer_notes, AnswerNote("only_number", (), "CAT-NOTE-ONLY-NUMBER"))
                out = replace(out, answer_notes=notes, note_texts=note_sentences(notes))
            if prepared.union is not None and out.message_id is None and (remarks := shapes.remarks(self, prepared, principal_id)):
                notes = (*out.answer_notes, *(AnswerNote(kind, values, message) for kind, values, message in remarks))
                out = replace(out, answer_notes=notes, note_texts=note_sentences(notes))
            if prepared.automatic and out.message_id is None:  # the status goes with the number, also into history
                notes = (*out.answer_notes, AnswerNote("found_automatically", (("name", prepared.name),), MSG_FOUND_ALONE))
                out = replace(out, answer_notes=notes, note_texts=note_sentences(notes))
            self._record(principal_id, out, call)
            getattr(self._tls, "part_resources", []).extend(out.resources)
            if call.masked or any(note.kind == "group_rows_limited" for note in out.answer_notes):
                self._tls.cut = True  # a part of a split that is not shown whole: no total over the parts
            return out, call
        finally:
            self._tls.catalogue = None
            self._tls.call = None

    def _each(self, prepared: cg.Prepared, principal_id: str) -> Calculation:
        if prepared.plan.time_split:
            return self._over_time(prepared, principal_id)
        out, call = self._calculate_one(prepared, principal_id, prepared.plan.period())
        note = self._date_note(prepared)
        if note is not None and not out.message_id:
            out = _noted(out, note)
        return self._calculation(out, call.rows, call.who)

    def _date_note(self, prepared: cg.Prepared) -> AnswerNote | None:
        """In a published layer a table may have no date of its own: the answer says that all rows are counted, or whose
        date the asked period was read from."""
        catalogue = self.catalogue_now()
        if getattr(catalogue, "topic", None) is None or not prepared.measures:
            return None
        table = prepared.measures[0].table
        if catalogue.topic.of(table) is not None:
            return None
        used = prepared.dated
        if used is not None and used.date_via:
            if not (prepared.plan.period() or prepared.plan.days):
                return None
            return AnswerNote("date_of", (("table", gm.spoken(used.date_via[1])),), MSG_DATE_OF)
        if prepared.time_column or any(e.table == table and e.role == gm.R_DATE for e in catalogue.entries):
            return None
        return AnswerNote("no_date", (("table", gm.spoken(table)),), MSG_NO_DATE_ALL)

    def _over_time(self, prepared: cg.Prepared, principal_id: str, unit: str = "", place: int = 0,
                   empty: "Callable[[tuple[_dt.date, _dt.date]], Answer | None] | None" = None) -> Calculation:
        """A split by year or month (or `unit` "day", its label at `place`): the first and last day with data, then every period
        on its own through the guarded path (so no guard is passed by). A period without a row is no line; `empty` may say
        that a period without a number is not one without rows."""
        plan = prepared.plan
        probe, call = self._calculate_one(replace(prepared, range_only=True), principal_id, plan.period())
        if call.date_range is None:
            return Calculation(probe)
        first, last, one = *call.date_range, _dt.timedelta(days=1)
        if unit and plan.days:  # the source names the days of its lists, whatever period was asked
            first, last = max(first, plan.days[0]), min(last, plan.days[1] - one)
            if first > last:
                return Calculation(self._worded(Answer(ar.REFUSAL, message_id=MSG_NO_DATA)))
        if unit == "day":
            days = (first + one * n for n in range((last - first).days + 1))
            pieces = [(day.isoformat(), (day, day + one)) for day in days]
        else:
            pieces = cg.parts(first, last, unit or plan.time_split)
        if len(pieces) > int(self._service.engine_setting("generated_measures", "max_time_parts")):
            raise cg.Refused(cg.TOO_MANY)
        found: list[tuple[_Thing, Any]] = []
        last: Answer | None = None
        remarks: list[AnswerNote] = []
        place = place if unit else plan.split.index(plan.time_split)
        for label, period in pieces:
            if plan.days:  # a range may start or end inside a month
                period = (max(period[0], plan.days[0]), min(period[1], plan.days[1]))
            out, call = self._calculate_one(replace(prepared, plan=replace(plan, top=0)), principal_id, period)
            if out.message_id == MSG_NO_DATA:
                why = empty(period) if empty is not None else None
                if why is None:
                    continue
                return Calculation(why)
            if out.message_id:
                return Calculation(out)
            last = out
            mine = [note for note in out.answer_notes if note.kind in _STATE_KINDS]
            remarks += [AnswerNote("state_part", (("part", label), ("text", said)), MSG_STATE_PART)
                        for said in note_sentences(tuple(mine))]
            for thing, (_, value) in zip(call.who, call.rows):
                if prepared.operation in (gm.ROWS, gm.DIFFERENT) and value == 0:
                    continue
                found.append((replace(thing, time=label, place=place), value))
        if last is None:
            return Calculation(self._worded(Answer(ar.REFUSAL, message_id=MSG_NO_DATA)))
        marked = [(labels, value, thing) for labels, (thing, value)
                  in zip(_labels([thing for thing, _ in found]), found)]
        marked = cg_top(marked, plan.top, lambda row: row[1], plan.low)
        rows = [(labels, value) for labels, value, _ in marked]
        if remarks:
            last = replace(last, answer_notes=(*(n for n in last.answer_notes if n.kind not in _STATE_KINDS), *remarks))
        places = _places(prepared.spec.formula, self._connector.dialect, [m.column_type for m in prepared.measures],
                         av.VerifierSettings.from_config(self._config), outer=plan.second)
        return self._calculation(self._combined(last, rows, places), rows, [thing for *_, thing in marked])

    def _share(self, prepared: cg.Prepared, principal_id: str) -> Calculation:
        """Each part as a percentage of the total of the same period: with filters, the total without them (per group of the
        split); without filters, each group's part of the total without the split."""
        plan = prepared.plan
        base = replace(prepared, plan=replace(plan, operation=prepared.operation, top=0))
        self._tls.principal = principal_id
        part = self._each(base, principal_id)
        if part.answer.message_id:
            return part
        split = plan.split if plan.filters else ()
        groups = prepared.groups if plan.filters else ()
        whole = self._each(replace(base, plan=replace(base.plan, filters=(), split=split), filters=(), groups=groups), principal_id)
        if whole.answer.message_id:
            return whole
        totals = {thing.match: value for thing, (_, value) in zip(whole.who, whole.rows)}
        pairs = [(labels, value, totals.get(thing.match if plan.filters else ()))
                 for labels, (thing, (_, value)) in zip(_labels(part.who), zip(part.who, part.rows))]
        if not pairs or not all(_is_number(value) and _is_number(total) for _, value, total in pairs):
            return Calculation(self._worded(Answer(ar.REFUSAL, message_id=MSG_NO_DATA)))
        parts = [av.exact_number(value) for _, value, _ in pairs]
        wholes = [av.exact_number(total) for *_, total in pairs]
        others = self._all_parts(base) if plan.filters else None
        why = av.share_block([*parts, *(others or ())], wholes)
        if why:
            return self._no_share(prepared, part, why, None if split else wholes[0], principal_id)
        rows = [(labels, part_value * 100 / whole_value) for (labels, _, _), part_value, whole_value
                in zip(pairs, parts, wholes)]  # exact: no float on the way
        rows = cg_top(rows, plan.top, lambda row: row[1], plan.low)
        out = self._combined(part.answer, rows, percent=True)
        shown = [Decimal(line.rpartition(" ")[2].removesuffix("%")) for line in out.text.split("\n")]
        if abs(sum(value for _, value in rows) - 100) < _WHOLE_TOLERANCE and sum(shown) != 100:
            out = _noted(out, AnswerNote("share_rounded", (), MSG_SHARE_ROUNDED))
        return self._calculation(out, rows)

    def _all_parts(self, base: cg.Prepared) -> list[Decimal] | None:
        """Every part of the whole a filtered share is taken from (grouped by the filtered columns, no filter), so that a
        negative one outside the filter is seen; None: these columns can not be grouped by."""
        plan = base.plan
        split = tuple(dict.fromkeys((*plan.split, *(column for column, _ in plan.filters))))
        try:
            every = cg.prepare(self.catalogue_now(), replace(plan, filters=(), split=split), operation_words=plan.operation)
            found = self._each(every, self._tls.principal)
        except cg.Refused:
            return None
        if found.answer.message_id:
            return None
        return [av.exact_number(value) for _, value in found.rows if _is_number(value)]

    def _no_share(self, prepared: cg.Prepared, part: Calculation, why: str, total: Decimal | None,
                  principal_id: str) -> Calculation:
        """The plain figures instead of the share, with the true reason and, where there is one total, that total."""
        settings = av.VerifierSettings.from_config(self._config)
        places = _places(prepared.spec.formula, self._connector.dialect, [m.column_type for m in prepared.measures], settings,
                         outer=prepared.operation if prepared.plan.per else "")
        rows = cg_top(list(part.rows), prepared.plan.top, lambda row: row[1], prepared.plan.low)
        out = _noted(self._combined(part.answer, rows, places), AnswerNote(why, (), _NOTE_IDS[why]))
        if total is not None:
            written = av.number_text(total, settings, places, av.list_places([total, *(v for _, v in rows)], settings, places))
            out = _noted(out, AnswerNote("share_total", (("total", written),), MSG_SHARE_TOTAL))
        return self._calculation(out, rows)

    def _combined(self, out: Answer, rows: Sequence[tuple[tuple[str, ...], Any]], places: int | None = None,
                  percent: bool = False) -> Answer:
        """The answer of several calculations: the lines of the rows, with the notes and source of the last one."""
        settings = av.VerifierSettings.from_config(self._config)
        places, sign = (settings.display_percent_decimals, "%") if percent else (places, "")  # the unit of the SHOWN figure
        listed = av.list_places([value for _, value in rows], settings, places)
        written = [(", ".join(labels), av.number_text(value, settings, places, listed) + sign, value) for labels, value in rows]
        text = "\n".join(f"{label}: {shown}" if label else shown for label, shown, _ in written)
        exact = tuple(kept + sign for label, shown, value in written if (kept := _exact(label, shown, value)))
        # "not the whole period you asked for" is about ONE period of the split: said of the whole list it would be false
        notes = tuple(n for n in out.answer_notes if n.kind != "partial_data_range")
        return replace(out, text=text, period=None, data_range=None, handoff=None, answer_notes=notes,
                       note_texts=note_sentences(notes), exact_values=exact, unit="")  # the caller knows the unit

    def _plan_range(self, route: ar.Route, builds: Sequence[tuple[mb.MetricSpec, mb.Built]], principal_id: str,
                    period: tuple[_dt.date, _dt.date] | None, filters: Sequence[mg.Filter], call: _Call) -> None:
        """First and last day up to today of the rows this plan reads (the rows of its certified plan, the row rule included)."""
        days: list[_dt.date] = []
        for _, sources in self._probe_groups(route, builds, principal_id, period, filters):
            if sources is None:
                raise _Stop(Answer(route.kind, message_id=av.MSG_REFUSED))
            for source in sources:
                if source.time is None:
                    raise _Stop(Answer(route.kind, message_id=av.MSG_REFUSED))
                before = exp.LT(this=source.time.copy(), expression=mg._day(self._today_limit()))  # noqa: SLF001
                every_day = call.plan is not None and call.plan.edge  # "the latest due date" may lie ahead
                row, columns = self._probe(source, [("first_day", exp.Min(this=source.time.copy())),
                                                    ("last_day", exp.Max(this=source.time.copy()))],
                                           where=() if every_day else (before,))
                days += [day for day in (_as_day(row.get(column)) for column in columns) if day is not None]
        if not days:
            raise _Stop(Answer(route.kind, message_id=MSG_NO_DATA))
        call.date_range = (min(days), max(days))

    def _layer_days(self, route: ar.Route, builds: Sequence[tuple[mb.MetricSpec, mb.Built]], principal_id: str,
                    period: tuple[_dt.date, _dt.date] | None, filters: Sequence[mg.Filter], call: _Call) -> Any:
        """Over the rows the number reads: (days with a value of every measure, first day, last day, lines without one)."""
        words = dict(getattr(call.plan, "measured", ()))
        for _, sources in self._probe_groups(route, builds, principal_id, period, filters):
            if sources is None:
                raise _Stop(Answer(route.kind, message_id=av.MSG_REFUSED))
            for source in sources:
                if source.time is None:
                    raise _Stop(Answer(route.kind, message_id=av.MSG_REFUSED))
                filled = [exp.Not(this=exp.Is(this=column.copy(), expression=exp.Null()))
                          for ident, column in source.measures if ident in words]
                day = exp.Substring(this=source.time.copy(), start=exp.Literal.number(1), length=exp.Literal.number(10)) \
                    if self._connector.dialect == "sqlite" else exp.Cast(this=source.time.copy(), to=exp.DataType.build("date"))
                valued = day if not filled else exp.Case(ifs=[exp.If(this=exp.and_(*filled), true=day)])
                full = exp.Star() if not filled else exp.Case(ifs=[exp.If(this=exp.and_(*filled), true=exp.Literal.number(1))])
                row, columns = self._probe(source, [
                    ("days", exp.Count(this=exp.Distinct(expressions=[valued]))),
                    ("first_day", exp.Min(this=source.time.copy())), ("last_day", exp.Max(this=source.time.copy())),
                    ("all_rows", exp.Count(this=exp.Star())), ("filled_rows", exp.Count(this=full))],
                    where=(exp.LT(this=source.time.copy(), expression=mg._day(self._today_limit())),))  # noqa: SLF001
                have, first, last, rows, there = (row.get(column) for column in columns)
                if not _count(rows):
                    return None
                return _count(have), _as_day(first), _as_day(last), _count(rows) - _count(there)
        return None

    def _source_days(self, call: _Call, period: tuple[_dt.date, _dt.date] | None) -> Any:
        """The same read from the source: {day: lines}; with `filled` only the lines that have those values."""
        limit = self._today_limit()
        filters, _name = self._live_conditions(call)
        try:
            rows, _, _ = self.live.figures(
                table=self._live_table(call), operation=gm.ROWS, measure="",
                filters=[*filters, *((column, "filled", "") for column in call.plan.filled)], groups=("day",),
                period=None if period is None else (period[0], min(period[1], limit)),
                principal=getattr(call, "principal", ""))
        except LiveRefusal as refused:
            raise _Stop(self._live_refusal(refused.code, str(refused))) from None
        found = {str(labels[0]): int(value) for labels, value in rows
                 if labels[0] is not None and str(labels[0]) < limit.isoformat()}
        return found or None

    def _measure_gaps(self, route: ar.Route, builds: Sequence[tuple[mb.MetricSpec, mb.Built]], principal_id: str,
                      period: tuple[_dt.date, _dt.date] | None, filters: Sequence[mg.Filter],
                      measured: Sequence[tuple[str, str]]) -> None:
        """A month of the asked period that has lines and not one value of a measure (`measured`: measure id, its words) is a
        hole: no number, and the measure and the month are named. A value of 0 is a value; a month without lines is no hole."""
        words = dict(measured)
        for _, sources in self._probe_groups(route, builds, principal_id, period, filters):
            if sources is None:
                raise _Stop(Answer(route.kind, message_id=av.MSG_REFUSED))
            for source in sources:
                mine = [(ident, column) for ident, column in source.measures if ident in words]
                if not mine:
                    continue
                counts = [("all_rows", exp.Count(this=exp.Star())),
                          *(("filled_rows", exp.Count(this=column.copy())) for _, column in mine)]
                known = [] if source.time is None else [  # rows after today are no part of any number
                    exp.LT(this=source.time.copy(), expression=mg._day(self._today_limit()))]  # noqa: SLF001
                row, columns = self._probe(source, counts, where=known)
                if all(_count(row.get(column)) == _count(row.get(columns[0])) for column in columns[1:]):
                    continue  # no value is missing anywhere: the usual case, one query
                pieces: list[tuple[str, tuple[_dt.date, _dt.date] | None]] = [("", period)]
                if source.time is not None:
                    found, ends = self._probe(source, [("first_day", exp.Min(this=source.time.copy())),
                                                       ("last_day", exp.Max(this=source.time.copy()))], where=known)
                    first, last = (_as_day(found.get(column)) for column in ends)
                    if first is not None and last is not None:
                        pieces = cg.parts(first, last, cg.MONTH)
                for label, piece in pieces:
                    where = [] if piece is None or source.time is None else [
                        exp.GTE(this=source.time.copy(), expression=mg._day(piece[0])),  # noqa: SLF001
                        exp.LT(this=source.time.copy(), expression=mg._day(piece[1]))]  # noqa: SLF001
                    row, columns = self._probe(source, counts, where=[*known, *where])
                    if not _count(row.get(columns[0])):
                        continue
                    for (ident, _), column in zip(mine, columns[1:]):
                        if not _count(row.get(column)):
                            raise _Stop(Answer(ar.REFUSAL, message_id="FIG-INCOMPLETE", message=get_message(
                                "FIG-INCOMPLETE", measure=words[ident], period=label or get_message("FIG-ALL"))))

    def _database_gone(self) -> bool:
        """Step C2: asked only after a failure; a probe that itself fails leaves the failure as it is."""
        try:
            return self._connector.database_unreachable() is True
        except Exception:  # noqa: BLE001
            return False

    def _once(self, question: str, principal_id: str, period: tuple[_dt.date, _dt.date] | None,
              filters: tuple[mg.Filter, ...], draft: Draft | None, default_period: bool,
              plan: cg.Prepared | None = None) -> tuple[Answer, _Call]:
        """One full normal answer (not yet written to the audit)."""
        call = self._tls.call = _Call(plan=plan)
        self._egress.ensure_healthy()
        try:
            out = self._on_generation(question, principal_id, period, filters, draft, default_period and period is not None, call)
        except _Stop as stop:
            out = stop.answer
            # T7: the unknown-figure reply carries nothing about what was asked, so a forbidden measure stays unknown
            if out.answer_notes and (call.checked or call.resources):
                # n12 F1: a refusal with notes from the data keeps EVERY checked path (tables and columns), so a right
                # taken away later hides it on every display (history and reload included)
                out = replace(out, resources=tuple(dict.fromkeys([*out.resources, *call.resources, *call.checked])))
            elif not out.resources and call.resources and out.message_id not in (MSG_NOTHING_FOUND, _MSG_ACL_DENIED):  # B1: otherwise a refusal carries them
                out = replace(out, resources=call.resources)
        return self._hidden_now_pass(self._worded(self._latest_guard(question, out))), call

    @staticmethod
    def _latest_guard(question: str, out: Answer) -> Answer:
        """The ONE check, after every path (fresh, cached, model-worded) and before the answer leaves the engine: a question for
        the latest/current value releases no number unless a period the USER asked for was applied."""
        if out.message_id or (out.period is not None and not out.period_default) or not language.load().asks_for_latest(question):
            return out
        if out.filters is None and not any(ch.isdigit() for ch in out.text):  # a text without a number (a definition) stays
            return out
        return Answer(out.kind, message_id=MSG_NO_LATEST, resources=out.resources)

    def _on_generation(self, question: str, principal_id: str, period: tuple[_dt.date, _dt.date] | None,
                       filters: tuple[mg.Filter, ...], draft: Draft | None, default_period: bool, call: _Call) -> Answer:
        """M1 wiring: the answer model of the active generation answers. If the entrypoint pins another generation, the answer
        starts again on the pinned one. One update publishes at most twice (the data, then the columns it offers), so two
        moves are followed (`update.question_tries_during_update`); after that it refuses (nothing is answered from a model of another generation)."""
        if self._catalogue_for is None:
            if call.plan is not None:
                self._tls.catalogue = call.plan.extend(self._base_catalogue)
            return self._answer(question, principal_id, period, filters, draft, default_period, call, None)
        pinned = getattr(self._tls, "generation", None)
        generation = pinned if pinned is not None else self._store.active_generation()
        attempts = 1 if pinned is not None else int(self._service.engine_setting("update", "question_tries_during_update"))
        pin = getattr(self._connector, "pin", None)  # a published layer: its file is the one of this generation
        for _attempt in range(attempts):
            if pin is not None:
                pin(generation)
            self._tls.catalogue = self._catalogue_for(generation) if generation is not None else None
            if call.plan is not None:
                self._tls.catalogue = call.plan.extend(self._catalogue)
            try:
                return self._answer(question, principal_id, period, filters, draft, default_period, call, generation)
            except _Moved as moved:
                generation = moved.generation
                call.left_out, call.members, call.consumed, call.masked, call.resources, call.checked = 0, (), [], [], (), ()
                call.dated = []
        raise _Stop(Answer(ar.REFUSAL, message_id=pg.MSG_CHANGED))

    def _waiting(self, kind: str, question: str, principal_id: str, call: _Call) -> Answer | None:
        """A measure the question names that waits for the admin's confirmation of the source review: MSG-KNW-04 with its name,
        ONLY for a user with rights on every table it depends on (mb.dependencies of the proposed binding). For anybody else None:
        the question goes on exactly like one with an unknown word (the measure is not in the answerable list), so id, text and
        audit record are the same. Exactly ONE rights read for every question, whether a waiting word is in it or not (the same
        work for both replies). The reply carries those tables as its resources (B1)."""
        cat = self._catalogue
        found = [(term, name, tables) for term, name, tables in cat.pending_terms
                 if re.search(rf"(?<![\w-]){re.escape(term)}(?![\w-])", question, re.IGNORECASE)]
        found.sort(key=lambda entry: -len(entry[0]))  # the longest (most exact) waiting word decides
        tables = found[0][2] if found else ()
        stand_in = next((t for _, _, t in cat.pending_terms if t), ()) or (cat.source_id or _STAND_IN,)
        allowed = self._gate.check(principal_id, tables or stand_in).allowed  # always read, even without a waiting word
        if not found or not tables or not allowed:
            return None
        call.resources = tuple(tables)
        shown = language.load().show_words([self._clean(found[0][1])], lambda text: text)
        return Answer(kind, message_id=MSG_UNCONFIRMED, message=get_message(MSG_UNCONFIRMED, subject=shown), resources=tuple(tables))

    def _nothing_found(self, kind: str, question: str, principal_id: str) -> Answer:
        """The refusal never repeats the question, so a forbidden measure cannot be distinguished from an unknown one."""
        visible = self._visible_measure_names(principal_id, question)
        limit = self._service.engine_setting("answer", "suggested_measure_limit")
        shown = ", ".join(visible[:limit])
        suggestions = get_message(MSG_MEASURE_SUGGESTIONS, measures=shown) if shown else ""
        return Answer(kind, message_id=MSG_NOTHING_FOUND, message=get_message(MSG_NOTHING_FOUND, suggestions=suggestions))

    def _visible_measure_names(self, principal_id: str, question: str) -> tuple[str, ...]:
        specs = self._visible_measures(principal_id, question)
        return tuple(map(self._cleaner(), [s.name or s.metric_id for s in specs])) if specs else ()

    def _visible_measures(self, principal_id: str, question: str) -> tuple[mb.MetricSpec, ...]:
        """Names only measures whose planned columns and at least one visible table row pass this principal's current rights."""
        cat = self._catalogue
        visible: list[tuple[int, int, float, int, mb.MetricSpec]] = []
        checked_tables: dict[str, bool] = {}
        question_words = {word.casefold() for word in re.findall(r"[^\W_]+", question)}
        clean: Callable[[str], str] | None = None  # the hidden names are read once for this list
        for position, spec in enumerate(cat.metrics):
            built = mb.build(spec, cat.model, declared=cat.parameters, overrides=cat.parameters, source_id=cat.source_id,
                             row_filter=lambda table: self._gate.row_filter(principal_id, f"{cat.source_id}/{table.replace('.', '/')}"))
            if not built.decision.allowed or not built.resources or not self._gate.check(principal_id, built.resources).allowed:
                continue
            tables = tuple(built.certificate.get("home_facts", ()))
            if not tables:
                continue
            for table in tables:
                if table not in checked_tables:
                    row_filter = self._gate.row_filter(principal_id, f"{cat.source_id}/{table.replace('.', '/')}")
                    checked_tables[table] = False
                    if pg.lets_every_row(row_filter):
                        checked_tables[table] = True
                    elif not pg.lets_no_row(row_filter):
                        decision = mb.visible_rows(cat.model, table, row_filter=row_filter)
                        rows = self._release(self._connector.execute_query(decision.sql(self._connector.dialect)), decision)
                        checked_tables[table] = bool(rows and rows[0].get(mg.VALUE_COLUMN))
            if not all(checked_tables.get(table, False) for table in tables):
                continue
            raw_label = spec.name or spec.metric_id
            clean = clean or self._cleaner()
            label = clean(raw_label)
            if label != raw_label:
                continue
            aliases = (spec.name or spec.metric_id, *spec.aliases)
            overlap = max((len({word.casefold() for word in re.findall(r"[^\W_]+", alias)} & question_words)
                           for alias in aliases), default=0)
            similarity = max((difflib.SequenceMatcher(None, question_word, alias_word.casefold()).ratio()
                              for question_word in question_words
                              for alias in aliases
                              for alias_word in re.findall(r"[^\W_]+", alias)), default=0.0)
            visible.append((spec.rank, -overlap, -similarity, position, spec))
        return tuple(item[4] for item in sorted(visible, key=lambda item: item[:4]))

    def _worded(self, out: Answer) -> Answer:
        if out.message_id == MSG_NO_DATA and any(note.kind == "latest_available_day" for note in out.answer_notes):
            out = replace(out, message=get_message(MSG_TODAY_EMPTY))
        if not out.message and out.message_id in _PLAIN:
            out = replace(out, message=get_message(out.message_id))
        elif not out.message and out.message_id:  # any other catalogue id (e.g. a G5 freshness id): its text when it needs no field
            out = replace(out, message=_fieldless_text(out.message_id))
        if out.answer_notes:
            out = replace(out, note_texts=note_sentences(out.answer_notes))
        if out.filters is not None:
            scope = _scope(out)
            out = replace(out, scope=scope)
        if out.source_lines:
            filters, period = _filters_text(out), _period_text(out)
            said = _plain_filters(out, self._clean)
            lines = tuple(replace(line, filters=filters, period=period, said=said) for line in out.source_lines)
            out = replace(out, source_lines=lines, source_text=_source_text(lines))
        if out.admin_record and _ADMIN_KEY in out.admin_record:
            fields = {k: v for k, v in out.admin_record.items() if k != _ADMIN_KEY}
            out = replace(out, admin_message=_admin_text(out.admin_record[_ADMIN_KEY], fields))
        return out

    # ---- steps -------------------------------------------------------------------------------------------------------------

    def _route(self, question: str, identifiers: Sequence[str]) -> ar.Route:
        cat = self._catalogue
        route = ar.route(question, metrics=cat.metrics, parameters=cat.parameters, identifiers=identifiers, settings=self._router,
                         dimensions=[d.id for d in cat.model.dimensions])
        if route.kind != ar.REFUSAL:
            return route
        record: dict[str, str] = {}
        if route.refused_name is not None:
            record = {_ADMIN_KEY: _ADMIN_PARAMETER, "parameter_name": self._clean(route.refused_name), "pack_id": cat.pack_id,
                      "pack_version": cat.pack_version}
        raise _Stop(Answer(ar.REFUSAL, message_id=route.message_id, admin_record=record))

    def _answer(self, question: str, principal_id: str, period: tuple[_dt.date, _dt.date] | None,
                filters: tuple[mg.Filter, ...], draft: Draft | None, default_period: bool, call: _Call,
                generation: int | None = None) -> Answer:
        self._tls.probe_rows = {}  # n9: probe rows of THIS answer attempt only
        consume_refresh_notice = getattr(self._connector, "consume_refresh_notice", None)
        if callable(consume_refresh_notice):
            consume_refresh_notice()
        call.principal = principal_id
        plan = call.plan
        # a measure that waits for the admin's source review (WO-APP5 2): never routed (it is not in the measure list); told only
        # to a user with rights on its tables. A plan was checked against the catalogue already.
        waiting = self._waiting(ar.REFUSAL, question, principal_id, call) if plan is None else None
        if waiting is not None:
            raise _Stop(waiting)
        if plan is not None:  # the figure and its groups are given: nothing is read from words
            first = ar.Route(_PLAN_ROUTE, metrics=(plan.spec.metric_id,))
        else:
            first = self._route(question, ())  # language and parameter refusals need no read at all
            if self._definition_request(question, first):
                first = self._definition_text_route(question, ())
            else:
                self._shared_name_check(first, question, principal_id)
        second_name = self._unassigned_second_measure(question, first) if plan is None else None
        if second_name:
            cleaned = self._echo(second_name)
            shown = language.load().show_words([cleaned], lambda text: text)
            raise _Stop(Answer(first.kind, message_id=MSG_UNKNOWN_WORD, message=self._unknown_words_message(shown),
                               refused_words=(cleaned,)))
        reader = self._catalogue.member_reader
        call.members = tuple(self._catalogue.members)
        vs.GROUPED.set(self._group_by_in(question)[0])
        vs.CUT.set(())
        if first.metrics:
            self._measure_rights(first, question, principal_id, filters, call=call)  # n9 point 8: before the member read and any query
            listed = call.members
            if reader is not None:  # the members THIS principal may see, read per answer (never shared between users)
                try:
                    listed = tuple(reader(principal_id))
                    call.members = listed
                except mg.MemberListLimitExceeded:
                    raise _Stop(Answer(first.kind, message_id=av.MSG_REFUSED)) from None
            if plan is None:
                period, filters, default_period = self._stated(question, first, period, filters, default_period, call)
                self._which_date(question, first, period, filters, principal_id)
            else:
                call.group_by, filters = plan.groups, self._plan_filters(plan, first, listed)
            if filters or call.group_by:  # n11 K1: the filter and group columns the question names, before any plan
                self._measure_rights(first, question, principal_id, filters, call.group_by, call)
        span = (period[0].isoformat(), period[1].isoformat()) if period else None
        applied = {f.dimension: f.value for f in filters}
        # G5 SEAM: authorize first; the handoff carries the principal, the pinned generation and the cache identity. The key also
        # holds period, filters, today's date (a definition can expire overnight), the mask setting and the hidden-name list (an
        # answer made under other privacy settings is never served).
        hidden_key = hashlib.sha256(json.dumps(sorted(self._hidden()), ensure_ascii=False).encode("utf-8")).hexdigest()
        # M1: the answer model's fingerprint is part of the key, so an answer made on another model is never served
        keyed = json.dumps([plan.key if plan is not None else question, span, applied, default_period, self._today().isoformat(), self._gate.masking(), hidden_key,
                            self._catalogue.model_fingerprint], ensure_ascii=False, sort_keys=True)
        sources, tables = self._plan_scope(first, filters, call)
        if self._scoped_prepare and not sources:
            # seam 2: no data source matches the question. The generic unknown-figure message never reveals authorization state
            # (the coordinator itself would give an empty source list an access refusal).
            raise _Stop(self._nothing_found(first.kind, question, principal_id))
        handoff = self._prepare(keyed, principal_id, sources, tables, first.kind)
        if self._catalogue_for is not None and not self._store.only_words_since(generation, handoff.pin.generation):
            raise _Moved(handoff.pin.generation)
        states = getattr(self._tls, "states", None)
        if states is not None:  # a calculation of several parts: the state each part reads
            states.append((handoff.pin.generation, handoff.source_watermarks))
        with self._store.reader_for(handoff.pin.generation) as reader:
            items = reader.read_items()
        passages, items = self._permitted_passages(items, principal_id, call)
        if plan is not None:
            route, passages, items = first, [], []
        else:
            route = self._route(question, [p.passage_id for p in passages])
            if self._definition_request(question, route):
                route = self._definition_text_route(question, [p.passage_id for p in passages])
        builds = self._plans(route, question, principal_id, period, span, filters, applied, call)
        return self._core(route, question, principal_id, handoff, builds, period, span, filters, applied, default_period, call,
                          passages, items, draft)

    def plannable(self, metric_id: str, principal_id: str) -> bool:
        """onecore O1: whether the core can plan this measure at all (no data read): for the loop's list of measures."""
        cat = self._catalogue
        spec = next((m for m in cat.metrics if m.metric_id == metric_id), None)
        if spec is None:
            return False
        source = cat.source_id
        try:
            self._refuse_unsafe_formula(ar.METRIC, spec)
            built = mb.build(spec, cat.model, declared=cat.parameters, overrides={}, period=None, filters=(),
                             source_id=source, row_filter=lambda table: self._gate.row_filter(principal_id, f"{source}/{table.replace('.', '/')}"))
        except Exception:  # noqa: BLE001 - a refusal or an unplannable measure: not calculable
            return False
        return bool(built.decision.allowed)

    def figures(self, question: str, principal_id: str, handoff: rc.AnswerHandoff, *, metric_ids: Sequence[str],
                period: tuple[_dt.date, _dt.date] | None, filters: Sequence[mg.Filter] = (), group_by: Sequence[str] = (),
                latest: bool = False, members: Sequence[tuple[str, str]] | None = None) -> tuple[Answer, list[av.ClaimRecord]]:
        """onecore O1: the ONLY way the AI loop gets figures. The model chose the plan (measures, period, members per dimension,
        breakdown); `question` is the user's ORIGINAL question, so every guard that reads it (latest, "or", running total, a named
        member the plan leaves out) sees what the user wrote, never only the model's words. Raises `_Stop` with the true reason;
        returns the released answer (its notes and day notice belong to every number) and its claims (one per figure)."""
        call = _Call(loop=True, latest_forced=latest, group_by=tuple(group_by))
        self._tls.probe_rows = {}  # probe rows of THIS core call only (as in `_answer`)
        route = ar.Route(ar.METRIC, metrics=tuple(dict.fromkeys(metric_ids)))
        filters = tuple(filters)
        call.members = tuple(members) if members is not None else tuple(self._catalogue.members)
        call.principal = principal_id
        counted = self._home(route.metrics)
        if filters and counted is not None:
            listed = call.members
            if self._catalogue.member_reader is not None:  # every column the value stands in, not only the caller's list
                marker = vs.QUESTION.set(" ".join((question, *(f.value for f in filters))))
                try:
                    listed = tuple(self._catalogue.member_reader(principal_id))
                except mg.MemberListLimitExceeded:
                    raise _Stop(Answer(route.kind, message_id=av.MSG_REFUSED)) from None
                finally:
                    vs.QUESTION.reset(marker)
            for chosen in filters:
                matched = {dimension for dimension, value in listed
                           if value.strip().casefold() == chosen.value.strip().casefold()}
                if matched and self.places_of(matched, counted)[1] != [chosen.dimension]:
                    raise _Stop(Answer(route.kind, message_id=MSG_VALUE_AMBIGUOUS))
        self._measure_rights(route, question, principal_id, filters, call.group_by, call)
        if len({f.dimension for f in filters}) != len(filters):  # O2: several members of one dimension are not added up here
            raise _Stop(Answer(route.kind, message_id=MSG_SEVERAL_MEMBERS))
        call.today_requested = period is not None and period[0] == self._today() and \
            (period[1] - period[0]).days == 1 and language.load().asks_for_today(question)
        span = (period[0].isoformat(), period[1].isoformat()) if period else None
        applied = {f.dimension: f.value for f in filters}
        builds = self._plans(route, question, principal_id, period, span, filters, applied, call)
        out = self._core(route, question, principal_id, handoff, builds, period, span, filters, applied, False, call, (), (), None)
        return out, list(call.claims)

    def _core(self, route: ar.Route, question: str, principal_id: str, handoff: rc.AnswerHandoff,
              builds: list[tuple[mb.MetricSpec, mb.Built]], period: tuple[_dt.date, _dt.date] | None, span: tuple[str, str] | None,
              filters: tuple[mg.Filter, ...], applied: Mapping[str, str], default_period: bool, call: _Call,
              passages: Sequence[tr.Passage], items: Sequence[Any], draft: Draft | None) -> Answer:
        """onecore O1: THE calculation core. From a complete plan (`builds` of the asked measures, period, filters, groups) to the
        released figures, with ALL guards in their order: rights on every planned column, stale source, running total and latest
        rule (on the user's ORIGINAL question), newest day and stock coverage, rows only up to today, stock by date, partial data,
        row rules, today without rows, empty-input share, partial groups, empty versus 0, the number check, rights again, release.
        The calculated path (`_answer`) and every figure tool of the AI loop (`figures`) come through here; nothing else reads
        figures. The claims of the released answer are kept in `call.claims` for the loop's cells."""
        if builds:  # n9 point 8: every table and column the plans read (group labels too) before any extra query
            planned = tuple(dict.fromkeys(r for _, built in builds for r in built.resources))
            if not planned or not self._gate.check(principal_id, planned).allowed:
                raise _Stop(self._nothing_found(route.kind, question, principal_id))
        if builds and (stale := self._stale(handoff)) is not None:  # before any probe reads the data of a stale source
            raise _Stop(Answer(route.kind, message_id=stale))
        if builds and call.plan is not None and getattr(self._tls, "trial", False):  # run-ask-plan: rights, links and the
            if getattr(self._tls, "count_persons", False):  # `few_persons`: the rule for enough people, and only it
                for _, built in builds:
                    self._enough_persons(built, [{}], [{}], call)
            getattr(self._tls, "trial_resources", []).extend(planned)
            raise _Stop(Answer(route.kind))  # formula passed; no data is read for a reading that is only offered
        # the admin's switch: the figures of this calculation from the source or from the published layer
        call.live = self.live.mode() if self.live is not None and builds and self._catalogue.topic is not None else ""
        live, call.live_filters = call.live == "live", filters
        if live:
            self._live_possible(route, question, principal_id, builds, call)
        if builds and period is None and language.load().asks_for_running_total(question):  # "so far" is not the newest day
            raise _Stop(Answer(route.kind, message_id=MSG_NO_LATEST))
        on_state, over_days = False, ""
        if builds and (held := self._state_of(builds)) is not None and not (call.plan is not None and call.plan.range_only):
            over_days = self._state_reading(call.plan, held, builds)
            if over_days and over_days != "days":
                first, last = self._state_dates(route, builds, principal_id, period)
                if first == last:
                    over_days = ""  # one day of the list: every figure is that day's
                elif over_days == "one":
                    raise _Stop(Answer(route.kind, message_id=MSG_STATE_NEEDS_DAY))
                elif over_days == "lines" and self._state_lines_unclear(call.plan, held):
                    raise _Stop(Answer(route.kind, message_id=MSG_STATE_LINES))
            day = None if over_days else self._state_day(route, builds, principal_id, held, period, filters, call)
            if day is not None:  # one date of the list: states are never added over days
                on_state = True
                period = (day, day + _dt.timedelta(days=1))
                call.latest_day = day.isoformat()
                span = (period[0].isoformat(), period[1].isoformat())
                builds = self._plans(route, question, principal_id, period, span, filters, applied, call)
        if not on_state and builds and period is None and (call.latest_forced or language.load().asks_for_latest(question)):
            groups = self._probe_groups(route, builds, principal_id, None, filters)
            newest = self._newest_day(groups)
            call.probe_notes.extend(newest.notes)
            if newest.status == _NO_ROWS:
                self._no_rows(route, builds, principal_id, None, {})
                raise _Stop(Answer(route.kind, message_id=MSG_NO_DATA, answer_notes=tuple(call.probe_notes)))
            if newest.status != _FOUND or newest.day is None:
                raise _Stop(Answer(route.kind, message_id=av.MSG_REFUSED,
                                   answer_notes=(*call.probe_notes, self._unchecked_note(newest.status))))
            self._stock_coverage(route, groups, newest.day, call)
            period = (newest.day, newest.day + _dt.timedelta(days=1))
            call.latest_day = period[0].isoformat()
            span = (period[0].isoformat(), period[1].isoformat())
            builds = self._plans(route, question, principal_id, period, span, filters, applied, call)
        if call.plan is not None and getattr(call.plan, "day_list", False):  # a confirmed figure: which days have data
            call.days = self._source_days(call, period) if live else \
                self._layer_days(route, builds, principal_id, period, filters, call)
            raise _Stop(Answer(route.kind))
        if call.plan is not None and call.plan.range_only:  # a split by year or month: only the days with data are asked here
            if live and call.plan.edge:
                raise _Stop(self._live_refusal("PLAN_UNSUPPORTED"))
            if live and (call.plan.plan.time_split or getattr(call.plan, "walk", False)):  # the approved lists, not the days the copy happens to hold
                try:
                    first, last = self.live.coverage(self._live_table(call))
                except LiveRefusal as refused:
                    raise _Stop(self._live_refusal(refused.code, str(refused))) from None
                call.date_range = (first, min(last, self._today_limit() - _dt.timedelta(days=1)))
                raise _Stop(Answer(route.kind))
            self._plan_range(route, builds, principal_id, period, filters, call)
            raise _Stop(Answer(route.kind))
        if live:  # the source is asked for the period up to today; the copy's first and last day say nothing about it
            limit = self._today_limit()
            if period is not None and period[0] >= limit:
                raise _Stop(Answer(route.kind, message_id=av.MSG_REFUSED, answer_notes=(
                    AnswerNote("period_in_future", (("start", period[0].isoformat()),), MSG_PERIOD_FUTURE),)))
            call.live_period = None if period is None else (period[0], min(period[1], limit))
        if builds and not live and (measured := getattr(call.plan, "measured", ())):  # a confirmed figure: no total with
            self._measure_gaps(route, builds, principal_id, period, filters, measured)  # a hole in it, said by its name
        if builds and not live and call.latest_day is None:  # n10 point A: every period counts only rows up to today
            bounded = self._up_to_today(route, builds, principal_id, period, filters, call)
            if bounded != period:
                period = bounded
                builds = self._plans(route, question, principal_id, period, span, filters, applied, call)
            window = self._stock_answer_coverage(route, builds, principal_id, period, filters, call)  # n10 point F: every stock answer
            if window is not None and window != period:  # n11 K4: the number reads the stock day(s), as the notes say
                period = window
                builds = self._plans(route, question, principal_id, period, span, filters, applied, call)
        if over_days:  # after the period is cut at today: the remarks count the days the number reads
            self._state_over_days(route, builds, principal_id, held, period, filters, over_days, call)
        found = self._passages(route, question, principal_id, passages, items)
        # the release covers every table the measures depend on (B2), not only the columns the plan reads
        resources = tuple(dict.fromkeys([r for _, built in builds for r in built.resources] + [p.resource for p in found]
                                        + (list(call.resources) if builds else [])))
        if not resources or not self._gate.check(principal_id, resources).allowed:
            raise _Stop(self._nothing_found(route.kind, question, principal_id))
        latest = language.load().asks_for_latest(question) or language.load().asks_for_today(question)
        bypasses = self._config.get("conversation.latest_bypasses_cache")
        if draft is None and not builds:
            hit = pg.cached(self._gate, self._cache, handoff, resources, latest=latest, latest_bypasses=bypasses,
                            current=self._current_identity)
            if hit is not None:
                self._recheck(route, handoff)
                return replace(hit, handoff=handoff) if isinstance(hit, Answer) else hit
        stale = self._stale(handoff)
        if stale is not None:
            raise _Stop(Answer(route.kind, message_id=stale))
        scope: dict[str, Any] = {}
        range_checked = True
        part_notes: tuple[AnswerNote, ...] = ()
        if builds:  # a data answer always states the filters, the period and any row limit the query used
            data_range, range_checked, part_notes = (self._partial_data_range(route, builds, principal_id, period, filters)
                                                     if period is not None and not live else (None, True, ()))
            scope = {"filters": tuple(sorted((k, str(v)) for k, v in applied.items())), "period": span, "period_default": default_period,
                     "row_limited": any(built.row_limited for _, built in builds), "data_range": data_range}
            if any(pg.lets_no_row(rows) for rows in self._row_rules(builds, principal_id).values()):
                raise _Stop(Answer(route.kind, message_id=pg.MSG_DENIED))  # the row rule lets no row through: never a number, not even 0
        if builds and call.today_requested and period is not None:
            state = self._rows_state(self._probe_groups(route, builds, principal_id, period, filters))
            if state == _NOT_CHECKABLE:
                raise _Stop(Answer(route.kind, message_id=av.MSG_REFUSED, answer_notes=(self._unchecked_note(state),), **scope))
            if state == _NO_ROWS:
                self._no_rows(route, builds, principal_id, period, scope)
                newest = self._newest_day(self._probe_groups(route, builds, principal_id, None, filters))
                notes = list(newest.notes)
                if newest.status == _FOUND and newest.day is not None:
                    notes.insert(0, AnswerNote("latest_available_day", (("requested_day", self._today().isoformat()),
                                                                       ("latest_day", newest.day.isoformat())), MSG_LATEST_AVAILABLE))
                raise _Stop(Answer(route.kind, message_id=MSG_NO_DATA, answer_notes=tuple(notes), **scope))
        answer_notes, empty_share = self._empty_ratio_notes(builds, self._probe_groups(route, builds, principal_id, period, filters))
        answer_notes = (*answer_notes, *call.probe_notes)
        columns = {d.id: (d.table, d.column) for d in self._catalogue.model.dimensions}
        for dimension, value in sorted(applied.items()):  # which column a value was looked for in is never left out
            note = self._filter_note(*columns.get(dimension, (dimension.rpartition(".")[0], dimension)), str(value))
            if note not in answer_notes:
                answer_notes = (*answer_notes, note)
        answer_notes = (*answer_notes, *_source_refresh_notes(self._connector))
        all_empty = any(note.kind == "inputs_all_empty" for note in answer_notes)
        answer_notes = tuple(note for note in answer_notes if note.kind != "inputs_all_empty")
        if all_empty:  # n10 point B / n11 K5: every entry of every input empty is no data, never 0
            raise _Stop(Answer(route.kind, message_id=MSG_NO_DATA, answer_notes=answer_notes, **scope))
        # n11 K5: only a division keeps the empty-row refusal (ruling as before); other inputs give the number with their count
        has_empty_rows = any(note.kind == "ratio_empty_rows" and any(value for _, value in note.values if isinstance(value, int))
                             for note in answer_notes)
        if has_empty_rows and (language.load().has_all_scope(question) or empty_share is None or
                               empty_share > float(self._service.engine_setting("answer", "max_empty_value_share"))):
            raise _Stop(Answer(route.kind, message_id=av.MSG_REFUSED, answer_notes=answer_notes, **scope))
        answer_notes = list(answer_notes)
        if not range_checked:
            answer_notes.append(AnswerNote("partial_range_not_checked", (), MSG_RANGE_NOT_CHECKED))
        if scope.get("data_range") is not None:
            answer_notes.append(AnswerNote("partial_data_range", (("start", scope["data_range"][0]),
                                                                  ("end", scope["data_range"][1])), "MSG-SEM-19"))
        answer_notes.extend(part_notes)
        if scope.get("data_range") is not None or part_notes or any("unknown_completeness" in built.decision.notes
                                                                    for _, built in builds):
            answer_notes.append(AnswerNote("completeness_unconfirmed", (("source", self._catalogue.source_id),), "MSG-SEM-22"))
        if answer_notes:
            scope["answer_notes"] = tuple(answer_notes)
        claims = self._claims(builds, span, applied, call)
        answer_notes.extend(_link_answer_notes(builds))
        if call.live:
            answer_notes.append(self._read_note(call))
        call.claims = list(claims)
        if builds and call.group_by and period is not None:
            answer_notes.extend(self._partial_groups(route, builds, principal_id, period, filters, call))
        answer_notes.extend(call.group_notes)
        if answer_notes:
            scope["answer_notes"] = tuple(answer_notes)
        if builds and not live and (not (claims or call.masked or call.dated) or any(c.raw_value is None or c.raw_value == 0 for c in claims)):
            self._rows_visible(route, builds, principal_id, period, scope)
        if builds and (not (claims or call.masked or call.dated) or any(c.raw_value is None for c in claims)):
            # rows are visible for the period but none is left after the question's filter (SUM/AVG give NULL), or a denominator is
            # zero (NULLIF gives NULL): say so, never a blank, a 0 or a guessed number. A COUNT over no row is 0, and that 0 is right.
            kind = _Stop
            if (call.loop and len(builds) == 1 and not call.group_by and "/" in builds[0][0].formula and period is not None
                    and self._rows_state(self._probe_groups(route, builds, principal_id, period, filters)) == _ROWS):
                kind = _NotDefined
            raise kind(Answer(route.kind, message_id=MSG_NO_DATA, **scope))
        # AI loop: a filtered group without a single row is no data, also where a COUNT over it would say 0
        if (call.loop and filters and not call.group_by and period is not None and any(c.raw_value == 0 for c in claims)
                and self._rows_state(self._probe_groups(route, builds, principal_id, period, filters)) == _NO_ROWS):
            raise _Stop(Answer(route.kind, message_id=MSG_NO_DATA, **scope))
        out = replace(self._verified(route, claims, builds, found, draft, call), **scope)
        out = replace(out, resources=resources)
        if builds and call.latest_day is not None and _dt.date.fromisoformat(call.latest_day) < self._today():
            out = replace(out, day_notice=get_message(MSG_OLD_DAY, day=_shown_value(call.latest_day)))
        if builds:
            columns = [d.column for d in self._catalogue.model.dimensions]
            used = tuple(self._rows_used(route, build, principal_id, period, filters, call) for build in builds)
            out = replace(out, source_lines=self._source_lines(builds, used), checked_at=self._catalogue.proof_checked_at,
                          amount_labels=tuple(spec.name or spec.metric_id for spec, _ in builds if is_amount(spec.formula, columns)))
        self._recheck(route, handoff)
        if draft is not None:  # a model-worded answer is never stored
            latest, bypasses = True, True
        # G5 SEAM: masking. Before release, the shared G5 check refuses (MSG-PRV-01) when any hidden or masked column VALUE is in the
        # text, labels, evidence ids, citations or filenames. Wired with the G5 merge (WO-G4-QA-STAMP "after G5 merge").
        released = pg.release(self._gate, self._cache, handoff, resources, out, latest=latest, latest_bypasses=bypasses,
                              cache_response=not builds, current=self._current_identity)
        self._egress.ensure_healthy()
        if released.message_id is not None:
            raise _Stop(Answer(route.kind, message_id=released.message_id))
        return replace(released.response, handoff=handoff) if isinstance(released.response, Answer) else released.response

    # ---- the switch: figures read from the source (engine/live_switch) --------------------------------------------------------

    def _live_refusal(self, code: str, sentence: str = "") -> Answer:
        if code == "NO_DATA":
            return Answer(ar.REFUSAL, message_id=MSG_NO_DATA)
        sentence = sentence or str(live_refusal(code))
        return Answer(ar.REFUSAL, message_id="CAT-REFUSE-LIVE", message=get_message("CAT-REFUSE-LIVE", reason=sentence))

    def _live_possible(self, route: ar.Route, question: str, principal_id: str,
                       builds: Sequence[tuple[mb.MetricSpec, mb.Built]], call: _Call) -> None:
        """What the source statement cannot do exactly gives no figure: never the copy's figure in its place."""
        plan, lang = call.plan, language.load()
        rows = self._row_rules(builds, principal_id)
        columns = {f"{t}.{c}" for t, c in plan.columns} if plan is not None else set()
        if (plan is None or len(builds) != 1 or plan.plan.per or plan.overlap or plan.plan.typed or plan.spec.where
                or getattr(plan, "composite", False)  # the source statement adds up one column only
                or any(built.row_limited for _, built in builds) or not all(pg.lets_every_row(r) for r in rows.values())
                or columns & self._crowd_columns() or lang.asks_for_latest(question) or lang.asks_for_today(question)
                or call.latest_forced or self._state_of(builds) is not None):
            raise _Stop(self._live_refusal("PLAN_UNSUPPORTED"))

    def _live_table(self, call: _Call) -> str:
        assert call.plan is not None
        found = next((table for table, _ in call.plan.columns), "") or str(call.plan.plan.column).partition(".")[0]
        return found.rpartition(".")[2]

    def _live_conditions(self, call: _Call) -> tuple[list[tuple[str, str, Any]], Callable[[str], str]]:
        """The plan's filters by column name, with the value as the source holds it; and the name of an entry."""
        prepared = call.plan
        dims = {d.id: (getattr(d, "table", ""), d.column)
                for d in (*self._catalogue.model.dimensions, *getattr(prepared, "extra", ()))}

        def name(entry: str) -> str:
            return dims[entry][1] if entry in dims else entry.rpartition(".")[2]

        several = {dimension for dimension, _, _ in (*getattr(prepared, "several", ()), *getattr(prepared, "numbers", ()),
                                                     *getattr(prepared, "texts", ()))}
        scales = getattr(getattr(self._catalogue, "topic", None), "scales", {})
        filters: list[tuple[str, str, Any]] = []
        for found in call.live_filters:
            values = [str(value) for value in found.raw_values]  # `number` only says how it is compared, never the value
            if found.number and (places := scales.get(dims.get(found.dimension, ("", "")), 0)):
                # the layer keeps this column in whole parts and the plan says the number so; the source holds the value
                values = [format(Decimal(value).scaleb(-places), "f") for value in values]
            if len(values) == 1:
                filters.append((name(found.dimension), found.op, values[0]))
            elif found.dimension in several and found.op in ("=", "!="):  # a confirmed figure: every value asked
                filters.append((name(found.dimension), "in" if found.op == "=" else "not_in", tuple(values)))
            else:  # several spellings counted as one: only the layer can
                raise _Stop(self._live_refusal("PLAN_UNSUPPORTED"))
        return filters, name

    def _live_rows(self, built: mb.Built, call: _Call) -> list[dict[str, Any]]:
        """The rows of the plan as the statement on the layer would give them, calculated in the source."""
        prepared = call.plan
        assert prepared is not None
        filters, name = AnswerEngine._live_conditions(self, call)
        operation = prepared.operation
        try:
            rows, snapshot, at = self.live.figures(
                table=self._live_table(call), operation=operation,
                measure="" if operation == gm.ROWS else name(prepared.plan.column), filters=filters,
                groups=[name(g) for g in call.group_by], period=call.live_period,
                date_column=name(prepared.plan.date_column) if prepared.plan.date_column else "",
                principal=getattr(call, "principal", ""))
        except LiveRefusal as refused:
            raise _Stop(self._live_refusal(refused.code, str(refused))) from None
        call.live_at, call.live_snapshot = at, snapshot
        columns = built.decision.columns[:len(call.group_by)]
        return [{**dict(zip(columns, labels)), mg.VALUE_COLUMN: value} for labels, value in rows]

    def _read_note(self, call: _Call) -> AnswerNote:
        """Where the figure comes from and of when, said with every figure while the app has the switch."""
        if call.live == "live":
            kind = "read_live" if call.live_snapshot else "read_live_moving"
            return AnswerNote(kind, (("time", self.live.moment(call.live_at)),), _NOTE_IDS[kind])
        kind = "read_layer_only" if call.live == "layer_only" else "read_layer"
        return AnswerNote(kind, (("time", self.live.moment(self._catalogue.read_at or "")),), _NOTE_IDS[kind])

    def _plan_filters(self, plan: cg.Prepared, route: ar.Route,
                      listed: Sequence[tuple[str, str]]) -> tuple[mg.Filter, ...]:
        """The plan's filters with the exact spellings of the data; a value this person can not see is refused by name."""
        out = []
        for dimension, value in plan.filters:
            op = plan.compare.get(dimension, "=")
            if dimension in plan.literal:  # named by its column: true/false or a number, not looked up as a member
                raw, number = plan.literal[dimension]
                spelled = tuple(dict.fromkeys(found for d, found in listed
                                              if d == dimension and found.strip().casefold() == raw.strip().casefold()))
                out.append(mg.Filter(dimension, cg.shown(value, op), spelled or (raw,), number, op))
                continue
            raws = tuple(dict.fromkeys(raw for found, raw in listed
                                       if found == dimension and raw.strip().casefold() == value.strip().casefold()))
            if not raws:
                column = next((d.column for d in self._catalogue.model.dimensions if d.id == dimension), dimension)
                raise _Stop(Answer(route.kind, message_id=cg.VALUE, message=get_message(
                    cg.VALUE, value=self._clean(value), name=self._clean(column))))
            out.append(mg.Filter(dimension, cg.shown(raws[0].strip(), op), raws, op=op))
        # a confirmed figure's typed conditions (engine/figure_execution): several stored values of one column, or a number
        for dimension, op, values in getattr(plan, "several", ()):
            found = []
            for value in values:
                spelled = [raw for name, raw in listed if name == dimension and raw.strip().casefold() == value.strip().casefold()]
                if not spelled and (dimension, value) in getattr(plan, "fixed", ()):
                    spelled = [value]  # a stored total line the layer no longer holds and the source still does
                if not spelled:
                    column = next((d.column for d in self._catalogue.model.dimensions if d.id == dimension), dimension)
                    raise _Stop(Answer(route.kind, message_id=cg.VALUE, message=get_message(
                        cg.VALUE, value=self._clean(value), name=self._clean(column))))
                found += spelled
            said = ", ".join(dict.fromkeys(raw.strip() for raw in found))
            out.append(mg.Filter(dimension, cg.shown(said, op), tuple(dict.fromkeys(found)), op=op))
        for dimension, op, values in getattr(plan, "numbers", ()):
            out.append(mg.Filter(dimension, cg.shown(", ".join(values), op), tuple(values), True, op))
        for dimension, op, values in getattr(plan, "texts", ()):
            out.append(mg.Filter(dimension, cg.shown(", ".join(values), op), tuple(values), False, op))
        return tuple(out)

    def _plan_rows(self, built: mb.Built, raw: Sequence[Mapping[str, Any]], rows: Sequence[Mapping[str, Any]],
                   call: _Call) -> tuple[list[Mapping[str, Any]], list[Mapping[str, Any]]]:
        """The rows of a plan: the top ones when asked (never out of a cut list), kept as (group labels, value)."""
        assert call.plan is not None
        plan, pairs = call.plan.plan, list(zip(raw, rows))
        if call.group_by and self._group_row_count(built) > int(self._service.load().get("sources.max_rows_per_query")):
            raise _Stop(Answer(ar.REFUSAL, message_id=cg.TOO_MANY, message=get_message(cg.TOO_MANY)))
        if plan.top and not plan.time_split and plan.operation != gm.SHARE:
            pairs = cg_top(pairs, plan.top, lambda pair: pair[1].get(mg.VALUE_COLUMN), plan.low)
            if len(pairs) > plan.top:  # equal figures at the last place: said, never one of them shown as the best
                call.group_notes.append(AnswerNote("tie", (("count", len(pairs)), ("top", plan.top)), "CAT-NOTE-TIE"))
        if call.plan.numbered:  # "Store 1": the number that stands for a thing without a name
            named = [dict(after) for _, after in pairs]
            for place, thing in call.plan.numbered:
                column = built.decision.columns[place]
                for row in named:
                    if row.get(column) is not None:
                        row[column] = get_message("CAT-NUMBERED", thing=thing.capitalize(), number=row[column])
            pairs = [(before, row) for (before, _), row in zip(pairs, named)]
        columns = built.decision.columns[:len(call.group_by)]
        keys = [columns[place] for place in call.plan.keyed]
        open_keys = {columns[place] for place in call.plan.open_keys}
        for before, row in pairs:
            numbers = [str(row.get(column)) for column in keys]
            call.who.append(_Thing(
                tuple(str(before.get(column)) for column in columns),
                tuple(_group_label(str(row.get(c))) for c in columns if c not in keys and row.get(c) != ""),
                tuple(n if c in open_keys and n.isdigit() else None for c, n in zip(keys, numbers))))
        if call.plan.keyed:  # the key stands behind the name: shown as a mark only where two rows carry the same name
            names = [column for column in columns if column not in keys]
            alike = collections.Counter(tuple(str(after.get(c)) for c in names) for after in rows)
            seen: collections.Counter = collections.Counter()
            marked = []
            for before, after in pairs:
                said, row = tuple(str(after.get(c)) for c in names), dict(after)
                seen[said] += 1
                for column in keys:  # the key itself only when it is a plain number; else the first, second ... of that name
                    number = str(row.get(column))
                    row[column] = get_message("CAT-SAME-NAME", number=number if column in open_keys and number.isdigit() else seen[said]) \
                        if alike[said] > 1 else ""
                marked.append((before, row))
            pairs = marked
        for _, row in pairs:
            labels = tuple(_group_label(str(row.get(column))) for column in built.decision.columns[:len(call.group_by)]
                           if row.get(column) != "")
            call.rows.append((labels, row.get(mg.VALUE_COLUMN)))
        return [before for before, _ in pairs], [after for _, after in pairs]

    def _rows_used(self, route: ar.Route, build: tuple[mb.MetricSpec, mb.Built], principal_id: str,
                   period: tuple[_dt.date, _dt.date] | None, filters: Sequence[mg.Filter], call: _Call) -> int | None:
        """How many rows the executed calculation read: a count over the same certified rows (period, filters, row rule)."""
        try:
            ((_, sources),) = self._probe_groups(route, [build], principal_id, period, filters, call)
            if not sources:
                return None
            counted: dict[str, int] = {}
            for source in sources:
                select, columns = source.query([("day_rows", exp.Count(this=exp.Star()))])
                counted[select.sql()] = _count(self._probe_rows(select, columns).get(columns[0]))
            return sum(counted.values())
        except Exception:  # the figure stands; the page then says nothing about rows
            return None

    def _source_lines(self, builds: Sequence[tuple[mb.MetricSpec, mb.Built]],
                      used: Sequence[int | None] = ()) -> tuple[SourceLine, ...]:
        """One line per measure; period and filters are filled from the answer's own scope when it is worded."""
        # a published Build answers from its copy: the time that copy was published, never the time of asking
        live_at = getattr(getattr(getattr(self, "_tls", None), "call", None), "live_at", None)
        read_at = (live_at is None and self._catalogue.topic is not None and self._catalogue.read_at
                   or (live_at or self._wall()).replace(microsecond=0).isoformat())
        lines = []
        for index, (spec, built) in enumerate(builds):
            rows = used[index] if index < len(used) else None
            plan = built.decision.plan
            tables = sorted({self._clean(t.name) for t in plan.find_all(exp.Table)}) if plan is not None else []
            source_id = self._catalogue.source_id
            excel_details = _excel_source_details(self._service, source_id, tables)
            if excel_details is not None:
                file_name, sheets, source_read_at = excel_details
                source_name = self._clean(file_name)
                source_tables = tuple(self._clean(sheet) for sheet in sheets) or tuple(tables)
                lines.append(SourceLine(self._clean(spec.name or spec.metric_id), source_name,
                                        source_tables, "", "", source_read_at or read_at, rows))
            else:
                lines.append(SourceLine(self._clean(spec.name or spec.metric_id), source_id,
                                        tuple(tables), "", "", read_at, rows))
        return tuple(lines)

    def _prepare(self, keyed: str, principal_id: str, sources: tuple[str, ...], tables: tuple[str, ...], kind: str) -> rc.AnswerHandoff:
        """Step C: the coordinator authorizes and checks freshness for exactly these sources, never for all of them by default
        (an empty list is refused by the G5 coordinator: nothing is authorized without a named source). Where the coordinator takes
        `resource_ids`, the ACL decides on the measures' tables, not on the whole source. A refusal is an answer with its message
        id, never an exception for the web page."""
        try:
            generation = getattr(self._tls, "generation", None)
            if self._generation_prepare:
                if self._resource_prepare and tables:
                    return self._entry.prepare(keyed, principal_id, source_ids=sources, resource_ids=tables,
                                               generation=generation)  # type: ignore[call-arg]
                if self._scoped_prepare:
                    return self._entry.prepare(keyed, principal_id, source_ids=sources,
                                               generation=generation)  # type: ignore[call-arg]
                return self._entry.prepare(keyed, principal_id, generation=generation)
            if self._resource_prepare and tables:
                return self._entry.prepare(keyed, principal_id, source_ids=sources, resource_ids=tables)  # type: ignore[call-arg]
            if self._scoped_prepare:
                return self._entry.prepare(keyed, principal_id, source_ids=sources)  # type: ignore[call-arg]
            return self._entry.prepare(keyed, principal_id)
        except rc.PrepareRefused as refused:
            raise _Stop(Answer(kind, message_id=refused.message_id)) from None

    def _plan_scope(self, route: ar.Route, filters: Sequence[mg.Filter], call: _Call) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """(sources, table ACL paths) of every table the asked measures depend on (mb.dependencies: measures, saved filter,
        dimensions, the question's filters, connection paths). The catalogue holds one source, so every such table belongs to
        `source_id`. No measure (a text question) or no table: nothing. Dependencies that can not be known: refused."""
        cat = self._catalogue
        if not route.metrics or not cat.source_id:
            return (), ()
        tables: set[str] = set()
        for spec in cat.metrics:
            if spec.metric_id in route.metrics:
                tables |= set(self._dependencies(spec, filters, route.kind))
        if not tables:
            return (), ()
        call.resources = mb.table_paths(tables, cat.source_id)
        return (cat.source_id,), call.resources

    def _dependencies(self, spec: mb.MetricSpec, filters: Sequence[mg.Filter], kind: str,
                      group_by: Sequence[str] = ()) -> tuple[str, ...]:
        """The model tables one measure depends on (THE function, mb.dependencies); unknown = refused, no name."""
        found = mb.dependencies(spec, self._catalogue.model, parameters=self._catalogue.parameters, filters=filters, group_by=group_by)
        if found is None:
            raise _Stop(Answer(kind, message_id=av.MSG_REFUSED))
        return found.tables

    def _definition_request(self, question: str, route: ar.Route) -> bool:
        """A metric named as a definition subject routes to text retrieval, never to a measure query."""
        if not route.metrics:
            return False
        lang = language.load()
        definition_words = lang.alternatives(lang.definition_words)
        metric_aliases = [alias for metric in self._catalogue.metrics if metric.metric_id in route.metrics for alias in metric.aliases]
        definition_subject = any(re.search(rf"\b(?:{definition_words})\b[^?]*\b{re.escape(alias)}\b", question, re.IGNORECASE)
                                 for alias in metric_aliases)
        meaning_question = any(
            re.search(rf"(?<!\w){re.escape(opener)}\b.*\b(?:{lang.alternatives(closers)})\s*\??$", question, re.IGNORECASE)
            for opener, closers in lang.meaning_question_words.items()
        )
        return definition_subject or meaning_question

    def _definition_text_route(self, question: str, identifiers: Sequence[str]) -> ar.Route:
        """Reroute a definition request through the existing text path and retain any passage identifiers."""
        return ar.route(question, metrics=(), parameters=self._catalogue.parameters, identifiers=identifiers, settings=self._router,
                        dimensions=[d.id for d in self._catalogue.model.dimensions])

    def _unassigned_second_measure(self, question: str, route: ar.Route) -> str | None:
        """Name a second metric used as the object of a measure-reference word without another applied role."""
        if len(route.metrics) < 2:
            return None
        second = next((metric for metric in self._catalogue.metrics if metric.metric_id == route.metrics[1]), None)
        if second is None:
            return None
        lang = language.load()
        references = lang.alternatives(lang.measure_reference_words)
        articles = lang.alternatives(lang.article_words)
        return next((alias for alias in second.aliases if re.search(
            rf"(?<![\w-])(?:{references})\s+(?:(?:{articles})\s+)?{re.escape(alias)}(?![\w-])", question, re.IGNORECASE
        )), None)

    # ---- one name, several figures --------------------------------------------------------------------------------------

    def _shared_spans(self, question: str) -> list[tuple[int, int, tuple[mb.MetricSpec, ...]]]:
        """Where the question uses a name that two or more loaded measures carry: (start, end, the carriers). Longest name
        first, like the router, so a longer name of one measure wins over a shared name inside it."""
        carriers: dict[str, list[mb.MetricSpec]] = {}
        for spec in self._catalogue.metrics:
            for name in {n.casefold() for n in (spec.name, *spec.aliases, *spec.shared_aliases) if n}:
                carriers.setdefault(name, []).append(spec)
        taken: list[tuple[int, int]] = []
        found: list[tuple[int, int, tuple[mb.MetricSpec, ...]]] = []
        for name in sorted(carriers, key=lambda n: (-len(n), n)):
            for match in re.finditer(rf"(?<!\w){re.escape(name)}(?!\w)", question, re.IGNORECASE):
                start, end = match.span()
                if any(start < b and a < end for a, b in taken):
                    continue
                taken.append((start, end))
                if len(carriers[name]) > 1:
                    found.append((start, end, tuple(carriers[name])))
        return sorted(found, key=lambda item: item[:2])

    def _rights_paths(self, spec: mb.MetricSpec, principal_id: str) -> tuple[str, ...]:
        """The tables and columns of a measure this user has the right to read; () otherwise. No data is read."""
        cat = self._catalogue
        found = mb.dependencies(spec, cat.model, parameters=cat.parameters)
        paths = tuple(mb.dependency_paths(found, cat.model, cat.source_id)) if found is not None else ()
        return paths if paths and self._gate.check(principal_id, paths).allowed else ()

    def _shared_name_check(self, route: ar.Route, question: str, principal_id: str) -> None:
        """Never a number for one of several figures the user may see under one name (askback3); and when only one of them is
        visible, never the number of yet another figure whose shorter name stands inside it. A document question stays one."""
        if route.kind == ar.TEXT and re.search(rf"\b(?:{'|'.join(map(re.escape, self._router.text_cue_words))})\b",
                                               question, re.IGNORECASE):
            return
        for start, end, specs in self._shared_spans(question):
            visible = [(spec, paths) for spec in specs if (paths := self._rights_paths(spec, principal_id))]
            if len(visible) > 1:
                name = self._echo(question[start:end])
                raise _Stop(Answer(route.kind, message_id=MSG_SHARED_NAME, message=get_message(MSG_SHARED_NAME, name=name),
                                   resources=tuple(dict.fromkeys(p for _, paths in visible for p in paths))))
            if visible and route.metrics and visible[0][0].metric_id not in route.metrics:
                raise _Stop(self._nothing_found(route.kind, question, principal_id))

    # ---- the period and filters a question states --------------------------------------------------------------------------

    def _stated(self, question: str, first: ar.Route, period: tuple[_dt.date, _dt.date] | None, filters: tuple[mg.Filter, ...],
                default_period: bool, call: _Call) -> tuple[tuple[_dt.date, _dt.date] | None, tuple[mg.Filter, ...], bool]:
        """Read the period and the member filters written in the question; a conflict with what the caller passed, two values of one
        dimension, two periods, a parameter stated twice, or an excluded member is refused (never one of them silently). Every part it
        recognises is recorded by position in `call.consumed` for the rest rule."""
        kind = first.kind
        stated = [name for name, _, _ in first.parameter_spans]
        if len(stated) != len(set(stated)):  # "concurrency 1 and concurrency 2": one value would be dropped silently
            raise _Stop(Answer(kind, message_id=av.MSG_REFUSED))
        spans = [(start, end) for _, start, end in first.parameter_spans]
        spans += language.phrase_spans(question, self._phrases(first, call, question), spans)
        # a year inside a listed name ("Team 2026") or a parameter value is no period: those parts are blanked before reading it
        lang = language.load()
        today_spans = language.phrase_spans(question, lang.today_words)
        if len(today_spans) > 1:
            raise _Stop(Answer(kind, message_id=av.MSG_REFUSED))
        call.today_requested = bool(today_spans)
        part = self._part_of_period(language.blank(question, spans))
        if part is not None:  # "the last week of March": never the whole month, and the true reason
            raise _Stop(self._not_understood(kind, part[0]))
        found, period_spans = self._period_in(language.blank(question, spans + today_spans), kind)
        call.read_periods = [(start, end) for start, end in period_spans if self._names_day_or_quarter(question[start:end])]
        spans += period_spans
        spans += today_spans
        spans += av.period_phrase_spans(language.blank(question, spans))  # "last month", "Q3": qualifiers_ok decides on them
        if today_spans:
            today = self._today()
            today_period = (today, today + _dt.timedelta(days=1))
            if (found is not None and found != today_period) or (period is not None and tuple(period) != today_period):
                raise _Stop(Answer(kind, message_id=av.MSG_REFUSED))
            period, default_period = today_period, False
        if found is not None:
            if period is not None and tuple(period) != found:
                raise _Stop(Answer(kind, message_id=av.MSG_REFUSED))
            period, default_period = found, False
        named, member_spans = self._members_in(question, kind, call, first)
        call.group_by, group_spans = self._group_by_in(question, first.metrics)
        call.consumed = spans + member_spans + group_spans
        given = {f.dimension: f for f in filters}
        for dimension, value in named.items():
            if dimension in given and given[dimension].value.strip().casefold() != value.strip().casefold():
                raise _Stop(Answer(kind, message_id=av.MSG_REFUSED))
        merged = dict(given)
        for dimension, value in named.items():
            raw_values = tuple(dict.fromkeys(raw for dim, raw in call.members
                                             if dim == dimension and raw.strip().casefold() == value.strip().casefold()))
            merged[dimension] = mg.Filter(dimension, value, raw_values)
        return period, tuple(merged.values()), default_period

    @staticmethod
    def _names_day_or_quarter(phrase: str) -> bool:
        """A period phrase the qualifier check cannot read itself: a quarter word, or a day written with a month name."""
        lang = language.load()
        quarters = lang.alternatives(word for spellings in lang.quarter_words.values() for word in spellings)
        if re.search(rf"(?<![\w-])(?:{quarters})(?![\w-])", phrase, re.IGNORECASE):
            return True
        return bool(re.search(rf"\b(?:{lang.alternatives(lang.months)})\b", phrase, re.IGNORECASE)
                    and re.search(r"(?<!\d)\d{1,2}(?!\d)", phrase))

    def _home(self, metric_ids: Sequence[str]) -> str | None:
        """The one table whose columns the asked figures read, when the figures were made by the Build; None otherwise."""
        cat = self._catalogue
        measures = {m.id: m.table for m in cat.model.measures}
        tables = {measures.get(name) for spec in cat.metrics if spec.metric_id in metric_ids
                  for name in _IDENTIFIER.findall(spec.formula) if name in measures}
        return next(iter(tables)) if len(tables) == 1 else None

    def _hops(self, home: str) -> dict[str, int]:
        """Tables reachable from `home` over accepted links (many to one), with the number of links."""
        found, edge = {home: 0}, [home]
        while edge:
            table = edge.pop(0)
            for link in self._catalogue.model.links:
                if link.accepted and link.child_table == table and link.parent_table not in found:
                    found[link.parent_table] = found[table] + 1
                    edge.append(link.parent_table)
        return found

    def places_of(self, found: set[str], counted: str) -> tuple[bool, list[str]]:
        """THE rule of a value that stands in columns, for every way to a filter: (they are the counted table's own, the
        columns it may mean). The counted table's own columns win; else every column of a table reachable over accepted
        links, nearest first. One: it is taken and named. Several: the person is asked, never one picked."""
        dims = {d.id: (d.table, d.column) for d in self._catalogue.model.dimensions}
        tables = {i: (dims.get(i) or (i.rpartition(".")[0], ""))[0] for i in found}
        # a column that points at a key says the same as the key: the value stands in one place, the nearer one
        columns = {i: dims.get(i) or (i.rpartition(".")[0], i.rpartition(".")[2]) for i in found}
        repeated = {(k.parent_table, k.parent_column) for k in self._catalogue.model.links
                    if k.accepted and not k.private and k.child_table != k.parent_table
                    and (k.child_table, k.child_column) in columns.values()}
        found = {i for i in found if columns[i] not in repeated}
        own = sorted(i for i in found if tables[i] == counted)
        if own:
            return True, own
        hops = self._hops(counted)
        return False, sorted((i for i in found if tables[i] in hops), key=lambda i: (hops[tables[i]], i))

    def _value_places(self, found: set[str], counted: str, value: str, kind: str, call: _Call) -> set[str]:
        """`places_of` for an answer given at once: one place is filtered (and named when it is not the counted table's);
        anything else is refused here and asked with buttons by the reading (`PlanWay._placed`)."""
        dims = {d.id: (d.table, d.column) for d in self._catalogue.model.dimensions}
        places = {i: dims.get(i) or (i.rpartition(".")[0], i.rpartition(".")[2]) for i in found}
        own, ordered = self.places_of(found, counted)
        if own:
            return set(ordered)
        if len(ordered) == 1:
            table, column = places[ordered[0]]
            if not self._own_closed(counted, {column.casefold()}, call.principal):
                if ordered[0] in dims:
                    call.probe_notes.append(self._filter_note(table, column, value))
                return set(ordered)
        said = ", ".join(self._clean(get_message("PLAN-SAY-OF", column=places[i][1], table=places[i][0]))
                         for i in (ordered or sorted(found)))
        raise _Stop(Answer(kind, message_id=MSG_VALUE_AMBIGUOUS, labels=tuple(ordered or sorted(found)),
                           message=get_message(MSG_VALUE_AMBIGUOUS, value=self._clean(value), places=said)))

    def _filter_note(self, table: str, column: str, value: str) -> AnswerNote:
        """The column a value filter used, said beside the figure in the names of the app."""
        entry = next((e for e in self._catalogue.entries if e.id == f"{table}.{column}"), None)
        name = next((e.name for e in self._catalogue.entries if e.id == table), "") or table
        return AnswerNote("filter_elsewhere", (
            ("column", self._clean(entry.name if entry is not None and entry.name else column)),
            ("table", self._clean(name)), ("value", self._clean(value))), MSG_FILTER_ELSEWHERE)

    def _own_closed(self, counted: str, names: set[str], principal_id: str) -> bool:
        """Whether the counted table has a column of one of these names that was not searched (protected, waiting, or not for
        this person). Nothing is read from it and nothing is said about what it holds."""
        cat = self._catalogue
        if any(table == counted and column.casefold() in names for table, column in cat.closed_columns):
            return True
        return bool(principal_id) and any(
            d.table == counted and d.column.casefold() in names and not self._gate.check(
                principal_id, tuple(p + f"/{d.column}" for p in mb.table_paths((counted,), cat.source_id))).allowed
            for d in cat.model.dimensions)

    def _group_by_in(self, question: str, metric_ids: Sequence[str] = ()) -> tuple[tuple[str, ...], list[tuple[int, int]]]:
        """Recognise one listed dimension after a configured grouping word and return its consumed span."""
        lang = language.load()
        grouping_words = lang.alternatives(lang.grouping_words)
        groups: list[str] = []
        spans: list[tuple[int, int]] = []
        for dimension in self._catalogue.model.dimensions:
            aliases = self._catalogue.dimension_aliases.get(dimension.id, ())
            terms = sorted(set((dimension.id, dimension.id.replace("_", " "), *aliases)), key=lambda term: (-len(term), term))
            for term in terms:
                match = re.search(rf"(?<![\w-])(?:{grouping_words})\s+{re.escape(term)}(?![\w-])", question, re.IGNORECASE)
                if match:
                    if dimension.id not in groups:
                        groups.append(dimension.id)
                        spans.append(match.span())
                    break
        home = self._home(metric_ids) if len(groups) > 1 else None
        if home is not None:  # one name, several columns: the one nearest to the figure's own table, when only one is nearest
            hops = self._hops(home)
            tables = {d.id: d.table for d in self._catalogue.model.dimensions}
            ranked = sorted((hops[tables[g]], g, s) for g, s in zip(groups, spans) if tables[g] in hops)
            if ranked and len({span for _, _, span in ranked}) == 1 and (len(ranked) == 1 or ranked[0][0] < ranked[1][0]):
                return (ranked[0][1],), [ranked[0][2]]
        if len(groups) > 1:
            return (), []
        return tuple(groups), spans

    def _members_in(self, question: str, kind: str, call: _Call, route: ar.Route) -> tuple[dict[str, str], list[tuple[int, int]]]:
        """(dimension -> the member the question names, where each named member stands). A member written as an assignment of its
        own dimension ("team=Tier1") also consumes the "team=" before it."""
        lang = language.load()
        exclusion = lang.alternatives(self._router.exclusion_words)
        article = lang.alternatives(lang.article_words)
        qualifiers = lang.alternatives(lang.qualifier_words)
        asked = set(route.metrics)
        measure_aliases = [alias for metric in self._catalogue.metrics if metric.metric_id in asked for alias in metric.aliases]
        measure_spans = language.phrase_spans(question, measure_aliases)
        dimensions = lang.alternatives(self._dimension_words())
        candidates: dict[tuple[int, int], set[str]] = {}
        lowered = question.lower()
        for dimension, value in call.members:
            if not language.may_stand(value, question, lowered):
                continue
            for match in re.finditer(rf"(?<![\w-]){re.escape(value)}(?![\w-])", question, re.IGNORECASE):
                start, end = match.span()
                if any(start < b and a < end for a, b in measure_spans):
                    continue
                prefix = question[:start]
                explicit = re.search(rf"(?<![\w-])(?:{dimensions})\s+$", prefix, re.IGNORECASE)
                qualified = re.search(rf"(?<![\w-])(?:{qualifiers})\s+(?:(?:{article})\s+)?$", prefix, re.IGNORECASE)
                if match.group(0) != value and not explicit and not qualified:
                    continue
                candidates.setdefault(match.span(), set()).add(dimension)
        layer_dimensions = {d.id: (d.table, d.column) for d in self._catalogue.model.dimensions}
        counted = self._home(route.metrics) if route.metrics else None
        if not route.metrics:  # no figure: a column outside the layer filters nothing and says nothing
            candidates = {span: found & layer_dimensions.keys() for span, found in candidates.items()
                          if found & layer_dimensions.keys()}
        # a value inside a longer value said ("York" in "New York") is that longer value only
        candidates = {(a, b): found for (a, b), found in candidates.items()
                      if not any(c <= a and b <= d and (c, d) != (a, b) for c, d in candidates)}
        if counted:
            for (start, end), found in candidates.items():
                candidates[start, end] = self._value_places(found, counted, question[start:end], kind, call)
        ambiguous = next((found for found in candidates.values() if len(found) > 1), None)
        if ambiguous is not None:
            raise _Stop(Answer(kind, message_id=MSG_BREAKDOWN, labels=tuple(sorted(ambiguous))))
        unlisted = next((dimension for found in candidates.values() for dimension in found if dimension not in layer_dimensions), None)
        if unlisted is not None:
            entry = next((item for item in self._catalogue.entries if item.id == unlisted), None)
            column = self._clean(entry.name if entry is not None and entry.name else unlisted.rsplit(".", 1)[-1])
            if entry is not None and entry.operations and not any(ready for _, ready in entry.operations):
                message_id = "PLAN-SAY-NOT-CONFIRMED"
                raise _Stop(Answer(kind, message_id=message_id,
                                   message=get_message(message_id, word=column[:1].upper() + column[1:])))
            message_id = MSG_VALUE_NOT_IN_LAYER
            raise _Stop(Answer(kind, message_id=message_id, message=get_message(message_id, column=column)))
        taken: list[tuple[int, int]] = []
        per_dimension: dict[str, list[str]] = {}
        canonical_members: dict[tuple[str, str], tuple[str, str]] = {}
        for dimension, raw_value in call.members:
            value = raw_value.strip()
            if value:
                canonical_members.setdefault((dimension, value.casefold()), (dimension, value))
        for dimension, value in sorted(canonical_members.values(), key=lambda pair: (-len(pair[1]), pair)):
            if not language.may_stand(value, question, lowered):
                continue
            for match in re.finditer(rf"(?<![\w-]){re.escape(value)}(?![\w-])", question, re.IGNORECASE):
                start, end = match.span()
                if any(start < b and a < end for a, b in measure_spans):
                    continue
                prefix = question[:start]
                explicit = re.search(rf"(?<![\w-])(?:{dimensions})\s+$", prefix, re.IGNORECASE)
                qualified = re.search(rf"(?<![\w-])(?:{qualifiers})\s+(?:(?:{article})\s+)?$", prefix, re.IGNORECASE)
                if match.group(0) != value and not explicit and not qualified:
                    continue
                if any(start < b and a < end for a, b in taken):
                    continue
                if dimension not in candidates.get(match.span(), ()):
                    continue
                taken.append((start, end))
                assigned = re.search(rf"(?<![\w-]){re.escape(dimension)}\s*=\s*$", question[:start], re.IGNORECASE)
                if assigned:
                    taken.append((assigned.start(), start))
                spoken_dimension = dimension.replace("_", " ")
                applied = explicit or re.search(rf"(?<![\w-]){re.escape(spoken_dimension)}\s+$", question[:start], re.IGNORECASE)
                if applied:
                    taken.append((applied.start(), start))
                if re.search(rf"\b(?:{exclusion})\s+(?:(?:{article})\s+)?$", question[:start], re.IGNORECASE):
                    left = re.findall(rf"(?<![\w-])(?:{exclusion})(?![\w-])", question[:start], re.IGNORECASE)
                    raise _Stop(self._not_understood(kind, left[-1]))  # "excluding Tier1" is not built in G4
                values = per_dimension.setdefault(dimension, [])
                if value not in values:
                    values.append(value)
        if any(len(values) > 1 for values in per_dimension.values()):
            raise _Stop(Answer(kind, message_id=MSG_BREAKDOWN))  # two groups of one dimension: one group at a time
        return {dimension: values[0] for dimension, values in per_dimension.items()}, taken

    def _part_of_period(self, text: str) -> re.Match[str] | None:
        """A part of a month ("last week of March", "end of May"): a wording that is not read yet."""
        lang = language.load()
        parts = lang.alternatives(self._service.engine_setting("answer", "period_part_words"))
        units = lang.alternatives(lang.relative_units)
        return re.search(rf"(?<![\w-])(?:{parts})(?:\s+(?:{parts}|{units}))*\s+(?:{lang.alternatives(lang.describing_words)})\s+"
                         rf"(?:{lang.alternatives(lang.months)})(?![\w-])", text, re.IGNORECASE)

    def _not_understood(self, kind: str, words: str) -> Answer:
        return Answer(kind, message_id=av.MSG_REFUSED, message=get_message(MSG_NOT_UNDERSTOOD, words=self._echo(words)))

    def _which_date(self, question: str, first: ar.Route, period: tuple[_dt.date, _dt.date] | None,
                    filters: Sequence[mg.Filter], principal_id: str) -> None:
        """A state said as what happened in a period, on a table with several dates: never read on one of them silently."""
        if period is None or not filters:
            return
        tables = {d.id: d.table for d in self._catalogue.model.dimensions}
        entries = self._plan_way._listing(self._catalogue, principal_id)  # noqa: SLF001
        for f in filters:
            dates = plan_rules.undated_state(question, str(f.value), tables.get(f.dimension, ""), entries)
            if dates:
                raise _Stop(Answer(first.kind, message_id=MSG_WHICH_DATE, message=get_message(
                    MSG_WHICH_DATE, word=self._echo(str(f.value)), dates=", ".join(dates))))

    def _period_in(self, text: str, kind: str) -> tuple[tuple[_dt.date, _dt.date] | None, list[tuple[int, int]]]:
        """(the period the question states, where it stands). `text` is the question with the parameters and everything the catalogue
        names already blanked by position (`language.blank`), so a year inside a listed name is no period. Read: ISO day(s), a
        year-month ("2026-12"), a month name with or without a year, a bare year. Slash and dot dates are never read (day and month
        order is ambiguous): their digits stay outside the returned spans, where the rest rule refuses them. None when the question
        states no period."""
        lang = language.load()
        refuse = _Stop(Answer(kind, message_id=av.MSG_REFUSED))
        spans: list[tuple[int, int]] = []

        def left(spans_: Sequence[tuple[int, int]]) -> str:
            return language.blank(text, spans_)

        days = []
        for match in _ISO_DAY.finditer(text):
            try:
                year, month, day = match.groups()
                days.append(_dt.date(int(year), int(month), int(day)))
            except ValueError:
                raise refuse from None
            spans.append(match.span())
        year_months = []
        for match in _YEAR_MONTH.finditer(left(spans)):
            year_months.append((int(match.group(1)), int(match.group(2))))
            spans.append(match.span())
        plain = [m for m in lang.months if m not in lang.months_capitalised_only]
        capital = [m.capitalize() for m in lang.months if m in lang.months_capitalised_only]
        month_names = rf"((?i:{lang.alternatives(plain)})|{lang.alternatives(capital)})"
        day_suffix = lang.alternatives(lang.day_ordinal_suffixes)
        named_days: list[_dt.date] = []
        day_spans: list[tuple[int, int]] = []
        month_day = re.compile(rf"\b{month_names}\s+(\d{{1,2}})(?:{day_suffix})?(?!\d)(?:,?\s+(\d{{4}})(?![\d-]))?")
        day_month = re.compile(rf"\b(\d{{1,2}})(?:{day_suffix})?(?!\d)\s+(?:(?:{lang.alternatives(lang.describing_words)})\s+)?{month_names}(?:\s+(\d{{4}})(?![\d-]))?")
        for match, month_first in [(m, True) for m in month_day.finditer(left(spans))] + [(m, False) for m in day_month.finditer(left(spans))]:
            parts = match.groups()
            month_name = parts[0] if month_first else parts[1]
            day_text = parts[1] if month_first else parts[0]
            year_text = parts[2]
            if year_text is None:
                raise _Stop(Answer(kind, message_id=av.MSG_REFUSED, message=get_message(MSG_NO_YEAR, words=self._echo(match.group(0)))))
            try:
                named_days.append(_dt.date(int(year_text), lang.months.index(month_name.casefold()) + 1, int(day_text)))
            except ValueError:
                raise refuse from None
            day_spans.append(match.span())
        spans += day_spans
        quarter_words = {word: int(number) for number, spellings in lang.quarter_words.items() for word in spellings}
        quarter_re = re.compile(rf"(?<![\w-])(?P<quarter>{lang.alternatives(quarter_words)})(?![\w-])"
                                rf"(?:\s+(?:(?:{lang.alternatives(lang.describing_words)})\s+)?(?P<year>\d{{4}})(?![\d-]))?", re.IGNORECASE)
        quarters = list(quarter_re.finditer(left(spans)))
        spans += [match.span() for match in quarters]
        month_re = re.compile(rf"\b{month_names}\b(?:\s+(\d{{4}})(?![\d-]))?")
        months = list(month_re.finditer(left(spans)))
        spans += [match.span() for match in months]
        years = list(_BARE_YEAR.finditer(left(spans)))
        spans += [match.span() for match in years]
        if sum(bool(x) for x in (days or named_days, year_months, quarters, months, years)) > 1 or len([*days, *named_days]) > 2 \
                or len(year_months) > 1 or len(quarters) > 1 or len(months) > 1 or len(years) > 1:
            raise _Stop(Answer(kind, message_id=self._two_periods(text, spans)))
        if named_days:
            spans = sorted(spans)
            ordered_days = list(zip((match.span() for match in _ISO_DAY.finditer(text)), days))
            ordered_days.extend(zip(day_spans, named_days))
            days = [value for _, value in sorted(ordered_days)]
        # fix5 (audit 40, points 1-2): a word may only be consumed when it had an effect. Two days are one range ONLY in the
        # configured forms ("between X and Y", "from X to Y"); "on X and Y", "X or Y", "X, Y" and two equal days in any other form
        # are refused. A range word right before a single day, month or year ("from 2026-12-10", "to December") has its other half
        # missing: refused, never read as the single period.
        if len(days) == 2:
            if not self._range_form(text, spans[0], spans[1]):
                raise _Stop(Answer(kind, message_id=self._two_periods(text, spans)))
        elif any(self._half_range(text, start) for start, _ in spans):
            raise refuse
        try:  # a year outside the calendar ("in 0000", "December 9999", "2026-13") is refused, never a crash
            if days:
                if days[-1] < days[0]:
                    raise refuse
                return (days[0], days[-1] + _dt.timedelta(days=1)), spans
            if year_months:
                return self._month_range(*year_months[0], len(lang.months)), spans
            if quarters:
                quarter = quarter_words[quarters[0].group("quarter").casefold()]
                today = self._today()
                current_quarter = (today.month - 1) // 3 + 1
                year_text = quarters[0].group("year")
                year = int(year_text) if year_text else (today.year if quarter <= current_quarter else today.year - 1)
                start_month = (quarter - 1) * 3 + 1
                start = self._month_range(year, start_month, len(lang.months))[0]
                end = self._month_range(year, start_month + 2, len(lang.months))[1]
                return (start, end), spans
            if months:
                number = lang.months.index(months[0].group(1).casefold()) + 1
                today = self._today()
                year = int(months[0].group(2)) if months[0].group(2) else (today.year if number <= today.month else today.year - 1)
                return self._month_range(year, number, len(lang.months)), spans
            if years:
                year = int(years[0].group(1))
                return (_dt.date(year, 1, 1), _dt.date(year + 1, 1, 1)), spans
        except ValueError:
            raise refuse from None
        return None, spans

    @staticmethod
    def _range_form(text: str, first: tuple[int, int], second: tuple[int, int]) -> bool:
        """The two day spans stand in a configured range form: an opening word (optionally with an article) right before the first,
        and only one of ITS closing words between the two (language file `range_words`)."""
        lang = language.load()
        article = lang.alternatives(lang.article_words)
        for opener, closers in lang.range_words.items():
            opens = re.search(rf"(?<![\w-]){re.escape(opener)}\s+(?:(?:{article})\s+)?$", text[:first[0]], re.IGNORECASE)
            joined = re.fullmatch(rf"\s+(?:{lang.alternatives(closers)})\s+(?:(?:{article})\s+)?", text[first[1]:second[0]], re.IGNORECASE)
            if opens and joined:
                return True
        return False

    @staticmethod
    def _half_range(text: str, start: int) -> bool:
        """An opening or closing range word stands right before the period that starts at `start`: half a range."""
        lang = language.load()
        words = [*lang.range_words, *(word for closers in lang.range_words.values() for word in closers)]
        article = lang.alternatives(lang.article_words)
        return re.search(rf"(?<![\w-])(?:{lang.alternatives(words)})\s+(?:(?:{article})\s+)?$", text[:start], re.IGNORECASE) is not None

    @staticmethod
    def _month_range(year: int, month: int, months_in_year: int) -> tuple[_dt.date, _dt.date]:
        start = _dt.date(year, month, 1)
        return start, (_dt.date(year + 1, 1, 1) if month == months_in_year else _dt.date(year, month + 1, 1))

    # ---- release checks ----------------------------------------------------------------------------------------------------

    def _measure_rights(self, route: ar.Route, question: str, principal_id: str, filters: Sequence[mg.Filter] = (),
                        group_by: Sequence[str] = (), call: _Call | None = None) -> None:
        """n9 point 8: the rights on every table and column the asked measures read, checked BEFORE any query of this answer (the
        member list, the latest day, today, the data range, the empty rows). The plans are built without reading data; a user
        without the right gets the same refusal whether the table is empty or filled, and the same one as for a measure that does
        not exist. n11 K1: the question's filter and group columns are dependencies too (checked again once they are read, before
        the plans); a measure without dependencies gets the reply for an unknown measure, never a message of the planner."""
        cat = self._catalogue
        resources: list[str] = []
        unplannable = False
        for spec in cat.metrics:
            if spec.metric_id not in route.metrics:
                continue
            # n10 point G: every table and column the measure DEPENDS on, read from its checked formula (no plan needed), so a
            # refused plan can not answer before the rights do; without dependencies the planned resources as before
            found = mb.dependencies(spec, cat.model, parameters=cat.parameters, filters=tuple(filters), group_by=tuple(group_by))
            if found is None:
                unplannable = True
                continue
            resources += mb.dependency_paths(found, cat.model, cat.source_id)
        allowed = not resources or self._gate.check(principal_id, tuple(dict.fromkeys(resources))).allowed
        if not allowed and self._service.engine_setting("answer", "missing_right_reason"):
            raise _Stop(Answer(route.kind, message_id=_MSG_ACL_DENIED))  # the true reason, naming nothing
        if unplannable or not allowed:
            raise _Stop(self._nothing_found(route.kind, question, principal_id))
        if call is not None:
            call.checked = tuple(dict.fromkeys([*call.checked, *resources]))

    def _row_rules(self, builds: Sequence[tuple[mb.MetricSpec, mb.Built]], principal_id: str) -> dict[str, Any]:
        """The principal's row rule for every table the measures read (None: the table has no row rule)."""
        source = self._catalogue.source_id
        tables = dict.fromkeys(table for _, built in builds for table in built.certificate.get("home_facts", ()))
        return {table: self._gate.row_filter(principal_id, f"{source}/{table.replace('.', '/')}") for table in tables}

    # ---- probes over the rows of the certified plan (n9) -------------------------------------------------------------------

    def _probe_groups(self, route: ar.Route, builds: Sequence[tuple[mb.MetricSpec, mb.Built]], principal_id: str,
                      period: tuple[_dt.date, _dt.date] | None, filters: Sequence[mg.Filter], call: _Call | None = None
                      ) -> list[tuple[mb.MetricSpec, tuple[mg.ProbeSource, ...] | None]]:
        """Per asked measure: the rows its certified plan reads for this period, these filters and this user's row rule (None: no
        certified plan, so nothing about its rows can be said)."""
        cat = self._catalogue
        source = cat.source_id
        grouping = {"group_by": tuple(call.group_by), "group_members": call.group_members} if call is not None else {}
        return [(spec, mb.probes(spec, cat.model, declared=cat.parameters, overrides=route.parameters, period=period,
                                 filters=tuple(filters), **grouping,
                                 row_filter=lambda table: self._gate.row_filter(principal_id, f"{source}/{table.replace('.', '/')}")))
                for spec, _ in builds]

    def _probe(self, source: mg.ProbeSource, projections: Sequence[tuple[str, exp.Expression]], *,
               where: Sequence[exp.Expression] = (), group: Sequence[exp.Expression] = ()) -> tuple[dict[str, Any], tuple[str, ...]]:
        select, columns = source.query(projections, where=where, group=group)
        return self._probe_rows(select, columns), columns

    def _probe_rows(self, select: exp.Select, columns: Sequence[str]) -> dict[str, Any]:
        """One probe row; the same probe (two measures over the same rows) is read once per answer."""
        decision = mg.probe_decision(select, columns)
        sql = decision.sql(self._connector.dialect)
        memo = getattr(self._tls, "probe_rows", None)
        if memo is not None and sql in memo:
            return dict(memo[sql])
        rows = self._release(self._connector.execute_query(sql), decision)
        row = dict(rows[0]) if rows else {}
        if memo is not None:
            memo[sql] = row
        return dict(row)

    def _rows_state(self, groups: Sequence[tuple[mb.MetricSpec, tuple[mg.ProbeSource, ...] | None]]) -> str:
        """n9 point 6: rows / no rows / can not be checked, over exactly the rows the number reads."""
        if not groups or any(sources is None for _, sources in groups):
            return _NOT_CHECKABLE
        for _, sources in groups:
            for source in sources or ():
                row, columns = self._probe(source, [("day_rows", exp.Count(this=exp.Star()))])
                if _count(row.get(columns[0])):
                    return _ROWS
        return _NO_ROWS

    def _newest_day(self, groups: Sequence[tuple[mb.MetricSpec, tuple[mg.ProbeSource, ...] | None]]) -> _Newest:
        """n9 points 2 and 4: the newest day up to today on which EVERY measure of the asked formulas has a row with a value, under
        the metric's own filter, the question's filters and the user's row rule. Rows dated after today are never used, only
        noted; a day on which not every part has data is unclear (refused). n10 point D: the common day is searched, never taken
        as the minimum of the newest days: each step reads, per block, the newest day up to the candidate of every part; it is found
        when all parts agree. "No common day" only when a part has no value up to the candidate; after the steps of the setting
        answer.common_day_search_steps without an answer it is "could not be checked"."""
        if not groups or any(sources is None for _, sources in groups):
            return _Newest(_NOT_CHECKABLE)
        limit = self._today_limit()
        newest: list[_dt.date] = []
        parts: list[tuple[mg.ProbeSource, list[exp.Expression | None]]] = []
        missing = later = False
        for _, sources in groups:
            for source in sources or ():
                if source.time is None:
                    return _Newest(_NOT_CHECKABLE)
                refs: list[exp.Expression | None] = [ref for _, ref in source.measures] or [None]
                projections: list[tuple[str, exp.Expression]] = []
                for ref in refs:
                    filled = _filled(ref)
                    before = exp.and_(exp.LT(this=source.time.copy(), expression=mg._day(limit)), *filled)
                    after = exp.and_(exp.GTE(this=source.time.copy(), expression=mg._day(limit)), *filled)
                    projections.append(("latest_day", exp.Max(this=exp.If(this=before, true=source.time.copy(), false=exp.Null()))))
                    projections.append(("later_rows", exp.Sum(this=_flag(after))))
                parts.append((source, refs))
                row, columns = self._probe(source, projections)
                for index in range(0, len(columns), 2):
                    day = _as_day(row.get(columns[index]))
                    later = later or _count(row.get(columns[index + 1])) > 0
                    if day is None:
                        missing = True
                    else:
                        newest.append(day)
        notes = ((AnswerNote("rows_after_today", (("today", self._today().isoformat()),), MSG_ROWS_AFTER_TODAY),)
                 if later else ())
        if missing or not newest:
            return _Newest(_NO_ROWS, notes=notes)
        day = min(newest)
        steps = int(self._service.engine_setting("answer", "common_day_search_steps"))
        while any(found != day for found in newest):  # the parts' newest days differ: search the newest day all of them share
            if steps <= 0:
                return _Newest(_NOT_CHECKABLE, notes=notes)
            steps -= 1
            newest = []
            for source, refs in parts:
                assert source.time is not None
                bound = exp.LT(this=source.time.copy(), expression=mg._day(day + _dt.timedelta(days=1)))
                row, columns = self._probe(source, [("common_day", exp.Max(this=exp.If(this=exp.and_(bound, *_filled(ref)),
                                                                                       true=source.time.copy(), false=exp.Null())))
                                                    for ref in refs])
                for column in columns:
                    found = _as_day(row.get(column))
                    if found is None:  # checked: this part has no value on or before the candidate, so no day is common
                        return _Newest(_UNCLEAR, notes=notes)
                    newest.append(found)
            day = min(newest)
        return _Newest(_FOUND, day, notes)

    def _state_of(self, builds: Sequence[tuple[mb.MetricSpec, mb.Built]]) -> tuple[str, tuple[str, ...]] | None:
        """(date column, thing columns) of the list of states these figures read, or None."""
        topic = getattr(self._catalogue, "topic", None)
        if topic is None:
            return None
        for resource in (r for _, built in builds for r in built.resources):
            parts = resource.split("/")
            facts = topic.of(parts[1]) if len(parts) > 1 else None
            if facts is not None and facts.table == parts[1] and facts.state is not None and facts.state[1]:
                return facts.state[0], facts.state[1]
        return None

    def _state_reading(self, plan: cg.Prepared | None, held: tuple[str, tuple[str, ...]],
                       builds: Sequence[tuple[mb.MetricSpec, mb.Built]]) -> str:
        """By the operation the plan holds, how a figure reads the days of a list of states: "" = its last day (a total, the
        last value, things counted or ranked), "days" = the total of every day first, "lines" = lines or days are counted over
        all the days asked, "one" = only clear for one day."""
        if plan is None:  # no plan: a plain total is the one figure whose day is known
            plain = all(isinstance(sqlglot.parse_one(spec.formula, dialect=self._connector.dialect), exp.Sum) for spec, _ in builds)
            return "" if plain else "one"
        if plan.daily:
            return plan.daily
        if plan.per:  # two steps over the things: their average is not one of the clear questions, their highest is a ranking
            return "one" if plan.plan.operation == gm.OP_AVG else ""
        if plan.operation == gm.ROWS or plan.operation == gm.DIFFERENT and any(m.column == held[0] for m in plan.measures):
            return "lines"
        return ""

    def _state_lines_unclear(self, plan: cg.Prepared, held: tuple[str, tuple[str, ...]]) -> bool:
        """"On how many days was it under 10": lines under a limit are days only when the one thing is named."""
        columns = {d.id: d.column for d in self._catalogue.model.dimensions}
        limited = any(d in plan.compare or d in plan.literal and columns.get(d) not in held[1] for d, _ in plan.filters)
        pinned = {columns.get(d) for d, _ in plan.filters if d not in plan.compare} | {columns.get(d) for d in plan.groups}
        topic = getattr(self._catalogue, "topic", None)
        facts = topic.of(plan.measures[0].table) if topic else None
        pinned |= {key for key, name in (facts.named if facts else {}).items() if name in pinned}  # named by its name
        return limited and not set(held[1]) <= pinned

    def _state_dates(self, route: ar.Route, builds: Sequence[tuple[mb.MetricSpec, mb.Built]], principal_id: str,
                     period: tuple[_dt.date, _dt.date] | None) -> tuple[_dt.date | None, _dt.date | None]:
        """The first and last date of the list inside the asked days, up to today, whatever is asked about."""
        limit = self._today_limit()
        firsts, lasts = [], []
        for _, sources in self._probe_groups(route, builds, principal_id, period, []):
            for source in sources or ():
                if source.time is None:
                    continue
                inside = [exp.LT(this=source.time.copy(), expression=mg._day(min(period[1], limit) if period else limit))]
                if period:
                    inside.append(exp.GTE(this=source.time.copy(), expression=mg._day(period[0])))
                row, columns = self._probe(source, [("state_first", exp.Min(this=source.time.copy())),
                                                    ("state_day", exp.Max(this=source.time.copy()))], where=inside)
                firsts.append(_as_day(row.get(columns[0])))
                lasts.append(_as_day(row.get(columns[1])))
        return (min((d for d in firsts if d is not None), default=None),
                max((d for d in lasts if d is not None), default=None))

    def _state_over_days(self, route: ar.Route, builds: Sequence[tuple[mb.MetricSpec, mb.Built]], principal_id: str,
                         held: tuple[str, tuple[str, ...]], period: tuple[_dt.date, _dt.date] | None,
                         filters: Sequence[mg.Filter], how: str, call: _Call) -> None:
        """The remarks of a figure over several days of a list of states: how many days it read, the day of a highest or
        lowest total, and the things that have no line on some of those days (counted, never filled)."""
        limit = self._today_limit()
        for _, sources in self._probe_groups(route, builds, principal_id, period, filters):
            for source in sources or ():
                if not isinstance(source.time, exp.Column):
                    continue
                keys = [exp.column(name, table=source.time.table, quoted=True) for name in held[1]]
                inside = [exp.LT(this=source.time.copy(), expression=mg._day(min(period[1], limit) if period else limit))]
                if period:
                    inside.append(exp.GTE(this=source.time.copy(), expression=mg._day(period[0])))
                inner, (on,) = source.query([("on_date", exp.Max(this=source.time.copy()))], group=[source.time.copy()],
                                            where=[w.copy() for w in inside])
                alias, counted = source.take("days"), source.take("day_count")
                days = _count(self._probe_rows(exp.select(exp.alias_(exp.Count(this=exp.Star()), counted)
                                                          ).from_(inner.subquery(alias)), (counted,)).get(counted))
                if not days:
                    continue
                inner, (have,) = source.query([("days_held", exp.Count(this=exp.Distinct(expressions=[source.time.copy()])))],
                                              group=keys, where=[w.copy() for w in inside])
                alias, counted, lines = source.take("things"), source.take("thing_count"), source.take("thing_days")
                found = self._probe_rows(exp.select(
                    exp.alias_(exp.Count(this=exp.Star()), counted), exp.alias_(exp.Sum(this=exp.column(have, table=alias)), lines)
                ).from_(inner.subquery(alias)), (counted, lines))
                things, missing = _count(found.get(counted)), _count(found.get(counted)) * days - _count(found.get(lines))
                if how == "lines":
                    call.probe_notes.append(AnswerNote("state_counted", (("days", days),), MSG_STATE_COUNTED))
                elif call.plan.plan.operation == gm.OP_AVG:
                    kind, text = ("state_averages", MSG_STATE_AVERAGES) if call.group_by else ("state_average", MSG_STATE_AVERAGE)
                    call.probe_notes.append(AnswerNote(kind, (("days", days),), text))
                else:
                    self._state_extreme(source, inside, days, call)
                if missing > 0:
                    call.probe_notes.append(AnswerNote("state_gaps", (
                        ("missing", missing), ("entities", things), ("days", days)), MSG_STATE_GAPS))
                return

    def _state_extreme(self, source: mg.ProbeSource, inside: Sequence[exp.Expression], days: int, call: _Call) -> None:
        """The day of the highest or lowest daily total: the same rows, totalled per day."""
        highest = call.plan.plan.operation == gm.OP_MAX
        value: exp.Expression = source.measures[0][1].copy()
        for _, ref in source.measures[1:]:
            value = exp.Mul(this=value, expression=ref.copy())
        inner, (day, total) = source.query([("on_date", exp.Max(this=source.time.copy())), ("day_total", exp.Sum(this=value))],
                                           group=[source.time.copy()], where=[w.copy() for w in inside])
        alias, other, first, same = (source.take(name) for name in ("totals", "every_total", "the_day", "same_total"))
        best = exp.select((exp.Max if highest else exp.Min)(this=exp.column(total, table=other))
                          ).from_(inner.copy().subquery(other))
        found = self._probe_rows(exp.select(
            exp.alias_(exp.Min(this=exp.column(day, table=alias)), first), exp.alias_(exp.Count(this=exp.Star()), same)
        ).from_(inner.subquery(alias)).where(exp.EQ(this=exp.column(total, table=alias), expression=best.subquery())), (first, same))
        on = _as_day(found.get(first))
        if on is None:
            return
        kind, text = ("state_highest", MSG_STATE_HIGHEST) if highest else ("state_lowest", MSG_STATE_LOWEST)
        call.probe_notes.append(AnswerNote(kind, (("days", days), ("day", on.isoformat())), text))
        if _count(found.get(same)) > 1:
            call.probe_notes.append(AnswerNote("state_tie", (("count", _count(found.get(same)) - 1),), MSG_STATE_TIE))

    def _state_day(self, route: ar.Route, builds: Sequence[tuple[mb.MetricSpec, mb.Built]], principal_id: str,
                   held: tuple[str, tuple[str, ...]], period: tuple[_dt.date, _dt.date] | None,
                   filters: Sequence[mg.Filter], call: _Call) -> _dt.date | None:
        """The last date of the list (inside the asked days, up to today), whatever is asked about: a thing without a row on it
        is counted and said, never filled from an older day. None: a split by the date itself, or no day to read."""
        date, things = held
        if any(d.id in call.group_by and d.column == date for d in self._catalogue.model.dimensions):
            return None
        _, day = self._state_dates(route, builds, principal_id, period)
        if day is None:
            return None
        call.probe_notes.append(AnswerNote("state_day", (("day", day.isoformat()),), MSG_STATE_DAY))
        start = day - _dt.timedelta(days=int(self._service.engine_setting("answer", "stock_lookback_days")))
        every, kept = builds, filters
        if call.plan is not None and call.plan.compare:
            kept = tuple(f for f in filters if f.dimension not in call.plan.compare)
            every = self._planned(route, "", principal_id, period, kept, call, [spec for spec, _ in builds])
        for _, sources in self._probe_groups(route, every, principal_id, period, kept):
            for source in sources or ():
                if not isinstance(source.time, exp.Column):
                    continue
                keys = [exp.column(name, table=source.time.table, quoted=True) for name in things]
                on_day = exp.and_(*_on_day(source.time, day))
                inner, (now,) = source.query([("on_day", exp.Max(this=_flag(on_day)))], group=keys, where=[
                    exp.GTE(this=source.time.copy(), expression=mg._day(start)),
                    exp.LT(this=source.time.copy(), expression=mg._day(day + _dt.timedelta(days=1)))])
                alias, counted, missed = source.take("things"), source.take("thing_rows"), source.take("missing_rows")
                gone = exp.EQ(this=exp.column(now, table=alias), expression=exp.Literal.number(0))
                found = self._probe_rows(exp.select(exp.alias_(exp.Count(this=exp.Star()), counted),
                                                    exp.alias_(exp.Sum(this=_flag(gone)), missed)
                                                    ).from_(inner.subquery(alias)), (counted, missed))
                missing = _count(found.get(missed))
                if missing:
                    call.probe_notes.append(AnswerNote("stock_entities_missing", (
                        ("missing", missing), ("entities", _count(found.get(counted))), ("day", day.isoformat())),
                        MSG_STOCK_MISSING))
                return day
        return day

    def _stock_coverage(self, route: ar.Route, groups: Sequence[tuple[mb.MetricSpec, tuple[mg.ProbeSource, ...] | None]],
                        day: _dt.date | Mapping[str, _dt.date], call: _Call) -> None:
        """n9 point 3: a stock on its newest day counts only the entities with a row that day (never carried forward: a closed
        account would come back). The entities of the data day before that have no row on the newest day are counted and noted
        ("N of M"); above the empty-value limit no number is given and the day before is offered. Counts only, never names.
        n11 K4: `day` per source table (each source its own stock day) or one day for all; missing items always give the number
        with the note, a refusal only above answer.stock_missing_refuse_share (its own setting); items without a row in the
        lookback days count as ended."""
        limit = float(self._service.engine_setting("answer", "stock_missing_refuse_share"))
        lookback = int(self._service.engine_setting("answer", "stock_lookback_days"))
        for _, sources in groups:
            for source in sources or ():
                if not source.entities or source.time is None:
                    continue
                own = day.get(source.table) if isinstance(day, Mapping) else day
                if own is None:
                    continue
                day_of_source, start = own, own - _dt.timedelta(days=lookback)
                filled = [condition for _, ref in source.measures for condition in _filled(ref)]
                before = exp.and_(exp.LT(this=source.time.copy(), expression=mg._day(day_of_source)), *filled)
                row, columns = self._probe(source, [("previous_day", exp.Max(this=exp.If(this=before, true=source.time.copy(),
                                                                                            false=exp.Null())))])
                previous = _as_day(row.get(columns[0]))
                if previous is None:
                    continue
                # n10 point F: every entity with a row in the `lookback` days before the day shown, not only on the data day before
                on_previous = exp.and_(exp.GTE(this=source.time.copy(), expression=mg._day(start)),
                                       exp.LT(this=source.time.copy(), expression=mg._day(day_of_source)))
                on_day = exp.and_(*_on_day(source.time, day_of_source))
                inner, (was, now) = source.query(
                    [("on_previous", exp.Max(this=_flag(on_previous))), ("on_day", exp.Max(this=_flag(on_day)))],
                    where=[exp.or_(on_previous.copy(), on_day.copy()), *filled], group=source.entities)
                alias = source.take("entity_days")
                was_there = exp.EQ(this=exp.column(was, table=alias), expression=exp.Literal.number(1))
                not_now = exp.EQ(this=exp.column(now, table=alias), expression=exp.Literal.number(0))
                counted, missed = source.take("entity_rows"), source.take("missing_rows")
                outer = exp.select(exp.alias_(exp.Sum(this=_flag(was_there)), counted),
                                   exp.alias_(exp.Sum(this=_flag(exp.and_(was_there.copy(), not_now))), missed)
                                   ).from_(inner.subquery(alias))
                found = self._probe_rows(outer, (counted, missed))
                entities, missing = _count(found.get(counted)), _count(found.get(missed))
                if not missing or not entities:
                    continue
                call.probe_notes.append(AnswerNote("stock_entities_missing", (("missing", missing), ("entities", entities),
                                                                             ("day", day_of_source.isoformat())), MSG_STOCK_MISSING))
                if missing / entities > limit:
                    offer = AnswerNote("ask_previous_day", (("day", previous.isoformat()),), MSG_ASK_PREVIOUS_DAY)
                    raise _Stop(Answer(route.kind, message_id=av.MSG_REFUSED, answer_notes=(*call.probe_notes, offer)))

    def _today_limit(self) -> _dt.date:
        """THE one boundary of every answer (n10 point A): rows dated after today never count, for "latest" and for every named,
        default or open period; the first day after today, as the end of a half-open period."""
        return self._today() + _dt.timedelta(days=1)

    def _ending_today(self, period: tuple[_dt.date, _dt.date] | None) -> tuple[_dt.date, _dt.date] | None:
        """A running year or month is proven up to today: its days still to come are no gap in the data (n10 point A)."""
        if period is None or not period[0] < self._today_limit() < period[1]:
            return period
        return period[0], self._today_limit()

    def _up_to_today(self, route: ar.Route, builds: Sequence[tuple[mb.MetricSpec, mb.Built]], principal_id: str,
                     period: tuple[_dt.date, _dt.date] | None, filters: Sequence[mg.Filter], call: _Call
                     ) -> tuple[_dt.date, _dt.date] | None:
        """n10 point A: the period the number reads, ending at the latest with today. A period that has not started: refused with
        that reason. A period that is not over: the number so far, with the last day that has data. All dates with rows dated after
        today: from the first day with data up to today, and the later rows are noted (only later rows: no data). n11 K2: a part
        without a date is read in full and named; the plan can not bound the dated parts alone, so dated rows after today next to
        an undated part are refused (never in the number), and a part that can not be probed is refused too."""
        limit = self._today_limit()
        if period is not None:
            if period[0] >= limit:
                raise _Stop(Answer(route.kind, message_id=av.MSG_REFUSED, answer_notes=(
                    AnswerNote("period_in_future", (("start", period[0].isoformat()),), MSG_PERIOD_FUTURE),)))
            if period[1] <= limit:
                return period
            clipped = (period[0], limit)
            last: _dt.date | None = None
            for _, sources in self._probe_groups(route, builds, principal_id, clipped, filters):
                for source in sources or ():
                    if source.time is None:
                        continue
                    # the same probe as the range check below (read once per answer)
                    row, columns = self._probe(source, [("first_day", exp.Min(this=source.time.copy())),
                                                        ("last_day", exp.Max(this=source.time.copy()))])
                    day = _as_day(row.get(columns[1]))
                    last = day if last is None or (day is not None and day > last) else last
            shown = last or (limit - _dt.timedelta(days=1))
            call.probe_notes.append(AnswerNote("period_not_over", (("start", period[0].isoformat()),
                                                                  ("end", (period[1] - _dt.timedelta(days=1)).isoformat()),
                                                                  ("last_day", shown.isoformat())), MSG_PERIOD_OPEN))
            return clipped
        first: _dt.date | None = None
        later = False
        undated: list[AnswerNote] = []
        for spec, sources in self._probe_groups(route, builds, principal_id, None, filters):
            if sources is None:
                raise _Stop(Answer(route.kind, message_id=av.MSG_REFUSED, answer_notes=(self._unchecked_note(_NOT_CHECKABLE),)))
            for source in sources:
                if source.time is None:
                    undated.append(AnswerNote("undated_part", (("part", self._part_name(spec, source, sources)),), MSG_UNDATED_PART))
                    continue
                row, columns = self._probe(source, [
                    ("first_day", exp.Min(this=exp.If(this=exp.LT(this=source.time.copy(), expression=mg._day(limit)),
                                                      true=source.time.copy(), false=exp.Null()))),
                    ("later_rows", exp.Sum(this=_flag(exp.GTE(this=source.time.copy(), expression=mg._day(limit)))))])
                day = _as_day(row.get(columns[0]))
                first = day if first is None or (day is not None and day < first) else first
                later = later or _count(row.get(columns[1])) > 0
        if later and undated:
            raise _Stop(Answer(route.kind, message_id=av.MSG_REFUSED, answer_notes=(
                AnswerNote("rows_after_today", (("today", self._today().isoformat()),), MSG_ROWS_AFTER_TODAY), *undated)))
        call.probe_notes.extend(undated)
        if not later:
            return None
        if not any(note.kind == "rows_after_today" for note in call.probe_notes):
            call.probe_notes.append(AnswerNote("rows_after_today", (("today", self._today().isoformat()),), MSG_ROWS_AFTER_TODAY))
        if first is None:
            raise _Stop(Answer(route.kind, message_id=MSG_NO_DATA, answer_notes=tuple(call.probe_notes)))
        return first, limit

    def _stock_answer_coverage(self, route: ar.Route, builds: Sequence[tuple[mb.MetricSpec, mb.Built]], principal_id: str,
                               period: tuple[_dt.date, _dt.date] | None, filters: Sequence[mg.Filter], call: _Call
                               ) -> tuple[_dt.date, _dt.date] | None:
        """n10 point F: a stock answer for a named day or a period is checked like "latest": the day it belongs to is the last day
        with a value in the period (never after today), its entities are compared with those of the days before (_stock_coverage),
        and a period answer names that day. n11 K4: every source has its OWN stock day (differing days are all named) and is
        checked against it. When every part is a stock, the period the number must read is returned (from the first to the last
        stock day), so an item without an entry on its source's day is really not included (None: keep the period)."""
        inside = self._probe_groups(route, builds, principal_id, period, filters)
        if not any(source.entities for _, sources in inside for source in sources or ()):
            return None
        times = {(t.name, t.time_column) for t in self._catalogue.model.tables if t.time_column}
        by_date = any(d.id in call.group_by and ((d.table, d.column) in times or "date" in (d.column_type or "").lower())
                      for d in self._catalogue.model.dimensions)
        if by_date:  # n12 F3: the plan picks each item's value before grouping by the date, so days would vanish: refused
            raise _Stop(Answer(route.kind, message_id=MSG_STOCK_BY_DATE))
        limit = self._today_limit()
        days: dict[str, _dt.date] = {}
        for _, sources in inside:
            for source in sources or ():
                if not source.entities or source.time is None:
                    continue
                filled = [condition for _, ref in source.measures for condition in _filled(ref)]
                before = exp.and_(exp.LT(this=source.time.copy(), expression=mg._day(limit)), *filled)
                row, columns = self._probe(source, [("stock_day", exp.Max(this=exp.If(this=before, true=source.time.copy(),
                                                                                         false=exp.Null())))])
                found = _as_day(row.get(columns[0]))
                if found is not None:
                    days[source.table] = max(found, days.get(source.table, found))
        if not days:
            return None
        shown = sorted(set(days.values()))
        if len(shown) > 1:  # n12 F2: one plan can not read each source on its own day: refused, both days named, never a mix
            raise _Stop(Answer(route.kind, message_id=av.MSG_REFUSED, answer_notes=(AnswerNote(
                "stock_days_differ", (("first", shown[0].isoformat()), ("last", shown[-1].isoformat())), MSG_STOCK_DAYS_DIFFER),)))
        # J1: only the "last value" kind of a stock belongs to one day. A first or average value needs the whole period, so it
        # is neither narrowed nor announced as "the value of that day"; grouped by a date, every step keeps its own days
        ids = {measure for _, sources in inside for source in sources or () if source.entities for measure, _ in source.measures}
        if any(m.id in ids and m.additivity in ("semi_additive:first", "semi_additive:avg") for m in self._catalogue.model.measures):
            return None  # n12 F3: the missing-items note is about the last day: not attached to a first or average stock
        if period is None or period[1] - period[0] > _dt.timedelta(days=1) or len(shown) > 1:
            call.probe_notes.extend(AnswerNote("stock_day", (("day", day.isoformat()),), MSG_STOCK_DAY) for day in shown)
        self._stock_coverage(route, self._probe_groups(route, builds, principal_id, None, filters), days, call)
        every_stock = all(sources is not None and all(source.entities for source in sources) for _, sources in inside)
        return (shown[0], shown[-1] + _dt.timedelta(days=1)) if every_stock and not by_date else None

    def _no_rows(self, route: ar.Route, builds: Sequence[tuple[mb.MetricSpec, mb.Built]], principal_id: str,
                 period: tuple[_dt.date, _dt.date] | None, scope: Mapping[str, Any]) -> None:
        """Before "no data": a row rule that hides every row is the access refusal (it never tells whether hidden rows exist)."""
        try:
            self._rows_visible(route, builds, principal_id, period, scope)
        except _Stop as stopped:
            if stopped.answer.message_id != MSG_NO_DATA:
                raise

    @staticmethod
    def _unchecked_note(status: str) -> AnswerNote:
        if status == _UNCLEAR:
            return AnswerNote("latest_day_unclear", (), MSG_LATEST_UNCLEAR)
        return AnswerNote("check_not_possible", (), MSG_NOT_CHECKABLE)

    def _partial_data_range(self, route: ar.Route, builds: Sequence[tuple[mb.MetricSpec, mb.Built]], principal_id: str,
                            period: tuple[_dt.date, _dt.date], filters: Sequence[mg.Filter]
                            ) -> tuple[tuple[str, str] | None, bool, tuple[AnswerNote, ...]]:
        """Report visible outer dates only when a requested daily period is partial; this does not check interior gaps. n9 point 5:
        read over exactly the rows the number reads (the question's filters, the metric's own filter, the user's row rule). n10
        point C: every part of the formula keeps its own range, never an intersection: when all parts cover the same days one
        range (as before), else one note per part that does not cover the whole period."""
        parts: list[tuple[str, _dt.date, _dt.date]] = []
        for spec, sources in self._probe_groups(route, builds, principal_id, period, filters):
            if sources is None:
                return None, False, ()
            for source in sources:
                if source.time is None:
                    return None, False, ()
                row, columns = self._probe(source, [("first_day", exp.Min(this=source.time.copy())),
                                                    ("last_day", exp.Max(this=source.time.copy()))])
                first, last = _as_day(row.get(columns[0])), _as_day(row.get(columns[1]))
                if first is None or last is None:
                    continue
                parts.append((self._part_name(spec, source, sources), first, last))
        partial = [part for part in parts if not (part[1] <= period[0] and part[2] + _dt.timedelta(days=1) >= period[1])]
        if not partial:
            return None, True, ()
        if len({(first, last) for _, first, last in parts}) == 1:
            return (partial[0][1].isoformat(), partial[0][2].isoformat()), True, ()
        notes = tuple(AnswerNote("partial_data_range_part", (("part", name), ("start", first.isoformat()), ("end", last.isoformat())),
                                 MSG_RANGE_PART) for name, first, last in dict.fromkeys(partial))
        return None, True, notes

    def _part_name(self, spec: mb.MetricSpec, source: mg.ProbeSource, sources: Sequence[mg.ProbeSource]) -> str:
        """The name of one part of a measure: the measure, and with several blocks also the block's own fields."""
        name = self._clean(spec.name or spec.metric_id)
        if len(sources) > 1:
            fields = language.load().show_words([self._clean(m) for m, _ in source.measures], lambda text: text)
            name = get_message(MSG_MEASURE_GROUP, measure=name, group=fields)
        return name

    def _partial_groups(self, route: ar.Route, builds: Sequence[tuple[mb.MetricSpec, mb.Built]], principal_id: str,
                        period: tuple[_dt.date, _dt.date], filters: Sequence[mg.Filter], call: _Call) -> tuple[AnswerNote, ...]:
        """n10 point C: in a breakdown the range is checked per group; the shown groups whose data does not cover the whole period
        are named (only groups this answer shows to this user, released like the answer's own group labels). n11 K3: the probe reads
        only the shown groups (their keys filter it, never a text), so no full scan and no cap hides a shown group; a key that can
        not be written as a filter gives "could not be checked for every group"."""
        columns = {dim.id: dim.column for dim in self._catalogue.model.dimensions}
        partial: list[str] = []
        literals = [_key_literal(key) for key in call.shown_keys if key is not None]
        if not call.keys_known or any(literal is None for literal in literals):
            return (AnswerNote("partial_groups_unchecked", (), MSG_GROUPS_UNCHECKED),)
        if not call.shown_keys:
            return ()
        for _, sources in self._probe_groups(route, builds, principal_id, period, filters, call):
            for source in sources or ():
                if source.time is None or not source.groups:
                    continue
                key = source.groups[0]
                shown = [exp.In(this=key.copy(), expressions=[literal.copy() for literal in literals])] if literals else []
                if None in call.shown_keys:
                    shown.append(exp.Is(this=key.copy(), expression=exp.Null()))
                select, names = source.query([("group_key", key), ("first_day", exp.Min(this=source.time.copy())),
                                              ("last_day", exp.Max(this=source.time.copy()))], where=[exp.or_(*shown)],
                                             group=source.groups)
                decision = mg.probe_decision(select, names)
                rows = self._release(self._connector.execute_query(decision.sql(self._connector.dialect)), decision,
                                     {names[0]: columns[call.group_by[0]]})
                for row in rows:
                    label = str(row.get(names[0]))
                    first, last = _as_day(row.get(names[1])), _as_day(row.get(names[2]))
                    if label not in call.shown_groups or first is None or last is None:
                        continue
                    if not (first <= period[0] and last + _dt.timedelta(days=1) >= period[1]) and label not in partial:
                        partial.append(label)
        if not partial:
            return ()
        # PM ruling: at most `answer.note_name_limit` names, then "and N more" (a long list is no sentence a user reads)
        lang, names = language.load(), sorted(partial)
        limit = int(self._service.engine_setting("answer", "note_name_limit"))
        shown = ", ".join(lang.show_words([_group_label(name)], lambda text: text) for name in names[:limit])
        if len(names) > limit:
            shown = get_message(MSG_AND_MORE, names=shown, count=len(names) - limit)
        return (AnswerNote("partial_groups", (("groups", shown),), MSG_PARTIAL_GROUPS),)

    def _empty_ratio_notes(self, builds: Sequence[tuple[mb.MetricSpec, mb.Built]],
                           groups: Sequence[tuple[mb.MetricSpec, tuple[mg.ProbeSource, ...] | None]] | None = None
                           ) -> tuple[tuple[AnswerNote, ...], float | None]:
        """n9 point 1: EVERY division of the formula, wherever it stands (under a minus, a multiplication, ABS, a CASE ...), gets
        the count of rows with an empty value on its numerator and on its denominator side, over the rows the number reads (one
        function for all; the same note and limit as before). A side over two fact tables adds the counts of both. No probe of
        the certified plan: the counts are "not measured", never 0."""
        notes: list[AnswerNote] = []
        largest_share = 0.0
        measures = {item.id: item for item in self._catalogue.model.measures}
        dimensions = tuple(item.id for item in self._catalogue.model.dimensions)
        by_spec = {id(spec): sources for spec, sources in groups} if groups is not None else {}
        for spec, _ in builds:
            checked = fa.check_formula(spec.formula, measures=measures, dimensions=dimensions, where=spec.where,
                                       parameters=self._catalogue.parameters, parameter_values=self._catalogue.parameters)
            divisions = [node for node in mg._walk_nodes(checked.ast) if node.get("t") == "div"] if checked.ast is not None else []
            inputs = sorted({n for n in mg._names(checked.ast) if n in measures}) if checked.ast is not None else []
            if not inputs:
                continue
            sources = by_spec.get(id(spec))
            if sources is None:
                notes.append(AnswerNote("ratio_empty_rows_not_measured", (("metric", spec.metric_id),), "MSG-SEM-21"))
                return tuple(notes), None
            seen: set[tuple[tuple[str, ...], tuple[str, ...]]] = set()
            covered: set[str] = set()
            for node in divisions:
                sides = tuple(tuple(sorted({n for n in mg._names(side) if n in measures})) for side in node.get("a", ())[:2])
                if len(sides) != 2 or sides in seen:
                    continue
                seen.add(sides)  # type: ignore[arg-type]
                covered.update(name for names in sides for name in names)
                counts = []
                for names in sides:
                    empty, total, _ = self._empty_rows(sources, names)
                    counts.append(empty)
                    if total:
                        largest_share = max(largest_share, empty / total)
                if any(counts):
                    notes.append(AnswerNote("ratio_empty_rows", (("numerator", counts[0]), ("denominator", counts[1])),
                                            "MSG-SEM-20"))
            # n10 point B: every other input column of the formula. n11 K5: an input read only by COUNT has no empty-entry rule
            # (COUNT skips empty entries by definition); the others give the number with the count, never a refusal for it,
            # and "no data" only when every entry of every input is empty (the marker inputs_all_empty, never shown)
            outside = set(_names_outside_count(checked.ast)) if checked.ast is not None else set()
            rest = [name for name in inputs if name not in covered and name in outside]
            if rest:
                empty, total, all_empty = self._empty_rows(sources, rest)
                if empty and total:
                    notes.append(AnswerNote("input_empty_rows", (("empty", empty), ("total", total)), MSG_INPUT_EMPTY))
                if total and all_empty == total:
                    notes.append(AnswerNote("inputs_all_empty", (), MSG_INPUT_EMPTY))
        return tuple(notes), largest_share

    def _empty_rows(self, sources: Sequence[mg.ProbeSource], names: Sequence[str]) -> tuple[int, int, int]:
        """(rows with an empty value in any of these measures, rows read, rows with all of them empty) over the sources that hold
        them (one probe per source)."""
        empty = total = every = 0
        for source in sources:
            refs = [ref for measure, ref in source.measures if measure in names]
            if not refs:
                continue
            condition = exp.or_(*[exp.Is(this=ref.copy(), expression=exp.Null()) for ref in refs])
            all_of = exp.and_(*[exp.Is(this=ref.copy(), expression=exp.Null()) for ref in refs])
            row, columns = self._probe(source, [("total_rows", exp.Count(this=exp.Star())), ("empty_rows", exp.Sum(this=_flag(condition))),
                                                ("all_empty_rows", exp.Sum(this=_flag(all_of)))])
            total += _count(row.get(columns[0]))
            empty += _count(row.get(columns[1]))
            every += _count(row.get(columns[2]))
        return empty, total, every

    def _rows_visible(self, route: ar.Route, builds: Sequence[tuple[mb.MetricSpec, mb.Built]], principal_id: str,
                      period: tuple[_dt.date, _dt.date] | None, scope: Mapping[str, Any]) -> None:
        """Top PM ruling (major 4), run when a value is empty or 0: the rows this principal may see for the asked period, BEFORE the
        question's own filters, are counted on every table the measures read. None visible under a row rule: the access refusal
        (MSG-ACC-01), which never tells whether rows exist. None at all without a row rule: no data (MSG-SEM-15), never 0."""
        for table, rows in self._row_rules(builds, principal_id).items():
            counted = mb.visible_rows(self._catalogue.model, table, period=period, row_filter=rows)
            found = self._release(self._connector.execute_query(counted.sql(self._connector.dialect)), counted)
            if not (found and found[0][mg.VALUE_COLUMN]):
                if not pg.lets_every_row(rows):  # a real row rule: never tell whether hidden rows exist
                    raise _Stop(Answer(route.kind, message_id=pg.MSG_DENIED))
                raise _Stop(Answer(route.kind, message_id=MSG_NO_DATA, **scope))


    def _recheck(self, route: ar.Route, handoff: rc.AnswerHandoff) -> None:
        """G5 SEAM: the entrypoint's pre-release recheck. Any change since authorization releases nothing."""
        now, before = self._entry.recheck_before_release(handoff), handoff.authorization
        if not now.allowed or (now.acl_version, now.effective_role_scope) != (before.acl_version, before.effective_role_scope):
            raise _Stop(Answer(route.kind, message_id=pg.MSG_CHANGED))

    @staticmethod
    def _stale(handoff: rc.AnswerHandoff) -> str | None:
        """Freshness decisions are G5's; a refused or missing one stops before any data is read."""
        if not handoff.freshness or any(r.decision is rc.FreshnessDecision.REFUSE for _, r in handoff.freshness):
            return next((r.message_id for _, r in handoff.freshness if r.message_id), pg.MSG_DENIED)
        return None

    def _permitted_passages(self, items: Sequence[Any], principal_id: str, call: _Call) -> tuple[list[tr.Passage], list[Any]]:
        """Saved items with text and an access path, permission filtered before anything looks at their words. Items the gate
        emptied or marked unusable are left out and counted (BL-G5-14); the count is audited, never their names."""
        left_out = [i for i in items if _unusable(i)]
        call.left_out = len(left_out)
        gone = set(self._catalogue.kept_paths)  # "Keep hidden": a saved text of such a column does not exist
        usable = [i for i in items if not _unusable(i) and i.content.get("text") and i.content.get("resource")
                  and str(i.content["resource"]) not in gone]
        allowed = set(self._gate.permitted(principal_id, [str(i.content["resource"]) for i in usable], surface=pg.Surface.INDEX))
        kept = [i for i in usable if i.content["resource"] in allowed]
        return [tr.Passage(i.item_id, str(i.content["resource"]), str(i.content["text"]),
                           str(i.content.get("title") or i.item_id)) for i in kept], kept

    def _search_ignore(self) -> tuple[str, ...]:
        """Words that find no passage: the configured ignore list, the router's text cue words and the language file's filler and
        document words."""
        lang = language.load()
        return tuple(dict.fromkeys([*self._ignore, *self._router.text_cue_words, *lang.filler_words, *lang.document_words]))

    def _passages(self, route: ar.Route, question: str, principal_id: str, passages: Sequence[tr.Passage],
                  items: Sequence[Any]) -> list[tr.Passage]:
        if route.kind == ar.METRIC:
            return []
        hidden = self._hidden()
        reader, winners = _Items(items), set()
        for item in items:
            out = kr.resolve(item.subject, dict(item.scope), self._today(), reader, self._resolve)
            if out.status == kr.STATUS_RESOLVED:
                winners.update(out.winner_ids)
            elif re.search(rf"(?<!\w){re.escape(item.subject)}(?!\w)", question, re.IGNORECASE):
                # G5 SEAM: masking. This cleans the resolver wording afterwards; replace with the shared build-from-allowed-fields function.
                words = self._gate.mask_output(kr.render_message(out, hidden_names=hidden), hidden_names=hidden)
                raise _Stop(Answer(route.kind, message_id=out.message_id, message=words))
        current = [p for p in passages if p.passage_id in winners]
        if route.identifiers:
            found = tr.lookup(route.identifiers, current, self._gate, principal_id, hidden_names=hidden)
        else:
            found = tr.search(question, current, self._gate, principal_id, ignore_words=self._search_ignore(),
                              limit=self._config.get("retrieval.final_top_k"), hidden_names=hidden,
                              share=float(self._config.get("retrieval.text_match_share")))
        if not found:
            raise _Stop(self._nothing_found(route.kind, question, principal_id))
        return found

    def _plans(self, route: ar.Route, question: str, principal_id: str, period: tuple[_dt.date, _dt.date] | None,
               span: tuple[str, str] | None, filters: tuple[mg.Filter, ...],
               applied: Mapping[str, str], call: _Call) -> list[tuple[mb.MetricSpec, mb.Built]]:
        """Plan every asked measure before any data is read. A period or filter the question states but the plan would not
        apply is refused, never silently dropped."""
        if not route.metrics:
            return []
        cat = self._catalogue
        values = self._values(call)
        specs = [m for m in cat.metrics if m.metric_id in route.metrics]
        names = [alias for m in specs for alias in m.aliases]
        for parameter, value in route.parameters.items():
            used = any(re.search(rf"(?<![\w-]){re.escape(str(parameter))}(?![\w-])", f"{spec.formula} {spec.where or ''}", re.IGNORECASE)
                       for spec in specs)
            if not used and value != cat.parameters.get(parameter):
                raise _Stop(Answer(route.kind, message_id=av.MSG_REFUSED))
        # THE rest rule (top PM ruling M2+M4): after recognition every word and sign of the question must have been consumed (a
        # measure, a period, a group, a member, a parameter value, a document id, or a filler word or sign of language.en.yaml).
        # Anything left over is refused here, before any measure query and before any cache read or write.
        if call.loop:  # onecore O1: the AI loop's tool gave the plan; only the guards that read the original question run below
            self._loop_plan_guards(route, question, specs, filters, call)
        elif call.plan is None:  # the words of a question are all accounted for; a plan has none
            self._parsed_plan_guards(route, question, span, filters, applied, call, names, values, specs)
        typed = call.plan.literal if call.plan is not None else {}  # named by its column: no member of a list
        if any(str(f.value if f.op == "=" else f.raw_values[0].strip()) not in values for f in filters if f.dimension not in typed):
            # a filter on a value the catalogue does not list exactly (or a catalogue that lists none) can not be confirmed: refuse,
            # never answer without it
            raise _Stop(Answer(route.kind, message_id=av.MSG_REFUSED))
        source = cat.source_id
        # R3: rights on EVERY table each asked measure refers to (measures, saved filter, the question's filters, the tables on
        # the connection paths between them), for all measures before any is planned: a planner refusal may then only name
        # tables this user may read. Without them: the reply to an unknown measure (T7), no table, column or measure name.
        return self._planned(route, question, principal_id, period, filters, call, specs)

    def _loop_plan_guards(self, route: ar.Route, question: str, specs: Sequence[mb.MetricSpec], filters: tuple[mg.Filter, ...],
                          call: _Call) -> None:
        """onecore O1/O3 for a plan of the AI loop: "or" between names in the ORIGINAL question, and every member the original
        question names must be in the plan (a filter or the breakdown): else no number, the model gets the reason to correct."""
        self._refuse_unclear_combination(route, question, specs, filters, call)
        self._refuse_left_out_wording(route.kind, question, call)  # before the correction: an excluded name is never "you named"
        planned = {str(f.value).casefold() for f in filters}
        grouped = set(call.group_by)
        named = language.phrase_spans(question, [member for _, member in call.members if member.strip()])
        for start, end in named:
            text = question[start:end].casefold()
            owners = {dimension for dimension, member in call.members if member.strip().casefold() == text}
            if text not in planned and not owners & grouped:
                raise _Stop(Answer(route.kind, message_id=MSG_MEMBER_NOT_PLANNED,
                                   message=get_message(MSG_MEMBER_NOT_PLANNED, member=self._clean(question[start:end]))))

    def _refuse_left_out_wording(self, kind: str, question: str, call: _Call) -> None:
        """A word that leaves something out ("excluding East", "without", "other than") anywhere in the ORIGINAL question outside
        the names of figures and members: no plan of the loop can be trusted to mean it, so no number."""
        names = [alias for metric in self._catalogue.metrics for alias in (metric.name, *metric.aliases) if alias]
        names += [member for _, member in call.members]
        rest = language.blank(question, language.phrase_spans(question, names))
        words = language.load().alternatives(
            (*self._router.exclusion_words, *self._service.engine_setting("answer", "exclusion_phrases")))
        found = re.search(rf"(?<![\w-])(?:{words})(?!\w)", rest, re.IGNORECASE)  # "non-East": a hyphen may follow
        if found:
            raise _LeftOut(self._not_understood(kind, found.group(0)))

    def _parsed_plan_guards(self, route: ar.Route, question: str, span: tuple[str, str] | None, filters: tuple[mg.Filter, ...],
                            applied: Mapping[str, str], call: _Call, names: Sequence[str], values: Sequence[str],
                            specs: Sequence[mb.MetricSpec]) -> None:
        """The word parser's guards: every word of the question accounted for, periods and filters it states applied."""
        rest = self._rest(question, route, call)
        if rest.numbers:
            # a number nothing accounts for ("last 30 days", "top 5", "01/12/2026", "at 9:00"): never a number for another scope
            raise _Stop(Answer(route.kind, message_id=av.MSG_REFUSED))
        if rest.signs:  # punctuation with meaning or an unrecognized mark is refused before words are considered
            raise _Stop(Answer(route.kind, message_id=av.MSG_REFUSED))
        lang = language.load()
        if _asks_why(question):
            raise _Stop(Answer(route.kind, message_id=MSG_WHY_UNSUPPORTED))
        grouping = rf"(?<!\w)(?:{lang.alternatives(lang.grouping_words)})(?!\w)"
        measure_spans = language.phrase_spans(question, [name for name in names if re.search(grouping, name, re.IGNORECASE)])
        asks_breakdown = lang.asks_for_breakdown(language.blank(question, measure_spans), self._dimension_words())
        if asks_breakdown and (not call.group_by or rest.words):
            raise _Stop(Answer(route.kind, message_id=MSG_BREAKDOWN))
        if rest.words and any(word.casefold() in {name.casefold() for name in self._dimension_words()} for word in rest.words):
            raise _Stop(Answer(route.kind, message_id=MSG_BREAKDOWN))
        if rest.words:  # a word nothing accounts for may be a filter or change the meaning: never answer as if it were not there
            cleaned = [self._echo(w) for w in rest.words]
            shown = language.load().show_words(cleaned, lambda text: text)
            raise _Stop(Answer(route.kind, message_id=MSG_UNKNOWN_WORD, message=self._unknown_words_message(shown),
                               refused_words=tuple(cleaned)))
        if rest.signs:  # "%", "/", ":", "-", an invisible character ...: refused, never read past
            raise _Stop(Answer(route.kind, message_id=av.MSG_REFUSED))
        self._refuse_unclear_combination(route, question, specs, filters, call)
        qualifier_question = language.blank(
            question, [*language.phrase_spans(question, lang.latest_only_words), *call.read_periods]
        )
        if not av.qualifiers_ok(
            qualifier_question, period=span, filters=tuple(applied.items()), known_values=values, names=names,
            today=self._today().isoformat(),
        ):
            raise _Stop(Answer(route.kind, message_id=av.MSG_REFUSED))

    def _planned(self, route: ar.Route, question: str, principal_id: str, period: tuple[_dt.date, _dt.date] | None,
                 filters: tuple[mg.Filter, ...], call: _Call, specs: Sequence[mb.MetricSpec]) -> list[tuple[mb.MetricSpec, mb.Built]]:
        cat = self._catalogue
        source = cat.source_id
        # R3: rights on EVERY table each asked measure refers to (measures, saved filter, the question's filters, the tables on
        # the connection paths between them), for all measures before any is planned: a planner refusal may then only name
        # tables this user may read. Without them: the reply to an unknown measure (T7), or, with
        # `answer.missing_right_reason` on, the missing right is said (MSG-ACL-01); never a table, column or measure name.
        referenced: set[str] = set()
        for spec in specs:
            tables = set(self._dependencies(spec, filters, route.kind, group_by=call.group_by))
            if tables and not self._gate.check(principal_id, self._table_paths(tables)).allowed:
                if self._service.engine_setting("answer", "missing_right_reason"):
                    raise _Stop(Answer(route.kind, message_id=_MSG_ACL_DENIED))
                raise _Stop(self._nothing_found(route.kind, question, principal_id))
            referenced |= tables
        for spec in specs:  # after the rights check: only a user who may read the measure learns why it is not answered
            self._refuse_unsafe_formula(route.kind, spec)
        call.resources = tuple(dict.fromkeys([*call.resources, *self._table_paths(referenced)]))
        builds = []
        group_members: list[tuple[str, str, tuple[str, ...]]] = []
        keys = {d.id for d in call.plan.extra} if call.plan is not None else set()  # numbers: no members, kept as they are
        for dimension in call.group_by:
            if dimension in keys:
                continue
            group_members.append((dimension, "", ()))  # enable source-member normalization even when no member is listed
            grouped: dict[str, list[str]] = {}
            labels: dict[str, str] = {}
            for member_dimension, raw in call.members:
                if member_dimension == dimension and raw.strip():
                    canonical = raw.strip().casefold()
                    grouped.setdefault(canonical, []).append(raw)
                    labels.setdefault(canonical, raw.strip())
            group_members.extend((dimension, labels[key], tuple(dict.fromkeys(raws))) for key, raws in grouped.items())
        call.group_members = tuple(group_members)
        for spec in sorted(specs, key=lambda m: route.metrics.index(m.metric_id)):
            built = mb.build(
                spec, _model_for(spec, cat.model), declared=cat.parameters, overrides=route.parameters, period=period, filters=filters,
                group_by=(*call.group_by, *(call.plan.build_groups if call.plan is not None else ())),
                group_members=tuple(group_members),
                source_id=source, row_filter=lambda table: self._gate.row_filter(principal_id, f"{source}/{table.replace('.', '/')}"),
            )
            if not built.decision.allowed:
                if self._names_other_table(str(built.decision.message or ""), referenced):
                    raise _Stop(self._nothing_found(route.kind, question, principal_id))  # backstop: never the name of another table
                # only a refusal with its own admin message carries an admin record; the others are fully told by their message
                record = {_ADMIN_KEY: _ADMIN_TYPE, **dict(built.decision.details)} if built.decision.message_id == mg.MSG_UNKNOWN_TYPE else {}
                if built.decision.reason == mg.REASON_AMBIGUOUS:  # M1 rule 8: two accepted ways, the admin must reject one
                    record = {_ADMIN_KEY: _ADMIN_PATH, **dict(built.decision.details)}
                message = self._incomplete_text(dict(built.decision.details)) if built.decision.message_id == mg.MSG_INCOMPLETE \
                    else built.decision.message
                message_id = built.decision.message_id
                if call.plan is not None and message_id == mg.MSG_LINK_UNCONFIRMED:
                    details = dict(built.decision.details)
                    ends = frozenset((details.get("table_a", ""), details.get("table_b", "")))
                    two = built.decision.reason == mg.REASON_AMBIGUOUS  # two ways in use: a choice, not a Yes
                    if two or ends not in cat.confirmable:  # no link waits for a Yes: never send the admin to look for one
                        message_id = cg.TWO_WAYS if two else cg.WAY
                        message = get_message(message_id, table_a=details.get("table_a", ""), table_b=details.get("table_b", ""))
                for other in cat.metrics:  # an internal figure id is never shown: its readable name stands for it
                    message = message and message.replace(other.metric_id, other.name or other.metric_id) \
                        if other.built_by_app else message
                raise _Stop(Answer(route.kind, message_id=message_id, message=message, admin_record=record))
            if call.plan is not None and call.plan.build_groups:
                built = call.plan.second_step(built)
            builds.append((spec, built))
        return builds

    def _table_paths(self, tables: Collection[str]) -> tuple[str, ...]:
        source = self._catalogue.source_id
        return tuple(sorted("/".join((*((source,) if source else ()), *table.split("."))) for table in tables))

    def _names_other_table(self, text: str, allowed: Collection[str]) -> bool:
        """A refusal text that names a model table (its name, its last part or its label) outside `allowed`."""
        for table in self._catalogue.model.tables:
            if table.name in allowed:
                continue
            for name in {table.name, table.name.split(".")[-1], table.label or ""} - {""}:
                if re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", text, re.IGNORECASE):
                    return True
        return False

    def _incomplete_text(self, fields: Mapping[str, str]) -> str:
        """MSG-SEM-03 for the user: the measures' names stand where the catalogue text has table names (table names are technical)."""
        names = {m.metric_id: m.name or m.metric_id for m in self._catalogue.metrics}
        first, second = (names.get(str(fields.get(k)), str(fields.get(k))) for k in ("metric_a", "metric_b"))
        return get_message(mg.MSG_INCOMPLETE, metric_a=first, metric_b=second, table_a=first, table_b=second)

    def _rest(self, question: str, route: ar.Route, call: _Call) -> language.Leftovers:
        """What is left of the question after everything `_stated` recognised (`call.consumed`) and the permitted document ids the
        route names were consumed by position (`language.unused_words`: no admin list and no exclusion word can make a word
        disappear)."""
        spans = list(call.consumed)
        spans += language.phrase_spans(question, route.identifiers, spans)
        return language.unused_words(question, used=spans, names=self._store_phrases(), documents=route.kind == ar.MIXED)

    def _store_phrases(self) -> tuple[str, ...]:
        """Words that name the data store as a whole ("in the database", "from the <connection name> system"): they change no
        number, as a whole phrase only. The connection name is the one the admin gave the database in use."""
        openings = self._service.engine_setting("answer", "whole_store_openings")
        nouns = tuple(self._service.engine_setting("answer", "whole_store_words"))
        source = self._catalogue.source_id
        names = {str(entry.get("name") or "").strip() for entry in (self._config.get("sources.sql_connections") or [])
                 if source and source in (str(entry.get("id") or ""), str(entry.get("name") or ""))}
        phrases = [f"{opening} {noun}" for opening in openings for noun in nouns]
        for name in sorted(names - {""}):
            phrases += [f"{opening} {name} {noun}" for opening in openings for noun in nouns]
            if name.split()[-1].casefold() in {noun.casefold() for noun in nouns}:  # "Sales database"
                phrases += [f"{opening} {name}" for opening in openings]
        return tuple(phrases)

    def _refuse_unclear_combination(self, route: ar.Route, question: str, specs: Sequence[mb.MetricSpec],
                                    filters: tuple[mg.Filter, ...], call: _Call) -> None:
        """Names joined by "or" are never read as "and"; with several measures a member name is applied to all of them only when it
        stands after the last measure ("a and b for X")."""
        lang = language.load()
        left = language.blank(question, [*call.consumed, *language.phrase_spans(question, route.identifiers, call.consumed)])
        if re.search(rf"(?<!\w)(?:{lang.alternatives(lang.alternative_words)})(?!\w)", left, re.IGNORECASE):
            raise _Stop(Answer(route.kind, message_id=MSG_OR))
        if len(specs) < 2:
            return
        measures = language.phrase_spans(question, [alias for spec in specs for alias in spec.aliases])
        members = language.phrase_spans(question, [str(f.value) for f in filters], measures)
        if measures and members and min(start for start, _ in members) < max(end for _, end in measures):
            raise _Stop(Answer(route.kind, message_id=MSG_WHOSE_FILTER))

    def _refuse_unsafe_formula(self, kind: str, spec: mb.MetricSpec) -> None:
        """AVG over a value that is not declared addable may be an average of averages (unknown counts as not addable); COALESCE
        around a total or a division shows a number where there is no data."""
        tree = sqlglot.parse_one(spec.formula)
        # a measure the Build made itself names only itself: it says nothing about a pack measure's column of the same name
        unaddable = {name.casefold() for m in self._catalogue.model.measures if m.additivity.startswith("non_additive")
                     for name in ((m.id,) if m.generated else (m.id, m.column))}
        if any(column.name.casefold() in unaddable for avg in tree.find_all(exp.Avg) for column in avg.find_all(exp.Column)):
            raise _Stop(Answer(kind, message_id=MSG_AVERAGE_OF_AVERAGES))
        if any(filled.find(exp.AggFunc, exp.Div) is not None for filled in tree.find_all(exp.Coalesce)):
            raise _Stop(Answer(kind, message_id=MSG_FILLED_IN))

    def _dimension_words(self) -> list[str]:
        """The words that name a dimension: its id (also spoken with spaces) and the pack's dimension terms and synonyms."""
        cat = self._catalogue
        spoken = [d.id.replace("_", " ") for d in cat.model.dimensions]
        return [*(d.id for d in cat.model.dimensions), *spoken, *cat.dimension_words]

    def _phrases(self, route: ar.Route, call: _Call, question: str) -> list[str]:
        """Only a requested measure alias or a listed member can be consumed here. Dimensions, unrelated measures and glossary
        concepts need a role in the question; their presence in the catalogue alone does not explain them."""
        cat = self._catalogue
        asked = set(route.metrics)
        phrases = [alias for metric in cat.metrics if metric.metric_id in asked for alias in metric.aliases]
        for term in cat.glossary_terms:
            member_role = any(
                term.casefold() in {dim_id.casefold(), dim_id.replace("_", " ").casefold(),
                                    *(alias.casefold() for alias in cat.dimension_aliases.get(dim_id, ()))}
                and re.search(
                    rf"(?:\b{re.escape(value)}\b\s+{re.escape(term)}\b|"
                    rf"\b{re.escape(term)}\s+\b{re.escape(value)}\b)", question, re.IGNORECASE
                )
                for dim_id, value in call.members
            )
            if member_role:
                phrases.append(term)
        return phrases + [value for _, value in call.members]

    def _release(self, rows: Sequence[Mapping[str, Any]], decision: mg.Decision | None,
                 group_columns: Mapping[str, str] | None = None) -> list[dict[str, Any]]:
        """THE release for this engine's queries (one function: `release_result`), origins from the built query. `group_columns`
        (result name -> company column): a group label is judged by the column it was READ from, whatever the query calls it."""
        origins = plan_origins(decision, self._sensitive) if decision is not None else {}
        for shown, column in (group_columns or {}).items():
            origins[shown] = {"function": _GROUP_ORIGIN, "source_classes": {column: self._sensitive.release_class(column, ())}}
        return release_result(rows, origins, policy=self._sensitive, audit=self._audit, config_service=self._service)

    def _claims(self, builds: Sequence[tuple[mb.MetricSpec, mb.Built]], span: tuple[str, str] | None,
                applied: Mapping[str, str], call: _Call) -> list[av.ClaimRecord]:
        """Rows are released BEFORE they become claims (so before the model draft, the text, the cache and the audit). A value the
        release masked is no number: it is shown as released, next to its measure name, and never checked or computed with."""
        claims: list[av.ClaimRecord] = []
        for place, (spec, built) in enumerate(builds):
            columns = {dim.id: dim.column for dim in self._catalogue.model.dimensions}
            grouped = {shown: columns[dimension] for shown, dimension in zip(built.decision.columns, call.group_by)}
            if call.live == "live":
                raw = self._live_rows(built, call)
                failed, notes = None, built.decision.notes  # the source statement makes its own link checks
            else:
                raw = self._connector.execute_query(built.decision.sql(self._connector.dialect))
                failed, notes = mg.check_result(built.decision, raw)
            if failed is not None:
                link = failed.link
                child_table, parent_table = (get_message("MSG-SEM-108"), get_message("MSG-SEM-109")) if link.private else (link.child_table, link.parent_table)
                missing = "" if link.private else f"{link.child_table}.{link.child_column} -> {link.parent_table}.{link.parent_column}"
                # a key that was unique when measured and repeats now says exactly that; "not confirmed" would be untrue
                stopped = {mg.CHECK_DUPLICATE: MSG_KEY_REPEATS, mg.CHECK_SPELLING: MSG_KEY_SPELLING}.get(failed.kind, mg.MSG_LINK_UNCONFIRMED)
                text = get_message(
                    stopped, metric=spec.name or spec.metric_id, other=parent_table,
                    table_a=child_table, table_b=parent_table,
                )
                raise _Stop(Answer(
                    ar.REFUSAL, message_id=stopped, message=text,
                    admin_record={
                        _ADMIN_KEY: stopped, "metric": spec.name or spec.metric_id,
                        "other": parent_table, "table_a": child_table, "table_b": parent_table,
                        "missing_link": missing,
                    },
                ))
            if notes != built.decision.notes:  # the numbers of rows without a partner go out with the answer
                builds[place] = (spec, replace(built, decision=replace(built.decision, notes=notes)))
            # a column with more values than one query returns has no full list: every unlisted value would be put together
            # as "not known yet", so no number is shown and the true reason is said
            if any(dimension in vs.CUT.get() and any(row.get(shown) == "MSG-SEM-24" for row in raw)
                   for shown, dimension in zip(built.decision.columns, call.group_by)):
                raise _Stop(Answer(ar.REFUSAL, message_id=cg.TOO_MANY, message=get_message(cg.TOO_MANY)))
            if built.decision.checks and call.live != "live":  # the check columns are read here only; they are no part of the answer
                hidden = {check.column for check in built.decision.checks}
                raw = [{name: value for name, value in row.items() if name not in hidden} for row in raw]
            if call.group_by and self._connector.dialect != "sqlite":  # no statement orders groups: a file gives them by name
                raw = _as_a_file_orders(raw, built.decision.columns[:len(call.group_by)])
            rows = self._release(raw, built.decision, grouped)
            raw, rows = self._enough_persons(built, raw, rows, call)
            if call.plan is not None:
                raw, rows = self._plan_rows(built, raw, rows, call)
                if call.plan.scale and call.live != "live":  # the source holds the figure itself, not whole parts
                    rows = [{**row, mg.VALUE_COLUMN: Decimal(str(row[mg.VALUE_COLUMN])).scaleb(-call.plan.scale)}
                            if _is_number(row.get(mg.VALUE_COLUMN)) else row for row in rows]
                    call.rows[:] = [(labels, Decimal(str(v)).scaleb(-call.plan.scale) if _is_number(v) else v)
                                    for labels, v in call.rows]
            label = spec.name or spec.metric_id
            known = {m.id: m for m in (*self._catalogue.model.measures, *(call.plan.measures if call.plan else ()))}
            used = [known[c.name] for c in sqlglot.parse_one(spec.formula, dialect=self._connector.dialect).find_all(exp.Column)
                    if c.name in known]
            two_steps = call.plan.plan if call.plan is not None and call.plan.plan.per else None
            if _may_total(spec.formula, self._connector.dialect, [m.additivity for m in used],
                          outer=two_steps.second if two_steps else "",
                          overlap=bool(call.plan is not None and call.plan.overlap), measures=len(builds)):
                call.additive.add(spec.metric_id)
                call.summable.add(spec.metric_id)
            if spec.definition:  # run-measures G2: the definition in words at the number
                call.group_notes.append(AnswerNote("definition", (("measure", label), ("text", spec.definition)), "MEA-DEF-NOTE"))
            if call.group_by:
                shown = [(before.get(built.decision.columns[0]), after) for before, after in zip(raw, rows)
                         if _is_number(after.get(mg.VALUE_COLUMN))]
                call.shown_groups.update(str(after.get(built.decision.columns[0])) for _, after in shown)
                call.keys_known = call.keys_known and len(raw) == len(rows)
                call.shown_keys.extend(key for key, _ in shown if key not in call.shown_keys)
            if call.group_by and any(row.get(built.decision.columns[0]) == "MSG-SEM-24" for row in rows):
                call.group_notes.append(AnswerNote("group_member_unknown", (), "MSG-SEM-24"))
            if call.group_by:
                row_limit = int(self._service.load().get("sources.max_rows_per_query"))
                group_count = len(raw) if call.live == "live" else self._group_row_count(built)
                limit_note = self._group_row_limit_note(group_count, row_limit)
                if limit_note is not None and not any(note.kind == "group_rows_limited" for note in call.group_notes):
                    call.group_notes.append(limit_note)
            days = set()
            if spec.rank == gm.RANK_EXTREME:  # a date as the query returned it (never a value the release changed)
                for index, (before, after) in enumerate(zip(raw, rows)):
                    value = after.get(mg.VALUE_COLUMN)
                    day = _ISO_DAY.match(str(value))
                    if not _is_number(value) and before.get(mg.VALUE_COLUMN) == value and day:
                        days.add(index)
                        group = f", {_group_label(str(after.get(built.decision.columns[0])))}" if call.group_by else ""
                        call.dated.append((label + group, str(_shown_value(day[0])), built.certificate["certificate_id"]))
            call.masked += [(label, str(row.get(mg.VALUE_COLUMN))) for index, row in enumerate(rows)
                            if index not in days and not _is_number(row.get(mg.VALUE_COLUMN))]
            bound = av.bind([row for row in rows if _is_number(row.get(mg.VALUE_COLUMN))], metric_id=spec.metric_id, unit=spec.unit,
                            label_column=built.decision.columns[0] if call.group_by else None, label=label, filters=applied, period=span,
                            certificate_id=built.certificate["certificate_id"], latest_day=call.latest_day)
            places = _places(spec.formula, self._connector.dialect, [m.column_type for m in used],
                             av.VerifierSettings.from_config(self._config), outer=two_steps.second if two_steps else "")
            bound = av.as_list([replace(claim, places=places) for claim in bound], av.VerifierSettings.from_config(self._config))
            if call.group_by:  # J6: the row label a user reads is words, never the id the plan marks such a group with
                named = [row for row in rows if _is_number(row.get(mg.VALUE_COLUMN))]  # the rows `bind` read, in their order
                columns_shown = built.decision.columns[:len(call.group_by)]  # first AND last name: one label of both, or two
                bound = [replace(claim, label=" ".join(_group_label(str(row.get(c))) for c in columns_shown if row.get(c) != ""))
                         for claim, row in zip(bound, named)]
            if call.group_by and len(builds) > 1:  # n10 point E: several measures in one breakdown: measure AND group on every number
                bound = [replace(claim, label=get_message(MSG_MEASURE_GROUP, measure=label, group=claim.label)) for claim in bound]
            claims += bound
        return claims

    @staticmethod
    def _two_periods(text: str, spans: Sequence[tuple[int, int]]) -> str:
        """The reason given for two periods, only as far as it is known: a why question is told that reasons cannot be explained
        yet; two periods joined by a word ("March and April") are a comparison; anything else (a dash, a slash) keeps the general
        text."""
        lang = language.load()
        if _asks_why(text):
            return MSG_WHY_UNSUPPORTED
        first, second = (sorted(spans) + [(0, 0), (0, 0)])[:2]
        joined = re.search(rf"(?<!\w)(?:{lang.alternatives(lang.joiner_words)})(?!\w)", text[first[1]:second[0]], re.IGNORECASE)
        return MSG_COMPARE_PERIODS if joined else av.MSG_REFUSED

    def _enough_persons(self, built: mb.Built, raw: Sequence[Mapping[str, Any]], rows: Sequence[Mapping[str, Any]],
                        call: _Call) -> tuple[list[Mapping[str, Any]], list[Mapping[str, Any]]]:
        """A place, category or status of persons groups and filters totals only: a group (or a filtered total) of fewer persons
        than the setting `min_persons_in_group` is not shown. What cannot be counted is not shown either."""
        crowd = {(d.table, d.column): d.persons for d in self._catalogue.model.dimensions if d.persons}
        crowd.update({(table, column): key for table, column, key in self._catalogue.person_amounts})
        plan = built.decision.plan
        if not crowd or plan is None:
            return list(raw), list(rows)
        tables = {t.alias_or_name: f"{t.db}.{t.name}" if t.db else t.name for t in plan.find_all(exp.Table)}
        hit = next(((c.table, crowd[(tables.get(c.table), c.name)]) for c in plan.find_all(exp.Column)
                    if (tables.get(c.table), c.name) in crowd), None)
        if hit is None:
            return list(raw), list(rows)
        least = int(self._service.engine_setting("generated_measures", "min_persons_in_group"))
        too_few = _Stop(Answer(ar.REFUSAL, message_id="CAT-REFUSE-TOO-FEW", message=get_message("CAT-REFUSE-TOO-FEW", k=least)))
        alias, key = hit
        here = [plan.args.get("from_") or plan.args.get("from"), *(plan.args.get("joins") or ())]
        if not isinstance(plan, exp.Select) or (call.plan is not None and call.plan.per) \
                or alias not in {part.this.alias_or_name for part in here if part is not None}:
            raise too_few
        width = len(call.group_by)
        one = exp.Star() if key == "*" else exp.Distinct(expressions=[exp.column(key, table=alias, quoted=True)])
        query = plan.copy()
        for part in ("order", "limit", "having"):
            query.set(part, None)
        query.set("expressions", [*(e.copy() for e in plan.expressions[:width]), exp.Count(this=one).as_("persons_in_group")])
        collect = getattr(self._tls, "persons_found", None)
        if collect is not None:  # only the groups that pass are read: the row limit of a source cuts none of them off
            query.set("having", exp.Having(this=exp.GTE(this=exp.Count(this=one.copy()), expression=exp.Literal.number(least))))
        names = (*built.decision.columns[:width], "persons_in_group")
        decision = mg.Decision(True, plan=mg._quote_reserved(query), columns=names)  # noqa: SLF001
        found = {tuple(str(row.get(n)) for n in names[:width]): int(row.get("persons_in_group") or 0)
                 for row in self._connector.execute_query(decision.sql(self._connector.dialect))}
        if collect is not None:  # `members_for_model`: the values that pass, read here and nowhere else
            collect.update(value for key, n in found.items() if n >= least for value in key)
            return [], []
        keep = [i for i, row in enumerate(raw) if found.get(tuple(str(row.get(n)) for n in names[:width]), 0) >= least]
        if not keep:
            raise too_few
        if len(keep) < len(raw):
            call.group_notes.append(AnswerNote("persons_too_few", (("k", least), ("n", len(raw) - len(keep))), "CAT-NOTE-TOO-FEW"))
        return [raw[i] for i in keep], [rows[i] for i in keep]

    def _group_row_count(self, built: mb.Built) -> int:
        """Count the complete grouped answer in SQL so a capped result can be labelled as partial."""
        if built.decision.plan is None:
            return 0
        grouped = built.decision.plan.copy().subquery("_GROUPED_ANSWER")
        query = exp.select(exp.Count(this=exp.Star()).as_("group_count")).from_(grouped)
        decision = mg.Decision(True, plan=mg._quote_reserved(query), columns=("group_count",))
        rows = self._release(self._connector.execute_query(decision.sql(self._connector.dialect)), decision)
        return int(rows[0]["group_count"]) if rows and rows[0].get("group_count") is not None else 0

    @staticmethod
    def _group_row_limit_note(group_count: int, row_limit: int) -> AnswerNote | None:
        if group_count <= row_limit:
            return None
        return AnswerNote("group_rows_limited", (("limit", row_limit), ("group_count", group_count)), "MSG-SEM-25")

    def _verified(self, route: ar.Route, claims: list[av.ClaimRecord], builds: Sequence[tuple[mb.MetricSpec, mb.Built]],
                  found: Sequence[tr.Passage], draft: Draft | None, call: _Call) -> Answer:
        # G5 SEAM: masking. Text, labels, ids and citations must be built field by field from allowed columns (shared G5 function).
        settings = av.VerifierSettings.from_config(self._config)
        parts = [av.render(claims, settings)] if claims else []
        parts += [f"{label}: {shown}" for label, shown in call.masked]  # released (masked) values: shown as released
        parts += [f"{p.text} [{p.passage_id}]" for p in found]
        rendered = "\n".join(parts)
        text = draft(rendered, claims, found) if draft else rendered
        verification = av.verify(
            text, claims, settings=settings, sensitive=self._sensitive, clock=self._clock,
            citations=[av.Citation(p.passage_id, p.text) for p in found], sources={p.passage_id: p.text for p in found},
            restricted_values=self._hidden(), known_values=self._values(call),
            scope_shown=bool(builds), today=self._today().isoformat(),  # every data answer is shown with its scope line, see _worded
        )
        if not verification.ok and (rendered or not call.dated):
            raise _Stop(Answer(route.kind, message_id=verification.message_id))
        # the dates come straight from the query, never from a draft or a model: added after the check of the figures
        text = "\n".join(part for part in (text, *(f"{label}: {day}" for label, day, _ in call.dated)) if part)
        labels = tuple(dict.fromkeys(note for _, built in builds for note in built.decision.notes))
        evidence = tuple(p.passage_id for p in found) + tuple(c.plan_certificate_id for c in claims) + tuple(c for _, _, c in call.dated)
        exact = tuple(kept for claim in claims if (kept := _exact(
            claim.label or claim.metric_id, av._shown(claim, settings) or "0", claim.raw_value,  # noqa: SLF001
            claim.unit in av._PERCENT_UNITS)))  # noqa: SLF001
        checked = tuple(CheckedFigure(claim.label or claim.metric_id, av._shown(claim, settings) or "0", claim.unit)
                        for claim in claims if claim.raw_value is not None)
        return replace(Answer(route.kind), text=text, evidence=evidence, labels=labels, exact_values=exact,
                       checked_figures=checked)

    def _record(self, principal_id: str, out: Answer, call: _Call, extra: Mapping[str, object] | None = None) -> None:
        """An audit failure raises, so nothing is returned unrecorded. Names typed by the user were cleaned before they got here."""
        if getattr(self._tls, "trial", False):  # run-ask-plan: a reading tried before it is offered; nothing is released
            return
        if getattr(self._tls, "quiet", False):  # an answer already given and recorded, read again for a follow-up
            return
        if out.message_id == MSG_UNCONFIRMED and out.resources:  # count31: what the admin's Yes is waited for, by number
            waiting_count.add(self._store, out.resources)
        notices = {"admin_notices": [km.redact_restricted(item, call.restricted_names)
                                     for item in self._catalogue.admin_notices]} if self._catalogue.admin_notices else {}
        self._write(_REFUSED if out.message_id else _RELEASED,
                    {"principal": principal_id, "route": out.kind, "message_id": out.message_id,
                     "admin_record": {key: km.redact_restricted(value, call.restricted_names)
                                      for key, value in out.admin_record.items()},
                     "evidence_count": len(out.evidence), "left_out": call.left_out,
                     "refused_words": [self._clean(w) for w in out.refused_words[: language.load().max_shown]
                                       if not km.find_restricted(w, call.restricted_names)], **notices,
                     **(extra or {})})

    def _record_failure(self, principal_id: str, error: Exception, call: _Call) -> None:
        """The error TYPE only: its text can carry SQL or values. Nothing was released."""
        self._write(_FAILED, {"principal": principal_id, "error_type": type(error).__name__, "released": False,
                              "left_out": call.left_out})

    def _write(self, kind: str, details: dict[str, object]) -> None:
        self._audit.record_event(
            # an answer is a local engine event written to the local audit store (the same convention as the knowledge store): never a
            # TDS connection of its own (deep-read 25)
            kind=kind, rule_id=_AUDIT_RULE, pid=os.getpid(), protocol=_AUDIT_PROTOCOL,
            remote_ip=str(self._config.get("network.engine_host")), remote_port=self._port, details=details,
        )
