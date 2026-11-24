# [[file:../../../agent-doc-transforms.org::*=staging=][=staging=:1]]
"""Org-mode turn staging buffer renderer and SQLite WAL index writer."""

import os
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from agent_org_documents.markdown_to_org import ConvertOptions, markdown_to_org
from agent_org_documents.schema import immediate_transaction, open_turns_db
from agent_org_documents.transcript import default_cache_dir, harness_cache_dir

if TYPE_CHECKING:
    from pathlib import Path

    from agent_org_documents.transcript import AssistantMessage

_ORG_HEADING_RE = re.compile(r"^(\*+)([ \t]+.*)$")
_ORG_VERBATIM_BEGIN_RE = re.compile(
    r"^[ \t]*#\+begin_(?:src|example|verbatim)\b", re.IGNORECASE
)
_ORG_VERBATIM_END_RE = re.compile(
    r"^[ \t]*#\+end_(?:src|example|verbatim)\b", re.IGNORECASE
)
_SLUG_UNSAFE_RE = re.compile(r"[^A-Za-z0-9._-]+")
_STANDALONE_SESSION_ID = "standalone"


@dataclass(frozen=True, slots=True)
class TurnLineage:
    """Branching lineage metadata for an external-editor turn."""

    turn_id: str
    session_id: str
    parent_turn_id: str | None
    turn_seq: int


@dataclass(frozen=True, slots=True)
class PreparedTurn:
    """Result of writing a canonical turn Org file and upserting turns.sqlite3."""

    file_path: Path
    db_path: Path
    lineage: TurnLineage
    input_line: int
    rendered: str


def _slugify(value: str, fallback: str = "session", *, max_len: int = 48) -> str:
    cleaned = _SLUG_UNSAFE_RE.sub("-", value.strip()).strip(".-")
    return cleaned[:max_len] if cleaned else fallback


def sanitize_session_id(session_id: str | None) -> str:
    """Return a filesystem-safe session identifier, defaulting to 'standalone'."""
    if not session_id:
        return _STANDALONE_SESSION_ID
    return _slugify(session_id, fallback=_STANDALONE_SESSION_ID, max_len=96)


def generate_turn_id(timestamp: datetime | None = None) -> str:
    """Generate a time-sortable turn ID formatted as '<YYYYMMDD-HHMMSS>-<6-hex>'."""
    ts = (timestamp or datetime.now(UTC)).astimezone(UTC).strftime("%Y%m%d-%H%M%S")
    return f"{ts}-{secrets.token_hex(3)}"


def _utc_iso(timestamp: datetime | None = None) -> str:
    return (timestamp or datetime.now(UTC)).astimezone(UTC).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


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
    project_slug = _slugify(cwd.resolve().name, fallback="workspace")
    effective_turn_id = turn_id or generate_turn_id(timestamp)
    base_name = f"ai-integration-{harness}-{project_slug}-{effective_turn_id}"
    candidate = turns_session_dir / f"{base_name}.org"
    suffix = 1
    while candidate.exists():
        candidate = turns_session_dir / f"{base_name}-{suffix}.org"
        suffix += 1
    return candidate


def next_turn_lineage(
    db_path: Path,
    session_id: str | None,
    *,
    turn_id: str | None = None,
    timestamp: datetime | None = None,
) -> TurnLineage:
    """Resolve turn_id, parent_turn_id (latest committed), and next turn_seq."""
    safe_session = sanitize_session_id(session_id)
    effective_turn_id = turn_id or generate_turn_id(timestamp)
    conn = open_turns_db(db_path)
    try:
        parent_row = conn.execute(
            """
            SELECT turn_id
            FROM turns
            WHERE session_id = ? AND status = 'committed'
            ORDER BY COALESCE(committed_at, updated_at) DESC,
                     turn_seq DESC,
                     turn_id DESC
            LIMIT 1
            """,
            (safe_session,),
        ).fetchone()
        parent_turn_id = (
            str(parent_row["turn_id"])
            if parent_row is not None and parent_row["turn_id"] is not None
            else None
        )
        seq_row = conn.execute(
            """
            SELECT COALESCE(MAX(turn_seq), 0) + 1 AS next_seq
            FROM turns
            WHERE session_id = ?
            """,
            (safe_session,),
        ).fetchone()
        turn_seq = int(seq_row["next_seq"]) if seq_row is not None else 1
    finally:
        conn.close()
    return TurnLineage(
        turn_id=effective_turn_id,
        session_id=safe_session,
        parent_turn_id=parent_turn_id,
        turn_seq=turn_seq,
    )


def write_turn_file_atomic(path: Path, content: str) -> None:
    """Atomically write the canonical turn '.org' file with mode 0600."""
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
            handle.write(content)
        tmp_path.chmod(0o600)
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def _make_input_preview(draft_text: str, *, max_len: int = 160) -> str:
    collapsed = " ".join(draft_text.split())
    return collapsed[:max_len]


