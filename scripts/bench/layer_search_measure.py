"""laysearch: the search in the layer over the known questions of contact centre and repairs (76), with 0, 200 and 1000
extra figures of invented businesses.

  prepare --out DIR                               the questions and the layers, written to DIR/inputs.json
  run --model minilm|bge-m3|none --out DIR        reads them; needs nothing of the menu test for minilm

minilm: the app's embedding adapter (OnnxEmbeddingAdapter) over the small ONNX model of scripts/understand.
bge-m3: the embedding server of the menu test. none: words only. Measurement only; nothing here is part of the app."""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import platform
import re
import shutil
import statistics
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))

from autorag.engine import embedding_adapter as ea  # noqa: E402
from autorag.engine import layer_search as ls  # noqa: E402

EXTRAS = (0, 200, 1000)
LENGTHS = (10, 20, 40)
EVERY = 5000
NEEDS = ("open",)


def figure(ident: str, source: str, name: str, meaning: str, unit: str) -> ls.Entry:
    return ls.Entry(ls.FIGURE, ident, source, (name, meaning, unit), NEEDS)


def value(source: str, column: str, text: str) -> ls.Entry:
    return ls.Entry(ls.VALUE, f"{column}={text}", source, (text,), NEEDS, source, column)


def invented(count: int) -> list[ls.Entry]:
    """The first `count` extra figures with the stored values of their businesses: the 200 of arm M2, then 800 more."""
    lines = []
    for path in (HERE / "target80_menu_data" / "decoys.txt", HERE / "layer_search_data" / "businesses.txt"):
        lines += [x for x in path.read_text(encoding="utf-8").splitlines() if x and not x.startswith("#")]
    out: list[ls.Entry] = []
    figures = 0
    for number, line in enumerate(lines):
        if figures >= count:
            break
        trade, record, first, second, named = line.split("|")
        for column, values in (x.split(": ") for x in (first, second)):
            out += [value(trade, column, v) for v in values.split(", ")]
        for item in named.split(";"):
            if figures >= count:
                break
            name, unit = item.strip().split("=")
            ident = f"x{number}-{trade}-{re.sub(r'[^a-z]+', '-', name.casefold()).strip('-')}"
            meaning = f"{name} ({trade})" if number < 20 else f"{name}, counted per {record} of the {trade}"
            out.append(figure(ident, trade, name, meaning, unit))
            figures += 1
    if figures != count:
        raise SystemExit(f"only {figures} extra figures in the files, {count} asked")
    return out


def real(company) -> list[ls.Entry]:
    out = [figure(i, f["source"], f["name"], f["meaning"], f["unit"]) for i, f in company.figures.items()]
    seen = {}
    for key, source in company.sources.items():
        for column, values in source["values"].items():
            for text in values:
                seen.setdefault((column, text), value(key, column, text))
    return out + list(seen.values())


def questions(work: Path) -> tuple[list[dict], dict]:
    """The 76 with their turns twice: continuous (every earlier question of the business, as the menu test asked them)
    and conversation (only the turns of its own conversation), and what is due."""
    import target80_menu as M
    import target80_second as T

    keys = M.keys_of(work)
    rows = M.part_questions("a") + M.part_questions("b")
    own = {}
    for name in ("contact", "repairs"):
        marked = T.marked(name)
        for at, q in enumerate(marked):
            own[name, q["id"]] = [t["text"] for t in T.turns_for(marked, at, "marked")]
    for q in rows:
        q["conversation"] = own.get((q["set"], q["id"]), q["turns"])
        key = keys[q["set"], q["id"]][4] or {}
        q["figures"] = list(dict.fromkeys(leg["figure"] for leg in key.get("legs", [])))
        q["legs"] = len(key.get("legs", []))
        values = []
        for leg in key.get("legs", []):
            for column, wanted in {**(leg.get("where") or {}), **(leg.get("share") or {})}.items():
                values += [(column, v) for v in wanted if isinstance(v, str)]
        q["values"] = list(dict.fromkeys(values))
    return rows, keys


def share(found: list[bool]) -> dict:
    return {"found": sum(found), "n": len(found), "percent": round(100 * sum(found) / len(found), 1) if found else None}


def score(asked: list[dict], lists: list[tuple[list[str], list[str]]], length: int) -> dict:
    figures, values, compared = [], [], []
    for q, (got, got_values) in zip(asked, lists):
        top, top_values = set(got[:length]), set(got_values[:length])
        figures += [f in top for f in q["figures"]]
        values += [f"{c}={v}" in top_values for c, v in q["values"]]
        if q["legs"] > 1:  # two sides: every figure and every stored value of both
            compared.append(set(q["figures"]) <= top and {f"{c}={v}" for c, v in q["values"]} <= top_values)
    return {"figure": share(figures), "value": share(values), "comparison": share(compared)}


