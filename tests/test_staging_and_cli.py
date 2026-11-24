"""Unit tests for staging Org rendering, turn lineage, SQLite index, and CLI."""

import io
import json
import re
import stat
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from agent_org_documents.cli import main
from agent_org_documents.schema import immediate_transaction, open_turns_db
from agent_org_documents.staging import (
    TurnLineage,
    create_turn_file_path,
    default_turns_db_path,
    find_input_body_line,
    generate_turn_id,
    increase_org_heading_levels,
    is_org_formatted,
    prepare_turn,
    render_staging_org,
    sanitize_session_id,
)
from agent_org_documents.transcript import AssistantMessage

if TYPE_CHECKING:
    import pytest

_TURN_ID_RE = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{6}$")


def test_render_staging_org_with_metadata_lineage_and_draft(tmp_path: Path) -> None:
    target = tmp_path / "agy-prompt.txt"
    cwd = tmp_path / "project"
    transcript = (
        tmp_path
        / "brain"
        / "conv-123"
        / ".system_generated"
        / "logs"
        / "transcript_full.jsonl"
    )

    msg = AssistantMessage(
        content="### Summary\n\n- **Status**: Ready with `code`.",
        transcript_path=transcript,
        conversation_id="conv-123",
        step_index=42,
        model="gemini-4-neon-high",
        created_at="2026-11-23T06:00:00Z",
        status="DONE",
        input_tokens=120,
        cache_read_tokens=500,
        output_tokens=64,
    )
    lineage = TurnLineage(
        turn_id="20261123-234501-a1b2c3",
        session_id="conv-123",
        parent_turn_id="20261123-234000-001122",
        turn_seq=2,
    )

    rendered = render_staging_org(
        target_file=target,
        cwd=cwd,
        draft_text="Draft prompt line 1\nDraft line 2",
        message=msg,
        lineage=lineage,
    )

    assert rendered.startswith("# -*- coding: utf-8; -*-\n")
    assert "#+STARTUP: show2levels hidedrawers" in rendered
    assert f"#+AI_INTEGRATION_TARGET: {target}" in rendered
    assert f"#+AI_INTEGRATION_CWD: {cwd}" in rendered
    assert "#+AI_INTEGRATION_TURN_ID: 20261123-234501-a1b2c3" in rendered
    assert "#+AI_INTEGRATION_SESSION_ID: conv-123" in rendered
    assert "* Last Agent Message\n:PROPERTIES:" in rendered
    assert ":TURN_ID: 20261123-234501-a1b2c3" in rendered
    assert ":SESSION_ID: conv-123" in rendered
    assert ":PARENT_TURN_ID: 20261123-234000-001122" in rendered
    assert ":TURN_SEQ: 2" in rendered
    assert ":CONVERSATION_ID: conv-123" in rendered
    assert ":STEP_INDEX: 42" in rendered
    assert ":MODEL: gemini-4-neon-high" in rendered
    assert ":OUTPUT_TOKENS: 64" in rendered
    assert ":END:\n** Summary\n- Status :: Ready with =code=." in rendered
    assert "\n\n\n* Input\nDraft prompt line 1\nDraft line 2\n" in rendered

    input_line = find_input_body_line(rendered)
    assert rendered.splitlines()[input_line - 1] == "Draft prompt line 1"


def test_render_staging_org_omits_parent_turn_id_when_none(tmp_path: Path) -> None:
    lineage = TurnLineage(
        turn_id="20261123-234501-a1b2c3",
        session_id="standalone",
        parent_turn_id=None,
        turn_seq=1,
    )
    rendered = render_staging_org(
        target_file=tmp_path / "agy.txt",
        cwd=tmp_path / "proj",
        draft_text="",
        message=None,
        lineage=lineage,
    )
    assert ":TURN_ID: 20261123-234501-a1b2c3" in rendered
    assert ":SESSION_ID: standalone" in rendered
    assert ":TURN_SEQ: 1" in rendered
    assert ":PARENT_TURN_ID:" not in rendered


def test_org_draft_increases_heading_levels_outside_src_blocks(tmp_path: Path) -> None:
    draft = (
        "* Existing Top\n"
        "Body text.\n\n"
        "** Existing Child\n"
        "#+begin_src org\n"
        "* Keep literal star in code block\n"
        "#+end_src"
    )
    assert is_org_formatted(draft)
    shifted = increase_org_heading_levels(draft, delta=1)
    assert shifted == (
        "** Existing Top\n"
        "Body text.\n\n"
        "*** Existing Child\n"
        "#+begin_src org\n"
        "* Keep literal star in code block\n"
        "#+end_src"
    )

    rendered = render_staging_org(
        target_file=tmp_path / "agy.txt",
        cwd=tmp_path / "demo-project",
        draft_text=draft,
        message=None,
    )
    assert "* Input\n** Existing Top\nBody text." in rendered
    assert "*** Existing Child\n#+begin_src org\n* Keep literal star" in rendered


