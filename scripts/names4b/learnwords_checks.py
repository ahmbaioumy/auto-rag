"""Validated, persistent everyday names for catalogue entries, suggested by the selected local model."""
from __future__ import annotations

import json
import hashlib
import os
import re
import tempfile
import threading
from pathlib import Path
from typing import Any, Mapping, Sequence

AI_ORIGIN = "suggested by the AI"
ADMIN_ORIGIN = "added by the admin"
_ENTRY_WORDS = re.compile(r"[^\W_]+", re.UNICODE)


def reply_schema(entries: Sequence[Mapping[str, Any]], max_terms: int, max_length: int) -> dict[str, Any]:
    """Fixed model reply: only catalogue ids and short strings; no rows or values are supplied."""
    ids = [str(entry["id"]) for entry in entries if _usable(entry)]
    phrase = {"type": "string", "minLength": 1, "maxLength": max_length}
    return {"type": "object", "properties": {"items": {"type": "array", "maxItems": len(ids), "items": {
        "type": "object", "properties": {"target": {"type": "string", "enum": ids},
            "words": {"type": "array", "maxItems": max_terms, "items": phrase},
            "verbs": {"type": "array", "maxItems": max_terms, "items": phrase}},
        "required": ["target", "words", "verbs"], "additionalProperties": False}}},
        "required": ["items"], "additionalProperties": False}


def _usable(entry: Mapping[str, Any]) -> bool:
    return entry.get("role") != "personal" and bool(entry.get("operations") or entry.get("waiting") or entry.get("group"))


def _contains(text: str, phrase: str) -> bool:
    return bool(re.search(rf"(?<![\w-]){re.escape(phrase)}(?![\w-])", text, re.IGNORECASE))


def _blocked_terms(entries: Sequence[Mapping[str, Any]], target: str, conditions: Sequence[str],
                   words: Mapping[str, Any]) -> tuple[str, ...]:
    blocked = list(conditions)
    from autorag.engine import language
    blocked.extend(language.load().months)
    for key in ("time", "rank", "rank_by_group", "numbers", "figure_words", "personal", "operations", "split",
                "relative_periods"):
        value = words.get(key, ())
        if isinstance(value, Mapping):
            blocked.extend(str(item) for item in value)
            blocked.extend(str(item) for group in value.values() for item in group)
        else:
            blocked.extend(str(item) for item in value)
    for entry in entries:
        if str(entry["id"]) != target:
            blocked.extend((str(entry.get("id", "")), str(entry.get("name", ""))))
    return tuple(item for item in blocked if item)


def validate_reply(reply: Any, entries: Sequence[Mapping[str, Any]], *, max_terms: int, conditions: Sequence[str] = (),
                   words: Mapping[str, Any] | None = None, stored_values: Sequence[str] = ()) -> list[dict[str, str]] | None:
    """Return safe target-term pairs, None for malformed/unsafe replies. Ambiguous words stay attached to both targets."""
    if not isinstance(reply, dict) or set(reply) != {"items"} or not isinstance(reply["items"], list):
        return None
    if words is None:
        from autorag.engine.config import get_engine_setting
        words = get_engine_setting("answer", "question_plan_words")
    if not conditions:
        from autorag.engine.config import get_engine_setting
        conditions = get_engine_setting("answer", "condition_words")
    usable = {str(entry["id"]): entry for entry in entries if _usable(entry)}
    output: list[dict[str, str]] = []
    terms_seen: set[tuple[str, str]] = set()
    targets_seen: set[str] = set()
    for item in reply["items"]:
        if not isinstance(item, dict) or set(item) != {"target", "words", "verbs"}:
            return None
        target, aliases, verbs = item["target"], item["words"], item["verbs"]
        if not isinstance(target, str) or target not in usable or not isinstance(aliases, list) or not isinstance(verbs, list):
            return None
        if target in targets_seen:
            return None
        targets_seen.add(target)
        if len(aliases) + len(verbs) > max_terms or any(not isinstance(term, str) or not term.strip() for term in aliases + verbs):
            return None
        blocked = (*_blocked_terms(entries, target, conditions, words or {}), *stored_values)
        for term in (*aliases, *verbs):
            clean = " ".join(term.split())
            tokens = _ENTRY_WORDS.findall(clean)
            if not tokens or len(tokens) > 3 or any(_contains(clean, bad) for bad in blocked):
                return None
            pair = (target, clean.casefold())
            if pair not in terms_seen:
                terms_seen.add(pair)
                output.append({"target": target, "word": clean, "origin": AI_ORIGIN})
    return output


def merge_target_terms(saved: Sequence[Mapping[str, Any]], current: Sequence[Mapping[str, Any]]) -> list[str]:
    """Admin terms take precedence over AI suggestions for the same target."""
    admin = {str(item["word"]).casefold() for item in current if item.get("origin") == ADMIN_ORIGIN}
    return list(dict.fromkeys(str(item["word"]) for item in (*saved, *current)
                              if item.get("origin") == ADMIN_ORIGIN or str(item["word"]).casefold() not in admin))


