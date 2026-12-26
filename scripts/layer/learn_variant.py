"""Measuring only: put one variant of the learning into the checkout before learn_proof runs.
before = the learning of the given commit; after = this commit; alone = one call per table; pretty = alone and without the
one-line request."""
import subprocess, sys
from pathlib import Path

FILES = ["autorag/engine/layer_learn.py", "autorag/config/prompts", "autorag/config/g1_config.yaml"]
variant, before = sys.argv[1], sys.argv[2]
subprocess.run(["git", "checkout", before if variant == "before" else "HEAD", "--", *FILES], check=True)
if variant in ("alone", "pretty"):
    config = Path(FILES[2])
    text = config.read_text(encoding="utf-8")
    assert "batch_columns: 12" in text
    config.write_text(text.replace("batch_columns: 12", "batch_columns: 0"), encoding="utf-8")
if variant == "pretty":
    for name in ("layer_words", "layer_thing", "layer_choose"):
        prompt = Path(FILES[1]) / f"{name}.md"
        lines = prompt.read_text(encoding="utf-8").splitlines()
        kept = [line for line in lines if not line.startswith("Write the JSON on one line")]
        assert len(kept) == len(lines) - 1
        prompt.write_text("\n".join(kept).rstrip() + "\n", encoding="utf-8")
