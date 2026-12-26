"""AppContainer child entry point. This module runs with an explicit module allowlist and no network capabilities."""

from __future__ import annotations

import json
import importlib.abc
import importlib.machinery
import os
import sys
from collections import OrderedDict
from pathlib import Path
from typing import Any

_DLL_DIR_HANDLES: list[Any] = []


def _initialize_imports() -> dict[str, Any]:
    payload = json.loads(sys.argv[1])
    repo_root = Path(payload["repo_root"]).resolve()
    allowed = {name: Path(path).resolve() for name, path in payload["module_paths"].items()}
    standard = [Path(path).resolve() for path in sys.path if path and "site-packages" not in path.casefold()]
    sys.path[:] = [str(repo_root), *(str(path) for path in standard)]
    for path in allowed.values():
        sibling_libs = path.parent / f"{path.name}.libs"
        if sibling_libs.is_dir() and hasattr(os, "add_dll_directory"):
            _DLL_DIR_HANDLES.append(os.add_dll_directory(str(sibling_libs)))

    class _AllowedImports(importlib.abc.MetaPathFinder):
        def find_spec(self, fullname: str, path: Any = None, target: Any = None) -> Any:
            if fullname in allowed:
                package_path = allowed[fullname]
                return importlib.machinery.PathFinder.find_spec(fullname, [str(package_path.parent)], target)
            if path is not None and any(fullname[:len(name)] == name and fullname[len(name):len(name) + 1] == "."
                                        for name in allowed):
                return importlib.machinery.PathFinder.find_spec(fullname, path, target)
            return None

    sys.meta_path[:] = [importlib.machinery.BuiltinImporter, importlib.machinery.FrozenImporter,
                        _AllowedImports(), importlib.machinery.PathFinder]
    return payload


def _run(payload: dict[str, Any]) -> None:
    from autorag.engine import embedding_adapter
    from autorag.engine.config import ConfigService

    service = ConfigService()
    setting = service.engine_setting
    model_dir = Path(payload["model_path"])
    manifest = Path(payload["manifest_path"])
    pins = setting("meaning_ranker", "model_pins")
    artifacts = embedding_adapter.verify_model_manifest(
        model_dir,
        expected_hashes=pins,
        manifest_file=manifest,
        svc=service,
    )
    # The public adapter loader refuses if a web client is installed in its interpreter. This worker has a
    # deliberately filtered sys.path and zero AppContainer capabilities, so the guard itself still passes here.
    adapter = embedding_adapter.load_onnx_adapter(artifacts, svc=service)
    def fit(text: str) -> str:  # a text longer than the model reads is cut, never a failure
        while len(adapter._unbounded_tokenizer.encode(text).ids) > adapter._max_seq_length:
            text = text[: len(text) // 2]
        return text

    text_vectors: OrderedDict[str, list[float]] = OrderedDict()
    cache_limit = setting("meaning_ranker", "text_cache_entries_max")
    cache_limit = cache_limit["default"] if isinstance(cache_limit, dict) else cache_limit
    sys.stdout.write(json.dumps({"ready": True}) + "\n")
    sys.stdout.flush()
    for line in sys.stdin:
        try:
            request = json.loads(line)
            texts = request.get("texts", request.get("prepare_texts", []))
            missing = list(dict.fromkeys(text for text in texts if text not in text_vectors))
            if missing:
                text_vectors.update(zip(missing, adapter.embed([fit(text) for text in missing])))
            for text in texts:
                text_vectors.move_to_end(text)
            while len(text_vectors) > cache_limit:
                text_vectors.popitem(last=False)
            if "prepare_texts" in request:
                sys.stdout.write(json.dumps({"prepared": len(texts)}) + "\n")
                sys.stdout.flush()
                continue
            vectors = adapter.embed([fit(question) for question in request["questions"]])
            scores = [[sum(left * right for left, right in zip(vector, text_vectors[text])) for text in texts]
                      for vector in vectors]
            sys.stdout.write(json.dumps({"scores": scores}) + "\n")
            sys.stdout.flush()
        except Exception:
            sys.stdout.write(json.dumps({"scores": []}) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    try:
        _run(_initialize_imports())
    except BaseException as error:  # the app's log says why the model did not start
        sys.stdout.write(json.dumps({"ready": False, "error": f"{type(error).__name__}: {error}"[:600]}) + "\n")
        sys.stdout.flush()
