"""Form 3, way MEANING: every entry of the catalogue ranked against each question with the app's embedding adapter."""
from __future__ import annotations

import json
import time

import common
import run_meaning

KEPT = 12


def main() -> None:
    model = run_meaning.adapter("minilm")
    out = common.folder("output_folder")
    for database in (*common.DATABASES, *common.SECOND):
        entries = json.loads((common.HERE / "lists3" / f"{database}.json").read_text(encoding="utf-8"))["entries"]
        # as `question_plan.offered`; not imported: this job runs without web clients, which the engine needs to import
        listed = [e for e in entries if e["role"] != "personal" and (e["group"] or e["operations"] or e["waiting"])]
        tables = {e["id"]: e["name"] for e in entries if e["kind"] == "table"}
        vectors = model.embed([f"{e['name']} of {tables.get(e['table'], e['table'])}. {e['meaning']}" for e in listed])
        runs = []
        for number, question in enumerate(common.questions(database), 1):
            began = time.perf_counter()
            vector = model.embed([question["question"]])[0]
            scores = [sum(a * b for a, b in zip(vector, other)) for other in vectors]
            order = sorted(range(len(listed)), key=lambda i: -scores[i])[:KEPT]
            runs.append({"number": number, "question": question["question"], "seconds": time.perf_counter() - began,
                         "ranked": [listed[i]["id"] for i in order]})
        (out / f"meaning3-{database}.json").write_text(json.dumps({"way": "meaning3", "database": database, "runs": runs},
                                                                  indent=1), encoding="utf-8")
        print(database, "done", flush=True)


if __name__ == "__main__":
    main()
