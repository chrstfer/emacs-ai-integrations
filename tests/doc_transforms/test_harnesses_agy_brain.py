"""Tests for Antigravity brain, Turn Trace, subagent tree, and SQLite explorer."""

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from agent_doc_transforms.cli import main
from agent_doc_transforms.harnesses import (
    build_subagent_tree,
    format_conversation_detail_org,
    format_conversation_list_org,
    format_subagent_tree_org,
    list_conversations,
    load_conversation_detail,
    to_dict,
)
from agent_doc_transforms.storage import TurnLineage, upsert_turn_index
from agent_doc_transforms.storage.turn_files import write_turn_file_atomic

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def _write_jsonl(path: Path, records: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "\n".join(json.dumps(r) for r in records) + "\n",
        encoding="utf-8",
    )


def test_list_conversations_rewind_artifacts_and_tokens(tmp_path: Path) -> None:
    brain_dir = tmp_path / "brain"
    cache_dir = tmp_path / "cache"

    # Conv 1: has transcript_full.jsonl with /rewind pruning + artifacts
    c1 = brain_dir / "conv-1"
    _write_jsonl(
        c1 / ".system_generated" / "logs" / "transcript_full.jsonl",
        [
            {
                "step_index": 0,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "created_at": "2026-11-28T01:00:00Z",
                "content": "Initial prompt",
            },
            {
                "step_index": 1,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-11-28T01:00:05Z",
                "model": "gemini-4-neon-high",
                "input_tokens": 100,
                "cache_read_tokens": 50,
                "output_tokens": 20,
                "content": "Pruned reply",
            },
            # /rewind back to step_index 1
            {
                "step_index": 1,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-11-28T01:01:00Z",
                "model": "gemini-4-neon-high",
                "input_tokens": 120,
                "cache_read_tokens": 80,
                "output_tokens": 30,
                "content": "Active reply",
            },
        ],
    )
    (c1 / "plan.md").write_text("# Plan\n", encoding="utf-8")
    (c1 / "notes" / "design.org").parent.mkdir(parents=True, exist_ok=True)
    (c1 / "notes" / "design.org").write_text("* Design\n", encoding="utf-8")
    (c1 / ".system_generated" / "ignored.md").write_text("ignore\n", encoding="utf-8")

    # Conv 2: compact transcript.jsonl fallback only, newer timestamp
    c2 = brain_dir / "conv-2"
    _write_jsonl(
        c2 / ".system_generated" / "logs" / "transcript.jsonl",
        [
            {
                "step_index": 0,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "created_at": "2026-11-28T02:00:00Z",
                "content": "Second conversation",
            },
            {
                "step_index": 1,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-11-28T02:00:02Z",
                "model": "gemini-4-hydrogen-medium",
                "input_tokens": 10,
                "cache_read_tokens": 0,
                "output_tokens": 5,
                "content": "Done",
            },
        ],
    )

    summaries = list_conversations(brain_dir, cache_dir=cache_dir)
    assert [s.conversation_id for s in summaries] == ["conv-2", "conv-1"]
    # Strictly read-only: missing DB must NOT be created
    assert not (cache_dir / "turns.sqlite3").exists()

    s1 = summaries[1]
    assert s1.pruned_entries == 1
    assert s1.active_entries == 2
    assert s1.input_tokens == 120
    assert s1.cache_read_tokens == 80
    assert s1.output_tokens == 30
    assert s1.artifacts == ("notes/design.org", "plan.md")
    assert s1.title == "Initial prompt"

    limited = list_conversations(brain_dir, cache_dir=cache_dir, limit=1)
    assert [s.conversation_id for s in limited] == ["conv-2"]


