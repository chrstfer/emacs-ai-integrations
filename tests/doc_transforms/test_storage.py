"""Tests for agent_doc_transforms.storage imperative shell."""

import stat
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest
from agent_doc_transforms.storage import (
    TurnLineage,
    create_turn_file_path,
    default_cache_dir,
    default_turns_db_path,
    default_turns_dir,
    detect_session_key,
    generate_turn_id,
    harness_cache_dir,
    immediate_transaction,
    load_turns_ddl,
    next_turn_lineage,
    open_turns_db,
    parse_turn_file_metadata,
    read_cwd_cache,
    read_session_cache,
    rebuild_index_from_disk,
    resolve_cache_paths,
    sanitize_session_id,
    update_cache_from_payload,
    upsert_turn_index,
    write_turn_file_atomic,
)

if TYPE_CHECKING:
    from pathlib import Path


def test_default_cache_dir_precedence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AI_INTEGRATION_CACHE_DIR", str(tmp_path / "explicit"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    assert default_cache_dir() == tmp_path / "explicit"

    monkeypatch.delenv("AI_INTEGRATION_CACHE_DIR")
    assert default_cache_dir() == tmp_path / "xdg" / "emacs" / "ai-integrations"

    paths = resolve_cache_paths(tmp_path / "root", harness="claude")
    assert paths.harness_dir == tmp_path / "root" / "claude"
    assert paths.by_session_dir == tmp_path / "root" / "claude" / "by-session"
    assert paths.by_cwd_dir == tmp_path / "root" / "claude" / "by-cwd"
    assert paths.turns_dir == default_turns_dir(tmp_path / "root", harness="claude")
    assert paths.db_path == default_turns_db_path(tmp_path / "root")
    assert (
        harness_cache_dir(tmp_path / "root", harness="agy")
        == tmp_path / "root" / "agy"
    )


def test_sanitize_and_turn_id_and_path(tmp_path: Path) -> None:
    assert sanitize_session_id(None) == "standalone"
    assert sanitize_session_id("  ../weird session/id  ") == "weird-session-id"

    ts = datetime(2026, 11, 24, 12, 34, 56, tzinfo=UTC)
    tid = generate_turn_id(ts)
    assert tid.startswith("20261124-123456-")
    assert len(tid) == len("20261124-123456-abcdef")

    cwd = tmp_path / "my-proj"
    cwd.mkdir()
    p1 = create_turn_file_path(
        cwd,
        session_id="sess-1",
        turn_id=tid,
        cache_dir=tmp_path,
        harness="agy",
    )
    assert p1.parent == tmp_path / "agy" / "turns" / "sess-1"
    assert p1.name == f"ai-integration-agy-my-proj-{tid}.org"

    p1.parent.mkdir(parents=True, exist_ok=True)
    p1.write_text("existing", encoding="utf-8")
    p2 = create_turn_file_path(
        cwd,
        session_id="sess-1",
        turn_id=tid,
        cache_dir=tmp_path,
        harness="agy",
    )
    assert p2.name == f"ai-integration-agy-my-proj-{tid}-1.org"


def test_write_turn_file_atomic_mode_0600_and_parse(tmp_path: Path) -> None:
    turn_path = tmp_path / "agy" / "turns" / "sess-1" / "turn-1.org"
    content = (
        "# -*- coding: utf-8; -*-\n"
        "#+TITLE: Antigravity Input\n"
        "#+AI_INTEGRATION_CWD: /tmp/demo-project\n"
        "#+AI_INTEGRATION_TURN_ID: 20261124-120000-aa11bb\n"
        "#+AI_INTEGRATION_SESSION_ID: sess-1\n"
        "\n"
        "* Last Agent Message\n"
        ":PROPERTIES:\n"
        ":TURN_ID: 20261124-120000-aa11bb\n"
        ":SESSION_ID: sess-1\n"
        ":PARENT_TURN_ID: 20261124-115900-000000\n"
        ":TURN_SEQ: 2\n"
        ":MODEL: gemini-2.5-pro\n"
        ":STEP_INDEX: 7\n"
        ":STATUS: committed\n"
        ":CREATED_AT: 2026-11-24T12:00:00Z\n"
        ":END:\n"
        "Hello from agent.\n"
        "\n"
        "* Input\n"
        "  Draft   line one\n"
        "line two\n"
    )
    write_turn_file_atomic(turn_path, content)
    mode = stat.S_IMODE(turn_path.stat().st_mode)
    assert mode == 0o600

    meta = parse_turn_file_metadata(turn_path)
    assert meta.turn_id == "20261124-120000-aa11bb"
    assert meta.session_id == "sess-1"
    assert meta.parent_turn_id == "20261124-115900-000000"
    assert meta.turn_seq == 2
    assert meta.cwd == "/tmp/demo-project"
    assert meta.model == "gemini-2.5-pro"
    assert meta.step_index == 7
    assert meta.status == "committed"
    assert meta.created_at == "2026-11-24T12:00:00Z"
    assert meta.input_preview == "Draft line one line two"


