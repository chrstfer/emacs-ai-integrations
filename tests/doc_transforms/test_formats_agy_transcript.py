"""Unit tests for the pure zero-I/O formats/agy_transcript vertical slice."""

import ast
import json
import re
from dataclasses import FrozenInstanceError
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

import pytest
from agent_doc_transforms.formats import agy_transcript
from agent_doc_transforms.formats.agy_transcript import (
    DEFAULT_IGNORED_PREFIXES,
    MODEL_SOURCE,
    PLANNER_RESPONSE_TYPE,
    TOOL_CALL_PATH_KEYS,
    AgyTranscriptParseOptions,
    ToolCallPath,
    TranscriptAssistantMessage,
    TranscriptEntry,
    TranscriptParseResult,
    WorkspaceOwnershipScore,
    assistant_message_to_property_drawer,
    extract_conversation_id_from_path,
    extract_last_assistant_message_from_lines,
    extract_tool_call_paths,
    is_pure_subpath,
    is_user_conversation_transcript,
    is_visible_assistant_entry,
    parse_transcript,
    parse_transcript_lines,
    score_transcript_workspace_ownership,
    score_workspace_ownership,
)
from agent_doc_transforms.ir import PropertyDrawer

if TYPE_CHECKING:
    from collections.abc import Iterator


def _jsonl(records: list[object]) -> str:
    return "\n".join(json.dumps(item) for item in records)


