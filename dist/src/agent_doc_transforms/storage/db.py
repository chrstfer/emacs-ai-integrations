# [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/agent-doc-transforms.org::storage-db][storage-db]]
"""SQLite WAL turns index, lineage tracking, and disk rebuild."""

import importlib.resources
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from agent_doc_transforms.storage.paths import (
    default_cache_dir,
    default_turns_db_path,
    generate_turn_id,
    sanitize_session_id,
)
from agent_doc_transforms.storage.turn_files import (
    TurnFileMetadata,
    make_input_preview,
    parse_turn_file_metadata,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

TURNS_SCHEMA_VERSION = 1

CONNECTION_PRAGMAS: tuple[str, ...] = (
    "PRAGMA journal_mode = WAL",
    "PRAGMA synchronous = NORMAL",
    "PRAGMA foreign_keys = ON",
    "PRAGMA busy_timeout = 3000",
)

_VALID_TURN_STATUSES = frozenset({"open", "saved", "committed", "aborted"})


@dataclass(frozen=True, slots=True)
class TurnLineage:
    """Branching lineage metadata for an external-editor turn."""

    turn_id: str
    session_id: str
    parent_turn_id: str | None
    turn_seq: int


def _utc_iso(timestamp: datetime | None = None) -> str:
    return (timestamp or datetime.now(UTC)).astimezone(UTC).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


def _resolve_turns_ddl_path() -> Path | None:
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "docs" / "schema" / "turns.sql"
        if candidate.is_file():
            return candidate
    return None


def load_turns_ddl() -> str:
    """Load the accepted ``turns.sql`` v1 DDL from package resources or source tree."""
    try:
        bundled = importlib.resources.files("agent_doc_transforms").joinpath(
            "_schema/turns.sql"
        )
        if bundled.is_file():
            return bundled.read_text(encoding="utf-8")
    except (FileNotFoundError, ModuleNotFoundError):
        pass

    source_path = _resolve_turns_ddl_path()
    if source_path is not None:
        return source_path.read_text(encoding="utf-8")

    raise FileNotFoundError("Unable to locate authoritative turns.sql schema DDL.")


def open_turns_db(db_path: Path | str) -> sqlite3.Connection:
    """Open ``turns.sqlite3`` with WAL pragmas and idempotent v1 DDL applied."""
    is_memory = str(db_path) == ":memory:"
    target = Path(db_path).expanduser()
    if not is_memory:
        target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(
        ":memory:" if is_memory else str(target),
        timeout=3.0,
        isolation_level=None,
    )
    conn.row_factory = sqlite3.Row
    try:
        for pragma in CONNECTION_PRAGMAS:
            conn.execute(pragma)
        ddl = load_turns_ddl()
        cleaned_lines = [
            line for line in ddl.splitlines() if not line.lstrip().startswith("--")
        ]
        for stmt in "\n".join(cleaned_lines).split(";"):
            trimmed = stmt.strip()
            if trimmed:
                conn.execute(trimmed)
        row = conn.execute("PRAGMA user_version").fetchone()
        version = int(row[0]) if row is not None else 0
        if version < TURNS_SCHEMA_VERSION:
            raise RuntimeError(
                f"Expected turns.sqlite3 user_version >= {TURNS_SCHEMA_VERSION}, "
                f"got {version}"
            )
    except Exception:
        conn.close()
        raise
    return conn


@contextmanager
def immediate_transaction(
    conn: sqlite3.Connection,
    *,
    retries: int = 3,
    retry_delay_s: float = 0.05,
) -> Iterator[sqlite3.Connection]:
    """Run a short ``BEGIN IMMEDIATE`` transaction with transient busy retries."""
    attempt = 0
    while True:
        try:
            conn.execute("BEGIN IMMEDIATE")
            break
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc).lower() or attempt >= retries:
                raise
            attempt += 1
            time.sleep(retry_delay_s * attempt)
    try:
        yield conn
    except Exception:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


