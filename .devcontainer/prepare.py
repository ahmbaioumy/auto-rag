"""Linux model server and model for the codespace: pinned downloads only (the app itself downloads nothing).

The app's offline manifest names the Windows build of llama-server. Here the SAME release's Linux build is put in its place
in THIS working copy: its two manifest entries (file and folder) and the manifest's anchor are computed from the files of the
checksum-pinned archive. The changed manifest is never committed.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from autorag import app_main  # noqa: E402
from autorag.engine.config import ConfigService  # noqa: E402
from autorag.tools.manifest import sha256_directory_tree, sha256_file  # noqa: E402

LLAMA_URL = "https://github.com/ggml-org/llama.cpp/releases/download/b13269/llama-b13269-bin-ubuntu-x64.tar.gz"
LLAMA_SHA256 = "b959b714177c61bd86e0bb227c930513e592ca2d27b84b35dbc81bf879e02bd4"


def fetch(url: str, target: Path, sha256: str) -> None:
    digest = hashlib.sha256()
    part = target.with_suffix(target.suffix + ".part")
    target.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(url, timeout=600) as source, part.open("wb") as out:  # noqa: S310 - fixed https address
        while chunk := source.read(1 << 20):
            digest.update(chunk)
            out.write(chunk)
    if digest.hexdigest() != sha256.lower():
        part.unlink()
        raise SystemExit(f"checksum of {target.name} does not match")
    part.replace(target)


def llama(svc: ConfigService) -> None:
    folder = REPO / str(svc.engine_setting("paths", "staging_root")) / "llama_cpp"
    with tempfile.TemporaryDirectory() as temporary:
        archive = Path(temporary) / "llama.tar.gz"
        fetch(LLAMA_URL, archive, LLAMA_SHA256)
        with tarfile.open(archive) as packed:
            packed.extractall(Path(temporary) / "out", filter="data")
        found = next((Path(temporary) / "out").rglob("llama-server"))
        shutil.rmtree(folder, ignore_errors=True)
        shutil.copytree(found.parent, folder)
    shutil.copy2(folder / "llama-server", folder / "llama-server.exe")  # the name the app's pinned setting uses

    manifest = REPO / str(svc.engine_setting("owner_sql_02", "offline_manifest_path"))
    anchor = REPO / str(svc.engine_setting("owner_sql_02", "manifest_anchor_path"))
    data = json.loads(manifest.read_text(encoding="utf-8"))
    for asset in data["assets"]:
        if asset["category"] == "llm_binary":
            binary = folder / "llama-server.exe"
            asset.update(sha256=sha256_file(binary), size_bytes=binary.stat().st_size)
        elif asset["category"] == "llm_runtime_tree":
            digest, count, size = sha256_directory_tree(folder)
            asset.update(sha256=digest, file_count=count, size_bytes=size)
    manifest.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8", newline="\n")
    anchor.write_text(sha256_file(manifest) + "\n", encoding="utf-8", newline="\n")


def model(svc: ConfigService) -> None:
    pins = yaml.safe_load((REPO / "scripts" / "result" / "settings.yaml").read_text(encoding="utf-8"))["settings"]
    target = app_main.app_root(svc) / str(svc.engine_setting("app_model", "model_folder")) / pins["model_file"]["default"]
    if not (target.exists() and sha256_file(target).lower() == pins["model_sha256"]["default"].lower()):
        fetch(pins["model_url"]["default"], target, pins["model_sha256"]["default"])


def practice() -> None:
    """The public example database the recording uses, to connect in the app: ~/practice/northwind.sqlite."""
    sys.path.insert(0, str(REPO / "scripts" / "result"))
    import result_test as rt

    target = Path.home() / "practice" / "northwind.sqlite"
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        rt._download_source(rt._read_yaml(REPO / "scripts" / "result" / "tuning" / "northwind" / "source.yaml"), target, rt._config()[0])


if __name__ == "__main__":
    service = ConfigService()
    llama(service)
    model(service)
    practice()
    print("model server, model and practice database ready")
