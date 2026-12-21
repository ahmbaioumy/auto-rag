"""WO-G6-DOCS S1-A: plain-text/markdown ingestion, deterministic structural chunker, ACL fields, masking.

No model, no OCR, no network. Every operational value comes from config (schema keys or g1_config `doc_ingest`).
Headings and the document title form a separate, non-quotable structural prefix; chunk text is the original span.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NoReturn

from autorag.engine.config import ConfigService, EngineConfig
from autorag.engine.sensitive import SensitivePolicy, build_policy, normalize_digits


class DocRefusal(ValueError):
    """Truthful refusal carrying a message ID from strings.en.yaml."""

    def __init__(self, message_id: str, text: str) -> None:
        super().__init__(text)
        self.message_id = message_id


def refuse(svc: ConfigService, message_id: str, **fields: Any) -> NoReturn:
    raise DocRefusal(message_id, svc.get_message(message_id, **fields))


def _setting(svc: ConfigService, key: str) -> Any:
    return svc.engine_setting("doc_ingest", key)


@dataclass(frozen=True)
class ChunkSpan:
    ordinal: int
    start: int
    end: int
    text: str
    structure: str


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    doc_id: str
    ordinal: int
    start: int
    end: int
    text: str  # masked (when masking is on), quotable original span
    search_text: str  # digit-normalised structural prefix + text; search only, never quoted
    structure: str  # title > heading path; non-quotable metadata
    content_hash: str
    folder: str
    allowed_roles: tuple[str, ...]
    deny_roles: tuple[str, ...]
    admin_only: bool
    authoritative: bool


def chunk_text(
    text: str,
    *,
    title: str,
    max_tokens: int,
    overlap_tokens: int,
    svc: ConfigService | None = None,
) -> list[ChunkSpan]:
    """Split at headings, then paragraphs, then word windows. Tokens are whitespace-separated words."""
    svc = svc or ConfigService()
    if overlap_tokens >= max_tokens or max_tokens < 1 or overlap_tokens < 0:
        refuse(svc, "MSG-DOC-06")
    heading_re = re.compile(str(_setting(svc, "heading_pattern")))
    word_re = re.compile(str(_setting(svc, "word_pattern")))
    sep = str(_setting(svc, "structure_separator"))

    stack: list[tuple[int, str]] = []
    # sections: (structure, words, paragraph-start word indexes)
    sections: list[tuple[str, list[tuple[int, int]], set[int]]] = []
    current: list[tuple[int, int]] = []
    starts: set[int] = set()
    in_paragraph = False
    current_structure = sep.join([title])

    def flush() -> None:
        nonlocal current, starts, in_paragraph
        if current:
            sections.append((current_structure, current, starts))
        current, starts, in_paragraph = [], set(), False

    offset = 0
    for line in text.splitlines(keepends=True):
        body = line.rstrip("\r\n")
        match = heading_re.match(body)
        if match:
            flush()
            level = len(match.group(1))
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, match.group(2).strip()))
            current_structure = sep.join([title] + [name for _, name in stack])
            in_paragraph = False
        elif not body.strip():
            in_paragraph = False
        else:
            if not in_paragraph:
                starts.add(len(current))
                in_paragraph = True
            for word in word_re.finditer(body):
                current.append((offset + word.start(), offset + word.end()))
        offset += len(line)
    flush()

    spans: list[ChunkSpan] = []
    for structure, words, para_starts in sections:
        count = len(words)
        i = 0
        while i < count:
            end = min(i + max_tokens, count)
            if end < count:
                cut = [j for j in para_starts if i + overlap_tokens < j <= end]
                if cut:
                    end = max(cut)
            first, last = words[i][0], words[end - 1][1]
            spans.append(ChunkSpan(len(spans), first, last, text[first:last], structure))
            if end >= count:
                break
            nxt = end - overlap_tokens
            i = nxt if nxt > i else end
    return spans


def normalise_folder(svc: ConfigService, folder: str) -> str:
    """Relative, case-folded, "/"-separated folder with "." and ".." resolved. Anything outside the root is refused."""
    sep = str(_setting(svc, "path_separator"))
    raw = folder.strip().replace("\\", sep)
    if re.match(str(_setting(svc, "absolute_folder_pattern")), raw):
        refuse(svc, "MSG-DOC-10", folder=folder)
    parent, current = str(_setting(svc, "parent_segment")), str(_setting(svc, "current_segment"))
    parts: list[str] = []
    for segment in raw.split(sep):
        name = segment.strip()
        if not name or name == current:
            continue
        if name == parent:
            if not parts:
                refuse(svc, "MSG-DOC-10", folder=folder)
            parts.pop()
            continue
        parts.append(name.casefold())
    return sep.join(parts)


def _try_normalise(svc: ConfigService, folder: str) -> str | None:
    try:
        return normalise_folder(svc, folder)
    except DocRefusal:
        return None


def _under(svc: ConfigService, folder: str, parent: str) -> bool:
    sep = str(_setting(svc, "path_separator"))
    return folder == parent or folder.startswith(parent + sep)


def resolve_acl(folder: str, config: EngineConfig, svc: ConfigService) -> tuple[tuple[str, ...], bool]:
    """(allowed_roles, admin_only). Nearest listed ancestor folder wins; an unlisted folder is admin-only."""
    norm = normalise_folder(svc, folder)
    if not config.get("documents.role_scope_from_folder"):
        return (), True
    nearest_chars = 0
    roles: tuple[str, ...] | None = None
    for scope in config.get("documents.folder_scopes") or []:
        scope_folder = _try_normalise(svc, str(scope["folder"]))
        if scope_folder is None:  # a listed folder outside the root grants nothing (fail closed)
            continue
        if _under(svc, norm, scope_folder) and (roles is None or len(scope_folder) > nearest_chars):
            nearest_chars = len(scope_folder)
            roles = tuple(str(r) for r in scope.get("roles", ()))
    if not roles:
        return (), True
    return roles, False


def _is_authoritative(folder: str, config: EngineConfig, svc: ConfigService) -> bool:
    root = config.get("documents.authoritative_folder")
    if not root:
        return False
    root_norm = _try_normalise(svc, str(root))
    return root_norm is not None and _under(svc, normalise_folder(svc, folder), root_norm)


def read_supported_text(path: Path, *, config: EngineConfig, svc: ConfigService) -> tuple[str, str]:
    """Return (text, sha256 of the bytes) or refuse truthfully (unsupported, image-only, too large, undecodable)."""
    suffix = path.suffix.lower()
    text_ext = [str(e) for e in _setting(svc, "text_extensions")]
    if suffix in [str(e) for e in _setting(svc, "image_extensions")]:
        refuse(svc, "MSG-DOC-02", name=path.name)
    if suffix not in text_ext:
        refuse(svc, "MSG-DOC-01", name=path.name, supported=", ".join(text_ext))
    limit_mb = int(config.get("documents.max_file_mb"))
    if path.stat().st_size > limit_mb * int(_setting(svc, "bytes_per_mb")):
        refuse(svc, "MSG-DOC-04", name=path.name, limit_mb=limit_mb)
    raw = path.read_bytes()
    try:
        return raw.decode("utf-8-sig"), hashlib.sha256(raw).hexdigest()
    except UnicodeDecodeError:
        refuse(svc, "MSG-DOC-05", name=path.name)


def ingest_file(
    path: Path,
    *,
    doc_id: str,
    folder: str,
    config: EngineConfig,
    svc: ConfigService | None = None,
    deny_roles: tuple[str, ...] = (),
    policy: SensitivePolicy | None = None,
) -> list[Chunk]:
    """Read, chunk, mask and attach ACL fields to every chunk. Nothing is stored here."""
    svc = svc or ConfigService()
    folder = normalise_folder(svc, folder)
    text, digest = read_supported_text(Path(path), config=config, svc=svc)
    title = Path(path).stem
    if config.get("privacy.mask_customer_data"):
        policy = policy or build_policy(config, svc)
        text = policy.mask_text(text)  # mask the whole document first: no value can straddle a chunk edge
        title = policy.mask_text(title)
    spans = chunk_text(
        text,
        title=title,
        max_tokens=int(config.get("retrieval.chunk_max_tokens")),
        overlap_tokens=int(config.get("retrieval.chunk_overlap_tokens")),
        svc=svc,
    )
    allowed, admin_only = resolve_acl(folder, config, svc)
    authoritative = _is_authoritative(folder, config, svc)
    joiner = str(_setting(svc, "chunk_id_separator"))
    chunks: list[Chunk] = []
    for span in spans:
        stored = span.text
        chunks.append(
            Chunk(
                chunk_id=f"{doc_id}{joiner}{span.ordinal}",
                doc_id=doc_id,
                ordinal=span.ordinal,
                start=span.start,
                end=span.end,
                text=stored,
                search_text=normalize_digits(f"{span.structure} {stored}"),
                structure=span.structure,
                content_hash=digest,
                folder=folder,
                allowed_roles=allowed,
                deny_roles=tuple(deny_roles),
                admin_only=admin_only,
                authoritative=authoritative,
            )
        )
    return chunks