def test_open_turns_db_pragmas_and_memory() -> None:
    ddl = load_turns_ddl()
    assert "CREATE TABLE IF NOT EXISTS turns" in ddl

    mem_conn = open_turns_db(":memory:")
    try:
        assert mem_conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert mem_conn.execute("PRAGMA busy_timeout").fetchone()[0] == 3000
        assert mem_conn.execute("PRAGMA user_version").fetchone()[0] >= 1
    finally:
        mem_conn.close()


def test_open_turns_db_wal_and_immediate_transaction(tmp_path: Path) -> None:
    db_path = tmp_path / "turns.sqlite3"
    conn = open_turns_db(db_path)
    try:
        journal = str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower()
        assert journal == "wal"
        assert conn.execute("PRAGMA synchronous").fetchone()[0] == 1
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 3000

        with immediate_transaction(conn):
            conn.execute(
                """
                INSERT INTO sessions (
                    session_id, harness, project, cwd, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    "s1",
                    "agy",
                    "proj",
                    "/tmp/proj",
                    "2026-11-24T00:00:00Z",
                    "2026-11-24T00:00:00Z",
                ),
            )

        with pytest.raises(RuntimeError, match="boom"), immediate_transaction(conn):
            conn.execute(
                """
                INSERT INTO sessions (
                    session_id, harness, project, cwd, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    "s2",
                    "agy",
                    "proj",
                    "/tmp/proj",
                    "2026-11-24T00:00:00Z",
                    "2026-11-24T00:00:00Z",
                ),
            )
            raise RuntimeError("boom")

        rows = conn.execute("SELECT session_id FROM sessions").fetchall()
        assert [r["session_id"] for r in rows] == ["s1"]
    finally:
        conn.close()


def test_sequential_parent_turn_id_linking(tmp_path: Path) -> None:
    db_path = tmp_path / "turns.sqlite3"
    cwd = tmp_path / "repo"
    cwd.mkdir()

    t1_ts = datetime(2026, 11, 24, 12, 0, 0, tzinfo=UTC)
    l1 = next_turn_lineage(db_path, "sess-seq", turn_id="t1", timestamp=t1_ts)
    assert l1 == TurnLineage(
        turn_id="t1",
        session_id="sess-seq",
        parent_turn_id=None,
        turn_seq=1,
    )
    f1 = create_turn_file_path(
        cwd, session_id="sess-seq", turn_id="t1", cache_dir=tmp_path
    )
    write_turn_file_atomic(f1, "#+TITLE: t1\n")
    upsert_turn_index(
        db_path,
        lineage=l1,
        harness="agy",
        project="repo",
        cwd=cwd,
        file_path=f1,
        status="committed",
        draft_text="first prompt",
        timestamp=t1_ts,
    )

    t2_ts = datetime(2026, 11, 24, 12, 1, 0, tzinfo=UTC)
    l2 = next_turn_lineage(db_path, "sess-seq", turn_id="t2", timestamp=t2_ts)
    assert l2 == TurnLineage(
        turn_id="t2",
        session_id="sess-seq",
        parent_turn_id="t1",
        turn_seq=2,
    )
    f2 = create_turn_file_path(
        cwd, session_id="sess-seq", turn_id="t2", cache_dir=tmp_path
    )
    write_turn_file_atomic(f2, "#+TITLE: t2\n")
    upsert_turn_index(
        db_path,
        lineage=l2,
        harness="agy",
        project="repo",
        cwd=cwd,
        file_path=f2,
        status="open",
        draft_text="second prompt",
        timestamp=t2_ts,
    )

    # Open turn t2 must not become parent of t3; parent remains committed t1.
    l3 = next_turn_lineage(db_path, "sess-seq", turn_id="t3")
    assert l3.parent_turn_id == "t1"
    assert l3.turn_seq == 3


