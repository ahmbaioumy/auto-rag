"""One command for one bench run on GitHub:  python -s scripts/bench/push.py <commit> [--model 8b] [--way N] [--name x]

The pushed commit = the product files of <commit> + scripts/bench from this folder (sentences.json as committed) + the
bench workflow as the only workflow. Made with a private index: no checkout, the working tree is not touched. It goes to
ci/bench-<model>-w<way> (one branch per kind of run, so the model stays in the cache); never force, never master.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

try:
    import yaml
except ModuleNotFoundError:  # "python -s" leaves out the packages installed for this user
    import site

    sys.path.append(site.getusersitepackages())
    import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SETTINGS = yaml.safe_load((HERE / "settings.yaml").read_text(encoding="utf-8"))["settings"]
STRINGS = yaml.safe_load((HERE / "strings.yaml").read_text(encoding="utf-8"))
SENTENCES = "scripts/bench/sentences.json"


def _run(cmd: list[str], *, check: bool = True, env: dict[str, str] | None = None, data: bytes | None = None) -> str:
    done = subprocess.run(cmd, cwd=ROOT, capture_output=True, env=env, input=data)
    if check and done.returncode != 0:
        raise SystemExit(f"{' '.join(cmd)}\n{done.stderr.decode('utf-8', 'replace')}")
    return done.stdout.decode("utf-8", "replace").strip() if done.returncode == 0 else ""


def _files() -> list[Path]:
    return sorted(p for p in HERE.iterdir() if p.is_file() and p.name not in ("sentences.json", "run_config.json"))


def commit_for(product: str, config: dict, parent: str) -> str:
    """The commit to push, without touching the working tree."""
    with tempfile.TemporaryDirectory() as tmp:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(tmp) / "index")}
        _run(["git", "read-tree", product], env=env)
        _run(["git", "rm", "--cached", "-r", "-f", "-q", "--ignore-unmatch", ".github/workflows", "scripts/bench"], env=env)

        def add(path: str, blob: str) -> None:
            _run(["git", "update-index", "--add", "--cacheinfo", f"100644,{blob},{path}"], env=env)

        def blob(data: bytes) -> str:
            return _run(["git", "hash-object", "-w", "--stdin"], data=data)

        for path in _files():
            add(f"scripts/bench/{path.name}", blob(path.read_bytes().replace(b"\r\n", b"\n")))
        add(SENTENCES, _run(["git", "rev-parse", f"HEAD:{SENTENCES}"]))
        add("scripts/bench/run_config.json", blob((json.dumps(config, indent=1) + "\n").encode("utf-8")))
        add(".github/workflows/bench.yml", blob((HERE / "bench.workflow.yml").read_bytes().replace(b"\r\n", b"\n")))
        tree = _run(["git", "write-tree"], env=env)
    message = (f"ci: bench product {config['product_commit'][:8]} {config['model']} way {config['way']}\n\n"
               "Co-Authored-By: Claude Sonnet 5.6 <noreply@anthropic.com>")
    return _run(["git", "commit-tree", tree, "-p", parent, "-m", message])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Push one core bench run to GitHub Actions")
    parser.add_argument("commit", help="product commit or branch")
    parser.add_argument("--model", choices=("4b", "8b"), default=str(SETTINGS["model"]["default"]))
    parser.add_argument("--way", default=str(SETTINGS["way"]["default"]))
    parser.add_argument("--set", action="append", default=[], metavar="answer_setting=value", dest="extra")
    parser.add_argument("--subset", default=str(SETTINGS["subset"]["default"]))
    parser.add_argument("--name", default="", help="own branch suffix, so that this run cancels no other one")
    parser.add_argument("--only", default="", help="sentence ids, comma separated: a short proof run")
    parser.add_argument("--diagnose", action="store_true", help="record every AI reading and calculate it against the key")
    parser.add_argument("--variants", default="", metavar="name:k=v,k=v;...",
                        help="read only: the direct reading of every answerable sentence, once per variant")
    parser.add_argument("--offered", action="store_true", help="no model: is the right reading among the candidates")
    parser.add_argument("--learnt", nargs="?", const="all", default="", metavar="run,run",
                        help="learn the everyday words, then the runs of settings.yaml learnt_runs (all or the named ones)")
    parser.add_argument("--why", action="store_true", help="no model: why the answerable sentences are refused (why.py)")
    parser.add_argument("--dry-run", action="store_true", help="make the commit, do not push")
    args = parser.parse_args(argv)

    product = _run(["git", "rev-parse", "--verify", f"{args.commit}^{{commit}}"], check=False)
    if not product:
        raise SystemExit(f"{STRINGS['invalid_commit']} {args.commit}")
    ways = SETTINGS["ways"]["default"]
    if args.way not in ways:
        raise SystemExit(STRINGS["invalid_way"])
    if args.subset != "all" and not (args.subset.isdigit() and int(args.subset) > 0):
        raise SystemExit(STRINGS["invalid_subset"])
    overrides = dict(ways[args.way])
    for pair in args.extra:
        key, _, value = pair.partition("=")
        overrides[key] = yaml.safe_load(value) if value not in ("on", "off") else value
    config = {"product_commit": product, "model": args.model, "way": args.way, "subset": args.subset,
              "overrides": overrides, "databases": SETTINGS["databases"]["default"],
              "shards": SETTINGS["shards_per_database"]["default"]}
    if args.only:
        config["only"] = args.only.split(",")
    if args.diagnose:
        config["diagnose"] = True
    if args.offered:
        config["offered"] = True
        if args.name == "walk":
            config["walk"] = True
    if args.learnt:
        config["runs"] = [r for r in SETTINGS["learnt_runs"]["default"]
                          if args.learnt == "all" or r["name"] in args.learnt.split(",")]
        config["shards"] = 1
    if args.why:
        config["why"] = True
        config["shards"] = 1
    if args.variants:
        def one(pairs: str) -> dict:
            read = dict(p.split("=", 1) for p in pairs.split(",") if p)
            return {k: v if v in ("on", "off") else yaml.safe_load(v) for k, v in read.items()}

        config["variants"] = {name: one(pairs) for name, _, pairs in
                              (part.partition(":") for part in args.variants.split(";") if part)}
    branch = f"ci/bench-{args.model}-w{args.way}" + (f"-{args.name}" if args.name else "")
    on_origin = _run(["git", "ls-remote", "origin", f"refs/heads/{branch}"])
    if on_origin:
        _run(["git", "fetch", "-q", "origin", branch])
    sha = commit_for(product, config, on_origin.split()[0] if on_origin else product)
    if args.dry_run:
        print(f"DRY RUN commit={sha} branch={branch}")
        return 0
    old = _run(["gh", "run", "list", "--branch", branch, "--json", "databaseId,status"], check=False)
    for run in json.loads(old or "[]"):
        if run["status"] != "completed":  # this push replaces it
            _run(["gh", "run", "cancel", str(run["databaseId"])], check=False)
    _run(["git", "push", "-q", "origin", f"{sha}:refs/heads/{branch}"])
    print(f"PUSHED {branch} commit={sha} product={product} model={args.model} way={args.way} overrides={overrides}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