def test_agy_transcript_zero_io_and_no_future_annotations() -> None:
    slice_dir = Path(agy_transcript.__file__).resolve().parent
    py_files = sorted(slice_dir.glob("*.py"))
    assert {p.name for p in py_files} == {"__init__.py", "parse.py", "schema.py"}

    forbidden_modules = {
        "__future__",
        "os",
        "io",
        "sqlite3",
        "subprocess",
        "tempfile",
        "shutil",
        "glob",
    }
    forbidden_attrs = {
        "open",
        "read_text",
        "write_text",
        "stat",
        "exists",
        "is_file",
        "is_dir",
        "resolve",
        "expanduser",
        "home",
        "cwd",
    }
    org_link_pattern = re.compile(r"\[" r"\[[^\]]+\]" r"\[[^\]]+\]" r"\]")

    for py_file in py_files:
        text = py_file.read_text(encoding="utf-8")
        assert not org_link_pattern.search(text), f"{py_file.name} has raw Org link"
        tree = ast.parse(text, filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    assert top not in forbidden_modules, (
                        f"{py_file.name} imports forbidden module {alias.name}"
                    )
                    assert alias.name != "pathlib", (
                        f"{py_file.name} imports pathlib directly"
                    )
            elif isinstance(node, ast.ImportFrom) and node.module:
                top = node.module.split(".")[0]
                assert top not in forbidden_modules, (
                    f"{py_file.name} imports from forbidden module {node.module}"
                )
                if node.module == "pathlib":
                    imported_names = {alias.name for alias in node.names}
                    assert imported_names <= {"PurePosixPath"}, (
                        f"{py_file.name} imports non-pure pathlib symbols: "
                        f"{imported_names}"
                    )
            elif (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "open"
            ):
                raise AssertionError(f"{py_file.name} calls open()")
            elif isinstance(node, ast.Attribute) and node.attr in forbidden_attrs:
                raise AssertionError(
                    f"{py_file.name} accesses forbidden I/O attribute .{node.attr}"
                )


def test_parse_transcript_skips_blank_malformed_and_non_dict_lines() -> None:
    empty_res = parse_transcript("")
    assert empty_res == TranscriptParseResult()

    raw = "\n".join(
        [
            "",
            "   ",
            "{not valid json",
            "[]",
            "42",
            '"just a string"',
            "null",
            json.dumps(
                {
                    "step_index": 1,
                    "source": MODEL_SOURCE,
                    "type": PLANNER_RESPONSE_TYPE,
                    "content": "Valid reply",
                }
            ),
        ]
    )
    res = parse_transcript(raw)
    assert res.total_lines == 8
    assert res.blank_lines == 2
    assert res.malformed_lines == 1
    assert res.non_dict_lines == 4
    assert res.parsed_entries == 1
    assert (
        res.total_lines
        == res.parsed_entries
        + res.blank_lines
        + res.malformed_lines
        + res.non_dict_lines
    )
    assert len(res.entries) == 1
    assert res.entries[0].line_number == 8
    assert res.last_assistant_message is not None
    assert res.last_assistant_message.content == "Valid reply"


def test_parse_transcript_extracts_latest_visible_assistant_message() -> None:
    records: list[object] = [
        {
            "step_index": 0,
            "source": "USER_EXPLICIT",
            "type": "USER_INPUT",
            "content": "hi",
        },
        {
            "step_index": 1,
            "source": MODEL_SOURCE,
            "type": PLANNER_RESPONSE_TYPE,
            "tool_calls": [{"name": "read_file", "args": {"Path": "/ws/a.py"}}],
        },
        {
            "step_index": 2,
            "source": MODEL_SOURCE,
            "type": "GENERIC",
            "content": "Internal thought not planner response",
        },
        {
            "step_index": 3,
            "source": MODEL_SOURCE,
            "type": PLANNER_RESPONSE_TYPE,
            "content": "   \n\t ",
        },
        {
            "step_index": 4,
            "source": MODEL_SOURCE,
            "type": PLANNER_RESPONSE_TYPE,
            "content": ["not", "a", "string"],
        },
        {
            "step_index": 5,
            "source": MODEL_SOURCE,
            "type": PLANNER_RESPONSE_TYPE,
            "status": "DONE",
            "created_at": "2026-11-24T06:00:00Z",
            "model": "gemini-4-neon-high",
            "input_tokens": 100,
            "cache_read_tokens": 200,
            "output_tokens": 50,
            "content": "First reply",
        },
        {
            "step_index": 6,
            "source": MODEL_SOURCE,
            "type": PLANNER_RESPONSE_TYPE,
            "status": "DONE",
            "created_at": "2026-11-24T06:10:00Z",
            "model": "gemini-4-neon-high",
            "input_tokens": 300,
            "cache_read_tokens": 400,
            "output_tokens": 80,
            "content": "  Latest **unstripped** reply\n",
        },
    ]
    text = _jsonl(records)
    opts = AgyTranscriptParseOptions(conversation_id="opt-conv")
    res = parse_transcript(text, opts)
    assert len(res.assistant_messages) == 2
    assert res.last_assistant_message is not None
    assert res.last_assistant_message.step_index == 6
    assert res.last_assistant_message.content == "  Latest **unstripped** reply\n"
    assert res.last_assistant_message.conversation_id == "opt-conv"
    assert res.last_assistant_message.input_tokens == 300
    assert res.last_assistant_message.cache_read_tokens == 400
    assert res.last_assistant_message.output_tokens == 80

    # Explicit keyword conversation_id overrides options.conversation_id.
    res_override = parse_transcript(text, opts, conversation_id="kw-conv")
    assert res_override.last_assistant_message is not None
    assert res_override.last_assistant_message.conversation_id == "kw-conv"

    assert is_visible_assistant_entry(
        {"source": MODEL_SOURCE, "type": PLANNER_RESPONSE_TYPE, "content": "ok"}
    )
    assert not is_visible_assistant_entry(
        {"source": MODEL_SOURCE, "type": PLANNER_RESPONSE_TYPE, "content": "   "}
    )


def test_parse_transcript_strict_int_and_opt_str_semantics() -> None:
    text = _jsonl(
        [
            {
                "step_index": True,
                "source": MODEL_SOURCE,
                "type": PLANNER_RESPONSE_TYPE,
                "model": "",
                "status": "DONE",
                "created_at": "",
                "input_tokens": False,
                "cache_read_tokens": 0,
                "output_tokens": "100",
                "content": "First",
            },
            {
                "step_index": 12.5,
                "source": MODEL_SOURCE,
                "type": PLANNER_RESPONSE_TYPE,
                "model": "m1",
                "input_tokens": 0,
                "cache_read_tokens": True,
                "output_tokens": 12.5,
                "content": "Second",
            },
        ]
    )
    res = parse_transcript(text)
    first, second = res.assistant_messages
    assert first.step_index is None
    assert first.model is None
    assert first.status == "DONE"
    assert first.created_at is None
    assert first.input_tokens is None
    assert first.cache_read_tokens == 0
    assert first.output_tokens is None

    assert second.step_index is None
    assert second.model == "m1"
    assert second.input_tokens == 0
    assert second.cache_read_tokens is None
    assert second.output_tokens is None


def test_parse_transcript_streaming_and_str_input_parity() -> None:
    text = _jsonl(
        [
            {
                "step_index": 1,
                "source": MODEL_SOURCE,
                "type": PLANNER_RESPONSE_TYPE,
                "tool_calls": [{"name": "read_file", "args": {"Path": "/ws/a.py"}}],
                "content": "Hello",
            },
            {
                "step_index": 2,
                "source": MODEL_SOURCE,
                "type": PLANNER_RESPONSE_TYPE,
                "content": "World",
            },
        ]
    )

    def line_gen() -> Iterator[str]:
        yield from text.splitlines()

    from_text = parse_transcript(text, conversation_id="conv-1")
    from_str_lines = parse_transcript_lines(text, conversation_id="conv-1")
    from_gen = parse_transcript_lines(line_gen(), conversation_id="conv-1")

    assert from_text == from_str_lines
    assert from_text == from_gen

    last_only = extract_last_assistant_message_from_lines(
        line_gen(), conversation_id="conv-1"
    )
    assert last_only == from_text.last_assistant_message

    no_paths = parse_transcript(
        text, AgyTranscriptParseOptions(extract_tool_paths=False)
    )
    assert no_paths.tool_call_paths == ()
    assert no_paths.entries[0].tool_call_paths == ()


def test_extract_tool_call_paths_all_keys_and_malformed_shapes() -> None:
    assert TOOL_CALL_PATH_KEYS == ("Path", "path", "file_path", "Cwd", "cwd")
    entry: dict[str, object] = {
        "step_index": 4,
        "tool_calls": [
            "not-a-dict",
            {"name": "bad_args", "args": "not-a-dict"},
            {
                "name": "read_file",
                "args": {
                    "Path": '  "/ws/proj/a.py"  ',
                    "path": "relative/ignored.py",
                    "file_path": "/ws/proj/b.py",
                    "Cwd": "/ws/proj",
                    "cwd": 123,
                },
            },
            {
                "name": "",
                "args": {
                    "cwd": "/ws/proj/sub",
                },
            },
        ],
    }
    extracted = extract_tool_call_paths(entry, line_number=9)
    assert extracted == (
        ToolCallPath(
            path="/ws/proj/a.py",
            arg_key="Path",
            tool_name="read_file",
            step_index=4,
            line_number=9,
        ),
        ToolCallPath(
            path="/ws/proj/b.py",
            arg_key="file_path",
            tool_name="read_file",
            step_index=4,
            line_number=9,
        ),
        ToolCallPath(
            path="/ws/proj",
            arg_key="Cwd",
            tool_name="read_file",
            step_index=4,
            line_number=9,
        ),
        ToolCallPath(
            path="/ws/proj/sub",
            arg_key="cwd",
            tool_name=None,
            step_index=4,
            line_number=9,
        ),
    )
    assert extract_tool_call_paths({"tool_calls": "not-a-list"}) == ()


def test_score_workspace_ownership_majority_and_exclusions() -> None:
    assert DEFAULT_IGNORED_PREFIXES == ("/tmp",)

    # 1/1 -> True
    s1 = score_workspace_ownership(["/ws/proj/src/app.py"], "/ws/proj")
    assert s1 == WorkspaceOwnershipScore(
        target_cwd="/ws/proj",
        matching_paths=1,
        total_paths=1,
        ignored_paths=0,
        owns_workspace=True,
    )

    # 1/2 (exactly 50%) -> True
    s_half = score_workspace_ownership(
        ["/ws/proj/a.py", "/ws/proj-other/b.py"], "/ws/proj"
    )
    assert s_half.matching_paths == 1
    assert s_half.total_paths == 2
    assert s_half.owns_workspace is True

    # 1/3 -> False; verifies /ws/proj-other does not collide with /ws/proj
    s_third = score_workspace_ownership(
        ["/ws/proj/a.py", "/ws/proj-other/b.py", "/ws/other/c.py"],
        "/ws/proj",
    )
    assert s_third.matching_paths == 1
    assert s_third.total_paths == 3
    assert s_third.owns_workspace is False

    # 0/0 -> False
    s_zero = score_workspace_ownership([], "/ws/proj")
    assert s_zero.owns_workspace is False

    # Lexical .. normalization and relative path ignoring
    s_norm = score_workspace_ownership(
        [
            "//ws/proj/sub/../main.py",
            "/ws/proj/sub/../../proj-other/leak.py",
            "relative/path.py",
        ],
        "/ws/proj/",
    )
    assert s_norm.matching_paths == 1
    assert s_norm.total_paths == 2
    assert s_norm.owns_workspace is True

    # .gemini and /tmp exclusions when target is outside them
    s_excl = score_workspace_ownership(
        [
            "/home/alice/.gemini/brain/123/note.md",
            "/tmp/scratch.txt",
            "/ws/proj/real.py",
        ],
        "/ws/proj",
        gemini_dir="/home/alice/.gemini",
    )
    assert s_excl == WorkspaceOwnershipScore(
        target_cwd="/ws/proj",
        matching_paths=1,
        total_paths=1,
        ignored_paths=2,
        owns_workspace=True,
    )

    # /tmp targets DO score /tmp paths rather than ignoring them (pytest tmp_path)
    s_tmp_target = score_workspace_ownership(
        ["/tmp/ws-a/README.org", "/tmp/ws-b/README.org"],
        "/tmp/ws-a",
    )
    assert s_tmp_target == WorkspaceOwnershipScore(
        target_cwd="/tmp/ws-a",
        matching_paths=1,
        total_paths=2,
        ignored_paths=0,
        owns_workspace=True,
    )

    # .gemini fallback via ".gemini" in path.parts when gemini_dir is None
    s_gemini_fallback = score_workspace_ownership(
        ["/var/home/.gemini/logs/a.json", "/ws/proj/a.py"],
        "/ws/proj",
    )
    assert s_gemini_fallback.ignored_paths == 1
    assert s_gemini_fallback.total_paths == 1
    assert s_gemini_fallback.owns_workspace is True

    # Custom is_in_workspace predicate (simulating nested .git exclusion)
    def deny_nested_repo(anc: PurePosixPath, desc: PurePosixPath) -> bool:
        return is_pure_subpath(anc, desc) and "nested-repo" not in desc.parts

    s_custom = score_workspace_ownership(
        ["/ws/proj/nested-repo/file.py"],
        "/ws/proj",
        is_in_workspace=deny_nested_repo,
    )
    assert s_custom.matching_paths == 0
    assert s_custom.total_paths == 1
    assert s_custom.owns_workspace is False

    # Transcript helper works on both TranscriptParseResult and Iterable[str]
    jsonl_lines = [
        json.dumps(
            {
                "source": MODEL_SOURCE,
                "type": PLANNER_RESPONSE_TYPE,
                "tool_calls": [
                    {"name": "read_file", "args": {"Path": "/ws/proj/a.py"}}
                ],
            }
        )
    ]
    parsed = parse_transcript_lines(jsonl_lines)
    assert score_transcript_workspace_ownership(parsed, "/ws/proj").owns_workspace
    assert score_transcript_workspace_ownership(jsonl_lines, "/ws/proj").owns_workspace

    with pytest.raises(ValueError, match="absolute POSIX path"):
        score_workspace_ownership(["/ws/proj/a.py"], "relative/cwd")


def test_extract_conversation_id_from_path() -> None:
    conv = "11111111-2222-3333-4444-555555555555"
    p = (
        f"/home/user/.gemini/antigravity-cli/brain/{conv}"
        "/.system_generated/logs/transcript.jsonl"
    )
    assert extract_conversation_id_from_path(p) == conv
    assert extract_conversation_id_from_path(PurePosixPath(p)) == conv
    assert (
        extract_conversation_id_from_path("/tmp/no-brain-segment/transcript.jsonl")
        is None
    )
    assert extract_conversation_id_from_path("/tmp/brain") is None


def test_assistant_message_to_property_drawer() -> None:
    msg = TranscriptAssistantMessage(
        content="Reply\nwith body",
        conversation_id="conv-123",
        step_index=0,
        model="gemini-4-neon-high",
        created_at="2026-11-24T06:10:00Z",
        status="DONE",
        input_tokens=0,
        cache_read_tokens=None,
        output_tokens=42,
    )
    drawer = assistant_message_to_property_drawer(
        msg,
        turn_id="turn-1",
        session_id="sess-1",
        parent_turn_id="turn-0",
        turn_seq=1,
        transcript_path="/home/user/brain/conv-123/transcript.jsonl\n",
    )
    assert isinstance(drawer, PropertyDrawer)
    assert drawer.get("turn_id") == "turn-1"
    assert drawer.get("SESSION_ID") == "sess-1"
    assert drawer.get("PARENT_TURN_ID") == "turn-0"
    assert drawer.get("TURN_SEQ") == "1"
    assert drawer.get("CONVERSATION_ID") == "conv-123"
    assert drawer.get("STEP_INDEX") == "0"
    assert drawer.get("MODEL") == "gemini-4-neon-high"
    assert drawer.get("CREATED_AT") == "2026-11-24T06:10:00Z"
    assert drawer.get("STATUS") == "DONE"
    assert drawer.get("INPUT_TOKENS") == "0"
    assert drawer.get("CACHE_READ_TOKENS") is None
    assert drawer.get("OUTPUT_TOKENS") == "42"
    assert (
        drawer.get("TRANSCRIPT_PATH") == "/home/user/brain/conv-123/transcript.jsonl "
    )

    unavailable = assistant_message_to_property_drawer(
        None, turn_id="turn-2", session_id="sess-1", turn_seq=2
    )
    assert unavailable.as_dict() == {
        "TURN_ID": "turn-2",
        "SESSION_ID": "sess-1",
        "TURN_SEQ": "2",
        "STATUS": "unavailable",
    }


def test_schema_dataclasses_are_frozen_and_slotted() -> None:
    opts = AgyTranscriptParseOptions()
    tcp = ToolCallPath(path="/ws/a.py", arg_key="Path")
    msg = TranscriptAssistantMessage(content="hi")
    entry = TranscriptEntry(line_number=1)
    score = WorkspaceOwnershipScore(
        target_cwd="/ws",
        matching_paths=1,
        total_paths=1,
        ignored_paths=0,
        owns_workspace=True,
    )
    res = TranscriptParseResult()

    with pytest.raises(FrozenInstanceError):
        opts.extract_tool_paths = False  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        tcp.path = "/other"  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        msg.content = "bye"  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        entry.line_number = 2  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        score.owns_workspace = False  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        res.total_lines = 5  # type: ignore[misc]

    for instance in (opts, tcp, msg, entry, score, res):
        assert not hasattr(instance, "__dict__")
        with pytest.raises(AttributeError):
            object.__setattr__(instance, "unexpected_attr", 123)


def test_is_user_conversation_transcript() -> None:
    assert is_user_conversation_transcript(
        [
            json.dumps(
                {
                    "step_index": 0,
                    "source": "USER_EXPLICIT",
                    "type": "USER_INPUT",
                    "content": "hello",
                }
            ),
            json.dumps(
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE"}
            ),
        ]
    )
    assert is_user_conversation_transcript([json.dumps({"source": "USER"})])
    assert is_user_conversation_transcript([json.dumps({"type": "USER_INPUT"})])

    # Blank, malformed, and non-dict lines before user input are skipped.
    assert is_user_conversation_transcript(
        [
            "",
            "{bad-json",
            "[]",
            json.dumps({"source": "USER_EXPLICIT", "type": "USER_INPUT"}),
        ]
    )

    # Subagent transcripts starting with SYSTEM/SYSTEM_SDK/SYSTEM_MESSAGE return False.
    assert not is_user_conversation_transcript(
        [
            json.dumps(
                {
                    "step_index": 0,
                    "source": "SYSTEM_SDK",
                    "type": "SYSTEM_MESSAGE",
                    "content": "subagent prompt",
                }
            ),
            json.dumps({"step_index": 1, "source": "USER_EXPLICIT"}),
        ]
    )
    assert not is_user_conversation_transcript([json.dumps({"source": "SYSTEM"})])
    assert not is_user_conversation_transcript(
        [json.dumps({"type": "SYSTEM_MESSAGE"})]
    )

    # Empty, non-dict, or >5 non-user dict lines return False.
    assert not is_user_conversation_transcript([])
    assert not is_user_conversation_transcript(["", "123", "{bad"])
    assert not is_user_conversation_transcript(
        [json.dumps({"source": "MODEL", "type": "PLANNER_RESPONSE"})]
    )
    assert not is_user_conversation_transcript(
        [
            *[json.dumps({"source": "MODEL", "step_index": idx}) for idx in range(5)],
            json.dumps({"source": "USER_EXPLICIT", "type": "USER_INPUT"}),
        ]
    )


def test_parse_transcript_prunes_mid_conversation_rewind_branch() -> None:
    text = _jsonl(
        [
            {
                "step_index": 760,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "content": "initial",
            },
            {
                "step_index": 765,
                "source": MODEL_SOURCE,
                "type": PLANNER_RESPONSE_TYPE,
                "content": "keep before",
            },
            {
                "step_index": 766,
                "source": MODEL_SOURCE,
                "type": PLANNER_RESPONSE_TYPE,
                "tool_calls": [
                    {"name": "read_file", "args": {"Path": "/ws/abandoned.py"}}
                ],
                "content": "abandoned 766",
            },
            {
                "step_index": 772,
                "source": MODEL_SOURCE,
                "type": PLANNER_RESPONSE_TYPE,
                "content": "abandoned 772",
            },
            {
                "step_index": 766,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "content": "rewound prompt",
            },
            {
                "step_index": 767,
                "source": MODEL_SOURCE,
                "type": PLANNER_RESPONSE_TYPE,
                "content": "resumed 767",
            },
        ]
    )

    res = parse_transcript(text, conversation_id="conv-rewind")
    assert [e.step_index for e in res.entries] == [760, 765, 766, 767]
    assert [e.step_index for e in res.pruned_entries] == [766, 772]
    assert [m.content for m in res.assistant_messages] == [
        "keep before",
        "resumed 767",
    ]
    assert res.tool_call_paths == ()
    assert res.last_assistant_message is not None
    assert res.last_assistant_message.step_index == 767
    assert res.last_assistant_message.content == "resumed 767"

    fast = extract_last_assistant_message_from_lines(
        text.splitlines(), conversation_id="conv-rewind"
    )
    assert fast == res.last_assistant_message


def test_parse_transcript_prunes_repeated_step_rewind_and_preserves_none_steps() -> (
    None
):
    text = _jsonl(
        [
            {
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "content": "no step",
            },
            {
                "step_index": 1299,
                "source": MODEL_SOURCE,
                "type": PLANNER_RESPONSE_TYPE,
                "content": "before",
            },
            {
                "step_index": 1300,
                "source": MODEL_SOURCE,
                "type": PLANNER_RESPONSE_TYPE,
                "content": "abandoned leaf 1300",
            },
            {
                "step_index": 1300,
                "source": MODEL_SOURCE,
                "type": PLANNER_RESPONSE_TYPE,
                "content": "resumed leaf 1300",
            },
        ]
    )

    res = parse_transcript(text, conversation_id="conv-leaf")
    assert [e.step_index for e in res.entries] == [None, 1299, 1300]
    assert [e.step_index for e in res.pruned_entries] == [1300]
    assert [m.content for m in res.assistant_messages] == [
        "before",
        "resumed leaf 1300",
    ]
    assert res.last_assistant_message is not None
    assert res.last_assistant_message.content == "resumed leaf 1300"

    fast = extract_last_assistant_message_from_lines(
        text.splitlines(), conversation_id="conv-leaf"
    )
    assert fast == res.last_assistant_message


def test_extract_last_assistant_message_fast_path_parity() -> None:
    lines = [
        "",
        "{malformed",
        "[]",
        json.dumps({"step_index": 10, "source": "USER_EXPLICIT", "type": "USER_INPUT"}),
        json.dumps(
            {
                "step_index": 11,
                "source": MODEL_SOURCE,
                "type": PLANNER_RESPONSE_TYPE,
                "content": "reply 11",
            }
        ),
        json.dumps(
            {
                "step_index": 15,
                "source": MODEL_SOURCE,
                "type": PLANNER_RESPONSE_TYPE,
                "content": "abandoned 15",
            }
        ),
        json.dumps({"step_index": 12, "source": "USER_EXPLICIT", "type": "USER_INPUT"}),
        json.dumps(
            {
                "step_index": True,
                "source": MODEL_SOURCE,
                "type": PLANNER_RESPONSE_TYPE,
                "content": "bool step",
            }
        ),
    ]
    opts = AgyTranscriptParseOptions(
        conversation_id="conv-parity", extract_tool_paths=False
    )
    expected = parse_transcript_lines(lines, opts).last_assistant_message
    actual = extract_last_assistant_message_from_lines(
        lines, conversation_id="conv-parity"
    )
    assert actual == expected
    assert actual is not None
    assert actual.content == "bool step"