def upsert_turn_index(
    db_path: Path,
    *,
    lineage: TurnLineage,
    harness: str,
    project: str,
    cwd: Path,
    file_path: Path,
    status: str = "open",
    message: AssistantMessage | None = None,
    transcript_path: Path | None = None,
    draft_text: str = "",
    timestamp: datetime | None = None,
) -> None:
    """Upsert session and turn metadata inside BEGIN IMMEDIATE in turns.sqlite3."""
    now_iso = _utc_iso(timestamp)
    resolved_cwd = str(cwd.resolve())
    resolved_file = str(file_path.resolve())
    effective_transcript = (
        str(transcript_path)
        if transcript_path is not None
        else (str(message.transcript_path) if message is not None else None)
    )
    model = message.model if message is not None else None
    step_index = message.step_index if message is not None else None
    preview = _make_input_preview(draft_text)

    conn = open_turns_db(db_path)
    try:
        with immediate_transaction(conn):
            conn.execute(
                """
                INSERT INTO sessions (
                    session_id, harness, project, cwd, transcript_path,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    harness = excluded.harness,
                    project = excluded.project,
                    cwd = excluded.cwd,
                    transcript_path = COALESCE(
                        excluded.transcript_path, sessions.transcript_path
                    ),
                    updated_at = excluded.updated_at
                """,
                (
                    lineage.session_id,
                    harness,
                    project,
                    resolved_cwd,
                    effective_transcript,
                    now_iso,
                    now_iso,
                ),
            )
            conn.execute(
                "DELETE FROM turns WHERE file_path = ? AND turn_id != ?",
                (resolved_file, lineage.turn_id),
            )
            conn.execute(
                """
                INSERT INTO turns (
                    turn_id, session_id, parent_turn_id, turn_seq, harness,
                    project, cwd, status, model, step_index, file_path,
                    input_modified, input_preview, created_at, updated_at,
                    committed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(turn_id) DO UPDATE SET
                    session_id = excluded.session_id,
                    parent_turn_id = excluded.parent_turn_id,
                    turn_seq = excluded.turn_seq,
                    harness = excluded.harness,
                    project = excluded.project,
                    cwd = excluded.cwd,
                    status = excluded.status,
                    model = excluded.model,
                    step_index = excluded.step_index,
                    file_path = excluded.file_path,
                    input_modified = excluded.input_modified,
                    input_preview = excluded.input_preview,
                    updated_at = excluded.updated_at,
                    committed_at = excluded.committed_at
                """,
                (
                    lineage.turn_id,
                    lineage.session_id,
                    lineage.parent_turn_id,
                    lineage.turn_seq,
                    harness,
                    project,
                    resolved_cwd,
                    status,
                    model,
                    step_index,
                    resolved_file,
                    0,
                    preview,
                    now_iso,
                    now_iso,
                    None,
                ),
            )
    finally:
        conn.close()


def is_org_formatted(text: str) -> bool:
    """Return True if TEXT contains Org-mode headings outside verbatim/src blocks."""
    in_block = False
    for line in text.splitlines():
        if not in_block and _ORG_VERBATIM_BEGIN_RE.match(line):
            in_block = True
            continue
        if in_block:
            if _ORG_VERBATIM_END_RE.match(line):
                in_block = False
            continue
        if _ORG_HEADING_RE.match(line):
            return True
    return False


def increase_org_heading_levels(text: str, delta: int = 1) -> str:
    """Increase Org-mode heading levels in TEXT by DELTA outside verbatim blocks."""
    if delta <= 0 or not text:
        return text
    prefix = "*" * delta
    in_block = False
    out: list[str] = []
    for line in text.splitlines():
        if not in_block and _ORG_VERBATIM_BEGIN_RE.match(line):
            in_block = True
            out.append(line)
            continue
        if in_block:
            if _ORG_VERBATIM_END_RE.match(line):
                in_block = False
            out.append(line)
            continue
        match = _ORG_HEADING_RE.match(line)
        if match:
            out.append(f"{prefix}{match.group(1)}{match.group(2)}")
        else:
            out.append(line)
    return "\n".join(out)


def _build_property_drawer(
    message: AssistantMessage | None,
    *,
    lineage: TurnLineage,
) -> list[str]:
    """Build Org :PROPERTIES: lines from turn lineage and transcript metadata."""
    lines = [
        ":PROPERTIES:",
        f":TURN_ID: {lineage.turn_id}",
        f":SESSION_ID: {lineage.session_id}",
    ]
    if lineage.parent_turn_id is not None:
        lines.append(f":PARENT_TURN_ID: {lineage.parent_turn_id}")
    lines.append(f":TURN_SEQ: {lineage.turn_seq}")

    if message is None:
        lines.append(":STATUS: unavailable")
        lines.append(":END:")
        return lines

    fields: list[tuple[str, str | int | None]] = [
        ("CONVERSATION_ID", message.conversation_id),
        ("STEP_INDEX", message.step_index),
        ("MODEL", message.model),
        ("CREATED_AT", message.created_at),
        ("STATUS", message.status),
        ("INPUT_TOKENS", message.input_tokens),
        ("CACHE_READ_TOKENS", message.cache_read_tokens),
        ("OUTPUT_TOKENS", message.output_tokens),
        ("TRANSCRIPT_PATH", str(message.transcript_path)),
    ]
    for key, value in fields:
        if value is not None:
            lines.append(f":{key}: {value}")
    lines.append(":END:")
    return lines