def test_create_turn_file_path_and_cli_print_edit_meta(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cache_dir = tmp_path / "cache"
    cwd = tmp_path / "cool-project"
    cwd.mkdir()
    target = tmp_path / "agy.txt"
    target.write_text("* Heading\nDraft", encoding="utf-8")

    turn_id = generate_turn_id()
    assert _TURN_ID_RE.match(turn_id)
    assert sanitize_session_id("../evil/path") == "evil-path"
    assert sanitize_session_id(None) == "standalone"

    preview = create_turn_file_path(
        cwd,
        session_id="abcdef123456",
        turn_id=turn_id,
        cache_dir=cache_dir,
    )
    assert preview.parent == cache_dir / "agy" / "turns" / "abcdef123456"
    assert preview.name == f"ai-integration-agy-cool-project-{turn_id}.org"

    rc = main(
        [
            "prepare-staging",
            "--target",
            str(target),
            "--cwd",
            str(cwd),
            "--cache-dir",
            str(cache_dir),
            "--brain-dir",
            str(tmp_path / "empty"),
            "--print-edit-meta",
        ]
    )
    assert rc == 0
    edit_path_str, line_str = capsys.readouterr().out.strip().split("\t")
    edit_path = Path(edit_path_str)
    assert edit_path.is_file()
    assert edit_path.parent == cache_dir / "agy" / "turns" / "standalone"
    assert stat.S_IMODE(edit_path.stat().st_mode) == 0o600

    content = edit_path.read_text(encoding="utf-8")
    lines = content.splitlines()
    assert lines[int(line_str) - 1] == "** Heading"
    assert ":SESSION_ID: standalone" in content
    assert ":TURN_SEQ: 1" in content
    assert "#+AI_INTEGRATION_SESSION_ID: standalone" in content

    db_path = default_turns_db_path(cache_dir)
    assert db_path == cache_dir / "turns.sqlite3"
    assert db_path.is_file()
    conn = open_turns_db(db_path)
    try:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        session_row = conn.execute(
            "SELECT * FROM sessions WHERE session_id = ?", ("standalone",)
        ).fetchone()
        assert session_row is not None
        assert session_row["harness"] == "agy"
        assert session_row["project"] == "cool-project"

        turn_row = conn.execute(
            "SELECT * FROM turns WHERE file_path = ?", (str(edit_path.resolve()),)
        ).fetchone()
        assert turn_row is not None
        assert _TURN_ID_RE.match(turn_row["turn_id"])
        assert turn_row["session_id"] == "standalone"
        assert turn_row["parent_turn_id"] is None
        assert turn_row["turn_seq"] == 1
        assert turn_row["harness"] == "agy"
        assert turn_row["status"] == "open"
        assert f":TURN_ID: {turn_row['turn_id']}" in content
        assert f"#+AI_INTEGRATION_TURN_ID: {turn_row['turn_id']}" in content
    finally:
        conn.close()


def test_prepare_turn_lineage_links_latest_committed_turn_and_increments_seq(
    tmp_path: Path,
) -> None:
    cache_dir = tmp_path / "cache"
    cwd = tmp_path / "proj"
    cwd.mkdir()
    target = tmp_path / "agy.txt"
    target.write_text("hello", encoding="utf-8")
    transcript = (
        tmp_path
        / "brain"
        / "sess-42"
        / ".system_generated"
        / "logs"
        / "transcript_full.jsonl"
    )
    msg = AssistantMessage(
        content="Reply",
        transcript_path=transcript,
        conversation_id="sess-42",
        step_index=3,
        model="gemini-test",
    )

    t1 = prepare_turn(
        target_file=target,
        cwd=cwd,
        draft_text="first draft",
        message=msg,
        cache_dir=cache_dir,
    )
    assert t1.file_path.parent == cache_dir / "agy" / "turns" / "sess-42"
    assert stat.S_IMODE(t1.file_path.stat().st_mode) == 0o600
    assert t1.lineage.session_id == "sess-42"
    assert t1.lineage.parent_turn_id is None
    assert t1.lineage.turn_seq == 1
    assert ":PARENT_TURN_ID:" not in t1.rendered

    # Turn 2 while Turn 1 is still open: seq increments, parent_turn_id stays None.
    t2 = prepare_turn(
        target_file=target,
        cwd=cwd,
        draft_text="second draft",
        message=msg,
        cache_dir=cache_dir,
    )
    assert t2.lineage.turn_seq == 2
    assert t2.lineage.parent_turn_id is None

    # Mark Turn 1 committed; Turn 3 must auto-link parent_turn_id to Turn 1.
    conn = open_turns_db(t1.db_path)
    try:
        with immediate_transaction(conn):
            conn.execute(
                """
                UPDATE turns
                SET status = 'committed', committed_at = '2026-11-23T23:00:00Z'
                WHERE turn_id = ?
                """,
                (t1.lineage.turn_id,),
            )
    finally:
        conn.close()

    t3 = prepare_turn(
        target_file=target,
        cwd=cwd,
        draft_text="third draft",
        message=msg,
        cache_dir=cache_dir,
    )
    assert t3.lineage.turn_seq == 3
    assert t3.lineage.parent_turn_id == t1.lineage.turn_id
    assert f":PARENT_TURN_ID: {t1.lineage.turn_id}" in t3.rendered
    assert ":TURN_SEQ: 3" in t3.rendered

    # Mark Turn 2 committed later; Turn 4 must auto-link to Turn 2.
    conn = open_turns_db(t1.db_path)
    try:
        with immediate_transaction(conn):
            conn.execute(
                """
                UPDATE turns
                SET status = 'committed', committed_at = '2026-11-23T23:05:00Z'
                WHERE turn_id = ?
                """,
                (t2.lineage.turn_id,),
            )
    finally:
        conn.close()

    t4 = prepare_turn(
        target_file=target,
        cwd=cwd,
        draft_text="fourth draft",
        message=msg,
        cache_dir=cache_dir,
    )
    assert t4.lineage.turn_seq == 4
    assert t4.lineage.parent_turn_id == t2.lineage.turn_id
    assert f":PARENT_TURN_ID: {t2.lineage.turn_id}" in t4.rendered

    conn = open_turns_db(t1.db_path)
    try:
        rows = conn.execute(
            """
            SELECT turn_id, parent_turn_id, turn_seq, status, model, step_index
            FROM turns
            WHERE session_id = ?
            ORDER BY turn_seq ASC
            """,
            ("sess-42",),
        ).fetchall()
        assert len(rows) == 4
        assert rows[2]["parent_turn_id"] == t1.lineage.turn_id
        assert rows[3]["parent_turn_id"] == t2.lineage.turn_id
        assert rows[3]["model"] == "gemini-test"
        assert rows[3]["step_index"] == 3
    finally:
        conn.close()


def test_cli_prepare_staging_and_cache_hook(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cache_dir = tmp_path / "cache"
    cwd = tmp_path / "myproj"
    cwd.mkdir()
    transcript = (
        tmp_path
        / "brain"
        / "uuid-999"
        / ".system_generated"
        / "logs"
        / "transcript_full.jsonl"
    )
    transcript.parent.mkdir(parents=True)
    transcript.write_text(
        json.dumps(
            {
                "step_index": 7,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "model": "gemini-test",
                "content": "### Hello\n\n1. **First**: Test `cli`.",
            }
        )
        + "\n",
        encoding="utf-8",
    )

    hook_payload = json.dumps(
        {
            "conversationId": "uuid-999",
            "transcriptPath": str(transcript),
            "cwd": str(cwd),
        }
    )
    monkeypatch.setattr(sys, "stdin", io.StringIO(hook_payload))
    rc = main(["cache-hook", "--cache-dir", str(cache_dir)])
    assert rc == 0
    assert capsys.readouterr().out.strip() == "{}"
    assert (cache_dir / "agy" / "by-cwd").is_dir()

    target = tmp_path / "agy-input.txt"
    target.write_text("existing draft", encoding="utf-8")
    output = tmp_path / "staging.org"

    rc2 = main(
        [
            "prepare-staging",
            "--target",
            str(target),
            "--output",
            str(output),
            "--cwd",
            str(cwd),
            "--cache-dir",
            str(cache_dir),
            "--brain-dir",
            str(tmp_path / "empty"),
            "--print-input-line",
        ]
    )
    assert rc2 == 0
    printed_line = int(capsys.readouterr().out.strip())
    assert stat.S_IMODE(output.stat().st_mode) == 0o600
    text = output.read_text(encoding="utf-8")
    assert text.splitlines()[printed_line - 1] == "existing draft"
    assert ":SESSION_ID: uuid-999" in text
    assert ":TURN_SEQ: 1" in text
    assert ":CONVERSATION_ID: uuid-999" in text
    assert "** Hello\n1. First :: Test =cli=." in text
    assert "* Input\nexisting draft\n" in text

    conn = open_turns_db(cache_dir / "turns.sqlite3")
    try:
        row = conn.execute(
            "SELECT session_id, status, file_path FROM turns WHERE session_id = ?",
            ("uuid-999",),
        ).fetchone()
        assert row is not None
        assert row["status"] == "open"
        assert row["file_path"] == str(output.resolve())
    finally:
        conn.close()


def test_cli_uses_env_cache_root_when_flag_omitted(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    env_cache = tmp_path / "custom-root"
    monkeypatch.setenv("AI_INTEGRATION_CACHE_DIR", str(env_cache))
    cwd = tmp_path / "envproj"
    cwd.mkdir()
    target = tmp_path / "prompt.txt"
    target.write_text("env test", encoding="utf-8")

    rc = main(
        [
            "prepare-staging",
            "--target",
            str(target),
            "--cwd",
            str(cwd),
            "--brain-dir",
            str(tmp_path / "empty"),
            "--print-edit-meta",
        ]
    )
    assert rc == 0
    turn_path_str, _ = capsys.readouterr().out.strip().split("\t")
    turn_path = Path(turn_path_str)
    assert turn_path.parent == env_cache / "agy" / "turns" / "standalone"
    assert (env_cache / "turns.sqlite3").is_file()
