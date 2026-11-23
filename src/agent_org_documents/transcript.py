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
    """Cached pointer from a workspace directory to an active transcript."""

    cwd: str
    transcript_path: str
    conversation_id: str | None
    updated_at: str
    source: str


def default_cache_dir() -> Path:
    """Return the XDG cache directory for agy transcript pointers."""
    xdg_cache = os.environ.get("XDG_CACHE_HOME")
    base = Path(xdg_cache) if xdg_cache else Path.home() / ".cache"
    return base / "my-ai-integration" / "agy"


def default_brain_dir() -> Path:
    """Return the default Antigravity CLI brain directory."""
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


def _cwd_cache_key(cwd: Path) -> str:
    normalized = str(cwd.resolve())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:24]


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
) -> CacheRecord | None:
    """Persist workspace-keyed and latest transcript pointers from a JSON payload."""
    transcript_str, conv_id, cwds = _extract_payload_paths(payload)
    if not transcript_str:
        return None

    transcript_path = prefer_full_transcript(Path(transcript_str).expanduser())
    if conv_id is None:
        conv_id = extract_conversation_id(transcript_path)

    target_cache = cache_dir or default_cache_dir()
    now_iso = datetime.now(UTC).isoformat()
    primary_cwd = str(Path(cwds[0]).expanduser().resolve()) if cwds else ""

    record = CacheRecord(
        cwd=primary_cwd,
        transcript_path=str(transcript_path),
        conversation_id=conv_id,
        updated_at=now_iso,
        source=source,
    )
    record_dict = asdict(record)

    for raw_cwd in cwds:
        cwd_path = Path(raw_cwd).expanduser()
        key_file = target_cache / "by-cwd" / f"{_cwd_cache_key(cwd_path)}.json"
        _write_json_atomic(key_file, record_dict)

    _write_json_atomic(target_cache / "latest.json", record_dict)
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
    return CacheRecord(
        cwd=str(raw.get("cwd", "")),
        transcript_path=tpath,
        conversation_id=raw.get("conversation_id")
        if isinstance(raw.get("conversation_id"), str)
        else None,
        updated_at=str(raw.get("updated_at", "")),
        source=str(raw.get("source", "cache")),
    )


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
    cwd_str = str(cwd.resolve())
    for candidate in candidates[:12]:
        try:
            text = candidate.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if cwd_str in text:
            return candidate, extract_conversation_id(candidate)

    newest = candidates[0]
    return newest, extract_conversation_id(newest)


def resolve_transcript_path(
    cwd: Path,
    *,
    cache_dir: Path | None = None,
    brain_dir: Path | None = None,
) -> tuple[Path, str | None] | None:
    """Resolve the active transcript path for cwd using cache then brain fallback."""
    target_cache = cache_dir or default_cache_dir()
    resolved_cwd = cwd.resolve()

    # 1. Exact cwd or ancestor workspace match in cache
    for ancestor in (resolved_cwd, *resolved_cwd.parents):
        key_file = target_cache / "by-cwd" / f"{_cwd_cache_key(ancestor)}.json"
        record = _load_cache_record(key_file)
        if record is not None:
            candidate = prefer_full_transcript(Path(record.transcript_path))
            if candidate.is_file():
                return candidate, record.conversation_id or extract_conversation_id(
                    candidate
                )
        if (ancestor / ".git").exists():
            break

    # 2. Direct brain directory discovery (prefers transcripts mentioning cwd)
    discovered = _discover_from_brain_dir(
        resolved_cwd, brain_dir or default_brain_dir()
    )
    if discovered is not None:
        return discovered

    # 3. Latest cached transcript as final fallback
    latest = _load_cache_record(target_cache / "latest.json")
    if latest is not None:
        candidate = prefer_full_transcript(Path(latest.transcript_path))
        if candidate.is_file():
            return candidate, latest.conversation_id or extract_conversation_id(
                candidate
            )

    return None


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