def test_turn_traces_and_sqlite_readonly_join_with_fallback(tmp_path: Path) -> None:
    brain_dir = tmp_path / "brain"
    cache_dir = tmp_path / "cache"
    conv_id = "conv-trace"

    # Create a canonical turn file and SQLite record for Turn 1 only.
    turn_file = cache_dir / "agy" / "turns" / conv_id / "turn-001.org"
    write_turn_file_atomic(
        turn_file,
        (
            "#+TITLE: Turn 1\n"
            ":PROPERTIES:\n"
            ":TURN_ID: 20261128-010000-aaaaaa\n"
            f":SESSION_ID: {conv_id}\n"
            ":TURN_SEQ: 1\n"
            ":STATUS: committed\n"
            ":END:\n\n"
            "* Input\n"
            "Full Emacs-edited prompt body\n"
            "with multiple lines.\n\n"
            "* Context\n"
            "Ignored\n"
        ),
    )
    db_path = cache_dir / "turns.sqlite3"
    upsert_turn_index(
        db_path,
        lineage=TurnLineage(
            turn_id="20261128-010000-aaaaaa",
            session_id=conv_id,
            parent_turn_id=None,
            turn_seq=1,
        ),
        harness="agy",
        project="proj",
        cwd=tmp_path,
        file_path=turn_file,
        status="committed",
        model="gemini-4-neon-high",
        step_index=0,
        draft_text="Full Emacs-edited prompt body",
        input_modified=1,
        committed_at="2026-11-28T01:00:12Z",
        timestamp=datetime(2026, 11, 28, 1, 0, 10, tzinfo=UTC),
    )

    _write_jsonl(
        brain_dir / conv_id / ".system_generated" / "logs" / "transcript_full.jsonl",
        [
            # Turn 1: matches SQLite turn by session_id + timestamp
            {
                "step_index": 0,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "created_at": "2026-11-28T01:00:12Z",
                "content": "Truncated or raw user input",
            },
            {
                "step_index": 1,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-11-28T01:00:13Z",
                "model": "gemini-4-neon-high",
                "input_tokens": 50,
                "cache_read_tokens": 10,
                "output_tokens": 15,
                "thinking": "Checking files and calling MCP.",
                "tool_calls": [
                    {"name": "read_file", "args": {"Path": "/ws/a.py"}},
                    {
                        "name": "call_mcp_tool",
                        "args": {
                            "ServerName": "afw_seq",
                            "ToolName": "think",
                            "Arguments": '{"thought": "step 1", "step": 1}',
                        },
                    },
                    {
                        "name": "call_mcp_tool",
                        "args": {
                            "ServerName": "custom",
                            "ToolName": "raw_tool",
                            "Arguments": "not-json-raw",
                        },
                    },
                ],
            },
            {
                "step_index": 2,
                "source": "MODEL",
                "type": "GENERIC",
                "status": "DONE",
                "created_at": "2026-11-28T01:00:14Z",
                "content": "file contents of a.py",
            },
            {
                "step_index": 3,
                "source": "MODEL",
                "type": "GENERIC",
                "status": "DONE",
                "created_at": "2026-11-28T01:00:15Z",
                "content": '{"ok": true}',
            },
            {
                "step_index": 4,
                "source": "MODEL",
                "type": "GENERIC",
                "status": "DONE",
                "created_at": "2026-11-28T01:00:16Z",
                "content": "raw-output",
            },
            {
                "step_index": 5,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-11-28T01:00:18Z",
                "model": "gemini-4-neon-high",
                "input_tokens": 70,
                "cache_read_tokens": 20,
                "output_tokens": 25,
                "content": "Final answer for turn 1.",
            },
            # Turn 2: bypassed Emacs (no SQLite match -> USER_INPUT fallback)
            {
                "step_index": 6,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "created_at": "2026-11-28T03:00:00Z",
                "content": "Direct terminal prompt",
            },
            {
                "step_index": 7,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-11-28T03:00:05Z",
                "model": "gemini-4-neon-high",
                "input_tokens": 20,
                "cache_read_tokens": 0,
                "output_tokens": 10,
                "content": "Direct reply.",
            },
        ],
    )

    detail = load_conversation_detail(conv_id, brain_dir=brain_dir, cache_dir=cache_dir)
    assert detail is not None
    assert len(detail.turns) == 2

    t1 = detail.turns[0]
    assert t1.turn_id == "20261128-010000-aaaaaa"
    assert t1.turn_status == "committed"
    assert t1.turn_file_path == str(turn_file)
    assert t1.sent_response == "Full Emacs-edited prompt body\nwith multiple lines."
    assert t1.assistant_response == "Final answer for turn 1."
    assert t1.input_tokens == 120
    assert t1.cache_read_tokens == 30
    assert t1.output_tokens == 40
    assert t1.trace.thinking == ("Checking files and calling MCP.",)
    assert len(t1.trace.tool_calls) == 3
    assert t1.trace.tool_calls[0].name == "read_file"
    assert t1.trace.tool_calls[0].output == "file contents of a.py"
    assert t1.trace.tool_calls[0].output_step_index == 2
    assert len(t1.trace.mcp_calls) == 2
    assert t1.trace.mcp_calls[0].server_name == "afw_seq"
    assert t1.trace.mcp_calls[0].tool_name == "think"
    assert t1.trace.mcp_calls[0].arguments == {"thought": "step 1", "step": 1}
    assert t1.trace.mcp_calls[0].output == '{"ok": true}'
    assert t1.trace.mcp_calls[1].arguments == "not-json-raw"
    assert t1.trace.mcp_calls[1].output == "raw-output"

    t2 = detail.turns[1]
    assert t2.turn_id is None
    assert t2.turn_status is None
    assert t2.turn_file_path is None
    assert t2.sent_response == "Direct terminal prompt"
    assert t2.assistant_response == "Direct reply."


