"""Build/check the v6.4 skills kit from its preserved v6.3 source tree."""
from __future__ import annotations

import argparse
import hashlib
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent
INNER = HERE / "CX_Knowledge_Assistant_Build_Kit"
OUT = HERE.parent / "AutoRAG_v6.4_Agent_Kit.zip"
PREFIX = "auto_rag_v6_4_agent_kit/"
INDEX = HERE / "INDEX.md"
MANIFEST = HERE / "MANIFEST.sha256"
EXCLUDED = {".git", "__pycache__", ".pytest_cache"}
EXPECTED_V62 = "c9a2ae5e82cc8fbbf4438fba14e5465e44129e754070f35885be57e7a9d80c86"
EXPECTED_V61 = "15026abf1792bee7efca88fbe0676c37dd349cac2c0370ba23d892db0751744b"
V62_COPY = HERE / "provenance" / "AutoRAG_v6.2_Team_Kit.zip"
V61_COPY = HERE / "provenance" / "AutoRAG_v6.1_Core_Kit.zip"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def files() -> list[Path]:
    result = []
    for path in HERE.rglob("*"):
        rel = path.relative_to(HERE)
        if not path.is_file() or path.suffix == ".pyc" or any(part in EXCLUDED for part in rel.parts):
            continue
        if path.is_symlink():
            raise ValueError(f"symlinks are not allowed in release input: {rel.as_posix()}")
        result.append(path)
    return sorted(result, key=lambda p: p.relative_to(HERE).as_posix().casefold())


def describe(rel: str) -> str:
    parts = rel.split("/")
    name = parts[-1]
    if rel == "INDEX.md": return "Generated full archive inventory; includes every member and this index."
    if rel == "MANIFEST.sha256": return "Generated SHA-256 manifest; hashes all files except this manifest."
    if name == "AutoRAG_Agent_Skills.md": return "Portable AI coding-agent skills guide, package checks, and tested v6.3 baseline findings."
    if name == "AutoRAG_Preimplementation_Reference.md": return "Comparative implementation research, code paths, algorithms, datasets and source references."
    if name == "AGENTS.md": return "Agent entrypoint and required-reading route."
    if name == "CONTEXT.md": return "Maintained package context and update instructions."
    if name == "CLAUDE.md": return "Controlling Claude Code instructions and historical v6.3 source text."
    if name == "README.md": return "Package entrypoint, scope, reading order and build/check commands."
    if ".claude/skills/" in rel and name == "SKILL.md":
        return "Reusable AI agent skill package instructions."
    if ".claude/agents/" in rel:
        return "Build-time role profile; role names do not prove execution or independence."
    if rel.startswith("provenance/"):
        return "Preserved original version archive for provenance and inherited validation."
    if rel.startswith("source_v6/"):
        return "Preserved inherited v6 source/reference material."
    if rel.startswith("business_formula_library/"):
        return "Separate formula-library source/data and its documentation."
    if "/audit/" in rel:
        return "Readiness audit, source trace, checklist, ledger, or gate evidence."
    if "/docs/" in rel:
        return "Project requirements, architecture, operating procedure, or research documentation."
    if "/tests/" in rel or "/tools/" in rel:
        return "Build-time verifier, validator, or regression test; not product runtime code."
    if "/poc/" in rel:
        return "Synthetic proof-of-concept fixture or harness; not live connector evidence."
    if name.lower().endswith((".json", ".yaml", ".yml", ".csv", ".sql")):
        return "Project data, configuration, fixture, or structured evidence file; inspect its parent documentation."
    if name.lower().endswith((".md", ".txt")):
        return "Project guidance, source note, or preserved historical record."
    return "Preserved project source or support file; consult its parent documentation."


