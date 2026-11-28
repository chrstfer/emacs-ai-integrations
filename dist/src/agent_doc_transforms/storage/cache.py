# [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/agent-doc-transforms.org::storage-cache][storage-cache]]
"""Session-scoped and workspace-keyed transcript pointer cache."""

import hashlib
import json
import os
import secrets
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agent_doc_transforms.storage.paths import harness_cache_dir


@dataclass(frozen=True, slots=True)
class CacheRecord:
    """Cached pointer from a session or workspace directory to an active transcript."""

    cwd: str
    transcript_path: str
    conversation_id: str | None
    updated_at: str
    source: str
    session_key: str | None = None


def detect_session_key() -> str | None:
    """Derive a per-terminal/pane session key shared across harness, hooks, editor."""
    explicit = os.environ.get("AI_INTEGRATION_SESSION_KEY", "").strip()
    if explicit:
        return explicit
    tmux_pane = os.environ.get("TMUX_PANE", "").strip()
    if tmux_pane:
        return f"tmux:{tmux_pane}"
    tty_env = os.environ.get("AI_INTEGRATION_TTY", "").strip()
    if tty_env:
        return f"tty:{tty_env}"
    for fd in (0, 1, 2):
        try:
            if os.isatty(fd):
                return f"tty:{os.ttyname(fd)}"
        except OSError:
            continue
    return None


def _hash_key(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _cwd_cache_key(cwd: Path) -> str:
    return _hash_key(str(cwd.resolve()))


def _session_cache_key(session_key: str) -> str:
    return _hash_key(session_key)


def _prefer_full_transcript(path: Path) -> Path:
    if path.name == "transcript.jsonl":
        full_candidate = path.with_name("transcript_full.jsonl")
        if full_candidate.is_file():
            return full_candidate
    return path


def _extract_conversation_id(transcript_path: Path) -> str | None:
    parts = transcript_path.parts
    for idx, part in enumerate(parts):
        if part == "brain" and idx + 1 < len(parts):
            return parts[idx + 1]
    return None


def _extract_payload_paths(
    payload: dict[str, Any],
) -> tuple[str | None, str | None, list[str]]:
    """Extract (transcript_path, conversation_id, cwds) from hook/statusLine JSON."""
    raw_transcript = payload.get("transcriptPath") or payload.get("transcript_path")
    transcript_str = (
        raw_transcript if isinstance(raw_transcript, str) and raw_transcript else None
    )

    raw_conv_id = payload.get("conversationId") or payload.get("conversation_id")
    conv_id = raw_conv_id if isinstance(raw_conv_id, str) and raw_conv_id else None

    cwds: list[str] = []
    for key in ("cwd", "current_dir", "project_dir"):
        val = payload.get(key)
        if isinstance(val, str) and val:
            cwds.append(val)

    workspace = payload.get("workspace")
    if isinstance(workspace, dict):
        for key in ("current_dir", "project_dir", "cwd", "path"):
            val = workspace.get(key)
            if isinstance(val, str) and val:
                cwds.append(val)
    elif isinstance(workspace, str) and workspace:
        cwds.append(workspace)

    workspace_paths = payload.get("workspacePaths") or payload.get("workspace_paths")
    if isinstance(workspace_paths, list):
        for item in workspace_paths:
            if isinstance(item, str) and item:
                cwds.append(item)

    deduped = list(dict.fromkeys(cwds))
    return transcript_str, conv_id, deduped


def write_json_atomic(path: Path, data: dict[str, Any]) -> None:
    """Atomically write JSON data to PATH with mode 0600."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(
        f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp"
    )
    fd = os.open(
        tmp_path,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL,
        0o600,
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(data, indent=2) + "\n")
        tmp_path.chmod(0o600)
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def load_cache_record(path: Path) -> CacheRecord | None:
    """Load and validate a CacheRecord JSON file, returning None if absent/corrupt."""
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except OSError, json.JSONDecodeError:
        return None
    if not isinstance(raw, dict):
        return None
    tpath = raw.get("transcript_path")
    if not isinstance(tpath, str) or not tpath:
        return None
    raw_sess = raw.get("session_key")
    return CacheRecord(
        cwd=str(raw.get("cwd", "")),
        transcript_path=tpath,
        conversation_id=raw.get("conversation_id")
        if isinstance(raw.get("conversation_id"), str)
        else None,
        updated_at=str(raw.get("updated_at", "")),
        source=str(raw.get("source", "cache")),
        session_key=raw_sess if isinstance(raw_sess, str) and raw_sess else None,
    )


def update_cache_from_payload(
    payload: dict[str, Any],
    *,
    cache_dir: Path | None = None,
    harness: str = "agy",
    source: str = "hook",
    session_key: str | None = None,
) -> CacheRecord | None:
    """Persist session-scoped and workspace-keyed transcript pointers."""
    transcript_str, conv_id, cwds = _extract_payload_paths(payload)
    if not transcript_str:
        return None

    transcript_path = _prefer_full_transcript(Path(transcript_str).expanduser())
    if conv_id is None:
        conv_id = _extract_conversation_id(transcript_path)

    effective_session = (
        session_key if session_key is not None else detect_session_key()
    )
    target_cache = harness_cache_dir(cache_dir, harness=harness)
    now_iso = datetime.now(UTC).isoformat()
    primary_cwd = str(Path(cwds[0]).expanduser().resolve()) if cwds else ""

    record = CacheRecord(
        cwd=primary_cwd,
        transcript_path=str(transcript_path),
        conversation_id=conv_id,
        updated_at=now_iso,
        source=source,
        session_key=effective_session,
    )
    record_dict = asdict(record)

    if effective_session:
        sess_key = _session_cache_key(effective_session)
        sess_file = target_cache / "by-session" / f"{sess_key}.json"
        write_json_atomic(sess_file, record_dict)

    for raw_cwd in cwds:
        cwd_path = Path(raw_cwd).expanduser()
        key_file = target_cache / "by-cwd" / f"{_cwd_cache_key(cwd_path)}.json"
        write_json_atomic(key_file, record_dict)

    return record


def read_session_cache(
    session_key: str | None = None,
    *,
    cache_dir: Path | None = None,
    harness: str = "agy",
) -> CacheRecord | None:
    """Read the cached transcript record for SESSION_KEY (or detected session)."""
    effective = session_key if session_key is not None else detect_session_key()
    if not effective:
        return None
    target_cache = harness_cache_dir(cache_dir, harness=harness)
    sess_file = target_cache / "by-session" / f"{_session_cache_key(effective)}.json"
    return load_cache_record(sess_file)


def read_cwd_cache(
    cwd: Path,
    *,
    cache_dir: Path | None = None,
    harness: str = "agy",
) -> CacheRecord | None:
    """Read the cached transcript record for an exact workspace CWD."""
    target_cache = harness_cache_dir(cache_dir, harness=harness)
    cwd_file = target_cache / "by-cwd" / f"{_cwd_cache_key(cwd)}.json"
    return load_cache_record(cwd_file)
# storage-cache ends here