def test_subagent_tree_and_cli_outputs(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    brain_dir = tmp_path / "brain"
    cache_dir = tmp_path / "cache"

    _write_jsonl(
        brain_dir / "parent-1" / ".system_generated" / "logs" / "transcript_full.jsonl",
        [
            {
                "step_index": 0,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "created_at": "2026-11-28T04:00:00Z",
                "content": "Delegate work",
            },
            {
                "step_index": 1,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-11-28T04:00:01Z",
                "model": "gemini-4-neon-high",
                "input_tokens": 100,
                "output_tokens": 20,
                "tool_calls": [
                    {
                        "name": "invoke_subagent",
                        "args": {"Role": "Builder", "TypeName": "self"},
                    }
                ],
            },
            {
                "step_index": 2,
                "source": "MODEL",
                "type": "GENERIC",
                "created_at": "2026-11-28T04:00:02Z",
                "content": '{"conversationId": "child-1", "status": "completed"}',
            },
            {
                "step_index": 3,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-11-28T04:00:05Z",
                "content": "Subagent finished.",
            },
        ],
    )
    _write_jsonl(
        brain_dir / "child-1" / ".system_generated" / "logs" / "transcript_full.jsonl",
        [
            {
                "step_index": 0,
                "source": "SYSTEM_SDK",
                "type": "SYSTEM_MESSAGE",
                "created_at": "2026-11-28T04:00:01Z",
                "content": "System prompt",
            },
            {
                "step_index": 1,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-11-28T04:00:03Z",
                "model": "gemini-4-hydrogen-medium",
                "input_tokens": 40,
                "output_tokens": 10,
                "content": "Child done.",
            },
        ],
    )

    # Default list excludes subagents
    roots = list_conversations(brain_dir, cache_dir=cache_dir)
    assert [s.conversation_id for s in roots] == ["parent-1"]
    assert roots[0].subagent_ids == ("child-1",)

    all_convs = list_conversations(
        brain_dir, cache_dir=cache_dir, include_subagents=True
    )
    assert {s.conversation_id for s in all_convs} == {"parent-1", "child-1"}

    tree = build_subagent_tree(brain_dir=brain_dir, cache_dir=cache_dir)
    assert len(tree) == 1
    assert tree[0].conversation_id == "parent-1"
    assert len(tree[0].children) == 1
    assert tree[0].children[0].conversation_id == "child-1"
    assert tree[0].children[0].role == "Builder"
    assert tree[0].children[0].type_name == "self"
    assert tree[0].children[0].parent_conversation_id == "parent-1"

    # Org formatters
    assert "#+TITLE: Antigravity Brain Conversations" in format_conversation_list_org(
        roots
    )
    detail = load_conversation_detail(
        "parent-1", brain_dir=brain_dir, cache_dir=cache_dir
    )
    assert detail is not None
    assert "Subagent finished." in format_conversation_detail_org(detail)
    assert "* parent-1" in format_subagent_tree_org(tree)
    assert "** child-1 (Builder)" in format_subagent_tree_org(tree)

    # CLI brain list (json & org)
    assert (
        main(
            [
                "brain",
                "list",
                "--brain-dir",
                str(brain_dir),
                "--cache-dir",
                str(cache_dir),
            ]
        )
        == 0
    )
    listed_json = json.loads(capsys.readouterr().out)
    assert len(listed_json) == 1
    assert listed_json[0]["conversation_id"] == "parent-1"

    assert (
        main(
            [
                "brain",
                "list",
                "--format",
                "org",
                "--include-subagents",
                "--brain-dir",
                str(brain_dir),
                "--cache-dir",
                str(cache_dir),
            ]
        )
        == 0
    )
    assert "child-1" in capsys.readouterr().out

    # CLI brain show (json without traces, json with traces, missing id)
    assert (
        main(
            [
                "brain",
                "show",
                "parent-1",
                "--brain-dir",
                str(brain_dir),
                "--cache-dir",
                str(cache_dir),
            ]
        )
        == 0
    )
    shown_no_trace = json.loads(capsys.readouterr().out)
    assert "trace" not in shown_no_trace["turns"][0]

    assert (
        main(
            [
                "brain",
                "show",
                "parent-1",
                "--include-traces",
                "--brain-dir",
                str(brain_dir),
                "--cache-dir",
                str(cache_dir),
            ]
        )
        == 0
    )
    shown_trace = json.loads(capsys.readouterr().out)
    assert shown_trace["turns"][0]["trace"]["tool_calls"][0]["name"] == (
        "invoke_subagent"
    )

    assert (
        main(
            [
                "brain",
                "show",
                "does-not-exist",
                "--brain-dir",
                str(brain_dir),
                "--cache-dir",
                str(cache_dir),
            ]
        )
        == 1
    )
    _ = capsys.readouterr()

    # CLI brain tree (json & org)
    assert (
        main(
            [
                "brain",
                "tree",
                "parent-1",
                "--format",
                "org",
                "--brain-dir",
                str(brain_dir),
                "--cache-dir",
                str(cache_dir),
            ]
        )
        == 0
    )
    assert "** child-1 (Builder)" in capsys.readouterr().out
    assert to_dict(tree[0])["children"][0]["conversation_id"] == "child-1"
