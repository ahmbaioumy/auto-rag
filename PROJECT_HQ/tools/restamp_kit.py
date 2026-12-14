"""Re-stamp the v6.4 kit: regenerate INDEX.md, MANIFEST.sha256, the release ZIP and its .zip.sha256 sidecar only.

Imports build_v64_bundle and calls only render_index, render_manifest, verify_zip and the zip writer
(same steps as build() up to the ZIP). It never calls build(), the harness or any checker.
Usage: python PROJECT_HQ/tools/restamp_kit.py
"""
import sys
import zipfile
from pathlib import Path

KIT = Path(__file__).resolve().parents[2] / "AutoRAG_Opus_Handoff" / "auto_rag_v6_4_agent_kit"
sys.path.insert(0, str(KIT))
import build_v64_bundle as b  # noqa: E402


def main() -> int:
    b.verify_baselines()
    b.INDEX.write_text(b.render_index(), encoding="utf-8", newline="\n")
    b.MANIFEST.write_text(b.render_manifest(), encoding="utf-8", newline="\n")
    with zipfile.ZipFile(b.OUT, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=7) as archive:
        for path in b.files():
            archive.write(path, b.PREFIX + path.relative_to(b.HERE).as_posix())
    count, digest = b.verify_zip(b.OUT)
    sidecar = b.OUT.with_name(b.OUT.name + ".sha256")
    sidecar.write_text(f"{digest}  {b.OUT.name}\n", encoding="utf-8", newline="\n")
    print(f"RESTAMP_OK members={count} zip_sha256={digest}")
    print(f"MANIFEST_sha256={b.sha256(b.MANIFEST)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
