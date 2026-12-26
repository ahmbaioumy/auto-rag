"""--diagnose: for every AI reading, taken or not, record its form, every check that speaks against it, and what the engine
calculates for it (same user, same guarded path) against the key. Watches only: nothing of it goes to the user."""
from __future__ import annotations

import copy
import time
from typing import Any

import judge


class Recorder:
    def __init__(self, engine: Any, runner: Any, adapter: Any, user: str) -> None:
        self.engine, self.user = engine, user
        self.items: list[dict[str, Any]] = []
        self.seen: list[dict[str, Any]] = []
        self.calls = 0
        self._context: dict[str, Any] = {}
        self._error = ""
        self._wrap(engine._plan_way, runner, adapter)  # noqa: SLF001

    def _wrap(self, way: Any, runner: Any, adapter: Any) -> None:
        from autorag.engine import plan_list, plan_way

        complete = adapter.complete_json

        def watched_complete(*a: Any, **k: Any) -> Any:
            try:
                return complete(*a, **k)
            except Exception as exc:
                self._error = f"{type(exc).__name__}: {str(exc)[:160]}"
                raise

        adapter.complete_json = watched_complete
        plan_form = runner.plan_form

        def watched_form(question: str, principal_id: str, **more: Any) -> Any:
            self._error, began = "", time.monotonic()
            self.calls += 1
            asked = more["schema"].get("properties", {})
            item = {"kind": "rewrite" if "question" in asked else "think" if "thought" in asked else "form",
                    "raw": None, "error": "", "seconds": 0.0}
            self.items.append(item)
            try:
                reply = plan_form(question, principal_id, **more)
                item["raw"] = copy.deepcopy(reply)
                return reply
            finally:
                item["error"] = self._error
                item["seconds"] = round(time.monotonic() - began, 1)

        runner.plan_form = watched_form
        fit = plan_list.fit

        def watched_fit(question: str, seen: Any, *a: Any, **k: Any) -> Any:
            got = fit(question, seen, *a, **k)
            self.seen = copy.deepcopy(list(seen))
            self._context["shown"] = copy.deepcopy(list(got[1])) if got else []
            return got

        plan_list.fit = watched_fit
        model_plan = way._model_plan  # noqa: SLF001

        def watched_plan(question: str, principal_id: str, entries: Any, words: Any, planner: Any, again: bool,
                         values: Any = (), **more: Any) -> Any:
            self._context = {"question": question, "words": words, "values": list(values),
                             "whole": more.get("deadline") is not None}
            before = len(self.items)
            got = model_plan(question, principal_id, entries, words, planner, again, values, **more)
            for item in self.items[before:]:
                if item["kind"] != "think":
                    item.update(self._context, kind="direct" if self._context["whole"] else "plan")
            return got

        way._model_plan = watched_plan  # noqa: SLF001
        if hasattr(way, "_rewrite_candidates"):
            rewrite = way._rewrite_candidates  # noqa: SLF001

            def watched_rewrite(question: str, principal_id: str, words: Any, values: Any, planner: Any, direct: Any,
                                deadline: float) -> Any:
                before = len(self.items)
                got = rewrite(question, principal_id, words, values, planner, direct, deadline)
                for item in self.items[before:]:
                    item.update(question=question, words=words, values=list(values), whole=True,
                                shown=copy.deepcopy(list(direct.shown)), direct_form=copy.deepcopy(direct.form))
                return got

            way._rewrite_candidates = watched_rewrite  # noqa: SLF001
        if hasattr(way, "_read_words"):
            read_words_step = way._read_words  # noqa: SLF001

            def watched_words(question: str, principal_id: str, catalogue: Any, entries: Any, words: Any, values: Any,
                              planner: Any) -> Any:
                got = read_words_step(question, principal_id, catalogue, entries, words, values, planner)
                if got is not None:
                    for reading in got[0]:
                        self.items.append({"kind": "words", "raw": dict(reading), "error": "", "seconds": 0.0,
                                           "question": question, "words": words, "values": list(values), "whole": False,
                                           "entries": copy.deepcopy(list(entries)), "conditions": list(got[1]),
                                           "nothing": list(got[2]), "plan_way": plan_way.__name__})
                return got

            way._read_words = watched_words  # noqa: SLF001

    # ---- after the sentence --------------------------------------------------------------------------------------------

    def checks(self, question: str, form: dict[str, Any], shown: Any, seen: Any, values: Any, words: Any,
               whole: bool) -> tuple[list[list[str]], bool, dict[str, Any]]:
        """(every check against the form in the product's order, the product takes it, the completed form)."""
        from autorag.engine import catalogue as cg, plan_list, plan_rules, plan_way, question_plan as qp

        form = plan_rules.completed(question, plan_list.filled(form), seen, words)
        bound = plan_list.bound(question, form, seen, whole=whole)
        fails: list[list[str]] = []
        validated = plan_rules.validate_reading(question, form, seen, values, words) if whole else ()
        for reason in validated:
            said = ", ".join(plan_rules.unaccounted_words(question, form, seen, words)) if reason == "unused" else ""
            if reason == "filter":
                said = ", ".join(f"{f.get('column')}={f.get('value')}" for f in form["filters"])
            if reason == "period":
                said = f"form year={form.get('year')} month={form.get('month')}"
            fails.append([f"validate:{reason}", said])
        if form.get("column") == cg.NONE:
            fails.append(["no column (the AI names no figure)", ", ".join(form.get("words_not_understood", ()))])
            return fails, False, form
        work = copy.deepcopy(form)
        taken = plan_way.accepted(question, work, shown, words, bound.words)
        known = {x["id"]: x for x in qp.listed(shown)}
        entry = known.get(form.get("column", ""))
        named = [*(f["column"] for f in form["filters"]), *form["split"]]
        before = len(fails)
        if entry is None or any(n not in known and n not in (cg.YEAR, cg.MONTH) for n in named):
            fails.append(["accepted:column not in the list", ", ".join([form.get("column", ""), *named])])
        else:
            part = copy.deepcopy(form)
            explained = tuple(plan_way._said(question.casefold(), words["roles"].get(entry["role"], ())))  # noqa: SLF001
            per, its = plan_way._per(question, shown, words), part.pop("per", "")  # noqa: SLF001
            noun = next((e["name"] for e in shown if e["id"] == its and e["kind"] == plan_way.gm.TABLE), "")
            if not per and noun and part["operation"] in plan_way._SECOND and plan_list.found(question, noun):  # noqa: SLF001
                per = its
            if per:
                if part["operation"] not in plan_way._SECOND or per not in entry.get("parents", ()) \
                        or entry["role"] not in plan_way._ADDED:  # noqa: SLF001
                    fails.append(["accepted:per (two steps) not possible", str(per)])
                part["per"] = per
                explained = (*explained, *plan_way._per_words(question, per, shown, words))  # noqa: SLF001
            left = qp.unused(question, part, shown, words,
                             (*explained, *bound.words, *plan_way._related(question, part)))  # noqa: SLF001
            if left:
                fails.append(["accepted:word left over", ", ".join(left)])
            checked = {**part, "split": part["split"] or [per]} if per else part
            for code in qp.checks(question, checked, shown, words):
                if code not in ("unused", "operation"):
                    said = {"period": f"form year={form.get('year')} month={form.get('month')}",
                            "value": ", ".join(str(f["value"]) for f in form["filters"])}.get(code, "")
                    fails.append([f"accepted:{code}", said])
            if plan_way._other_thing(question, part, shown, words, bound.words):  # noqa: SLF001
                fails.append(["accepted:group of another thing", ", ".join(part["split"])])
            asked = [op for op, group in words["operations"].items() if plan_way._said(question.casefold(), group)]  # noqa: SLF001
            ranking = bool(plan_way._said(question.casefold(), words["rank"]))  # noqa: SLF001
            if asked and part["operation"] not in asked and not (part["operation"] == plan_way.gm.ROWS and ranking):
                fails.append(["accepted:operation word", f"asked {'/'.join(asked)}, form {part['operation']}"])
        mismatch = (taken is None) != (len(fails) > before)
        if mismatch:
            fails.append(["CHECK RECORD INCOMPLETE", f"product taken={taken is not None}"])
        return fails, taken is not None and not validated, form

    def calculated(self, form: dict[str, Any], key_rows: list[Any], kind: str) -> dict[str, str]:
        engine = self.engine
        engine._tls.catalogue = None  # noqa: SLF001
        try:
            answer = engine.calculate(form, self.user).answer
            if answer.message_id is not None:
                return {"verdict": "cannot", "answer": str(answer.message_id)}
            text = str(answer.text or "")
            right = kind == "answer" and judge._reply_matches({}, {"text": text, "visible": text}, key_rows)  # noqa: SLF001
            return {"verdict": "right" if right else "wrong", "answer": text[:200]}
        except Exception as exc:  # noqa: BLE001 - a form the engine can not even read
            return {"verdict": "cannot", "answer": f"{type(exc).__name__}: {str(exc)[:120]}"}
        finally:
            engine._tls.catalogue = None  # noqa: SLF001

    def finish(self, key_rows: list[Any], kind: str) -> list[dict[str, Any]]:
        out = []
        for item in self.items:
            if item["kind"] == "think":
                out.append(item)
                continue
            try:
                self._finish_one(item, key_rows, kind)
            except Exception as exc:  # noqa: BLE001 - the record says so, the run goes on
                item["fault"] = f"{type(exc).__name__}: {str(exc)[:200]}"
            item["shown"] = [e["id"] for e in item.get("shown", ())]
            for heavy in ("words", "entries"):
                item.pop(heavy, None)
            out.append(item)
        self.items = []
        return out

    def _finish_one(self, item: dict[str, Any], key_rows: list[Any], kind: str) -> None:
        from autorag.engine import catalogue as cg, plan_list, plan_rules, plan_way, read_words
        from autorag.engine import question_plan as qp

        if item["kind"] == "words":
            question, words, entries, reading = item["question"], item["words"], item["entries"], item["raw"]
            plans = [f for f, _ in plan_way.candidates(question, read_words.bound(entries, reading), item["values"], words,
                                                      [], read=tuple(reading)) if read_words.uses(f, reading)]
            item["fails"] = [["words:condition word", ", ".join(item["conditions"])]] if item["conditions"] else []
            if not plans:
                item["fails"].append(["words:no plan from this reading", str(reading)])
                item.update(verdict="cannot", answer="no plan")
                return
            item["form"] = plans[0]
            item.update(self.calculated(plans[0], key_rows, kind))
            return
        raw = item["raw"]
        if not isinstance(raw, dict):
            late = "Timeout" in item["error"] or "Deadline" in item["error"] or not item["error"]
            item["fails"] = [["no answer (time)" if late else "no answer (schema/broken form)", item["error"]]]
            item.update(verdict="none", answer="")
            return
        question, words, values = item["question"], item["words"], item["values"]
        shown = item["shown"]
        if item["kind"] != "rewrite":
            against: list[str] = []
            if item["kind"] == "direct" or "parts" in raw:  # as the product does: what the parts call not understood, and what they demand
                from autorag.engine import read_form

                against, raw = read_form.parts_against(raw), read_form.merged(raw)
            fails, taken, form = self.checks(question, raw, shown, self.seen, values, words, item["whole"])
            fails += [[f"parts:{reason}", ""] for reason in against]
            taken = taken and not against
            item.update(fails=fails, taken=taken, form=form)
            if form.get("column") == cg.NONE:
                item.update(verdict="cannot", answer="no column")
            else:
                item.update(self.calculated(form, key_rows, kind))
            return
        # the rewrite: the same steps as PlanWay._rewrite_candidates
        way = self.engine._plan_way  # noqa: SLF001
        protected = [value for _, value in values]
        protected.extend(plan_way.get_engine_setting("answer", "condition_words"))
        protected.extend(way._set("ask_back_never_correct_words"))  # noqa: SLF001
        protected.extend(words.get("deduction_words", ()))
        protected.extend(plan_way.language.load().months)
        for group in words["numbers"].values():
            protected.extend(group)
        rewritten = read_words.rewritten(question, raw.get("question"), tuple(dict.fromkeys(protected)))
        if rewritten is None:
            item.update(fails=[["rewrite: protected word or number lost", str(raw.get("question"))[:160]]],
                        verdict="cannot", answer="rewrite refused")
            return
        candidates = [f for f, _ in plan_way.candidates(rewritten, shown, values, words)]
        if not candidates:
            item.update(fails=[["rewrite: the code reads no plan from it", rewritten[:160]]], verdict="cannot",
                        answer="no plan")
            return
        direct = item.get("direct_form")
        results = []
        for candidate in candidates:
            form = plan_rules.completed(question, plan_list.filled(candidate), shown, words)
            bindings = plan_list.bound(question, form, shown, whole=True)
            fails = [[f"rewrite:validate:{r}", ", ".join(plan_rules.unaccounted_words(question, form, shown, words))
                      if r == "unused" else ""] for r in plan_rules.validate_reading(question, form, shown, values, words)]
            if plan_way.accepted(question, copy.deepcopy(form), shown, words, bindings.words) is None:
                fails.append(["rewrite:accepted", ", ".join(qp.unused(question, form, shown, words, bindings.words))])
            results.append({"form": form, "fails": fails, "taken": not fails,
                            "same_as_direct": bool(direct) and plan_rules.same_to_read(direct, form, shown),
                            **self.calculated(form, key_rows, kind)})
        best = next((r for r in results if r["taken"]), results[0])
        item.update(best, rewritten=rewritten, candidates=len(results), all=results[:6])