def render_index() -> str:
    entries = [p.relative_to(HERE).as_posix() for p in files()]
    if "INDEX.md" not in entries: entries.append("INDEX.md")
    if "MANIFEST.sha256" not in entries: entries.append("MANIFEST.sha256")
    entries = sorted(set(entries), key=str.casefold)
    groups: dict[str, list[str]] = {"Package controls": [], "Package-root documents and build files": [],
        "Active inner AutoRAG project kit": [], "Preserved formula/source materials": [], "Historical provenance and inherited sources": []}
    for rel in entries:
        if rel in {"INDEX.md", "MANIFEST.sha256"}:
            groups["Package controls"].append(rel)
        elif rel.startswith("CX_Knowledge_Assistant_Build_Kit/"):
            groups["Active inner AutoRAG project kit"].append(rel)
        elif rel.startswith("provenance/") or rel.startswith("source_v6/"):
            groups["Historical provenance and inherited sources"].append(rel)
        elif rel.startswith("business_formula_library/"):
            groups["Preserved formula/source materials"].append(rel)
        elif rel.startswith("CX_Knowledge_Assistant_Build_Kit"):
            groups["Active inner AutoRAG project kit"].append(rel)
        else:
            groups["Package-root documents and build files"].append(rel)
    out = ["# Auto-RAG v6.4 complete archive index", "", "Generated by `build_v64_bundle.py`. This list is regenerated from actual package files on every build. The SHA-256 manifest hashes all listed files other than itself; the index is hashed by the manifest. `.git`, cache directories and `.pyc` build artifacts are excluded from the deliverable.", "", f"**Indexed archive members:** {len(entries)}", ""]
    for title, paths in groups.items():
        if not paths: continue
        out.extend([f"## {title}", ""])
        for rel in paths:
            out.append(f"- [`{rel}`](<{rel}>) — {describe(rel)}")
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def render_manifest() -> str:
    rows = []
    for path in files():
        rel = path.relative_to(HERE).as_posix()
        if rel == "MANIFEST.sha256":
            continue
        rows.append(f"{sha256(path)}  {rel}")
    return "\n".join(rows) + "\n"


def verify_baselines() -> None:
    for path, expected in ((V62_COPY, EXPECTED_V62), (V61_COPY, EXPECTED_V61)):
        if not path.is_file() or sha256(path) != expected:
            raise ValueError(f"preserved provenance archive mismatch: {path}")
    with zipfile.ZipFile(V62_COPY) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)) or any(".." in PurePosixPath(n).parts for n in names):
            raise ValueError("v6.2 provenance archive has duplicate or unsafe paths")


def check_local_links(root: Path) -> int:
    package_boundary = root.parent if root.name == "CX_Knowledge_Assistant_Build_Kit" else root
    paths = [root / "README.md", root / "CLAUDE.md", root / "AGENTS.md", root / "CONTEXT.md",
        root / "AutoRAG_Agent_Skills.md", root / "AutoRAG_Preimplementation_Reference.md"]
    if not (root / "CX_Knowledge_Assistant_Build_Kit").is_dir():
        paths.extend([root / "docs" / "V6_SKILL_INVOCATION_MATRIX.md", root / ".claude" / "skills" / "cc-wfm-domain" / "SKILL.md"])
        paths.extend(sorted((root / ".claude" / "agents").glob("*.md")))
    failures = []
    checked = 0
    link_re = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
    for source in paths:
        if not source.is_file():
            failures.append(f"missing linked-document source {source.relative_to(root)}")
            continue
        text = source.read_text(encoding="utf-8")
        for match in link_re.finditer(text):
            target = match.group(1).strip().strip("<>")
            if not target or re.match(r"^[a-z][a-z0-9+.-]*:", target, flags=re.I) or target.startswith("#"):
                continue
            target = target.split("#", 1)[0].split("?", 1)[0]
            if not target:
                continue
            checked += 1
            resolved = (source.parent / target).resolve()
            if package_boundary.resolve() not in resolved.parents and resolved != package_boundary.resolve():
                failures.append(f"local link escapes package: {source.relative_to(root)} -> {target}")
            elif not resolved.exists():
                failures.append(f"broken local link: {source.relative_to(root)} -> {target}")
    if failures:
        raise ValueError("local Markdown links failed:\n" + "\n".join(failures))
    if not (root / "CX_Knowledge_Assistant_Build_Kit").is_dir():
        matrix = (root / "docs" / "V6_SKILL_INVOCATION_MATRIX.md").read_text(encoding="utf-8")
        cc = (root / ".claude" / "skills" / "cc-wfm-domain" / "SKILL.md").read_text(encoding="utf-8")
        if "AutoRAG_Agent_Skills.md" not in matrix or "AutoRAG_Preimplementation_Reference.md" not in matrix:
            raise ValueError("active skill invocation matrix must link both standalone guides")
        if "AutoRAG_Agent_Skills.md" not in cc or "AutoRAG_Preimplementation_Reference.md" not in cc:
            raise ValueError("CC/WFM skill must link both standalone guides")
        for profile in sorted((root / ".claude" / "agents").glob("*.md")):
            text = profile.read_text(encoding="utf-8")
            if "AutoRAG_Agent_Skills.md" not in text or "AutoRAG_Preimplementation_Reference.md" not in text:
                raise ValueError(f"agent profile missing standalone guide links: {profile.name}")
    for guide in (root / "AutoRAG_Agent_Skills.md",):
        text = guide.read_text(encoding="utf-8")
        section = text.split("### Routing/evaluation set for all 23 skills", 1)
        if len(section) != 2:
            raise ValueError("AI skills guide is missing the complete routing/evaluation set")
        table = section[1].split("These are proposed evaluation prompts", 1)[0]
        routed = set(re.findall(r"^\| `([a-z0-9-]+)` \|", table, flags=re.M))
        skill_root = root / "CX_Knowledge_Assistant_Build_Kit" / ".claude" / "skills" if (root / "CX_Knowledge_Assistant_Build_Kit").is_dir() else root / ".claude" / "skills"
        expected = {p.parent.name for p in skill_root.glob("*/SKILL.md")}
        if len(routed) != 23 or routed != expected:
            raise ValueError(f"skill routing rows do not match inventory; missing={sorted(expected-routed)} extra={sorted(routed-expected)}")
    return checked


