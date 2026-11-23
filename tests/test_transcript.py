"""Unit tests for transcript discovery, caching, and message extraction."""

import json
import os
from typing import TYPE_CHECKING

from agent_org_documents.transcript import (
    extract_conversation_id,
    extract_last_assistant_message,
    resolve_transcript_path,
    update_cache_from_payload,
)

if TYPE_CHECKING:
    from pathlib import Path


def _write_jsonl(path: Path, entries: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(item) for item in entries]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_extract_last_assistant_message_prefers_full_transcript(tmp_path: Path) -> None:
    conv_id = "11111111-2222-3333-4444-555555555555"
    logs_dir = tmp_path / "brain" / conv_id / ".system_generated" / "logs"
    compact = logs_dir / "transcript.jsonl"
    full = logs_dir / "transcript_full.jsonl"

    _write_jsonl(
        compact,
        [
            {
                "step_index": 2,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "content": "truncated...",
            }
        ],
    )
    _write_jsonl(
        full,
        [
            {
                "step_index": 0,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "content": "hi",
            },
            {
                "step_index": 1,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "tool_calls": [{"name": "read_file"}],
            },
            {
                "step_index": 2,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "created_at": "2026-11-23T06:00:00Z",
                "model": "gemini-4-neon-high",
                "input_tokens": 100,
                "cache_read_tokens": 200,
                "output_tokens": 50,
                "content": "First reply",
            },
            {
                "step_index": 5,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "created_at": "2026-11-23T06:10:00Z",
                "model": "gemini-4-neon-high",
                "input_tokens": 300,
                "cache_read_tokens": 400,
                "output_tokens": 80,
                "content": "Latest **full** reply",
            },
        ],
    )

    msg = extract_last_assistant_message(compact)
    assert msg is not None
    assert msg.transcript_path == full
    assert msg.conversation_id == conv_id
    assert msg.step_index == 5
    assert msg.model == "gemini-4-neon-high"
    assert msg.input_tokens == 300
    assert msg.cache_read_tokens == 400
    assert msg.output_tokens == 80
    assert msg.content == "Latest **full** reply"


def test_cache_hook_and_statusline_resolution(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    subdir = workspace / "sub"
    subdir.mkdir(parents=True)
    cache_dir = tmp_path / "cache"
    transcript = (
        tmp_path
        / "brain"
        / "aaaa-bbbb"
        / ".system_generated"
        / "logs"
        / "transcript_full.jsonl"
    )
    _write_jsonl(transcript, [{"step_index": 1}])

    record = update_cache_from_payload(
        {
            "conversationId": "aaaa-bbbb",
            "transcriptPath": str(transcript.with_name("transcript.jsonl")),
            "cwd": str(workspace),
        },
        cache_dir=cache_dir,
        source="hook",
    )
    assert record is not None
    assert record.transcript_path == str(transcript)

    resolved = resolve_transcript_path(
        subdir, cache_dir=cache_dir, brain_dir=tmp_path / "empty-brain"
    )
    assert resolved == (transcript, "aaaa-bbbb")

    # Also test snake_case statusLine payload
    transcript2 = (
        tmp_path
        / "brain"
        / "cccc-dddd"
        / ".system_generated"
        / "logs"
        / "transcript_full.jsonl"
    )
    _write_jsonl(transcript2, [{"step_index": 1}])
    record2 = update_cache_from_payload(
        {
            "transcript_path": str(transcript2),
            "workspace": {"current_dir": str(workspace)},
        },
        cache_dir=cache_dir,
        source="statusline",
    )
    assert record2 is not None
    assert record2.conversation_id == "cccc-dddd"
    resolved2 = resolve_transcript_path(
        workspace, cache_dir=cache_dir, brain_dir=tmp_path / "empty-brain"
    )
    assert resolved2 == (transcript2, "cccc-dddd")


def test_brain_dir_fallback_matches_cwd(tmp_path: Path) -> None:
    ws_a = tmp_path / "ws-a"
    ws_b = tmp_path / "ws-b"
    ws_a.mkdir()
    ws_b.mkdir()
    brain_dir = tmp_path / "brain"

    t_a = brain_dir / "conv-a" / ".system_generated" / "logs" / "transcript_full.jsonl"
    t_b = brain_dir / "conv-b" / ".system_generated" / "logs" / "transcript_full.jsonl"
    _write_jsonl(t_a, [{"content": f"working in {ws_a}"}])
    _write_jsonl(t_b, [{"content": f"working in {ws_b}"}])

    # Make t_b newer than t_a
    os.utime(t_a, (1000, 1000))
    os.utime(t_b, (2000, 2000))

    resolved = resolve_transcript_path(
        ws_a, cache_dir=tmp_path / "no-cache", brain_dir=brain_dir
    )
    assert resolved == (t_a, "conv-a")
    assert extract_conversation_id(t_a) == "conv-a"
