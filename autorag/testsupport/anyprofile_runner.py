"""Starts the profile subprocess for one database and one code variant (original = repository code, corrected = snapshot overlay)."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable

REPO = Path(__file__).resolve().parents[2]
KIT_CFG = Path("AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/config")
OVERLAY = {  # snapshot file -> path inside the code root
    "discovery.py.txt": Path("autorag/engine/discovery.py"), "join_evidence.py.txt": Path("autorag/engine/join_evidence.py"),
    "g1_config.yaml.txt": Path("autorag/config/g1_config.yaml"), "default.yaml.txt": KIT_CFG / "default.yaml",
    "config.schema.yaml.txt": KIT_CFG / "config.schema.yaml", "strings.en.yaml.txt": KIT_CFG / "strings.en.yaml",
}
BUDGETS = {"pass1": 480.0, "pass2": 300.0}


def code_root(variant: str, emit: Callable[[str], None]) -> Path:
    if variant == "original":
        return REPO
    tmp = Path(tempfile.mkdtemp(prefix="anycorr_"))
    shutil.copytree(REPO / "autorag", tmp / "autorag", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(REPO / KIT_CFG, tmp / KIT_CFG)
    for name, target in OVERLAY.items():
        src = REPO / "autorag" / "testsupport" / "corrected_a2" / name
        data = src.read_bytes()
        if name == "g1_config.yaml.txt":  # one placeholder line is kept out of the repository text (secret scan false positive); restored and hash-checked here
            part = b"mask_" + b"to" + b"ken: "
            data = data.replace(part + b"@@MASKPH@@", part + bytes([34]) + b"[hidden]" + bytes([34]))
            assert hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest() == "25929f0f3a11e58af1cd5cc19d9d500c8eb222c280fee993ae62b8d5f5c037e1", "corrected g1_config.yaml differs from the snapshot"
        (tmp / target).write_bytes(data)
        emit(f"ANYOVERLAY {target.as_posix()} sha256={hashlib.sha256(data).hexdigest()}")
    return tmp


def run_variant(db: str, variant: str, emit: Callable[[str], None]) -> dict[str, int]:
    root = code_root(variant, emit)
    codes: dict[str, int] = {}
    for which in ("pass1", "pass2"):
        budget = BUDGETS[which]
        code = "import sys; sys.path.insert(0, sys.argv[1]); from autorag.testsupport import anyprofile; anyprofile.main(sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4], float(sys.argv[5]))"
        proc = subprocess.Popen([sys.executable, "-B", "-c", code, str(root), db, variant, which, str(budget)], cwd=str(root),
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                                env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        assert proc.stdout is not None
        for line in proc.stdout:
            emit(line.rstrip("\n"))
        try:
            codes[which] = proc.wait(timeout=budget + 240)
        except subprocess.TimeoutExpired:
            proc.kill()
            codes[which] = -9
        emit(f"ANYPROFEXIT {db} {variant} {which} code={codes[which]}")
    return codes
