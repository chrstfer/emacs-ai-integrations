# [[file:../../../agent-doc-transforms.org::*=transcript=][=transcript=:1]]
"""Antigravity CLI transcript discovery, caching, and message extraction."""

import hashlib
import json
import os
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


@dataclass(frozen=True, slots=True)
class AssistantMessage:
    """Latest visible assistant message and metadata from a transcript."""

    content: str
    transcript_path: Path
    conversation_id: str | None = None
    step_index: int | None = None
    model: str | None = None
    created_at: str | None = None
    status: str | None = None
    input_tokens: int | None = None
    cache_read_tokens: int | None = None
    output_tokens: int | None = None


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
    """Derive a per-terminal/pane session key shared across agy, hooks, and editor."""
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


def default_brain_dir() -> Path:
    """Return the default Antigravity CLI brain directory."""
    app_dir = os.environ.get("ANTIGRAVITY_APP_DATA_DIR", "").strip()
    if app_dir:
        return Path(app_dir).expanduser() / "brain"
    return Path.home() / ".gemini" / "antigravity-cli" / "brain"


def prefer_full_transcript(path: Path) -> Path:
    """Return sibling transcript_full.jsonl when available."""
    if path.name == "transcript.jsonl":
        full_candidate = path.with_name("transcript_full.jsonl")
        if full_candidate.is_file():
            return full_candidate
    return path


def extract_conversation_id(transcript_path: Path) -> str | None:
    """Infer conversation UUID from .../brain/<id>/.system_generated/logs/..."""
    parts = transcript_path.parts
    for idx, part in enumerate(parts):
        if part == "brain" and idx + 1 < len(parts):
            return parts[idx + 1]
    return None