def measure(layer: ls.Layer, asked: list[dict], way: str, turns: str) -> tuple[list, list[float]]:
    lists, times = [], []
    for q in asked:
        began = time.perf_counter()
        got = layer.search(q[turns], lambda needs: True, way=way, limit=EVERY)  # the whole ranking: a short list is its start
        times.append(1000 * (time.perf_counter() - began))
        lists.append(([h.ident for h in got.of(ls.FIGURE)], [h.ident for h in got.of(ls.VALUE)]))
    return lists, times


def prepare(out: Path) -> None:
    """Everything that needs the menu test and its databases, in a process of its own."""
    import target80_menu as M
    import target80_second as T
    import target80c_repairs as R

    work = out / "work"
    asked, _ = questions(work)
    fix = R.parsed(M.config("jobs.json")["repairs"])
    companies = {name: [vars(e) for e in real(T.company(T.figures_of(name), M.database_of(name, work), fix))]
                 for name in ("contact", "repairs")}
    (out / "inputs.json").write_text(json.dumps({"questions": asked, "companies": companies}, ensure_ascii=False),
                                     encoding="utf-8")


def run(args, embed, model_bytes: int) -> dict:
    inputs = json.loads((args.out / "inputs.json").read_text(encoding="utf-8"))
    asked = inputs["questions"]
    companies = {name: [ls.Entry(**{**e, "texts": tuple(e["texts"]), "needs": tuple(e["needs"])}) for e in entries]
                 for name, entries in inputs["companies"].items()}
    ways = ("words",) if embed is None else ls.WAYS
    result = {"model": args.model, "machine": f"{platform.processor()}", "model_bytes": model_bytes,
              "questions": len(asked), "sizes": [], "scores": [], "misses": [], "shared_names": []}
    wanted = {f for q in asked for f in q["figures"]}
    due_words = {e.ident: set(e.texts[0].casefold().split()) for c in companies.values() for e in c if e.ident in wanted}
    for entry in invented(max(EXTRAS)):
        if entry.kind != ls.FIGURE:
            continue
        words = set(entry.texts[0].casefold().split())
        for ident, mine in due_words.items():
            if len(words & mine) * 2 >= min(len(words), len(mine)):
                result["shared_names"].append([entry.texts[0], entry.source, ident])
    for extra in EXTRAS:
        layers = {}
        for name, own in companies.items():
            entries = own + invented(extra)
            layer = ls.Layer(lambda generation, e=entries: e, lambda: 1, embed=embed)
            began = time.perf_counter()
            layer.search(["ready"], lambda needs: True)  # prepares the vectors and builds the indexes
            seconds = time.perf_counter() - began
            ready = layer._ready  # noqa: SLF001
            size = sum(len(db.serialize()) for db in ready.indexes.values())
            size += ready.matrix.nbytes if ready.matrix is not None else 0
            layers[name] = layer
            result["sizes"].append({"extra": extra, "company": name, "prepare_seconds": round(seconds, 2),
                                    "index_bytes": size, "figures": sum(e.kind == ls.FIGURE for e in entries),
                                    "values": sum(e.kind == ls.VALUE for e in entries)})
        for way in ways:
            for turns in ("turns", "conversation"):
                default = ls.entries()["newest_turn_places"]["default"]
                for places in (1, 2, 3) if extra == max(EXTRAS) else (default,):
                    lists, times = [], []
                    for layer in layers.values():
                        layer._asked.clear()  # noqa: SLF001 - within one pass earlier turns are known, as in a live chat
                    for q in asked:
                        layer = layers[q["company"]]
                        layer.settings["newest_turn_places"] = places
                        got, took = measure(layer, [q], way, turns)
                        lists += got
                        times += took
                    for length in LENGTHS:
                        result["scores"].append({
                            "extra": extra, "way": way, "turns": turns, "places": places, "length": length,
                            **score(asked, lists, length), "ms_median": round(statistics.median(times), 1),
                            "ms_max": round(max(times), 1)})
                    if places != default:
                        continue
                    for q, (got, got_values) in zip(asked, lists):
                        missing = [f for f in q["figures"] if f not in got[:20]]
                        lost = [f"{c}={v}" for c, v in q["values"] if f"{c}={v}" not in got_values[:20]]
                        if missing or lost:
                            result["misses"].append({
                                "extra": extra, "way": way, "turns": turns, "id": q["id"], "asked": q[turns][-3:],
                                "figures": {f: got.index(f) + 1 for f in missing},
                                "values": {v: got_values.index(v) + 1 if v in got_values else None for v in lost},
                                "before_it": got[:5]})
                print(f"done extra={extra} way={way} turns={turns}", flush=True)
    return result