def safe_extract(archive: zipfile.ZipFile, destination: Path) -> None:
    root = destination.resolve()
    names = set()
    for info in archive.infolist():
        name = info.filename
        rel = PurePosixPath(name)
        if name in names:
            raise ValueError(f"duplicate archive member: {name}")
        names.add(name)
        if rel.is_absolute() or ".." in rel.parts or "\\" in name:
            raise ValueError(f"unsafe archive member: {name}")
        target = (destination / Path(*rel.parts)).resolve()
        if root not in target.parents and target != root:
            raise ValueError(f"archive path escapes destination: {name}")
        target.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(info) as source, target.open("wb") as output:
            shutil.copyfileobj(source, output)


def run(command: list[str], cwd: Path) -> None:
    print("RUN", " ".join(command), flush=True)
    subprocess.run(command, cwd=cwd, check=True)


def expected_archive_names() -> set[str]:
    return {PREFIX + p.relative_to(HERE).as_posix() for p in files()}


def verify_zip(archive_path: Path) -> tuple[int, str]:
    expected = expected_archive_names()
    with zipfile.ZipFile(archive_path) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)):
            raise ValueError("duplicate archive paths")
        if set(names) != expected:
            missing, extra = sorted(expected - set(names)), sorted(set(names) - expected)
            raise ValueError(f"archive inventory mismatch; missing={missing[:5]} extra={extra[:5]}")
        if any(n.startswith("/") or ".." in PurePosixPath(n).parts or "\\" in n for n in names):
            raise ValueError("unsafe archive path")
        for info in archive.infolist():
            if info.file_size > 0 and info.compress_size == 0:
                raise ValueError(f"invalid compressed member: {info.filename}")
        manifest_name = PREFIX + "MANIFEST.sha256"
        manifest_text = archive.read(manifest_name).decode("utf-8")
        parsed = {}
        for line in manifest_text.splitlines():
            digest, rel = line.split("  ", 1)
            parsed[rel] = digest
        expected_manifest_paths = {n[len(PREFIX):] for n in names if n != manifest_name}
        if set(parsed) != expected_manifest_paths:
            raise ValueError("archive manifest does not cover every file except itself")
        for rel, digest in parsed.items():
            if hashlib.sha256(archive.read(PREFIX + rel)).hexdigest() != digest:
                raise ValueError(f"archive hash mismatch: {rel}")
        return len(names), hashlib.sha256(archive_path.read_bytes()).hexdigest()


def check_only() -> int:
    verify_baselines()
    expected_index = render_index()
    expected_manifest = render_manifest()
    if not INDEX.is_file() or INDEX.read_text(encoding="utf-8") != expected_index:
        raise ValueError("INDEX.md is stale; run `python build_v64_bundle.py` to regenerate")
    if not MANIFEST.is_file() or MANIFEST.read_text(encoding="utf-8") != expected_manifest:
        raise ValueError("MANIFEST.sha256 is stale; run `python build_v64_bundle.py` to regenerate")
    outer_links = check_local_links(HERE)
    inner_links = check_local_links(INNER)
    if not OUT.is_file():
        raise FileNotFoundError(f"release ZIP missing: {OUT}")
    count, digest = verify_zip(OUT)
    print(f"V64_CHECK_OK members={count} local_links={outer_links + inner_links} sha256={digest}")
    return 0