def _hash_key(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _cwd_cache_key(cwd: Path) -> str:
    return _hash_key(str(cwd.resolve()))


def _session_cache_key(session_key: str) -> str:
    return _hash_key(session_key)


def _write_json_atomic(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(f".{os.getpid()}.tmp")
    tmp_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    tmp_path.replace(path)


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


def update_cache_from_payload(
    payload: dict[str, Any],
    *,
    cache_dir: Path | None = None,
    source: str = "hook",
    session_key: str | None = None,
) -> CacheRecord | None:
    """Persist session-scoped and workspace-keyed transcript pointers."""
    transcript_str, conv_id, cwds = _extract_payload_paths(payload)
    if not transcript_str:
        return None

    transcript_path = prefer_full_transcript(Path(transcript_str).expanduser())
    if conv_id is None:
        conv_id = extract_conversation_id(transcript_path)

    effective_session = (
        session_key if session_key is not None else detect_session_key()
    )
    target_cache = harness_cache_dir(cache_dir, harness="agy")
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
        _write_json_atomic(sess_file, record_dict)

    for raw_cwd in cwds:
        cwd_path = Path(raw_cwd).expanduser()
        key_file = target_cache / "by-cwd" / f"{_cwd_cache_key(cwd_path)}.json"
        _write_json_atomic(key_file, record_dict)

    return record


def _load_cache_record(path: Path) -> CacheRecord | None:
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


def _same_git_workspace(ancestor: Path, descendant: Path) -> bool:
    """Return True if descendant is inside ancestor without crossing a .git root."""
    anc = ancestor.resolve()
    desc = descendant.resolve()
    if desc == anc:
        return True
    try:
        desc.relative_to(anc)
    except ValueError:
        return False
    cur = desc
    while cur != anc:
        if (cur / ".git").exists():
            return False
        cur = cur.parent
    return True


def _extract_tool_call_paths(entry: dict[str, Any]) -> list[str]:
    """Extract file/workspace paths strictly from MODEL tool_calls arguments."""
    tool_calls = entry.get("tool_calls")
    if not isinstance(tool_calls, list):
        return []
    paths: list[str] = []
    for call in tool_calls:
        if not isinstance(call, dict):
            continue
        args = call.get("args")
        if not isinstance(args, dict):
            continue
        for key in ("Path", "path", "file_path", "Cwd", "cwd"):
            val = args.get(key)
            if isinstance(val, str) and val:
                cleaned = val.strip().strip('"')
                if cleaned.startswith("/"):
                    paths.append(cleaned)
    return paths


def _transcript_owns_workspace(transcript_path: Path, target_cwd: Path) -> bool:
    """Return True if transcript tool-call file paths belong primarily to target_cwd."""
    resolved_target = target_cwd.resolve()
    target_str = str(resolved_target)
    gemini_dir = str(Path.home() / ".gemini")
    matching = 0
    total = 0
    try:
        with transcript_path.open("r", encoding="utf-8", errors="replace") as handle:
            for raw_line in handle:
                line = raw_line.strip()
                if not line or '"tool_calls"' not in line:
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(entry, dict):
                    continue
                for raw_path in _extract_tool_call_paths(entry):
                    if raw_path.startswith(gemini_dir) and not target_str.startswith(
                        gemini_dir
                    ):
                        continue
                    if raw_path.startswith("/tmp/") and not target_str.startswith(
                        "/tmp/"
                    ):
                        continue
                    candidate = Path(raw_path)
                    total += 1
                    if _same_git_workspace(resolved_target, candidate):
                        matching += 1
    except OSError:
        return False
    return matching > 0 and matching * 2 >= total


def _discover_from_brain_dir(
    cwd: Path, brain_dir: Path
) -> tuple[Path, str | None] | None:
    if not brain_dir.is_dir():
        return None

    candidates: list[Path] = []
    for entry in brain_dir.iterdir():
        if not entry.is_dir():
            continue
        logs_dir = entry / ".system_generated" / "logs"
        full_log = logs_dir / "transcript_full.jsonl"
        compact_log = logs_dir / "transcript.jsonl"
        if full_log.is_file():
            candidates.append(full_log)
        elif compact_log.is_file():
            candidates.append(compact_log)

    if not candidates:
        return None

    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    for candidate in candidates[:12]:
        if _transcript_owns_workspace(candidate, cwd):
            return candidate, extract_conversation_id(candidate)

    # Never fall back blindly to an unrelated session's transcript
    return None


def _resolve_from_env_conversation(
    brain_dir: Path | None,
) -> tuple[Path, str | None] | None:
    conv_id = os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "").strip()
    if not conv_id:
        return None
    root = brain_dir if brain_dir is not None else default_brain_dir()
    logs_dir = root / conv_id / ".system_generated" / "logs"
    for name in ("transcript_full.jsonl", "transcript.jsonl"):
        candidate = logs_dir / name
        if candidate.is_file():
            return candidate, conv_id
    return None


def resolve_transcript_path(
    cwd: Path,
    *,
    cache_dir: Path | None = None,
    brain_dir: Path | None = None,
    session_key: str | None = None,
) -> tuple[Path, str | None] | None:
    """Resolve the active transcript strictly isolated to the current session/cwd."""
    # 1. Exact conversation ID from Antigravity runtime environment
    env_match = _resolve_from_env_conversation(brain_dir)
    if env_match is not None:
        return env_match

    target_cache = harness_cache_dir(cache_dir, harness="agy")
    resolved_cwd = cwd.resolve()
    effective_session = (
        session_key if session_key is not None else detect_session_key()
    )

    # 2. Exact session-scoped cache (tmux pane / tty), validated against workspace cwd
    if effective_session:
        sess_key = _session_cache_key(effective_session)
        sess_file = target_cache / "by-session" / f"{sess_key}.json"
        sess_record = _load_cache_record(sess_file)
        if sess_record is not None:
            candidate = prefer_full_transcript(Path(sess_record.transcript_path))
            cwd_ok = not sess_record.cwd or _same_git_workspace(
                Path(sess_record.cwd), resolved_cwd
            )
            if candidate.is_file() and cwd_ok:
                conv_id = sess_record.conversation_id or extract_conversation_id(
                    candidate
                )
                return candidate, conv_id

    # 3. Exact cwd (or enclosing repo root without crossing a nested .git boundary),
    # rejecting records owned by a different known session_key.
    for ancestor in (resolved_cwd, *resolved_cwd.parents):
        key_file = target_cache / "by-cwd" / f"{_cwd_cache_key(ancestor)}.json"
        record = _load_cache_record(key_file)
        if record is not None:
            session_conflict = (
                effective_session is not None
                and record.session_key is not None
                and record.session_key != effective_session
            )
            if not session_conflict:
                candidate = prefer_full_transcript(Path(record.transcript_path))
                if candidate.is_file():
                    return candidate, record.conversation_id or extract_conversation_id(
                        candidate
                    )
        if (ancestor / ".git").exists():
            break

    # 4. Strict workspace-owned fallback in brain_dir (only when no session conflict)
    if effective_session is None:
        return _discover_from_brain_dir(
            resolved_cwd, brain_dir or default_brain_dir()
        )

    # Even with a session_key (e.g. hooks not wired yet), allow strict workspace-owned
    # brain discovery ONLY if no other session owns this cwd in cache.
    exact_cwd_record = _load_cache_record(
        target_cache / "by-cwd" / f"{_cwd_cache_key(resolved_cwd)}.json"
    )
    if (
        exact_cwd_record is not None
        and exact_cwd_record.session_key is not None
        and exact_cwd_record.session_key != effective_session
    ):
        return None

    return _discover_from_brain_dir(resolved_cwd, brain_dir or default_brain_dir())


def _opt_int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _opt_str(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def extract_last_assistant_message(
    transcript_path: Path,
    *,
    conversation_id: str | None = None,
) -> AssistantMessage | None:
    """Extract the latest visible MODEL PLANNER_RESPONSE entry from JSONL transcript."""
    resolved = prefer_full_transcript(transcript_path)
    if not resolved.is_file():
        return None

    last_entry: dict[str, Any] | None = None
    with resolved.open("r", encoding="utf-8", errors="replace") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(entry, dict):
                continue
            if (
                entry.get("source") == "MODEL"
                and entry.get("type") == "PLANNER_RESPONSE"
                and isinstance(entry.get("content"), str)
                and entry["content"].strip()
            ):
                last_entry = entry

    if last_entry is None:
        return None

    conv_id = conversation_id or extract_conversation_id(resolved)
    return AssistantMessage(
        content=str(last_entry["content"]),
        transcript_path=resolved,
        conversation_id=conv_id,
        step_index=_opt_int(last_entry.get("step_index")),
        model=_opt_str(last_entry.get("model")),
        created_at=_opt_str(last_entry.get("created_at")),
        status=_opt_str(last_entry.get("status")),
        input_tokens=_opt_int(last_entry.get("input_tokens")),
        cache_read_tokens=_opt_int(last_entry.get("cache_read_tokens")),
        output_tokens=_opt_int(last_entry.get("output_tokens")),
    )
# =transcript=:1 ends here