def table(result: dict) -> str:
    out = [f"## laysearch, model {result['model']} ({result['machine']}), {result['questions']} known questions", "",
           "| extra | way | turns | newest places | list | due figure % | due value % | comparison % | ms median / max |",
           "|" + "---|" * 9]
    for s in result["scores"]:
        cell = lambda k: f"{s[k]['percent']} ({s[k]['found']}/{s[k]['n']})"  # noqa: E731
        out.append(f"| {s['extra']} | {s['way']} | {s['turns']} | {s['places']} | {s['length']} | {cell('figure')} | "
                   f"{cell('value')} | {cell('comparison')} | {s['ms_median']} / {s['ms_max']} |")
    out += ["", f"model files: {result['model_bytes']} bytes", "",
            "| extra | company | figures | values | seconds to prepare | index and vectors, bytes |", "|" + "---|" * 6]
    out += [f"| {s['extra']} | {s['company']} | {s['figures']} | {s['values']} | {s['prepare_seconds']} | "
            f"{s['index_bytes']} |" for s in result["sizes"]]
    out += ["", "Extra figures whose names share half their words with a due figure: "
            + "; ".join(f"{n} ({t}) ~ {d}" for n, t, d in result["shared_names"])]
    return "\n".join(out) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["prepare", "run"])
    parser.add_argument("--model", choices=["none", "minilm", "bge-m3"], default="none")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--model-cache", type=Path, default=Path(".bench-models"))
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    if args.command == "prepare":
        prepare(args.out)
        return
    cache = args.model_cache.resolve()
    cache.mkdir(parents=True, exist_ok=True)

    def fetch(url: str, target: Path, sha256: str) -> None:
        if not target.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            request = urllib.request.Request(url, headers={"User-Agent": "measurement-program"})
            with urllib.request.urlopen(request) as source, target.open("wb") as out:
                shutil.copyfileobj(source, out)
        if hashlib.sha256(target.read_bytes()).hexdigest() != sha256.lower():
            raise SystemExit(f"SHA-256 mismatch: {target.name}")

    size = 0
    searching = contextlib.nullcontext()
    if args.model == "minilm":
        spec = yaml.safe_load((HERE.parent / "understand" / "settings.yaml").read_text(encoding="utf-8"))
        spec = spec["embeddings"]["minilm"]
        for relative, sha in spec["files"].items():
            target = cache / "minilm" / relative
            fetch(f"https://huggingface.co/{spec['repo']}/resolve/{spec['revision']}/{relative}", target, sha)
            size += target.stat().st_size
        model, tokenizer = list(spec["files"])
        folder = cache / "minilm"
        searching = contextlib.nullcontext(ea.load_onnx_adapter(ea.VerifiedModelArtifacts(
            model_dir=folder, model_file=folder / model, tokenizer_file=folder / tokenizer,
            dimension=spec["dimension"], model_format="onnx", file_hashes=dict(spec["files"]))))
    elif args.model == "bge-m3":
        import runner as B
        import target80_menu as M

        llama = B.SETTINGS["llama"]
        archive = cache / f"llama-{llama['tag']}.zip"
        B._fetch_verified(llama["zip_url"], archive, llama["zip_sha256"])  # noqa: SLF001
        with zipfile.ZipFile(archive) as packed:
            packed.extractall(args.out.resolve() / "llama_cpp")
        searching = M.embedder(cache, args.out)
    with searching as embed:
        if args.model == "bge-m3":
            import target80_menu as M

            size = (cache / M.config()["embedding"]["file"]).stat().st_size
        result = run(args, embed, size)
    (args.out / f"result-{args.model}.json").write_text(json.dumps(result, indent=1, ensure_ascii=False),
                                                        encoding="utf-8")
    page = table(result)
    (args.out / f"report-{args.model}.md").write_text(page, encoding="utf-8")
    print(page, flush=True)
    for miss in result["misses"]:
        if miss["extra"] == 1000 and miss["turns"] == "turns":
            print("MISS", json.dumps(miss, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main()