def changed_targets(old: str, now: Mapping[str, str], before: Mapping[str, str]) -> tuple[str, ...]:
    return tuple(target for target, mark in now.items() if before.get(target) != mark or (not old and mark))


def entry_mark(entry: Mapping[str, Any], source_id: str) -> str:
    material = (source_id, entry["id"], entry["name"], entry["meaning"], entry["role"],
                entry["operations"], entry["waiting"])
    return hashlib.sha256(json.dumps(material, sort_keys=True).encode("utf-8")).hexdigest()


class EverydayWordStore:
    """Small JSON knowledge layer. Removed terms stay removed across a re-learn for the same target mark."""
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.RLock()
        self._data: dict[str, Any] = {"status": "not learned", "marks": {}, "terms": [], "removed": []}

    def load(self) -> None:
        with self._lock:
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and all(isinstance(data.get(key), expected) for key, expected in
                                                  (("status", str), ("marks", dict), ("terms", list), ("removed", list))):
                    self._data = data
            except (OSError, ValueError, TypeError):
                return

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(dir=self.path.parent, prefix=self.path.name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                json.dump(self._data, stream, ensure_ascii=False, sort_keys=True)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name, self.path)
        finally:
            if os.path.exists(name):
                os.unlink(name)

    def replace(self, mark: str, terms: Sequence[Mapping[str, Any]], *, targets: Sequence[str] | None = None) -> None:
        with self._lock:
            removed = set(self._data["removed"])
            changed = set(targets or (item["target"] for item in terms))
            kept = [item for item in self._data["terms"]
                    if item.get("target") not in changed or item.get("origin") == ADMIN_ORIGIN]
            kept.extend(item for item in terms if (item["target"], item["word"].casefold()) not in removed)
            self._data.update(status="ready", terms=kept)
            self._data["marks"] = dict(self._data["marks"], **{target: mark for target in changed})
            self._save()

    def add(self, target: str, word: str, *, origin: str = ADMIN_ORIGIN) -> None:
        clean = " ".join(word.split())
        with self._lock:
            self._data["terms"] = [item for item in self._data["terms"]
                                   if not (item["target"] == target and item["word"].casefold() == clean.casefold())]
            self._data["terms"].append({"target": target, "word": clean, "origin": origin})
            self._data["removed"] = [pair for pair in self._data["removed"] if pair != [target, clean.casefold()]]
            self._data["status"] = "ready"
            self._save()

    def delete(self, target: str, word: str) -> None:
        folded = word.casefold()
        with self._lock:
            self._data["terms"] = [item for item in self._data["terms"]
                                   if not (item["target"] == target and item["word"].casefold() == folded)]
            pair = [target, folded]
            if pair not in self._data["removed"]:
                self._data["removed"].append(pair)
            self._save()

    def words_for(self, target: str) -> tuple[str, ...]:
        with self._lock:
            found = [item for item in self._data["terms"] if item.get("target") == target]
            return tuple(merge_target_terms((), found))

    def status(self, mark: str = "") -> str:
        with self._lock:
            if mark and mark not in self._data["marks"].values():
                return "not learned"
            return str(self._data["status"])

    def target_mark(self, target: str) -> str:
        with self._lock:
            return str(self._data["marks"].get(target, ""))

    def ready_for(self, targets: Mapping[str, str]) -> bool:
        with self._lock:
            return bool(targets) and all(self._data["marks"].get(target) == mark for target, mark in targets.items())

    def confirm(self, targets: Sequence[tuple[str, str]]) -> None:
        confirmed = set(targets)
        with self._lock:
            self._data["terms"] = [dict(item, confirmed=True)
                                   if (item.get("target"), str(item.get("word", "")).casefold()) in confirmed
                                   else item for item in self._data["terms"]]
            self._save()

    def terms(self) -> tuple[dict[str, str], ...]:
        with self._lock:
            return tuple(dict(item) for item in self._data["terms"])



def matched_targets(question: str, terms: Sequence[Mapping[str, Any]]) -> tuple[str, ...]:
    """Whole-word matches only; caller must route every match through its normal confirmation buttons."""
    return tuple(dict.fromkeys(str(item["target"]) for item in terms
                               if isinstance(item.get("word"), str) and _contains(question, item["word"])))


def matches_for(question: str, terms: Sequence[Mapping[str, Any]]) -> tuple[dict[str, str], ...]:
    return tuple(dict(item) for item in terms if isinstance(item.get("word"), str) and _contains(question, item["word"]))


def validate_admin_word(target: str, word: str, entries: Sequence[Mapping[str, Any]], *,
                        conditions: Sequence[str], words: Mapping[str, Any],
                        stored_values: Sequence[str] = ()) -> str | None:
    """Normalize an admin term and reject a condition, period, rank, other entry name, or personal target."""
    usable = {str(entry["id"]): entry for entry in entries if _usable(entry)}
    clean = " ".join(word.split())
    if target not in usable or not clean:
        return None
    blocked = (*_blocked_terms(entries, target, conditions, words), *stored_values)
    if any(_contains(clean, item) for item in blocked):
        return None
    return clean
