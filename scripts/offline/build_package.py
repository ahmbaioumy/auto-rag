"""Builds the one folder a person copies to a Windows PC without internet. GitHub only: it downloads and installs.

    python -I scripts/offline/build_package.py --source <checkout of the version to pack> --tesseract <folder> --out <new folder>
        [--models small,qwen3-4b]

Ready parts used: the pinned standalone Python (python-build-standalone) and its own pip with the hash-pinned requirement
files; the official llama.cpp zip; `scripts/coredata/ocr_portable.ps1` (Tesseract) and `ocr_closure` (import reader);
`scripts/web/fetch_htmx.ps1`; `autorag.tools.manifest.verify_manifest`. Settings: package.json beside this file.
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SETTINGS = json.loads((HERE / "package.json").read_text(encoding="utf-8"))
CHECKLIST = "files.sha256.json"


def say(text: str) -> None:
    print(text.encode("ascii", "backslashreplace").decode("ascii"), flush=True)


def sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def fetch(url: str, target: Path, wanted: str) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    say(f"DOWNLOAD {url}")
    with urllib.request.urlopen(url, timeout=900) as source, target.open("wb") as out:  # noqa: S310 - pinned https
        shutil.copyfileobj(source, out, 1 << 20)
    if sha256(target) != wanted.lower():
        raise SystemExit(f"checksum of {target.name} does not match the pin")
    return target


def run(*command: object, **kwargs) -> str:
    done = subprocess.run([str(c) for c in command], text=True, capture_output=True, **kwargs)
    if done.returncode:
        raise SystemExit(f"{command[0]} failed ({done.returncode}): {done.stdout[-3000:]}{done.stderr[-3000:]}")
    return done.stdout


def requirement_blocks(path: Path, left_out: set[str]) -> str:
    """The pins of a requirement file without the named test tools; each pin keeps its hashes."""
    text = "\n".join(line for line in path.read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith("#"))
    text = re.sub(r"\\\n\s*", " ", text)
    kept = [line for line in text.splitlines()
            if line.strip() and re.split(r"[=<>\s]", line.strip(), maxsplit=1)[0].lower() not in left_out]
    return "\n".join(kept) + "\n"


def copy_app(source: Path, app: Path) -> None:
    listed = run("git", "-C", source, "ls-files", "-z", "--", "autorag", *SETTINGS["kit_folders"]).split("\0")
    for name in filter(None, listed):
        if name.startswith(tuple(SETTINGS["app_left_out"])):
            continue
        (app / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source / name, app / name)


def python_and_packages(source: Path, app: Path, work: Path) -> Path:
    pin = SETTINGS["python_archive"]
    archive = fetch(pin["url"], work / "python.tar.gz", pin["sha256"])
    with tarfile.open(archive) as packed:
        packed.extractall(app / "autorag_staging", filter="data")
    python = app / "autorag_staging" / "python" / "python.exe"
    left_out = {name.lower() for name in SETTINGS["requirements_left_out"]}
    for name, extra in (("requirements-ci.txt", ()), ("requirements-nodeps.txt", ("--no-deps",)),
                        ("requirements-rules.txt", ("--no-deps",))):
        wanted = work / name
        wanted.write_text(requirement_blocks(source / "autorag" / name, left_out), encoding="utf-8")
        say(run(python, "-I", "-B", "-m", "pip", "install", "--no-compile", "--no-warn-script-location", "--require-hashes",
                "--only-binary=:all:", *extra, "-r", wanted)[-600:])
    site = python.parent / "Lib" / "site-packages"
    for name in SETTINGS["removed_after_install"]:  # the GPL part of one wheel (requirements-rules.txt says why)
        target = site / name
        shutil.rmtree(target) if target.is_dir() else target.unlink()
    say("PACKAGES " + run(python, "-I", "-B", "-m", "pip", "list", "--format=freeze").replace("\n", " "))
    return python


def model_server(app: Path, work: Path) -> None:
    pin = SETTINGS["llama_archive"]
    with zipfile.ZipFile(fetch(pin["url"], work / "llama.zip", pin["sha256"])) as packed:
        packed.extractall(work / "llama")
    found = next((work / "llama").rglob("llama-server.exe")).parent
    shutil.copytree(found, app / "autorag_staging" / "llama_cpp")


def models(app: Path, names: list[str]) -> None:
    listed = json.loads((app / "autorag" / "manifests" / "offline_manifest.json").read_text(encoding="utf-8"))["assets"]
    for name in names:
        item = dict(SETTINGS["model_downloads"][name])
        if item.get("manifest_asset"):
            asset = next(a for a in listed if a["category"] == "gguf_model")
            item.update(file=Path(asset["local_path"]).name, sha256=asset["sha256"],
                        url=item["url"].format(version=asset["version"], file=Path(asset["local_path"]).name))
        fetch(item["url"], app / "autorag_staging" / "models" / item["file"], item["sha256"])


def vc_runtime(python: Path) -> None:
    """The Microsoft C runtime beside python.exe (its own application folder, and the working folder the app is started
    in, so the model server finds it too): a clean PC may not have it and installing it needs an administrator."""
    base = os.environ.get("ProgramFiles", "")
    for pattern in SETTINGS["vc_runtime_folders"]:
        found = sorted(glob.glob(os.path.join(base, pattern)),
                       key=lambda p: [int(n) for n in re.findall(r"\d+", p)])
        if not found:
            raise SystemExit("no Microsoft C runtime folder found: " + pattern)
        for library in Path(found[-1]).glob("*.dll"):
            if not (python.parent / library.name).exists():
                shutil.copy2(library, python.parent / library.name)
        say("VC RUNTIME from " + found[-1])


def missing_libraries(app: Path, imports) -> list[str]:
    """Every library a program or module of the package loads is in the package or is part of Windows itself."""
    binaries = [p for p in app.rglob("*") if p.suffix.lower() in (".exe", ".dll", ".pyd")]
    packed = {p.name.lower() for p in binaries}
    system = {p.name.lower() for p in (Path(os.environ["SYSTEMROOT"]) / "System32").glob("*.dll")}
    python_folder = app / "autorag_staging" / "python"
    runtime = tuple(SETTINGS["vc_runtime_prefixes"])
    found = []
    for binary in binaries:
        for name in (n.lower() for n in imports(binary)):
            if name.startswith(("api-ms-", "ext-ms-")):
                continue
            if name.startswith(runtime):
                # never taken from the builder's Windows: beside the program, beside python.exe, or a wheel's own copy
                if not ((binary.parent / name).exists() or (python_folder / name).exists()
                        or (name in packed and name not in system)):
                    found.append(f"{binary.relative_to(app)} needs {name}")
            elif name not in packed and name not in system:
                found.append(f"{binary.relative_to(app)} needs {name}")
    return found


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--tesseract", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--models", default=SETTINGS["models"])
    args = parser.parse_args()
    source, out = args.source.resolve(), args.out.resolve()
    if out.exists():
        raise SystemExit("the output folder must not exist yet")
    app = out / "app"
    app.mkdir(parents=True)
    work = Path(tempfile.mkdtemp(prefix="package_", dir=os.environ.get("RUNNER_TEMP") or None))

    copy_app(source, app)
    web_asset = SETTINGS["htmx"]["path"]
    run("pwsh", "-NoProfile", "-File", source / "scripts" / "web" / "fetch_htmx.ps1")  # pinned SHA-384
    shutil.copy2(source / web_asset, app / web_asset)
    python = python_and_packages(source, app, work)
    model_server(app, work)
    shutil.copytree(args.tesseract, app / "tesseract")
    vc_runtime(python)
    models(app, [n for n in args.models.split(",") if n])

    sys.path.insert(0, str(HERE.parent / "coredata"))
    import ocr_closure

    wrong = ocr_closure.problems(app / "tesseract")
    wrong += missing_libraries(app, ocr_closure.imports)
    if wrong:
        raise SystemExit("PACKAGE REFUSED:\n" + "\n".join(wrong))
    # the app's own check of the model server against the pinned list, with the packaged Python
    say(run(python, "-B", "-c",
            "import json,pathlib; from autorag.tools.manifest import verify_manifest as v; "
            "a=pathlib.Path.cwd(); m=a/'autorag'/'manifests'; "
            "print(json.dumps(v(m/'offline_manifest.json', m/'manifest_anchor.sha256', a/'autorag_staging', "
            "categories=frozenset(['llm_binary','llm_runtime_tree']))))", cwd=app, env=dict(os.environ, PYTHONPATH=str(app))))

    for name in ("Start Auto-RAG.cmd", "Stop Auto-RAG.cmd", "READ ME.txt"):
        text = (HERE / "files" / name).read_text(encoding="utf-8")
        (out / name).write_bytes(text.replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-8"))
    for name in ("start.py", "start.json"):
        shutil.copy2(HERE / "files" / name, app / name)
    commit = run("git", "-C", source, "rev-parse", "HEAD").strip()
    (out / "VERSION.txt").write_text(f"Auto-RAG offline package\nversion {commit}\nmodels {args.models}\n", encoding="utf-8")

    listed = {p.relative_to(out).as_posix(): [p.stat().st_size, sha256(p)]
              for p in sorted(out.rglob("*")) if p.is_file()}
    (app / CHECKLIST).write_text(json.dumps({"version": commit, "files": listed}), encoding="utf-8")
    size = sum(v[0] for v in listed.values())
    longest = max(len(name) for name in listed)
    say(f"PACKAGE files={len(listed)} bytes={size} longest_path={longest} version={commit}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
