"""One command: measure any commit with the own/short wordings (GitHub, 6 parallel places). Run on the PC.

    python -s scripts/result/measure_push.py <commit> [--dry]

Snapshot = <commit> + scripts/result of THIS checkout (same questions, judge and browser person every time) + print-only
DIAG lines (why a question was refused, what the learner's model replied) - .github/workflows/manual.yml. Never merged.
Push goes through .worktrees/ci-result with its local branch ci-setup-one (workflow result-test.yml, 3 databases x
learned/none); --dry stops before the push. Read the finished run with read_one.py."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parents[2]


def git(*args, repo=HERE, data=None, env=None) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], input=data, capture_output=True, check=True,
                          env=env).stdout.decode("utf-8").replace("\r\n", "\n")


PATCHES = {  # file: [(the line(s) to find, once, what replaces them)]; an anchor that is gone is reported, not fatal
    "autorag/engine/plan_way.py": [
        ("            if form is None:\n                break  # late or broken",
         "            print(\"DIAG-PLAN \" + repr({\"q\": question, \"form\": form, \"ok\": explained is not None, "
         "\"left\": list(left)}), flush=True)\n            if form is None:\n                break  # late or broken"),
        ("        key = (principal_id, conversation_id)\n        self._pending.pop(key, None)\n        if not shown:\n",
         "        print(\"DIAG-OFFER \" + repr({\"q\": typed, \"after\": after, \"n\": len(shown), "
         "\"ai\": planner is not None,\n            \"nothing\": _nothing_called(question, entries, words), "
         "\"left\": list(modelled.left), \"why\": [w[0] for w in why]}), flush=True)\n"
         "        key = (principal_id, conversation_id)\n        self._pending.pop(key, None)\n        if not shown:\n")],
    "autorag/engine/layer_learn.py": [
        ("        suggestions = checks.reply(reply, item)\n",
         "        suggestions = checks.reply(reply, item)\n        print(\"DIAG-LEARN \" + json.dumps({\"table\": "
         "item[\"table\"], \"reply\": reply, \"kept\": [[s[\"subject\"], s[\"names\"]] for s in suggestions or []]}), "
         "flush=True)\n")],
}


def main(commit: str, dry: bool) -> None:
    sha = git("rev-parse", "--verify", commit + "^{commit}").strip()
    main_repo = Path(git("rev-parse", "--path-format=absolute", "--git-common-dir").strip()).parent
    clone = main_repo / ".worktrees" / "ci-result"
    work = Path(tempfile.mkdtemp(prefix="measure-"))
    env = dict(os.environ, GIT_INDEX_FILE=str(work / "index"))
    git("read-tree", sha, env=env)
    git("rm", "-r", "-f", "-q", "--cached", "--ignore-unmatch", "scripts/result", env=env)
    git("read-tree", "--prefix=scripts/result/", "HEAD:scripts/result", env=env)
    git("update-index", "--force-remove", ".github/workflows/manual.yml", env=env)
    for path, subs in PATCHES.items():
        try:
            text = git("show", f"{sha}:{path}")
        except subprocess.CalledProcessError:
            print(f"DIAG SKIPPED, no file: {path}")
            continue
        for old, new in subs:
            if text.count(old) == 1:
                text = text.replace(old, new)
            else:
                print(f"DIAG SKIPPED, anchor gone in {path}: {old.strip().splitlines()[0]}")
        blob = git("hash-object", "-w", "--stdin", "--no-filters", data=text.encode("utf-8")).strip()
        git("update-index", "--cacheinfo", f"100644,{blob},{path}", env=env)
    tree = git("write-tree", env=env).strip()
    snap = git("commit-tree", tree, "-p", sha, "-m", f"measurement of {sha[:7]} (not for merge)\n\n"
               "Co-Authored-By: Claude Sonnet 5.6 <noreply@anthropic.com>").strip()
    branch = f"one-measure-{snap[:10]}"
    git("branch", "-f", branch, snap)  # the name carries the commit id: nothing else is overwritten
    git("fetch", "-q", "local", f"{branch}:{branch}", repo=clone)
    script = work / "push.sh"
    script.write_bytes(git("show", "HEAD:scripts/ci/push_gate_branch.sh", repo=clone)
                       .replace('"ci-setup"', '"ci-setup-one"').encode("utf-8"))
    command = ["bash", script.as_posix(), *([] if dry else ["--push"]), "--keep-master-zip", branch,
               "ci/result-ownwords-one", "ALL"]
    print(f"MEASURE {sha[:7]} snapshot {snap[:7]} branch {branch}", flush=True)
    bash = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Git" / "bin" / "bash.exe"
    command[0] = str(bash) if bash.exists() else "bash"
    sys.exit(subprocess.run(command, cwd=clone).returncode)


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--dry"]
    if len(args) != 1:
        sys.exit(__doc__)
    main(args[0], "--dry" in sys.argv)
