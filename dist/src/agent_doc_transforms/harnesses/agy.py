"""Antigravity CLI (agy) harness adapter with strict cross-session isolation."""

import os
from pathlib import Path, PurePosixPath

from agent_doc_transforms.formats.agy_transcript import (
    TranscriptAssistantMessage,
    extract_conversation_id_from_path,
    extract_last_assistant_message_from_lines,
    score_transcript_workspace_ownership,
)
from agent_doc_transforms.storage.cache import (
    detect_session_key,
    read_cwd_cache,
    read_session_cache,
)

_MAX_BRAIN_SCAN_CANDIDATES = 12


def default_brain_dir() -> Path:
    """Return the default Antigravity CLI brain directory."""
    app_dir = os.environ.get("ANTIGRAVITY_APP_DATA_DIR", "").strip()
    if app_dir:
        return Path(app_dir).expanduser() / "brain"
    return Path.home() / ".gemini" / "antigravity-cli" / "brain"


def prefer_full_transcript(path: Path) -> Path:
    """Return sibling ``transcript_full.jsonl`` when ``path`` is compact."""
    if path.name == "transcript.jsonl":
        full_candidate = path.with_name("transcript_full.jsonl")
        if full_candidate.is_file():
            return full_candidate
    return path


def _same_git_workspace(ancestor: Path, descendant: Path) -> bool:
    """Return True if ``descendant`` is inside ``ancestor`` without crossing `.git`."""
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


def _is_in_git_workspace(anc: PurePosixPath, desc: PurePosixPath) -> bool:
    return _same_git_workspace(Path(str(anc)), Path(str(desc)))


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


def _discover_from_brain_dir(
    cwd: Path,
    brain_dir: Path,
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
    target_str = str(cwd.resolve())
    for candidate in candidates[:_MAX_BRAIN_SCAN_CANDIDATES]:
        try:
            with candidate.open("r", encoding="utf-8", errors="replace") as handle:
                score = score_transcript_workspace_ownership(
                    handle,
                    target_str,
                    is_in_workspace=_is_in_git_workspace,
                )
        except OSError:
            continue
        if score.owns_workspace:
            return candidate, extract_conversation_id_from_path(candidate.as_posix())

    return None


class AgyHarnessAdapter:
    """Session resolver and transcript reader for Antigravity CLI (``agy``)."""

    @property
    def harness_name(self) -> str:
        """Return the canonical harness identifier."""
        return "agy"

    def resolve_session(
        self,
        cwd: Path,
        *,
        cache_dir: Path | None = None,
        brain_dir: Path | None = None,
        session_key: str | None = None,
    ) -> tuple[Path, str | None] | None:
        """Resolve active transcript strictly isolated to the current session/cwd."""
        env_match = _resolve_from_env_conversation(brain_dir)
        if env_match is not None:
            return env_match

        resolved_cwd = cwd.resolve()
        effective_session = (
            session_key if session_key is not None else detect_session_key()
        )

        if effective_session:
            sess_record = read_session_cache(
                effective_session,
                cache_dir=cache_dir,
                harness=self.harness_name,
            )
            if sess_record is not None:
                candidate = prefer_full_transcript(Path(sess_record.transcript_path))
                cwd_ok = not sess_record.cwd or _same_git_workspace(
                    Path(sess_record.cwd), resolved_cwd
                )
                if candidate.is_file() and cwd_ok:
                    conv_id = (
                        sess_record.conversation_id
                        or extract_conversation_id_from_path(candidate.as_posix())
                    )
                    return candidate, conv_id

        for ancestor in (resolved_cwd, *resolved_cwd.parents):
            record = read_cwd_cache(
                ancestor,
                cache_dir=cache_dir,
                harness=self.harness_name,
            )
            if record is not None:
                session_conflict = (
                    effective_session is not None
                    and record.session_key is not None
                    and record.session_key != effective_session
                )
                if not session_conflict:
                    candidate = prefer_full_transcript(Path(record.transcript_path))
                    if candidate.is_file():
                        conv_id = (
                            record.conversation_id
                            or extract_conversation_id_from_path(candidate.as_posix())
                        )
                        return candidate, conv_id
            if (ancestor / ".git").exists():
                break

        effective_brain = brain_dir if brain_dir is not None else default_brain_dir()
        return _discover_from_brain_dir(resolved_cwd, effective_brain)

    def read_last_message(
        self,
        transcript_path: Path,
        *,
        conversation_id: str | None = None,
    ) -> TranscriptAssistantMessage | None:
        """Read the latest visible assistant message from ``transcript_path``."""
        effective_path = prefer_full_transcript(transcript_path)
        if not effective_path.is_file():
            return None
        effective_conv_id = conversation_id or extract_conversation_id_from_path(
            effective_path.as_posix()
        )
        try:
            with effective_path.open("r", encoding="utf-8", errors="replace") as handle:
                return extract_last_assistant_message_from_lines(
                    handle,
                    conversation_id=effective_conv_id,
                )
        except OSError:
            return None


__all__ = [
    "AgyHarnessAdapter",
    "default_brain_dir",
    "prefer_full_transcript",
]