def find_input_body_line(rendered_org: str, input_heading: str = "Input") -> int:
    """Return the 1-based line number of the body immediately below `* Input`."""
    target = f"* {input_heading}"
    lines = rendered_org.splitlines()
    for idx, line in enumerate(lines, start=1):
        if line.rstrip() == target:
            return idx + 1
    return max(1, len(lines))


def render_staging_org(
    *,
    target_file: Path,
    cwd: Path,
    draft_text: str,
    message: AssistantMessage | None,
    lineage: TurnLineage | None = None,
    options: ConvertOptions | None = None,
) -> str:
    """Render the staging Org-mode document for an agy external edit session."""
    opts = options or ConvertOptions()
    effective_lineage = lineage or TurnLineage(
        turn_id=generate_turn_id(),
        session_id=sanitize_session_id(
            message.conversation_id if message is not None else None
        ),
        parent_turn_id=None,
        turn_seq=1,
    )
    parts: list[str] = [
        "# -*- coding: utf-8; -*-",
        "#+TITLE: Antigravity Input",
        "#+STARTUP: show2levels hidedrawers",
        f"#+AI_INTEGRATION_TARGET: {target_file}",
        f"#+AI_INTEGRATION_CWD: {cwd}",
        f"#+AI_INTEGRATION_TURN_ID: {effective_lineage.turn_id}",
        f"#+AI_INTEGRATION_SESSION_ID: {effective_lineage.session_id}",
        "",
        "* Last Agent Message",
        *_build_property_drawer(message, lineage=effective_lineage),
    ]

    has_nested_subheadings = False
    if message is not None:
        converted = markdown_to_org(message.content, opts).rstrip()
        if converted:
            parts.append(converted)
            has_nested_subheadings = any(
                line.startswith("**") for line in converted.splitlines()
            )
    else:
        parts.append("(No previous assistant message found for this session.)")

    if has_nested_subheadings:
        parts.extend(["", ""])
    else:
        parts.append("")

    parts.append("* Input")
    if draft_text:
        prepared_draft = draft_text.rstrip("\n")
        if is_org_formatted(prepared_draft):
            prepared_draft = increase_org_heading_levels(prepared_draft, delta=1)
        parts.append(prepared_draft)
    else:
        parts.append("")

    return "\n".join(parts) + "\n"


def prepare_turn(
    *,
    target_file: Path,
    cwd: Path,
    draft_text: str,
    message: AssistantMessage | None,
    conversation_id: str | None = None,
    transcript_path: Path | None = None,
    output_file: Path | None = None,
    cache_dir: Path | None = None,
    harness: str = "agy",
    options: ConvertOptions | None = None,
    timestamp: datetime | None = None,
) -> PreparedTurn:
    """Resolve lineage, write canonical '.org' atomically (0600), and upsert SQLite."""
    now = timestamp or datetime.now(UTC)
    resolved_cwd = cwd.resolve()
    raw_session = conversation_id or (
        message.conversation_id if message is not None else None
    )
    session_id = sanitize_session_id(raw_session)
    db_path = default_turns_db_path(cache_dir)
    lineage = next_turn_lineage(db_path, session_id, timestamp=now)

    if output_file is not None:
        turn_path = output_file.resolve()
    else:
        turn_path = create_turn_file_path(
            resolved_cwd,
            session_id=lineage.session_id,
            turn_id=lineage.turn_id,
            cache_dir=cache_dir,
            harness=harness,
            timestamp=now,
        )

    rendered = render_staging_org(
        target_file=target_file,
        cwd=resolved_cwd,
        draft_text=draft_text,
        message=message,
        lineage=lineage,
        options=options,
    )
    write_turn_file_atomic(turn_path, rendered)
    upsert_turn_index(
        db_path,
        lineage=lineage,
        harness=harness,
        project=resolved_cwd.name or "workspace",
        cwd=resolved_cwd,
        file_path=turn_path,
        status="open",
        message=message,
        transcript_path=transcript_path,
        draft_text=draft_text,
        timestamp=now,
    )
    return PreparedTurn(
        file_path=turn_path,
        db_path=db_path,
        lineage=lineage,
        input_line=find_input_body_line(rendered),
        rendered=rendered,
    )
# =staging=:1 ends here