def next_turn_lineage(
    db_path: Path | str,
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


def _upsert_session_row(
    conn: sqlite3.Connection,
    *,
    session_id: str,
    harness: str,
    project: str,
    cwd: str,
    transcript_path: str | None,
    created_at: str,
    updated_at: str,
) -> None:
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
            session_id,
            harness,
            project,
            cwd,
            transcript_path,
            created_at,
            updated_at,
        ),
    )


def _upsert_turn_row(
    conn: sqlite3.Connection,
    *,
    lineage: TurnLineage,
    harness: str,
    project: str,
    cwd: str,
    status: str,
    model: str | None,
    step_index: int | None,
    file_path: str,
    input_modified: int,
    input_preview: str,
    created_at: str,
    updated_at: str,
    committed_at: str | None,
) -> None:
    conn.execute(
        "DELETE FROM turns WHERE file_path = ? AND turn_id != ?",
        (file_path, lineage.turn_id),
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
            cwd,
            status,
            model,
            step_index,
            file_path,
            input_modified,
            input_preview,
            created_at,
            updated_at,
            committed_at,
        ),
    )


def upsert_turn_index(
    db_path: Path | str,
    *,
    lineage: TurnLineage,
    harness: str,
    project: str,
    cwd: Path,
    file_path: Path,
    status: str = "open",
    model: str | None = None,
    step_index: int | None = None,
    transcript_path: Path | str | None = None,
    draft_text: str = "",
    input_modified: int = 0,
    committed_at: str | None = None,
    timestamp: datetime | None = None,
) -> None:
    """Upsert session and turn metadata inside BEGIN IMMEDIATE in turns.sqlite3."""
    now_iso = _utc_iso(timestamp)
    resolved_cwd = str(cwd.resolve())
    resolved_file = str(file_path.resolve())
    effective_transcript = str(transcript_path) if transcript_path is not None else None
    effective_committed_at = (
        now_iso if status == "committed" and committed_at is None else committed_at
    )
    preview = make_input_preview(draft_text)

    conn = open_turns_db(db_path)
    try:
        with immediate_transaction(conn):
            _upsert_session_row(
                conn,
                session_id=lineage.session_id,
                harness=harness,
                project=project,
                cwd=resolved_cwd,
                transcript_path=effective_transcript,
                created_at=now_iso,
                updated_at=now_iso,
            )
            _upsert_turn_row(
                conn,
                lineage=lineage,
                harness=harness,
                project=project,
                cwd=resolved_cwd,
                status=status,
                model=model,
                step_index=step_index,
                file_path=resolved_file,
                input_modified=input_modified,
                input_preview=preview,
                created_at=now_iso,
                updated_at=now_iso,
                committed_at=effective_committed_at,
            )
    finally:
        conn.close()


@dataclass(frozen=True, slots=True)
class _ScannedTurn:
    harness: str
    session_id: str
    turn_id: str
    parent_turn_id: str | None
    turn_seq: int
    project: str
    cwd: str
    status: str
    model: str | None
    step_index: int | None
    file_path: str
    input_preview: str
    transcript_path: str | None
    created_at: str
    updated_at: str
    committed_at: str | None


