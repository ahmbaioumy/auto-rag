"""FLOW's three-question benchmark and private known-number comparison."""

from __future__ import annotations

import logging
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

from autorag.engine import generated_measures as gm


class FlowChecks:
    def __init__(self, config: Any, answers: Any, knowledge: Any, publish_state: Any, model_service: Any = None) -> None:
        self.config, self.answers, self.knowledge, self.publish_state, self.model_service = config, answers, knowledge, publish_state, model_service

    def _say(self, key: str, **values: Any) -> str:
        return str(self.config.get_message(key, **values))

    @staticmethod
    def _data_version(answer: Any) -> str:
        handoff = getattr(answer, "handoff", None)
        pin = getattr(handoff, "pin", None)
        generation = getattr(pin, "generation", None)
        return str(generation) if generation is not None else ""

    @staticmethod
    def _counts(item: Any) -> bool:
        """A decision that gives a figure to ask for. "use" (smallest and largest only) and "hidden" give none."""
        return item.get("choice") in (gm.SUM, gm.AVG, gm.LAST)

    def _confirmed_measures(self, principal: str, data: Any = None) -> list[str]:
        found: list[str] = []
        if data is None:
            knowledge = self.knowledge() if callable(self.knowledge) else self.knowledge
            data = knowledge.columns(principal) if knowledge is not None else {}
        for _table, entries in data.get("tables", ()):
            for item in entries:
                proposal = item.get("proposal")
                name = str(getattr(proposal, "name", "") or getattr(proposal, "column", "")).strip()
                if self._counts(item) and name and name not in found:
                    found.append(name)
        return found

    def _test_ai(self) -> bool:
        """The model that is already loaded answers the test itself: a second copy beside it needs its memory twice."""
        running = getattr(self.model_service, "test_running", None)
        passed = running() if callable(running) else None
        if isinstance(passed, bool):
            return passed
        selected = self.model_service.snapshot().get("selected", {}) if self.model_service is not None else {}
        source = selected.get("source")
        if source == "local" and selected.get("model_file"):
            return bool(self.model_service.test_choice(source=source, model_file=selected["model_file"]))
        if source == "company" and selected.get("endpoint"):
            return bool(self.model_service.test_choice(source=source, endpoint=selected["endpoint"]))
        return False

    def benchmark(self, principal: str) -> dict[str, Any]:
        count = int(self.config.engine_setting("flow_checks", "benchmark_question_count"))
        try:
            ai_tested = self._test_ai()
        except Exception as error:
            logging.getLogger(__name__).warning("flow_ai_test_failed error_type=%s", type(error).__name__)
            ai_tested = False
        knowledge = self.knowledge() if callable(self.knowledge) else self.knowledge
        data = knowledge.columns(principal) if knowledge is not None else {}
        measures = self._confirmed_measures(principal, data)
        table_names = {table for table, entries in data.get("tables", ()) if not any(self._counts(item) for item in entries)}
        sizes = sorted(((name, rows) for name, rows in data.get("table_sizes", ())
                        if name in table_names and isinstance(rows, int)), key=lambda item: item[1], reverse=True)
        asked_of = lambda key, field, name: (self._say(key, **{field: name}), name)  # noqa: E731
        by_measure = [asked_of("UI-FLOW-QUESTION", "measure", name) for name in measures]
        by_table = [asked_of("UI-FLOW-TABLE-QUESTION", "table", name) for name, _rows in sizes]
        questions = by_measure[:count]
        questions += by_table[:count - len(questions)]
        # asked only when one of those is refused: further figures, further tables, then the rows of any other table
        others = [asked_of("UI-FLOW-TABLE-QUESTION", "table", name) for name, rows in data.get("table_sizes", ())
                  if name not in table_names and isinstance(rows, int)]
        spare = [item for item in (*by_measure[count:], *by_table, *others) if item not in questions][:2 * count]
        if not ai_tested:  # nothing is asked: the page still names the questions and what stops them
            reason = "UI-FLOW-AI-TEST-FAILED"
            self.publish_state.record_step("step_4a", False, reason)
            return {"ok": False, "message_id": reason,
                    "questions": [self._failed(question, reason, self._say(reason)) for question, _label in questions]}
        if not questions:
            self.publish_state.record_step("step_4a", False, "UI-FLOW-NO-OPEN-TABLES")
            return {"ok": False, "message_id": "UI-FLOW-NO-OPEN-TABLES"}
        good: list[dict[str, Any]] = []
        refused: list[dict[str, Any]] = []
        asked: list[dict[str, Any]] = []
        for number, (question, label) in enumerate((*questions, *spare)):
            if len(good) == count or (number >= len(questions) and not refused):
                break
            reading = self._read(principal, question, label)
            (good if reading["ok"] else refused).append(reading)
            asked.append(reading)
        # a question the check chose and the app can not calculate is replaced; with too few others it stays the reason
        passed = bool(good) and (len(good) == count or not refused)
        readings = good if passed else asked if len(asked) <= count else (refused + good)[:count]
        reason = "" if passed else refused[0]["message_id"]
        said = {}
        if reason and "{" in self._say(reason):  # a text with blanks is only whole as the app's answer said it
            said, reason = {"message": refused[0]["answer"]}, "UI-FLOW-CALC-NOT-CHECKED"
        self.publish_state.record_step("step_4a", passed, reason)
        return {"ok": passed, "message_id": reason or "UI-FLOW-CONNECTION-WORKS", "ai_tested": True,
                "questions": readings, **said}

    @staticmethod
    def _failed(question: str, message_id: str, answer: str) -> dict[str, Any]:
        return {"question": question, "ok": False, "message_id": message_id, "answer": answer, "checked_figures": ()}

    def _read(self, principal: str, question: str, label: str) -> dict[str, Any]:
        """One of the three questions: its checked figure, or the app's own words why there is none."""
        answer = self.answers.ask(principal, "", question, learn=False)
        reader = self._say("UI-FLOW-READER-AI") if getattr(answer, "ai_steps", None) else self._say("UI-FLOW-READER-APP")
        followed = False
        reading_question = question
        if getattr(answer, "choices", ()):
            reading_question = str(answer.choices[0].value)
            answer = self.answers.ask(principal, "", reading_question, learn=False)
            followed = True
        message_id = str(getattr(answer, "message_id", None) or "")
        if not message_id and (not getattr(answer, "checked_figures", ()) or not getattr(answer, "source_lines", ())
                               or any(not line.read_at for line in answer.source_lines)
                               or not self._data_version(answer)):
            message_id = "UI-FLOW-CALC-NOT-CHECKED"
        if message_id:
            said = str(getattr(answer, "message", "") or "") or self._say(message_id)
            choices = "; ".join(str(choice.value) for choice in getattr(answer, "choices", ()) or ())
            text = " ".join(part for part in (str(getattr(answer, "text", "") or ""), said, choices) if part)
            return {**self._failed(question, message_id, text), "reading_question": reading_question,
                    "reader": reader, "reading_reader": reader, "followed_reading": followed}
        return {"question": question, "ok": True, "message_id": "", "reading_question": reading_question,
                "followed_reading": followed, "reader": reader,
                "reading_reader": self._say("UI-FLOW-READER-AI") if getattr(answer, "ai_steps", None)
                else self._say("UI-FLOW-READER-APP"),
                "checked_figures": tuple({"name": label, "value": figure.displayed, "unit": figure.unit}
                                         for figure in answer.checked_figures)}

    def own_number(self, principal: str, question: str, expected: Decimal | str | None, unit: str,
                   reading_question: str = "") -> dict[str, Any]:
        if expected is None or not str(expected).strip():
            return {"status": "not_checked", "message_id": "UI-FLOW-NUMBER-ENTER"}
        if str(expected).strip() in str(question):
            return {"status": "not_checked", "message_id": "UI-FLOW-OWN-NUMBER-QUESTION-ONLY"}
        try:
            known_number = Decimal(str(expected).strip())
            if not known_number.is_finite():
                return {"status": "not_checked", "message_id": "UI-FLOW-NUMBER-ENTER"}
        except (InvalidOperation, ValueError):
            return {"status": "not_checked", "message_id": "UI-FLOW-NUMBER-ENTER"}
        answer = self.answers.ask(principal, "", reading_question or question, learn=False)
        refused = str(getattr(answer, "message_id", None) or "") == "CONFIRM-UNSUPPORTED"
        if refused and not reading_question and not getattr(answer, "choices", ()):
            # the AI's statement can not be calculated: the app's own reading is asked, without the AI
            answer = self.answers.ask(principal, "", question, learn=False, without_ai=True)
        if getattr(answer, "choices", ()) and not reading_question:
            return {"status": "choose_reading", "message_id": "UI-FLOW-CHOOSE-READING",
                    "choices": tuple(str(choice.value) for choice in answer.choices)}
        if getattr(answer, "message_id", None):
            said = str(getattr(answer, "message", "") or "")  # the text with its reason filled in
            return {"status": "not_checked", "message_id": str(answer.message_id), **({"message": said} if said else {})}
        figures = tuple(getattr(answer, "checked_figures", ()) or ())
        source_lines = tuple(getattr(answer, "source_lines", ()) or ())
        if len(figures) > 1:
            return {"status": "not_checked", "message_id": "UI-FLOW-NUMBER-ONE-FIGURE"}
        if len(figures) != 1 or not source_lines or any(not line.read_at for line in source_lines):
            return {"status": "not_checked", "message_id": "UI-FLOW-CALC-NOT-CHECKED"}
        data_version = self._data_version(answer)
        if not data_version:
            return {"status": "not_checked", "message_id": "UI-FLOW-CALC-NOT-CHECKED"}
        figure = figures[0]
        shown = str(figure.displayed).replace(",", "").removesuffix("%")
        places = len(shown.partition(".")[2]) if "." in shown else 0
        try:
            calculated = Decimal(shown)
            rounded_expected = Decimal(str(expected)).quantize(calculated, rounding=ROUND_HALF_UP)
        except (InvalidOperation, ValueError):
            return {"status": "not_checked", "message_id": "UI-FLOW-CALC-NOT-CHECKED"}
        difference = rounded_expected - calculated
        reading = tuple({"measure": str(line.measure), "filters": str(line.filters), "period": str(line.period),
                         "data_version": data_version, "read_at": str(line.read_at)}
                        for line in getattr(answer, "source_lines", ()))
        supplied_unit = str(unit).strip()
        app_unit = str(figure.unit).strip()  # a figure without a unit cannot contradict the unit a person typed
        same = difference == 0 and (not supplied_unit or not app_unit or supplied_unit.casefold() == app_unit.casefold())
        return {"status": "same" if same else "different",
                "message_id": "UI-FLOW-NUMBER-SAME" if same else "UI-FLOW-NUMBER-DIFFERENT",
                "expected": format(rounded_expected, f".{places}f"), "calculated": format(calculated, f".{places}f"),
                "difference": format(difference, f".{places}f"), "unit": supplied_unit or str(figure.unit),
                "calculated_unit": str(figure.unit),
                "reading": reading, "reader": self._say("UI-FLOW-READER-AI") if getattr(answer, "ai_steps", None)
                else self._say("UI-FLOW-READER-APP")}
