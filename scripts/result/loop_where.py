"""Local, before the push: which local branches have the code of each step feature. Writes scripts/result/where.json.

Usage: python loop_where.py <repository with the local branches> <ref prefix, e.g. refs/remotes/local> <output file>
It only says where code with that marker exists; whether a step works is decided in the running app.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import yaml


def git(repo: str, *args: str) -> str:
    done = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    return done.stdout


def main(repo: str, prefix: str, out: str) -> int:
    features = yaml.safe_load((Path(__file__).with_name("loop_settings.yaml")).read_text(encoding="utf-8"))["features"]
    refs = [line.split() for line in git(repo, "for-each-ref", "--sort=-committerdate",
                                         "--format=%(refname) %(objectname:short)", prefix).splitlines()]
    refs = [(name[len(prefix) + 1:], sha) for name, sha in refs if name.startswith(prefix + "/app-")]
    found = {}
    for key, feature in features.items():
        found[key] = []
        for name, sha in refs:
            if git(repo, "grep", "-l", "-E", feature["pattern"], sha, "--", *feature["path"].split()).strip():
                found[key].append(f"{name} {sha}")
    Path(out).write_text(json.dumps(found, indent=2), encoding="utf-8")
    for key, names in found.items():
        print(f"{key}: {', '.join(names[:3]) or '-'}")
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:4]))