def test_atomic_cache_writes_and_reads(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AI_INTEGRATION_SESSION_KEY", "tmux:%99")
    assert detect_session_key() == "tmux:%99"

    cwd = tmp_path / "workspace"
    cwd.mkdir()
    transcript = (
        tmp_path
        / "brain"
        / "conv-abc"
        / ".system_generated"
        / "logs"
        / "transcript.jsonl"
    )
    transcript.parent.mkdir(parents=True)
    transcript.write_text("{}\n", encoding="utf-8")

    record = update_cache_from_payload(
        {
            "transcriptPath": str(transcript),
            "cwd": str(cwd),
        },
        cache_dir=tmp_path / "cache",
        harness="agy",
        source="hook",
    )
    assert record is not None
    assert record.conversation_id == "conv-abc"
    assert record.session_key == "tmux:%99"

    by_sess = read_session_cache(cache_dir=tmp_path / "cache", harness="agy")
    assert by_sess is not None
    assert by_sess.transcript_path == str(transcript)

    by_cwd = read_cwd_cache(cwd, cache_dir=tmp_path / "cache", harness="agy")
    assert by_cwd is not None
    assert by_cwd.conversation_id == "conv-abc"

    for json_file in (tmp_path / "cache" / "agy").rglob("*.json"):
        assert stat.S_IMODE(json_file.stat().st_mode) == 0o600


def test_rebuild_index_from_disk_after_deleting_db(tmp_path: Path) -> None:
    cache_dir = tmp_path / "cache"
    db_path = default_turns_db_path(cache_dir)
    cwd = tmp_path / "demo"
    cwd.mkdir()

    turn1_path = create_turn_file_path(
        cwd,
        session_id="sess-rebuild",
        turn_id="20261124-100000-111111",
        cache_dir=cache_dir,
        harness="agy",
    )
    write_turn_file_atomic(
        turn1_path,
        "\n".join(
            [
                f"#+AI_INTEGRATION_CWD: {cwd}",
                "* Last Agent Message",
                ":PROPERTIES:",
                ":TURN_ID: 20261124-100000-111111",
                ":SESSION_ID: sess-rebuild",
                ":TURN_SEQ: 1",
                ":STATUS: committed",
                ":MODEL: gemini-2.5-pro",
                ":STEP_INDEX: 1",
                ":CREATED_AT: 2026-11-24T10:00:00Z",
                ":END:",
                "",
                "* Input",
                "First turn input",
                "",
            ]
        ),
    )

    turn2_path = create_turn_file_path(
        cwd,
        session_id="sess-rebuild",
        turn_id="20261124-100500-222222",
        cache_dir=cache_dir,
        harness="agy",
    )
    write_turn_file_atomic(
        turn2_path,
        "\n".join(
            [
                f"#+AI_INTEGRATION_CWD: {cwd}",
                "* Last Agent Message",
                ":PROPERTIES:",
                ":TURN_ID: 20261124-100500-222222",
                ":SESSION_ID: sess-rebuild",
                ":PARENT_TURN_ID: 20261124-100000-111111",
                ":TURN_SEQ: 2",
                ":STATUS: open",
                ":MODEL: gemini-2.5-pro",
                ":STEP_INDEX: 2",
                ":CREATED_AT: 2026-11-24T10:05:00Z",
                ":END:",
                "",
                "* Input",
                "Second turn input",
                "",
            ]
        ),
    )

    if db_path.exists():
        db_path.unlink()

    count = rebuild_index_from_disk(cache_dir)
    assert count == 2
    assert db_path.is_file()

    conn = open_turns_db(db_path)
    try:
        sess_rows = conn.execute("SELECT * FROM sessions").fetchall()
        assert len(sess_rows) == 1
        assert sess_rows[0]["session_id"] == "sess-rebuild"
        assert sess_rows[0]["harness"] == "agy"

        turn_rows = conn.execute(
            "SELECT * FROM turns ORDER BY turn_seq ASC"
        ).fetchall()
        assert len(turn_rows) == 2
        assert turn_rows[0]["turn_id"] == "20261124-100000-111111"
        assert turn_rows[0]["parent_turn_id"] is None
        assert turn_rows[0]["input_preview"] == "First turn input"
        assert turn_rows[1]["turn_id"] == "20261124-100500-222222"
        assert turn_rows[1]["parent_turn_id"] == "20261124-100000-111111"
        assert turn_rows[1]["input_preview"] == "Second turn input"
    finally:
        conn.close()
