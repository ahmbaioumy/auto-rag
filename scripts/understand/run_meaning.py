"""B4, way MEANING: the question against the readable names and meanings with the app's embedding adapter and a small English
ONNX model. The result is a suggestion (best N), never a direct answer. Usage: run_meaning.py [--second] [--tag t]."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

import psutil

import common

sys.path.insert(0, str(common.ROOT))
from autorag.engine import embedding_adapter as ea  # noqa: E402


def adapter(name: str):
    spec = common.CFG["embeddings"][name]
    target = common.folder("data_folder") / name
    for relative, sha in spec["files"].items():
        common.fetch(f"https://huggingface.co/{spec['repo']}/resolve/{spec['revision']}/{relative}", target / relative, sha)
    model, tokenizer = list(spec["files"])
    return ea.load_onnx_adapter(ea.VerifiedModelArtifacts(
        model_dir=target, model_file=target / model, tokenizer_file=target / tokenizer, dimension=spec["dimension"],
        model_format="onnx", file_hashes=dict(spec["files"])))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--second", action="store_true")
    parser.add_argument("--tag", default="first")
    args = parser.parse_args()
    out = common.folder("output_folder")
    many = common.setting("suggestions")
    for name in common.CFG["embeddings"]:
        model = adapter(name)
        for database in common.SECOND if args.second else common.DATABASES:
            data = json.loads((common.HERE / "lists" / f"{database}.json").read_text(encoding="utf-8"))
            spaces = {kind: (data[kind], model.embed([f"{i['name']}. {i['meaning']}" for i in data[kind]]))
                      for kind in ("figures", "groups")}
            runs = []
            for number, question in enumerate(common.questions(database), 1):
                began = time.perf_counter()
                vector = model.embed([question["question"]])[0]
                best = {}
                for kind, (items, vectors) in spaces.items():
                    scores = [sum(a * b for a, b in zip(vector, other)) for other in vectors]
                    order = sorted(range(len(items)), key=lambda i: -scores[i])[:many]
                    best[kind] = [items[i]["id"] for i in order]
                runs.append({"number": number, "question": question["question"], "seconds": time.perf_counter() - began, **best})
            memory = psutil.Process(os.getpid()).memory_info()
            facts = {"way": "meaning", "model": name, "database": database, "set": args.tag,
                     "licence": common.CFG["embeddings"][name]["licence"],
                     "cores": psutil.cpu_count(logical=False), "logical": os.cpu_count(),
                     "memory_mb": round(getattr(memory, "peak_wset", memory.rss) / 1048576), "runs": runs}
            (out / f"meaning-{args.tag}-{name}-{database}.json").write_text(json.dumps(facts, indent=1), encoding="utf-8")
            print(name, database, "done", flush=True)


if __name__ == "__main__":
    main()
