"""GitHub only: fetch the pinned meaning model into its folder, set the minimum score to measure, and show that the model
answers inside its own process.  python scripts/meaning/ci_model.py fetch | score <value> | check"""
from __future__ import annotations

import hashlib
import re
import sys
import time
import urllib.request
from pathlib import Path

from autorag.engine import meaning_ranker
from autorag.engine.config import ConfigService

ROOT = Path(__file__).resolve().parents[2]


def fetch() -> None:
    service = ConfigService()
    folder = ROOT / meaning_ranker._value(service, "model_path")
    folder.mkdir(parents=True, exist_ok=True)
    urls = service.engine_setting("meaning_ranker", "model_file_urls")
    for name, expected in service.engine_setting("meaning_ranker", "model_pins").items():
        digest = hashlib.sha256()
        with urllib.request.urlopen(urls[name], timeout=300) as response, (folder / name).open("wb") as output:
            while block := response.read(1 << 20):
                digest.update(block)
                output.write(block)
        if digest.hexdigest() != expected:
            raise SystemExit(f"hash differs: {name}")
    print("model fetched, hashes right")


def score(value: float) -> None:
    path = ROOT / "autorag" / "config" / "g1_config.yaml"
    text, found = re.subn(r"minimum_score: \{default: [0-9.]+", f"minimum_score: {{default: {value}",
                          path.read_text(encoding="utf-8"))
    if found != 1:
        raise SystemExit("minimum_score not found")
    path.write_text(text, encoding="utf-8")


def check() -> None:
    began = time.monotonic()
    ranker = meaning_ranker.MeaningRanker()
    texts = [f"Column {number} of Table. A figure of the data." for number in range(120)]
    ranker.prepare(texts)
    print(f"start and prepare {time.monotonic() - began:.2f} s")
    for _ in range(3):
        began = time.monotonic()
        ranker.rank_many([f"word{number}" for number in range(20)], texts)
        print(f"20 words against 120 names {time.monotonic() - began:.3f} s")
    ranker.close()


if __name__ == "__main__":
    if sys.argv[1] == "score":
        score(float(sys.argv[2]))
    else:
        {"fetch": fetch, "check": check}[sys.argv[1]]()
