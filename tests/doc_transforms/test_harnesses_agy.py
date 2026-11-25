"""Unit and isolation regression tests for agent_doc_transforms.harnesses.agy."""

import json
import os
from typing import TYPE_CHECKING

from agent_doc_transforms.formats.agy_transcript import (
    extract_conversation_id_from_path,
)
from agent_doc_transforms.harnesses import (
    AgyHarnessAdapter,
    HarnessAdapter,
    default_brain_dir,
    prefer_full_transcript,
)
from agent_doc_transforms.storage import (
    default_cache_dir,
    harness_cache_dir,
    update_cache_from_payload,
)

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def _write_jsonl(path: Path, entries: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(item) for item in entries]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_agy_adapter_implements_harness_protocol() -> None:
    adapter = AgyHarnessAdapter()
    assert isinstance(adapter, HarnessAdapter)
    assert adapter.harness_name == "agy"


def test_read_last_message_prefers_full_transcript(tmp_path: Path) -> None:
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

    adapter = AgyHarnessAdapter()
    assert prefer_full_transcript(compact) == full
    msg = adapter.read_last_message(compact)
    assert msg is not None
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
    assert (cache_dir / "agy" / "by-cwd").is_dir()

    adapter = AgyHarnessAdapter()
    resolved = adapter.resolve_session(
        subdir, cache_dir=cache_dir, brain_dir=tmp_path / "empty-brain"
    )
    assert resolved == (transcript, "aaaa-bbbb")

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
    resolved2 = adapter.resolve_session(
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
    _write_jsonl(
        t_a,
        [
            {
                "step_index": 0,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "content": "hi",
            },
            {
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "tool_calls": [
                    {"name": "read_file", "args": {"Path": str(ws_a / "README.org")}}
                ],
            },
        ],
    )
    _write_jsonl(
        t_b,
        [
            {
                "step_index": 0,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "content": "hi",
            },
            {
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "tool_calls": [
                    {"name": "read_file", "args": {"Path": str(ws_b / "README.org")}}
                ],
            },
        ],
    )

    os.utime(t_a, (1000, 1000))
    os.utime(t_b, (2000, 2000))

    adapter = AgyHarnessAdapter()
    resolved = adapter.resolve_session(
        ws_a, cache_dir=tmp_path / "no-cache", brain_dir=brain_dir
    )
    assert resolved == (t_a, "conv-a")
    assert extract_conversation_id_from_path(t_a.as_posix()) == "conv-a"


def test_isolation_prevents_cross_session_leaks(tmp_path: Path) -> None:
    ws_a = tmp_path / "proj-a"
    ws_b = tmp_path / "proj-b"
    ws_c = tmp_path / "proj-c"
    ws_child = ws_a / "nested-repo"
    for d in (ws_a, ws_b, ws_c, ws_child):
        d.mkdir(parents=True)
    (ws_child / ".git").mkdir()

    cache_dir = tmp_path / "cache"
    brain_dir = tmp_path / "brain"

    t_a = brain_dir / "conv-a" / ".system_generated" / "logs" / "transcript_full.jsonl"
    t_b = brain_dir / "conv-b" / ".system_generated" / "logs" / "transcript_full.jsonl"

    _write_jsonl(
        t_b,
        [
            {
                "step_index": 0,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "content": "hi",
            },
            {
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "tool_calls": [
                    {"name": "read_file", "args": {"Path": str(ws_b / "app.py")}}
                ],
            },
        ],
    )
    _write_jsonl(
        t_a,
        [
            {
                "step_index": 0,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "content": "hi",
            },
            {
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "tool_calls": [
                    {"name": "read_file", "args": {"Path": str(ws_a / "main.py")}}
                ],
            },
            {
                "source": "MODEL",
                "type": "GENERIC",
                "content": f"Read tmp file mentioning {ws_b}",
            },
        ],
    )
    os.utime(t_b, (1000, 1000))
    os.utime(t_a, (2000, 2000))

    adapter = AgyHarnessAdapter()

    # 1. Substring mention in output must NOT hijack ws_b
    assert adapter.resolve_session(
        ws_b, cache_dir=cache_dir, brain_dir=brain_dir
    ) == (t_b, "conv-b")

    # 2. Unrelated ws_c must NOT fall back to newest transcript conv-a
    assert (
        adapter.resolve_session(ws_c, cache_dir=cache_dir, brain_dir=brain_dir)
        is None
    )

    # 3. Cached ws_a must NOT leak conv-a into ws_c
    update_cache_from_payload(
        {"conversationId": "conv-a", "transcriptPath": str(t_a), "cwd": str(ws_a)},
        cache_dir=cache_dir,
    )
    assert (
        adapter.resolve_session(
            ws_c, cache_dir=cache_dir, brain_dir=tmp_path / "empty-brain"
        )
        is None
    )

    # 4. Separate nested git repo must NOT inherit parent ws_a's cached session
    assert (
        adapter.resolve_session(
            ws_child, cache_dir=cache_dir, brain_dir=tmp_path / "empty-brain"
        )
        is None
    )


def test_same_cwd_sessions_isolated_by_session_key(tmp_path: Path) -> None:
    shared_ws = tmp_path / "shared-ws"
    shared_ws.mkdir()
    cache_dir = tmp_path / "cache"
    brain_dir = tmp_path / "empty-brain"

    t_5 = (
        tmp_path
        / "brain"
        / "conv-5"
        / ".system_generated"
        / "logs"
        / "transcript_full.jsonl"
    )
    t_8 = (
        tmp_path
        / "brain"
        / "conv-8"
        / ".system_generated"
        / "logs"
        / "transcript_full.jsonl"
    )
    _write_jsonl(t_5, [{"step_index": 1}])
    _write_jsonl(t_8, [{"step_index": 1}])

    update_cache_from_payload(
        {"conversationId": "conv-5", "transcriptPath": str(t_5), "cwd": str(shared_ws)},
        cache_dir=cache_dir,
        session_key="tmux:%5",
    )
    update_cache_from_payload(
        {"conversationId": "conv-8", "transcriptPath": str(t_8), "cwd": str(shared_ws)},
        cache_dir=cache_dir,
        session_key="tmux:%8",
    )

    adapter = AgyHarnessAdapter()
    assert (cache_dir / "agy" / "by-session").is_dir()
    assert adapter.resolve_session(
        shared_ws, cache_dir=cache_dir, brain_dir=brain_dir, session_key="tmux:%5"
    ) == (t_5, "conv-5")
    assert adapter.resolve_session(
        shared_ws, cache_dir=cache_dir, brain_dir=brain_dir, session_key="tmux:%8"
    ) == (t_8, "conv-8")

    # Third pane in same cwd with no cache must NOT receive pane %8's session!
    assert (
        adapter.resolve_session(
            shared_ws, cache_dir=cache_dir, brain_dir=brain_dir, session_key="tmux:%9"
        )
        is None
    )

    # Reusing pane %5 in a DIFFERENT workspace must NOT return shared_ws's session!
    other_ws = tmp_path / "other-ws"
    other_ws.mkdir()
    assert (
        adapter.resolve_session(
            other_ws, cache_dir=cache_dir, brain_dir=brain_dir, session_key="tmux:%5"
        )
        is None
    )


def test_default_cache_and_brain_dir_env_overrides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    xdg = tmp_path / "xdg-cache"
    monkeypatch.delenv("AI_INTEGRATION_CACHE_DIR", raising=False)
    monkeypatch.setenv("XDG_CACHE_HOME", str(xdg))
    assert default_cache_dir() == xdg / "emacs" / "ai-integrations"
    assert harness_cache_dir() == xdg / "emacs" / "ai-integrations" / "agy"

    override = tmp_path / "override-cache"
    monkeypatch.setenv("AI_INTEGRATION_CACHE_DIR", str(override))
    assert default_cache_dir() == override
    assert harness_cache_dir() == override / "agy"

    app_dir = tmp_path / "app-data"
    monkeypatch.setenv("ANTIGRAVITY_APP_DATA_DIR", str(app_dir))
    assert default_brain_dir() == app_dir / "brain"


def test_direct_env_conversation_id_takes_priority(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app_dir = tmp_path / "app-data"
    conv_id = "env-conv-999"
    t_env = (
        app_dir
        / "brain"
        / conv_id
        / ".system_generated"
        / "logs"
        / "transcript_full.jsonl"
    )
    _write_jsonl(t_env, [{"step_index": 1}])

    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("ANTIGRAVITY_CONVERSATION_ID", conv_id)
    monkeypatch.setenv("ANTIGRAVITY_APP_DATA_DIR", str(app_dir))

    adapter = AgyHarnessAdapter()
    resolved = adapter.resolve_session(
        ws, cache_dir=tmp_path / "empty-cache", brain_dir=None
    )
    assert resolved == (t_env, conv_id)


def test_subagent_transcript_skipped_in_favor_of_user_conversation(
    tmp_path: Path,
) -> None:
    ws = tmp_path / "proj"
    (ws / ".git").mkdir(parents=True)
    brain_dir = tmp_path / "brain"

    t_user = (
        brain_dir / "conv-user" / ".system_generated" / "logs" / "transcript_full.jsonl"
    )
    t_subagent = (
        brain_dir
        / "conv-subagent"
        / ".system_generated"
        / "logs"
        / "transcript_full.jsonl"
    )
    _write_jsonl(
        t_user,
        [
            {
                "step_index": 0,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "content": "fix bug",
            },
            {
                "step_index": 1,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "tool_calls": [
                    {"name": "read_file", "args": {"Path": str(ws / "app.py")}}
                ],
            },
        ],
    )
    _write_jsonl(
        t_subagent,
        [
            {
                "step_index": 0,
                "source": "SYSTEM_SDK",
                "type": "SYSTEM_MESSAGE",
                "content": "subagent bootstrap",
            },
            {
                "step_index": 1,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "tool_calls": [
                    {"name": "read_file", "args": {"Path": str(ws / "app.py")}}
                ],
            },
        ],
    )

    os.utime(t_user, (1000, 1000))
    os.utime(t_subagent, (2000, 2000))

    adapter = AgyHarnessAdapter()
    resolved = adapter.resolve_session(
        ws, cache_dir=tmp_path / "empty-cache", brain_dir=brain_dir
    )
    assert resolved == (t_user, "conv-user")


def test_nested_git_reference_clone_resolves_for_project_root_not_bare_parent(
    tmp_path: Path,
) -> None:
    bare_parent = tmp_path / "devel"
    ws = bare_parent / "main-repo"
    subrepo = ws / "references" / "subrepo"
    (ws / ".afw_project").mkdir(parents=True)
    (subrepo / ".git").mkdir(parents=True)

    brain_dir = tmp_path / "brain"
    t_conv = (
        brain_dir / "conv-sub" / ".system_generated" / "logs" / "transcript_full.jsonl"
    )
    _write_jsonl(
        t_conv,
        [
            {
                "step_index": 0,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "content": "inspect reference clone",
            },
            {
                "step_index": 1,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "tool_calls": [
                    {
                        "name": "read_file",
                        "args": {"Path": str(subrepo / "README.md")},
                    }
                ],
            },
        ],
    )

    adapter = AgyHarnessAdapter()
    # Pass 2 resolves because ws has a project marker (.afw_project).
    assert adapter.resolve_session(
        ws, cache_dir=tmp_path / "empty-cache", brain_dir=brain_dir
    ) == (t_conv, "conv-sub")

    # Bare parent directory without project markers must NOT steal child repo's session.
    assert (
        adapter.resolve_session(
            bare_parent, cache_dir=tmp_path / "empty-cache", brain_dir=brain_dir
        )
        is None
    )


def test_brain_dir_discovery_scans_compact_caches_paths_and_returns_full(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pathlib import Path as _Path
    from typing import Any as _Any

    ws = tmp_path / "main-repo"
    subrepo = ws / "references" / "subrepo"
    (ws / ".afw_project").mkdir(parents=True)
    (subrepo / ".git").mkdir(parents=True)

    brain_dir = tmp_path / "brain"
    logs_dir = brain_dir / "conv-opt" / ".system_generated" / "logs"
    compact = logs_dir / "transcript.jsonl"
    full = logs_dir / "transcript_full.jsonl"

    entries: list[dict[str, object]] = [
        {
            "step_index": 0,
            "source": "USER_EXPLICIT",
            "type": "USER_INPUT",
            "content": "inspect reference clone",
        },
        {
            "step_index": 1,
            "source": "MODEL",
            "type": "PLANNER_RESPONSE",
            "tool_calls": [
                {
                    "name": "read_file",
                    "args": {"Path": str(subrepo / "README.md")},
                }
            ],
        },
    ]
    _write_jsonl(compact, entries)
    _write_jsonl(full, entries)

    open_counts: dict[_Path, int] = {}
    orig_open = _Path.open

    def counting_open(self: _Path, *args: _Any, **kwargs: _Any) -> _Any:
        open_counts[self] = open_counts.get(self, 0) + 1
        return orig_open(self, *args, **kwargs)

    monkeypatch.setattr(_Path, "open", counting_open)

    adapter = AgyHarnessAdapter()
    resolved = adapter.resolve_session(
        ws, cache_dir=tmp_path / "empty-cache", brain_dir=brain_dir
    )
    assert resolved == (full, "conv-opt")
    assert open_counts.get(full, 0) == 0
    assert open_counts.get(compact, 0) == 2
