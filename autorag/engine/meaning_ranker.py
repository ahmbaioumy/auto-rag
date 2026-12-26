"""Out-of-process semantic ranking for catalogue entries, isolated by the existing AppContainer worker."""

from __future__ import annotations

import importlib.util
import json
import logging
import math
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable, Sequence

from autorag.engine import appcontainer_worker
from autorag.engine import embedding_adapter
from autorag.engine.config import ConfigService, _REPO_ROOT

_LOG = logging.getLogger("autorag.meaning")


class MeaningUnavailable(RuntimeError):
    """The isolated ranker could not start or did not return a valid score vector."""


def _value(service: ConfigService, key: str) -> Any:
    raw = service.engine_setting("meaning_ranker", key)
    return raw.get("default") if isinstance(raw, dict) and "default" in raw else raw


def _child_import_paths(service: ConfigService) -> dict[str, Path]:
    paths: dict[str, Path] = {}
    for name in _value(service, "child_imports"):
        spec = importlib.util.find_spec(str(name))
        if spec is None:
            raise MeaningUnavailable()
        if spec.submodule_search_locations:
            locations = list(spec.submodule_search_locations)
            if len(locations) != 1:
                raise MeaningUnavailable()
            paths[str(name)] = Path(locations[0]).resolve()
        elif spec.origin:
            paths[str(name)] = Path(spec.origin).resolve()  # a module of one file (typing_extensions)
    return paths


def rank_visible_terms(terms: Sequence[str], entries: Sequence[dict[str, Any]], ranker: Any,
                       cached_texts: dict[str, str] | None = None) -> list[dict[str, float]]:
    """For each term the score of each entry, in ONE call. Only entries already filtered through the caller's current table
    and column ACLs are sent."""
    texts = ([cached_texts[str(entry["id"])] for entry in entries] if cached_texts is not None else
             [f"{entry['name']} of {entry['table']}. {entry.get('meaning', '')}" for entry in entries])
    rows = ranker.rank_many(list(terms), texts)
    if len(rows) != len(terms) or any(len(row) != len(entries) or any(
            not isinstance(score, (int, float)) or not math.isfinite(score) for score in row) for row in rows):
        raise ValueError("meaning ranker returned invalid scores")
    return [{str(entry["id"]): float(score) for entry, score in zip(entries, row)} for row in rows]


