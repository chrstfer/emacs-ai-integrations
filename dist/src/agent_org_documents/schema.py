"""Authoritative SQLite turns.sql v1 schema loader and WAL connection contract."""

import importlib.resources
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

TURNS_SCHEMA_VERSION = 1

CONNECTION_PRAGMAS: tuple[str, ...] = (
    "PRAGMA journal_mode = WAL",
    "PRAGMA synchronous = NORMAL",
    "PRAGMA foreign_keys = ON",
    "PRAGMA busy_timeout = 3000",
)


def resolve_turns_ddl_path() -> Path | None:
    """Return the workspace ``docs/schema/turns.sql`` path when running from source."""
    candidate = Path(__file__).resolve().parents[3] / "docs" / "schema" / "turns.sql"
    return candidate if candidate.is_file() else None


def load_turns_ddl() -> str:
    """Load the accepted ``turns.sql`` v1 DDL from package resources or source tree."""
    try:
        bundled = importlib.resources.files("agent_org_documents").joinpath(
            "_schema/turns.sql"
        )
        if bundled.is_file():
            return bundled.read_text(encoding="utf-8")
    except (FileNotFoundError, ModuleNotFoundError):
        pass

    source_path = resolve_turns_ddl_path()
    if source_path is not None:
        return source_path.read_text(encoding="utf-8")

    raise FileNotFoundError("Unable to locate authoritative turns.sql schema DDL.")


def open_turns_db(db_path: Path | str) -> sqlite3.Connection:
    """Open ``turns.sqlite3`` with WAL pragmas and idempotent v1 DDL applied."""
    target = Path(db_path).expanduser()
    if str(db_path) != ":memory:":
        target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(
        str(db_path) if str(db_path) == ":memory:" else str(target),
        timeout=3.0,
        isolation_level=None,
    )
    conn.row_factory = sqlite3.Row
    try:
        for pragma in CONNECTION_PRAGMAS:
            conn.execute(pragma)
        ddl = load_turns_ddl()
        # Execute statements individually so isolation_level=None stays clean.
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
