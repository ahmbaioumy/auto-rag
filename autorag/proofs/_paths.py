"""Safe repo-relative path formatting for proof evidence JSONs (wo-g1-fix1d)."""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def display_path(
    path: Path | str,
    *,
    repo_root: Path | None = None,
    staging_root: Path | None = None,
) -> str:
    """Return a repo-relative POSIX path if under repo_root, else a username-free placeholder.

    Never raises ValueError when a proof runs from a clean copy against an external --root.
    """
    resolved = Path(path).resolve()
    root = (repo_root if repo_root is not None else REPO_ROOT).resolve()
    try:
        return resolved.relative_to(root).as_posix()
    except ValueError:
        pass

    if staging_root is not None:
        resolved_staging = Path(staging_root).resolve()
        try:
            rel_staging = resolved.relative_to(resolved_staging).as_posix()
            if rel_staging == ".":
                return f"<external>/{resolved.name}"
            return f"<staging_root>/{rel_staging}"
        except ValueError:
            pass

    return f"<external>/{resolved.name}"
