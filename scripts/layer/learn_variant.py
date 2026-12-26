"""Measuring only: put the learning of the given commit (before) or of this commit (after) into the checkout."""
import subprocess, sys

FILES = ["autorag/engine/layer_learn.py", "autorag/config/prompts", "autorag/config/g1_config.yaml"]
variant, before = sys.argv[1], sys.argv[2]
subprocess.run(["git", "checkout", before if variant == "before" else "HEAD", "--", *FILES], check=True)
