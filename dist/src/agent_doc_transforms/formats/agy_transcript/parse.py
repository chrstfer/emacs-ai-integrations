# [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/agent-doc-transforms.org::agy-tr-parse][agy-tr-parse]]
"""Pure zero-I/O JSONL parser and metadata extractor for Antigravity transcripts."""

import json
import posixpath
import re
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

from agent_doc_transforms.formats.agy_transcript.schema import (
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
)
from agent_doc_transforms.ir import NodeProperty, PropertyDrawer

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

_STEP_INDEX_RE = re.compile(r'"step_index"\s*:\s*(\d+)')


def _opt_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    return value if isinstance(value, int) else None


def _opt_str(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _normalize_posix_path(raw_path: str) -> PurePosixPath | None:
    cleaned = raw_path.strip().strip('"').strip()
    if not cleaned.startswith("/"):
        return None
    collapsed = "/" + cleaned.lstrip("/")
    return PurePosixPath(posixpath.normpath(collapsed))


def _sanitize_property_value(value: str | int) -> str:
    return str(value).replace("\r", " ").replace("\n", " ")


def is_visible_assistant_entry(entry: Mapping[str, object]) -> bool:
    """Return True if entry represents a visible MODEL PLANNER_RESPONSE reply."""
    content = entry.get("content")
    return (
        entry.get("source") == MODEL_SOURCE
        and entry.get("type") == PLANNER_RESPONSE_TYPE
        and isinstance(content, str)
        and bool(content.strip())
    )


def is_user_conversation_transcript(lines: Iterable[str]) -> bool:
    """Return True if transcript head has a user entry before any system bootstrap."""
    line_iter = lines.splitlines() if isinstance(lines, str) else lines
    inspected = 0
    for raw_line in line_iter:
        stripped = raw_line.strip()
        if not stripped:
            continue
        try:
            raw_obj = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if not isinstance(raw_obj, dict):
            continue
        inspected += 1
        source = raw_obj.get("source")
        entry_type = raw_obj.get("type")
        if source in {"SYSTEM", "SYSTEM_SDK"} or entry_type == "SYSTEM_MESSAGE":
            return False
        if source in {"USER", "USER_EXPLICIT"} or entry_type == "USER_INPUT":
            return True
        if inspected >= 5:
            break
    return False


def extract_tool_call_paths(
    entry: Mapping[str, object],
    *,
    line_number: int | None = None,
) -> tuple[ToolCallPath, ...]:
    """Extract absolute POSIX path arguments from entry tool_calls."""
    tool_calls = entry.get("tool_calls")
    if not isinstance(tool_calls, list):
        return ()

    step_index = _opt_int(entry.get("step_index"))
    paths: list[ToolCallPath] = []
    for call in tool_calls:
        if not isinstance(call, dict):
            continue
        args = call.get("args")
        if not isinstance(args, dict):
            continue
        tool_name = _opt_str(call.get("name"))
        for key in TOOL_CALL_PATH_KEYS:
            val = args.get(key)
            if isinstance(val, str):
                cleaned = val.strip().strip('"').strip()
                if cleaned.startswith("/"):
                    paths.append(
                        ToolCallPath(
                            path=cleaned,
                            arg_key=key,
                            tool_name=tool_name,
                            step_index=step_index,
                            line_number=line_number,
                        )
                    )
    return tuple(paths)


def parse_transcript_lines(
    lines: Iterable[str],
    options: AgyTranscriptParseOptions | None = None,
    *,
    conversation_id: str | None = None,
) -> TranscriptParseResult:
    """Parse an iterable of JSONL transcript lines into structured records."""
    opts = options or AgyTranscriptParseOptions()
    effective_conv_id = (
        conversation_id if conversation_id is not None else opts.conversation_id
    )
    line_iter = lines.splitlines() if isinstance(lines, str) else lines

    entries: list[TranscriptEntry] = []
    pruned_entries: list[TranscriptEntry] = []
    assistant_messages: list[TranscriptAssistantMessage] = []
    max_seen_step: int | None = None
    total_lines = 0
    parsed_entries = 0
    blank_lines = 0
    malformed_lines = 0
    non_dict_lines = 0

    for line_number, raw_line in enumerate(line_iter, start=1):
        total_lines += 1
        stripped = raw_line.strip()
        if not stripped:
            blank_lines += 1
            continue
        try:
            raw_obj = json.loads(stripped)
        except json.JSONDecodeError:
            malformed_lines += 1
            continue
        if not isinstance(raw_obj, dict):
            non_dict_lines += 1
            continue

        parsed_entries += 1
        source = _opt_str(raw_obj.get("source"))
        entry_type = _opt_str(raw_obj.get("type"))
        step_index = _opt_int(raw_obj.get("step_index"))
        model = _opt_str(raw_obj.get("model"))
        created_at = _opt_str(raw_obj.get("created_at"))
        status = _opt_str(raw_obj.get("status"))
        content = _opt_str(raw_obj.get("content"))
        input_tokens = _opt_int(raw_obj.get("input_tokens"))
        cache_read_tokens = _opt_int(raw_obj.get("cache_read_tokens"))
        output_tokens = _opt_int(raw_obj.get("output_tokens"))
        tool_paths = (
            extract_tool_call_paths(raw_obj, line_number=line_number)
            if opts.extract_tool_paths
            else ()
        )
        visible = is_visible_assistant_entry(raw_obj)

        if step_index is not None:
            if max_seen_step is not None and step_index <= max_seen_step:
                kept_entries: list[TranscriptEntry] = []
                for prior in entries:
                    if prior.step_index is not None and prior.step_index >= step_index:
                        pruned_entries.append(prior)
                    else:
                        kept_entries.append(prior)
                entries = kept_entries
                assistant_messages = [
                    msg
                    for msg in assistant_messages
                    if msg.step_index is None or msg.step_index < step_index
                ]
            max_seen_step = step_index

        entries.append(
            TranscriptEntry(
                line_number=line_number,
                source=source,
                entry_type=entry_type,
                step_index=step_index,
                model=model,
                created_at=created_at,
                status=status,
                content=content,
                input_tokens=input_tokens,
                cache_read_tokens=cache_read_tokens,
                output_tokens=output_tokens,
                tool_call_paths=tool_paths,
                is_visible_assistant=visible,
            )
        )
        if visible:
            assistant_messages.append(
                TranscriptAssistantMessage(
                    content=str(raw_obj["content"]),
                    conversation_id=effective_conv_id,
                    step_index=step_index,
                    model=model,
                    created_at=created_at,
                    status=status,
                    input_tokens=input_tokens,
                    cache_read_tokens=cache_read_tokens,
                    output_tokens=output_tokens,
                )
            )

    all_tool_paths = (
        tuple(tp for entry in entries for tp in entry.tool_call_paths)
        if opts.extract_tool_paths
        else ()
    )
    last_message = assistant_messages[-1] if assistant_messages else None
    return TranscriptParseResult(
        entries=tuple(entries),
        assistant_messages=tuple(assistant_messages),
        last_assistant_message=last_message,
        tool_call_paths=all_tool_paths,
        total_lines=total_lines,
        parsed_entries=parsed_entries,
        blank_lines=blank_lines,
        malformed_lines=malformed_lines,
        non_dict_lines=non_dict_lines,
        pruned_entries=tuple(pruned_entries),
    )


def parse_transcript(
    text: str,
    options: AgyTranscriptParseOptions | None = None,
    *,
    conversation_id: str | None = None,
) -> TranscriptParseResult:
    """Parse raw JSONL transcript text into structured records."""
    return parse_transcript_lines(
        text.splitlines(), options, conversation_id=conversation_id
    )


def extract_last_assistant_message_from_lines(
    lines: Iterable[str],
    *,
    conversation_id: str | None = None,
) -> TranscriptAssistantMessage | None:
    """Return the latest visible MODEL PLANNER_RESPONSE message from JSONL lines."""
    line_iter = lines.splitlines() if isinstance(lines, str) else lines
    assistant_messages: list[TranscriptAssistantMessage] = []
    max_seen_step: int | None = None

    for raw_line in line_iter:
        stripped = raw_line.strip()
        if not stripped:
            continue
        if PLANNER_RESPONSE_TYPE not in stripped:
            match = _STEP_INDEX_RE.search(stripped)
            if match is not None:
                regressed_step = int(match.group(1))
                if max_seen_step is not None and regressed_step <= max_seen_step:
                    assistant_messages = [
                        msg
                        for msg in assistant_messages
                        if msg.step_index is None or msg.step_index < regressed_step
                    ]
                max_seen_step = regressed_step
            continue

        try:
            raw_obj = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if not isinstance(raw_obj, dict):
            continue

        step_index = _opt_int(raw_obj.get("step_index"))
        if step_index is not None:
            if max_seen_step is not None and step_index <= max_seen_step:
                assistant_messages = [
                    msg
                    for msg in assistant_messages
                    if msg.step_index is None or msg.step_index < step_index
                ]
            max_seen_step = step_index

        if is_visible_assistant_entry(raw_obj):
            assistant_messages.append(
                TranscriptAssistantMessage(
                    content=str(raw_obj["content"]),
                    conversation_id=conversation_id,
                    step_index=step_index,
                    model=_opt_str(raw_obj.get("model")),
                    created_at=_opt_str(raw_obj.get("created_at")),
                    status=_opt_str(raw_obj.get("status")),
                    input_tokens=_opt_int(raw_obj.get("input_tokens")),
                    cache_read_tokens=_opt_int(raw_obj.get("cache_read_tokens")),
                    output_tokens=_opt_int(raw_obj.get("output_tokens")),
                )
            )

    return assistant_messages[-1] if assistant_messages else None


def extract_conversation_id_from_path(
    transcript_path: str | PurePosixPath,
) -> str | None:
    """Infer conversation UUID from .../brain/<id>/.system_generated/logs/..."""
    parts = PurePosixPath(str(transcript_path)).parts
    for idx, part in enumerate(parts):
        if part == "brain" and idx + 1 < len(parts):
            conv_id = parts[idx + 1]
            return conv_id if conv_id else None
    return None


def is_pure_subpath(ancestor: PurePosixPath, descendant: PurePosixPath) -> bool:
    """Return True if descendant equals or is lexically inside ancestor."""
    return descendant == ancestor or descendant.is_relative_to(ancestor)


def score_workspace_ownership(
    tool_call_paths: Iterable[ToolCallPath | str],
    target_cwd: str | PurePosixPath,
    *,
    gemini_dir: str | PurePosixPath | None = None,
    ignored_prefixes: tuple[str, ...] = DEFAULT_IGNORED_PREFIXES,
    is_in_workspace: Callable[[PurePosixPath, PurePosixPath], bool] | None = None,
) -> WorkspaceOwnershipScore:
    """Score whether tool-call paths belong primarily to target_cwd."""
    target_norm = _normalize_posix_path(str(target_cwd))
    if target_norm is None:
        msg = f"target_cwd must be an absolute POSIX path: {target_cwd!r}"
        raise ValueError(msg)

    gemini_norm = (
        _normalize_posix_path(str(gemini_dir)) if gemini_dir is not None else None
    )
    ignored_norms = tuple(
        norm
        for raw in ignored_prefixes
        if (norm := _normalize_posix_path(raw)) is not None
    )

    target_in_gemini = (
        is_pure_subpath(gemini_norm, target_norm)
        if gemini_norm is not None
        else ".gemini" in target_norm.parts
    )
    matcher = is_in_workspace if is_in_workspace is not None else is_pure_subpath

    matching_paths = 0
    total_paths = 0
    ignored_paths = 0

    for item in tool_call_paths:
        raw_str = item.path if isinstance(item, ToolCallPath) else item
        cand_norm = _normalize_posix_path(raw_str)
        if cand_norm is None:
            continue

        cand_in_gemini = (
            is_pure_subpath(gemini_norm, cand_norm)
            if gemini_norm is not None
            else ".gemini" in cand_norm.parts
        )
        if cand_in_gemini and not target_in_gemini:
            ignored_paths += 1
            continue

        if any(
            is_pure_subpath(prefix, cand_norm)
            and not is_pure_subpath(prefix, target_norm)
            for prefix in ignored_norms
        ):
            ignored_paths += 1
            continue

        total_paths += 1
        if matcher(target_norm, cand_norm):
            matching_paths += 1

    owns_workspace = matching_paths > 0 and matching_paths * 2 >= total_paths
    return WorkspaceOwnershipScore(
        target_cwd=str(target_norm),
        matching_paths=matching_paths,
        total_paths=total_paths,
        ignored_paths=ignored_paths,
        owns_workspace=owns_workspace,
    )


def score_transcript_workspace_ownership(
    source: TranscriptParseResult | Iterable[str],
    target_cwd: str | PurePosixPath,
    *,
    gemini_dir: str | PurePosixPath | None = None,
    ignored_prefixes: tuple[str, ...] = DEFAULT_IGNORED_PREFIXES,
    is_in_workspace: Callable[[PurePosixPath, PurePosixPath], bool] | None = None,
) -> WorkspaceOwnershipScore:
    """Score workspace ownership from a parsed transcript or raw JSONL lines."""
    if isinstance(source, TranscriptParseResult):
        paths: tuple[ToolCallPath, ...] = source.tool_call_paths
    else:
        paths = parse_transcript_lines(source).tool_call_paths
    return score_workspace_ownership(
        paths,
        target_cwd,
        gemini_dir=gemini_dir,
        ignored_prefixes=ignored_prefixes,
        is_in_workspace=is_in_workspace,
    )


def assistant_message_to_property_drawer(
    message: TranscriptAssistantMessage | None,
    *,
    turn_id: str | None = None,
    session_id: str | None = None,
    parent_turn_id: str | None = None,
    turn_seq: int | None = None,
    transcript_path: str | None = None,
) -> PropertyDrawer:
    """Convert assistant message metadata and lineage into an IR PropertyDrawer."""
    props: list[NodeProperty] = []
    lineage_fields: tuple[tuple[str, str | int | None], ...] = (
        ("TURN_ID", turn_id),
        ("SESSION_ID", session_id),
        ("PARENT_TURN_ID", parent_turn_id),
        ("TURN_SEQ", turn_seq),
    )
    for key, val in lineage_fields:
        if val is not None:
            props.append(NodeProperty(key, _sanitize_property_value(val)))

    if message is None:
        props.append(NodeProperty("STATUS", "unavailable"))
        return PropertyDrawer(properties=tuple(props))

    message_fields: tuple[tuple[str, str | int | None], ...] = (
        ("CONVERSATION_ID", message.conversation_id),
        ("STEP_INDEX", message.step_index),
        ("MODEL", message.model),
        ("CREATED_AT", message.created_at),
        ("STATUS", message.status),
        ("INPUT_TOKENS", message.input_tokens),
        ("CACHE_READ_TOKENS", message.cache_read_tokens),
        ("OUTPUT_TOKENS", message.output_tokens),
        ("TRANSCRIPT_PATH", transcript_path),
    )
    for key, val in message_fields:
        if val is not None:
            props.append(NodeProperty(key, _sanitize_property_value(val)))

    return PropertyDrawer(properties=tuple(props))


__all__ = [
    "assistant_message_to_property_drawer",
    "extract_conversation_id_from_path",
    "extract_last_assistant_message_from_lines",
    "extract_tool_call_paths",
    "is_pure_subpath",
    "is_user_conversation_transcript",
    "is_visible_assistant_entry",
    "parse_transcript",
    "parse_transcript_lines",
    "score_transcript_workspace_ownership",
    "score_workspace_ownership",
]
# agy-tr-parse ends here