def _collect_harness_turns(
    harness_name: str,
    turns_root: Path,
) -> list[_ScannedTurn]:
    if not turns_root.is_dir():
        return []

    collected: list[_ScannedTurn] = []
    for session_dir in sorted(turns_root.iterdir(), key=lambda p: p.name):
        if not session_dir.is_dir():
            continue
        fallback_seq = 1
        for org_file in sorted(session_dir.glob("*.org"), key=lambda p: p.name):
            if not org_file.is_file():
                continue
            meta: TurnFileMetadata = parse_turn_file_metadata(org_file)
            mtime_iso = _utc_iso(
                datetime.fromtimestamp(org_file.stat().st_mtime, tz=UTC)
            )
            session_id = meta.session_id or sanitize_session_id(session_dir.name)
            turn_id = meta.turn_id or org_file.stem
            seq = (
                meta.turn_seq
                if meta.turn_seq is not None and meta.turn_seq >= 1
                else fallback_seq
            )
            fallback_seq = max(fallback_seq + 1, seq + 1)
            cwd_str = meta.cwd or ""
            project = (Path(cwd_str).name or "workspace") if cwd_str else "workspace"
            status = (
                meta.status
                if meta.status in _VALID_TURN_STATUSES
                else "open"
            )
            created_at = meta.created_at or mtime_iso
            committed_at = mtime_iso if status == "committed" else None
            collected.append(
                _ScannedTurn(
                    harness=harness_name,
                    session_id=session_id,
                    turn_id=turn_id,
                    parent_turn_id=meta.parent_turn_id,
                    turn_seq=seq,
                    project=project,
                    cwd=cwd_str,
                    status=status,
                    model=meta.model,
                    step_index=meta.step_index,
                    file_path=str(org_file.resolve()),
                    input_preview=meta.input_preview,
                    transcript_path=meta.transcript_path,
                    created_at=created_at,
                    updated_at=mtime_iso,
                    committed_at=committed_at,
                )
            )
    return collected


def rebuild_index_from_disk(
    cache_dir: Path | None = None,
    *,
    harness: str | None = None,
    db_path: Path | None = None,
) -> int:
    """Scan ``<cache-root>/<harness>/turns/<session-id>/*.org`` and rebuild SQLite."""
    root = (cache_dir if cache_dir is not None else default_cache_dir()).expanduser()
    effective_db = db_path if db_path is not None else default_turns_db_path(root)

    harness_dirs: list[tuple[str, Path]] = []
    if harness is not None:
        harness_dirs.append((harness, root / harness / "turns"))
    elif root.is_dir():
        for entry in sorted(root.iterdir(), key=lambda p: p.name):
            turns_dir = entry / "turns"
            if entry.is_dir() and turns_dir.is_dir():
                harness_dirs.append((entry.name, turns_dir))

    scanned: list[_ScannedTurn] = []
    for h_name, t_dir in harness_dirs:
        scanned.extend(_collect_harness_turns(h_name, t_dir))

    scanned.sort(key=lambda t: (t.session_id, t.turn_seq, t.created_at, t.turn_id))
    known_turn_ids = {t.turn_id for t in scanned}

    conn = open_turns_db(effective_db)
    try:
        with immediate_transaction(conn):
            if harness is not None:
                conn.execute("DELETE FROM turns WHERE harness = ?", (harness,))
                conn.execute("DELETE FROM sessions WHERE harness = ?", (harness,))
            else:
                conn.execute("DELETE FROM turns")
                conn.execute("DELETE FROM sessions")

            for item in scanned:
                _upsert_session_row(
                    conn,
                    session_id=item.session_id,
                    harness=item.harness,
                    project=item.project,
                    cwd=item.cwd,
                    transcript_path=item.transcript_path,
                    created_at=item.created_at,
                    updated_at=item.updated_at,
                )

            for item in scanned:
                parent_id = (
                    item.parent_turn_id
                    if item.parent_turn_id in known_turn_ids
                    and item.parent_turn_id != item.turn_id
                    else None
                )
                _upsert_turn_row(
                    conn,
                    lineage=TurnLineage(
                        turn_id=item.turn_id,
                        session_id=item.session_id,
                        parent_turn_id=parent_id,
                        turn_seq=item.turn_seq,
                    ),
                    harness=item.harness,
                    project=item.project,
                    cwd=item.cwd,
                    status=item.status,
                    model=item.model,
                    step_index=item.step_index,
                    file_path=item.file_path,
                    input_modified=0,
                    input_preview=item.input_preview,
                    created_at=item.created_at,
                    updated_at=item.updated_at,
                    committed_at=item.committed_at,
                )
    finally:
        conn.close()

    return len(scanned)
# storage-db ends here
