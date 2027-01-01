"""Word, text and code files: completeness.py calls them "not supported" because the page offered no such file when it was
written. This measures them with its own counters, its own admin and its own comparison, now that the page does.

    python scripts/layer/documents_proof.py --source word --out out/word
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import completeness as checker  # noqa: E402

made = checker.made


def measure(kind: str, work: Path) -> dict:
    sources = work / "sources"
    sources.mkdir(parents=True, exist_ok=True)
    if kind == "word":
        path = made.word_file(sources / "returns.docx")
        inventory = checker.count_word(path)
        cells = [cell.text for row in __import__("docx").Document(path).tables[0].rows for cell in row.cells]
        inventory = [{**t, "as_text": cells} if t["kind"] in ("table", "row", "column", "code_value") else t
                     for t in inventory]
    elif kind == "text":
        path = made.text_file(sources / "hours.txt")
        inventory = checker.count_text(path)
    else:
        path = sources / "measures.py"
        path.write_text(made.CODE_FILE, encoding="utf-8")
        inventory = checker.count_code(path)
    app = checker.App(work / "app")
    app.build([], files=[path])
    folder, handed = app.export(work / "layer_copy")
    return {"source": kind, "supported": True, "inventory": inventory, "visible": app.visible, "notes": app.notes,
            "handed": handed, "folder": folder,
            "results": checker.compare(inventory, checker.read_saved(folder), app.visible)}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", choices=("word", "text", "code"), required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    out = Path(args.out).resolve()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as work:
        result = measure(args.source, Path(work))
        checker.write(result, out)
        shutil.copytree(result["folder"], out / "layer_copy", dirs_exist_ok=True)
        print(json.dumps(checker.summary(result)), flush=True)
        for note in result["notes"]:
            print("NOTE", note)
        for r in result["results"]:
            print(r["status"], r["kind"], r["name"], r["why"])
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    code = main()
    sys.stdout.flush()
    os._exit(code)  # the app's background threads must not hold the job open