def build() -> int:
    if not INNER.is_dir():
        raise FileNotFoundError(INNER)
    verify_baselines()
    INDEX.write_text(render_index(), encoding="utf-8", newline="\n")
    MANIFEST.write_text(render_manifest(), encoding="utf-8", newline="\n")
    archive_files = files()
    with tempfile.TemporaryDirectory(prefix="autorag_v64_release_") as temporary:
        temp_root = Path(temporary)
        with zipfile.ZipFile(OUT, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=7) as archive:
            for path in archive_files:
                archive.write(path, PREFIX + path.relative_to(HERE).as_posix())
        member_count, digest = verify_zip(OUT)
        extracted = temp_root / "clean"
        with zipfile.ZipFile(OUT) as archive:
            safe_extract(archive, extracted)
        clean_outer = extracted / PREFIX.rstrip("/")
        clean_inner = clean_outer / "CX_Knowledge_Assistant_Build_Kit"
        for rel in ("AutoRAG_Agent_Skills.md", "AutoRAG_Preimplementation_Reference.md", "INDEX.md", "MANIFEST.sha256"):
            if not (clean_outer / rel).is_file():
                raise ValueError(f"clean archive missing required root file: {rel}")
        if (clean_inner / "AutoRAG_Agent_Skills.md").read_bytes() != (clean_outer / "AutoRAG_Agent_Skills.md").read_bytes():
            normalized_outer = (clean_outer / "AutoRAG_Agent_Skills.md").read_text(encoding="utf-8").replace("CX_Knowledge_Assistant_Build_Kit/", "")
            if normalized_outer != (clean_inner / "AutoRAG_Agent_Skills.md").read_text(encoding="utf-8"):
                raise ValueError("outer and inner skills guides differ beyond relative-link adaptation")
        if (clean_inner / "AutoRAG_Preimplementation_Reference.md").read_bytes() != (clean_outer / "AutoRAG_Preimplementation_Reference.md").read_bytes():
            raise ValueError("outer and inner research reference differ")
        outer_links = check_local_links(clean_outer)
        inner_links = check_local_links(clean_inner)
        for rel, expected in (("provenance/AutoRAG_v6.2_Team_Kit.zip", EXPECTED_V62), ("provenance/AutoRAG_v6.1_Core_Kit.zip", EXPECTED_V61)):
            if sha256(clean_outer / rel) != expected:
                raise ValueError(f"clean-extract provenance mismatch: {rel}")
        for script_name, expected_text in (("build_v61_bundle.py", "Historical v6.1 builder disabled"), ("build_v62_bundle.py", "Historical v6.2 builder disabled"), ("build_v63_bundle.py", "Historical v6.3 builder disabled")):
            result = subprocess.run([sys.executable, script_name], cwd=clean_outer, text=True, capture_output=True)
            if result.returncode == 0 or expected_text not in (result.stdout + result.stderr):
                raise ValueError(f"historical builder safety check failed: {script_name}")
        if any((clean_outer.parent / name).exists() for name in ("AutoRAG_v6.1_Core_Kit.zip", "AutoRAG_v6.2_Team_Kit.zip", "AutoRAG_v6.3_Opus_Kit.zip")):
            raise ValueError("a historical builder wrote or replaced a sibling archive")
        run([sys.executable, "tools/check_agent_skills.py"], clean_inner)
        run([sys.executable, "-m", "unittest", "tests.test_agent_skills", "tests.test_review_record", "tests.test_v63_readiness", "-v"], clean_inner)
        run([sys.executable, "tools/check_v62_kit.py"], clean_inner)
        run([sys.executable, "tools/check_review_record.py", "--preflight", "examples/preflight-record-example.json"], clean_inner)
        run([sys.executable, "tools/check_review_record.py", "--handoff", "examples/handoff-record-example.json"], clean_inner)
        run([sys.executable, "tools/check_review_record.py", "examples/review-record-example.json"], clean_inner)
        run([sys.executable, "tools/check_v63_readiness.py"], clean_inner)
        run([sys.executable, "poc/v6_validation/check_bundle_integrity.py"], clean_inner)
        run([sys.executable, "poc/v6_validation/validate_fixtures.py"], clean_inner)
        run([sys.executable, "tests/test_upstream_regressions.py"], clean_inner)
        run([sys.executable, "poc/v6_1_core_validation/run_core_harness.py"], clean_inner)
    print(f"ARCHIVE_OK path={OUT} members={member_count} local_links={outer_links + inner_links} sha256={digest}", flush=True)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="read-only check of index, manifest and existing ZIP")
    args = parser.parse_args()
    return check_only() if args.check else build()


if __name__ == "__main__":
    raise SystemExit(main())