class MeaningRanker:
    """One persistent, zero-capability worker with a bounded request time and explicit teardown."""

    def __init__(self, service: ConfigService | None = None, *, worker_factory: Callable[[], Any] | None = None,
                 timeout_sec: float | None = None, model_path: str | Path | None = None) -> None:
        self.service = service or ConfigService()
        self.timeout_sec = float(timeout_sec if timeout_sec is not None else _value(self.service, "rank_timeout_sec"))
        self.model_path = model_path
        self._worker_factory = worker_factory
        self._worker: Any = None
        self._work_dir: tempfile.TemporaryDirectory[str] | None = None
        self._lock = threading.Lock()
        self._failures = 0
        self._restarting = False
        self._closed = False
        self._unavailable = not bool(_value(self.service, "enabled"))

    def _failure_limit(self) -> int:
        return int(_value(self.service, "failures_before_disable"))

    def _failed(self, error: BaseException) -> None:
        self._failures += 1
        if self._failures >= self._failure_limit():
            self._unavailable = True
            self._hint(error)
            return
        if not self._restarting and not self._unavailable:
            self._restarting = True
            threading.Thread(target=self._restart, daemon=True, name="meaning-ranker-restart").start()

    def _restart(self) -> None:
        try:
            with self._lock:
                if not self._unavailable and self._worker is None:
                    self._start()
        except Exception as error:
            self._failed(error)
        finally:
            self._restarting = False

    def _discard_worker(self) -> None:
        if self._worker is not None:
            self._worker.teardown()
            self._worker = None
        if self._work_dir is not None:
            self._work_dir.cleanup()
            self._work_dir = None

    def _hint(self, error: BaseException) -> None:
        _LOG.warning("%s (%s: %s)", self.service.get_message("PLAN-MEANING-OFFLINE"), type(error).__name__, error)

    def _start(self) -> Any:
        if self._worker is not None:
            return self._worker
        if self._unavailable:
            raise MeaningUnavailable()
        if self._worker_factory is not None:
            self._worker = self._worker_factory()
            return self._worker
        model_raw = str(self.model_path if self.model_path is not None else _value(self.service, "model_path"))
        model_dir = Path(model_raw)
        if not model_dir.is_absolute():
            model_dir = _REPO_ROOT / model_dir
        model_dir = model_dir.resolve()
        script = (_REPO_ROOT / str(_value(self.service, "worker_script"))).resolve()
        module_paths = _child_import_paths(self.service)
        python = Path(sys.executable).resolve()
        manifest = Path(str(_value(self.service, "manifest_path")))
        if not manifest.is_absolute():
            manifest = _REPO_ROOT / manifest
        # folder and hashes are checked HERE: inside the AppContainer the folders above cannot be looked at
        found = embedding_adapter.verify_model_manifest(
            model_dir, expected_hashes=self.service.engine_setting("meaning_ranker", "model_pins"),
            manifest_file=manifest.resolve(), svc=self.service)
        artifacts = {"model_dir": str(found.model_dir), "model_file": str(found.model_file),
                     "tokenizer_file": str(found.tokenizer_file), "dimension": found.dimension,
                     "model_format": found.model_format, "file_hashes": found.file_hashes}
        payload = json.dumps({"repo_root": str(_REPO_ROOT), "artifacts": artifacts,
                              "module_paths": {name: str(path) for name, path in module_paths.items()}})
        work = tempfile.TemporaryDirectory(prefix=str(_value(self.service, "worker_temp_prefix")))
        self._work_dir = work
        try:
            worker = appcontainer_worker.launch_worker(
                executable=python,
                args=("-I", "-S", str(script), payload),
                # a folder inside the Python folder is already granted with it: every extra grant costs seconds at the start
                runtime_dirs=(Path(sys.prefix), _REPO_ROOT, *(p if p.is_dir() else p.parent for p in module_paths.values()
                                                              if not p.is_relative_to(Path(sys.prefix).resolve()))),
                model_dirs=(model_dir,),
                input_dirs=(),
                work_dir=Path(work.name),
                svc=self.service,
            )
        except Exception:
            work.cleanup()
            self._work_dir = None
            raise
        try:
            ready = json.loads(worker.read_line(timeout_sec=float(_value(self.service, "startup_timeout_sec"))))
            if not isinstance(ready, dict) or ready.get("ready") is not True:
                raise MeaningUnavailable(str(ready.get("error", "")) if isinstance(ready, dict) else "")
        except Exception:
            worker.teardown()
            work.cleanup()
            self._work_dir = None
            raise
        self._worker = worker
        return worker

    def rank(self, question: str, texts: Sequence[str]) -> list[float]:
        return self.rank_many([question], texts)[0]

    def rank_many(self, questions: Sequence[str], texts: Sequence[str]) -> list[list[float]]:
        if not texts or not questions:
            return [[] for _ in questions]
        if self._unavailable or not self._lock.acquire(timeout=self.timeout_sec):
            raise MeaningUnavailable()
        if self._worker is None and self._worker_factory is None:  # a question never waits for the model to start
            self._lock.release()
            raise MeaningUnavailable()
        try:
            if self._unavailable:
                raise MeaningUnavailable()
            worker = self._start()
            worker.write_line(json.dumps({"questions": list(questions), "texts": list(texts)}, ensure_ascii=False))
            response = json.loads(worker.read_line(timeout_sec=self.timeout_sec))
            scores = response.get("scores") if isinstance(response, dict) else None
            if not isinstance(scores, list) or len(scores) != len(questions):
                raise MeaningUnavailable()
            if any(not isinstance(row, list) or len(row) != len(texts) or any(
                    isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(score)
                    for score in row) for row in scores):
                raise MeaningUnavailable()
            self._failures = 0
            return [[float(score) for score in row] for row in scores]
        except Exception as error:
            self._discard_worker()
            self._failed(error)
            raise MeaningUnavailable() from error
        finally:
            self._lock.release()

    def prepare(self, texts: Sequence[str]) -> None:
        """Pre-embed one Build's immutable catalogue text before any question is asked."""
        if not texts:
            return
        if not self._lock.acquire(timeout=float(_value(self.service, "prepare_timeout_sec"))):
            raise MeaningUnavailable()
        try:
            if self._unavailable:
                raise MeaningUnavailable()
            worker = self._start()
            worker.write_line(json.dumps({"prepare_texts": list(texts)}, ensure_ascii=False))
            response = json.loads(worker.read_line(timeout_sec=float(_value(self.service, "prepare_timeout_sec"))))
            if not isinstance(response, dict) or response.get("prepared") != len(texts):
                raise MeaningUnavailable()
            self._failures = 0
        except Exception as error:
            self._discard_worker()
            self._failed(error)
            raise MeaningUnavailable() from error
        finally:
            if self._closed:
                self._discard_worker()
            self._lock.release()

    def close(self) -> None:
        """Never waits for a preparation that is running: that one ends the process itself when it is done."""
        self._closed = True
        self._unavailable = True
        if self._lock.acquire(blocking=False):
            try:
                self._discard_worker()
            finally:
                self._lock.release()


def semantic_order(entries: Sequence[dict[str, Any]], scores: Sequence[float], *, minimum_score: float) -> list[dict[str, Any]]:
    """Keep qualifying semantic matches in descending score order; equal scores retain catalogue order."""
    if len(entries) != len(scores):
        raise ValueError
    indexed = [(index, entry, float(score)) for index, (entry, score) in enumerate(zip(entries, scores))
               if math.isfinite(float(score)) and float(score) >= minimum_score]
    indexed.sort(key=lambda item: (-item[2], item[0]))
    return [entry for _, entry, _ in indexed]


__all__ = ["MeaningRanker", "MeaningUnavailable", "rank_visible_terms", "semantic_order"]
