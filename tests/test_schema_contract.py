"""Dual-runtime contract tests for docs/schema/turns.sql v1 (ADR-0007)."""

import shutil
import sqlite3
import subprocess
from typing import TYPE_CHECKING

import pytest
from agent_doc_transforms.storage.db import (
    TURNS_SCHEMA_VERSION,
    immediate_transaction,
    load_turns_ddl,
    open_turns_db,
)

if TYPE_CHECKING:
    from pathlib import Path


def test_turns_ddl_pragmas_strict_tables_and_constraints(tmp_path: Path) -> None:
    ddl = load_turns_ddl()
    assert "CREATE TABLE IF NOT EXISTS sessions" in ddl
    assert "CREATE TABLE IF NOT EXISTS turns" in ddl

    db_path = tmp_path / "turns.sqlite3"
    conn = open_turns_db(db_path)
    try:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 3000
        assert conn.execute("PRAGMA user_version").fetchone()[0] == TURNS_SCHEMA_VERSION

        with immediate_transaction(conn):
            conn.execute(
                """
                INSERT INTO sessions (
                    session_id, harness, project, cwd, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    "sess-001",
                    "agy",
                    "demo",
                    "/tmp/demo",
                    "2026-11-23T22:00:00Z",
                    "2026-11-23T22:00:00Z",
                ),
            )
            conn.execute(
                """
                INSERT INTO turns (
                    turn_id, session_id, parent_turn_id, turn_seq, harness,
                    project, cwd, status, file_path, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "20261123-220000-a1b2c3",
                    "sess-001",
                    None,
                    1,
                    "agy",
                    "demo",
                    "/tmp/demo",
                    "open",
                    "/tmp/demo/turn1.org",
                    "2026-11-23T22:00:00Z",
                    "2026-11-23T22:00:00Z",
                ),
            )

        with pytest.raises(sqlite3.IntegrityError), immediate_transaction(conn):
            conn.execute(
                """
                INSERT INTO turns (
                    turn_id, session_id, turn_seq, harness, project, cwd,
                    status, file_path, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "20261123-220100-d4e5f6",
                    "sess-001",
                    2,
                    "agy",
                    "demo",
                    "/tmp/demo",
                    "invalid-status",
                    "/tmp/demo/turn2.org",
                    "2026-11-23T22:01:00Z",
                    "2026-11-23T22:01:00Z",
                ),
            )
    finally:
        conn.close()


def test_python_and_emacs_share_wal_turns_db(tmp_path: Path) -> None:
    if shutil.which("emacs") is None:
        pytest.skip("emacs binary not installed")

    db_path = tmp_path / "turns.sqlite3"
    conn = open_turns_db(db_path)
    try:
        with immediate_transaction(conn):
            conn.execute(
                """
                INSERT INTO sessions (
                    session_id, harness, project, cwd, created_at, updated_at
                ) VALUES (
                    'sess-dual', 'agy', 'proj', '/tmp/proj',
                    '2026-11-23T22:00:00Z', '2026-11-23T22:00:00Z'
                )
                """
            )
            conn.execute(
                """
                INSERT INTO turns (
                    turn_id, session_id, parent_turn_id, turn_seq, harness,
                    project, cwd, status, file_path, created_at, updated_at
                ) VALUES (
                    '20261123-220000-112233', 'sess-dual', NULL, 1, 'agy',
                    'proj', '/tmp/proj', 'open', '/tmp/proj/t1.org',
                    '2026-11-23T22:00:00Z', '2026-11-23T22:00:00Z'
                )
                """
            )

        # While Python keeps the WAL connection open, Emacs opens the same DB
        # and updates the turn status to committed inside BEGIN IMMEDIATE.
        elisp = (
            "(progn "
            "(require 'ai-integration) "
            f'(let ((db (ai-integration-turns-db-open "{db_path}"))) '
            "(unwind-protect "
            "(progn "
            '(sqlite-execute db "BEGIN IMMEDIATE") '
            "(sqlite-execute db \"UPDATE turns SET status = 'committed', "
            'input_modified = 1 WHERE turn_id = ?" '
            '\'("20261123-220000-112233")) '
            '(sqlite-execute db "COMMIT")) '
            "(sqlite-close db))))"
        )
        proc = subprocess.run(
            ["emacs", "--batch", "-L", "dist/lisp", "--eval", elisp],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr

        row = conn.execute(
            "SELECT status, input_modified FROM turns WHERE turn_id = ?",
            ("20261123-220000-112233",),
        ).fetchone()
        assert row is not None
        assert row["status"] == "committed"
        assert row["input_modified"] == 1
    finally:
        conn.close()
