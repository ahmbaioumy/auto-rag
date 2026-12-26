#!/usr/bin/env python3
"""Validate the project's current SKILL.md frontmatter subset without dependencies."""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL_ROOT = ROOT / ".claude" / "skills"
AGENT_ROOT = ROOT / ".claude" / "agents"
NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
FIELDS = {"name", "description", "disable-model-invocation"}
AGENT_FIELDS = {"name", "description", "tools"}


def scalar(value: str, key: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError(f"{key} must have a scalar value")
    if value.startswith('"'):
        if len(value) < 2 or not value.endswith('"'):
            raise ValueError(f"{key} has an unterminated double-quoted scalar")
        body = value[1:-1]
        # Accept the YAML double-quoted escapes used in this project subset.
        try:
            import json
            parsed = json.loads(value)
        except Exception as exc:
            raise ValueError(f"{key} has an invalid double-quoted scalar: {exc}") from exc
        if not isinstance(parsed, str):
            raise ValueError(f"{key} must be a string")
        return parsed
    if value.startswith("'"):
        if len(value) < 2 or not value.endswith("'"):
            raise ValueError(f"{key} has an unterminated single-quoted scalar")
        return value[1:-1].replace("''", "'")
    if ":" in value or re.search(r"\s+#", value):
        raise ValueError(f"{key} contains YAML-significant punctuation; quote the value")
    if value[0] in "-?:,[]{}#&*!|>'%@`\"" or value in {"true", "false", "null", "~"}:
        raise ValueError(f"{key} must be quoted to remain a string scalar")
    return value


def parse_frontmatter(text: str, folder_name: str) -> dict[str, object]:
    if text.startswith("\ufeff"):
        raise ValueError("UTF-8 BOM before frontmatter")
    lines = text.splitlines()
    if not lines or lines[0] != "---":
        raise ValueError("SKILL.md must start with a --- frontmatter delimiter")
    try:
        end = lines.index("---", 1)
    except ValueError as exc:
        raise ValueError("missing closing --- frontmatter delimiter") from exc
    data: dict[str, object] = {}
    for number, line in enumerate(lines[1:end], start=2):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line[:1].isspace():
            raise ValueError(f"line {number}: nested frontmatter fields are outside this project's subset")
        if ":" not in line:
            raise ValueError(f"line {number}: expected key: value")
        key, raw = line.split(":", 1)
        key = key.strip()
        if key not in FIELDS:
            raise ValueError(f"line {number}: unsupported project frontmatter key {key!r}; update checker before adopting it")
        if key in data:
            raise ValueError(f"line {number}: duplicate key {key!r}")
        if key == "disable-model-invocation":
            value = raw.strip()
            if value not in {"true", "false"}:
                raise ValueError("disable-model-invocation must be true or false")
            data[key] = value == "true"
        else:
            data[key] = scalar(raw, key)
    for required in ("name", "description"):
        if required not in data:
            raise ValueError(f"missing required {required!r}")
    name = str(data["name"])
    description = str(data["description"])
    if len(name) > 64 or not NAME_RE.fullmatch(name):
        raise ValueError("name must be <=64 lowercase alphanumeric/hyphen characters with no edge or repeated hyphens")
    if name != folder_name:
        raise ValueError(f"name {name!r} does not match skill directory {folder_name!r}")
    if not description.strip() or len(description) > 1024:
        raise ValueError("description must be non-empty and <=1024 characters")
    return data


def parse_agent_frontmatter(text: str, filename_stem: str) -> dict[str, str]:
    if text.startswith("\ufeff"):
        raise ValueError("UTF-8 BOM before frontmatter")
    lines = text.splitlines()
    if not lines or lines[0] != "---":
        raise ValueError("agent profile must start with a --- frontmatter delimiter")
    try:
        end = lines.index("---", 1)
    except ValueError as exc:
        raise ValueError("missing closing --- frontmatter delimiter") from exc
    data: dict[str, str] = {}
    for number, line in enumerate(lines[1:end], start=2):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line[:1].isspace() or ":" not in line:
            raise ValueError(f"line {number}: expected simple key: value field")
        key, raw = line.split(":", 1)
        key = key.strip()
        if key not in AGENT_FIELDS:
            raise ValueError(f"line {number}: unsupported agent-profile field {key!r}")
        if key in data:
            raise ValueError(f"line {number}: duplicate key {key!r}")
        data[key] = scalar(raw, key)
    for required in AGENT_FIELDS:
        if required not in data:
            raise ValueError(f"missing required {required!r}")
    name = data["name"]
    if len(name) > 64 or not NAME_RE.fullmatch(name):
        raise ValueError("name must be <=64 lowercase alphanumeric/hyphen characters")
    if name != filename_stem:
        raise ValueError(f"name {name!r} does not match profile filename {filename_stem!r}")
    if not data["description"].strip() or len(data["description"]) > 1024:
        raise ValueError("description must be non-empty and <=1024 characters")
    tools = [item.strip() for item in data["tools"].split(",")]
    if not tools or any(not item for item in tools) or len(tools) != len(set(tools)):
        raise ValueError("tools must be a non-empty comma-separated list without duplicates")
    return data


def main() -> int:
    errors: list[str] = []
    files = sorted(SKILL_ROOT.glob("*/SKILL.md"))
    folders = sorted(p for p in SKILL_ROOT.iterdir() if p.is_dir()) if SKILL_ROOT.exists() else []
    if not files:
        print(f"ERROR no SKILL.md files under {SKILL_ROOT}", file=sys.stderr)
        return 1
    found = {p.parent.name for p in files}
    missing = [p.name for p in folders if p.name not in found]
    for folder in missing:
        errors.append(f"{folder}: missing case-sensitive SKILL.md")
    for path in files:
        try:
            parse_frontmatter(path.read_text(encoding="utf-8"), path.parent.name)
        except (OSError, UnicodeError, ValueError) as exc:
            errors.append(f"{path.relative_to(ROOT).as_posix()}: {exc}")
    if len(files) != 23:
        errors.append(f"expected 23 active project skills, found {len(files)}")
    profiles = sorted(AGENT_ROOT.glob("*.md"))
    if len(profiles) != 13:
        errors.append(f"expected 13 agent role profiles, found {len(profiles)}")
    for path in profiles:
        try:
            parse_agent_frontmatter(path.read_text(encoding="utf-8"), path.stem)
        except (OSError, UnicodeError, ValueError) as exc:
            errors.append(f"{path.relative_to(ROOT).as_posix()}: {exc}")
    if errors:
        print("SKILL_FRONTMATTER_FAIL")
        for error in errors:
            print(f"- {error}")
        return 1
    print(f"SKILL_AND_AGENT_FRONTMATTER_OK skills={len(files)} profiles={len(profiles)} subset=project-fields-only")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
