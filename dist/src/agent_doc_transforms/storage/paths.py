# [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/agent-doc-transforms.org::storage-paths][storage-paths]]
"""Filesystem paths, XDG cache resolution, and turn ID helpers."""

import os
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

_SLUG_UNSAFE_RE = re.compile(r"[^A-Za-z0-9._-]+")
_STANDALONE_SESSION_ID = "standalone"


@dataclass(frozen=True, slots=True)
class CachePaths:
    """Resolved cache, session/cwd index, turns, and SQLite DB paths."""

    cache_dir: Path
    harness: str
    harness_dir: Path
    by_session_dir: Path
    by_cwd_dir: Path
    turns_dir: Path
    db_path: Path


def default_cache_dir() -> Path:
    """Return the unified AI integration cache root directory."""
    override = os.environ.get("AI_INTEGRATION_CACHE_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    xdg_cache = os.environ.get("XDG_CACHE_HOME", "").strip()
    base = Path(xdg_cache).expanduser() if xdg_cache else Path.home() / ".cache"
    return base / "emacs" / "ai-integrations"


def harness_cache_dir(
    cache_dir: Path | None = None,
    *,
    harness: str = "agy",
) -> Path:
    """Return the harness-scoped cache directory under the unified cache root."""
    root = cache_dir if cache_dir is not None else default_cache_dir()
    return root / harness


def default_turns_dir(
    cache_dir: Path | None = None,
    *,
    harness: str = "agy",
) -> Path:
    """Return the persistent turns directory under '<cache-root>/<harness>/turns'."""
    return harness_cache_dir(cache_dir, harness=harness) / "turns"


def default_turns_db_path(cache_dir: Path | None = None) -> Path:
    """Return the cross-harness SQLite WAL index path '<cache-root>/turns.sqlite3'."""
    root = cache_dir if cache_dir is not None else default_cache_dir()
    return root / "turns.sqlite3"


def resolve_cache_paths(
    cache_dir: Path | None = None,
    *,
    harness: str = "agy",
) -> CachePaths:
    """Resolve all cache and turn storage paths for a harness."""
    root = (cache_dir if cache_dir is not None else default_cache_dir()).expanduser()
    h_dir = root / harness
    return CachePaths(
        cache_dir=root,
        harness=harness,
        harness_dir=h_dir,
        by_session_dir=h_dir / "by-session",
        by_cwd_dir=h_dir / "by-cwd",
        turns_dir=h_dir / "turns",
        db_path=root / "turns.sqlite3",
    )


def slugify(value: str, fallback: str = "session", *, max_len: int = 48) -> str:
    """Sanitize an arbitrary string into a filesystem-safe slug."""
    cleaned = _SLUG_UNSAFE_RE.sub("-", value.strip()).strip(".-")
    return cleaned[:max_len] if cleaned else fallback


def sanitize_session_id(session_id: str | None) -> str:
    """Return a filesystem-safe session identifier, defaulting to 'standalone'."""
    if not session_id:
        return _STANDALONE_SESSION_ID
    return slugify(session_id, fallback=_STANDALONE_SESSION_ID, max_len=96)


def generate_turn_id(timestamp: datetime | None = None) -> str:
    """Generate a time-sortable turn ID formatted as '<YYYYMMDD-HHMMSS>-<6-hex>'."""
    ts = (timestamp or datetime.now(UTC)).astimezone(UTC).strftime("%Y%m%d-%H%M%S")
    return f"{ts}-{secrets.token_hex(3)}"


def create_turn_file_path(
    cwd: Path,
    *,
    session_id: str | None = None,
    turn_id: str | None = None,
    cache_dir: Path | None = None,
    harness: str = "agy",
    timestamp: datetime | None = None,
) -> Path:
    """Build a persistent turn '.org' path under '<harness>/turns/<session-id>/'."""
    safe_session = sanitize_session_id(session_id)
    turns_session_dir = default_turns_dir(cache_dir, harness=harness) / safe_session
    project_slug = slugify(cwd.resolve().name, fallback="workspace")
    effective_turn_id = turn_id or generate_turn_id(timestamp)
    base_name = f"ai-integration-{harness}-{project_slug}-{effective_turn_id}"
    candidate = turns_session_dir / f"{base_name}.org"
    suffix = 1
    while candidate.exists():
        candidate = turns_session_dir / f"{base_name}-{suffix}.org"
        suffix += 1
    return candidate
# storage-paths ends here
