# [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/agent-doc-transforms.org::harnesses-agy-brain][harnesses-agy-brain]]
"""Read-only Antigravity brain, transcript, Turn Trace, and SQLite turn explorer."""

import json
import re
import sqlite3
from dataclasses import asdict, dataclass, field, is_dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from agent_doc_transforms.formats.agy_transcript import (
    MODEL_SOURCE,
    is_user_conversation_transcript,
    is_visible_assistant_entry,
    parse_transcript_lines,
)
from agent_doc_transforms.harnesses.agy import default_brain_dir
from agent_doc_transforms.storage.paths import default_turns_db_path

if TYPE_CHECKING:
    from collections.abc import Sequence

_CONVERSATION_ID_RE = re.compile(
    r'"?conversationId"?\s*[:=]\s*"?([A-Za-z0-9._-]+)"?'
)
_TOP_HEADING_RE = re.compile(r"^\*[ \t]+(.*)$")
_TIMESTAMP_MATCH_WINDOW_SECONDS = 600.0


@dataclass(frozen=True, slots=True)
class ToolCallTrace:
    """Single model tool call paired with its following MODEL GENERIC output."""

    name: str
    args: dict[str, Any] = field(default_factory=dict)
    output: str | None = None
    step_index: int | None = None
    output_step_index: int | None = None
    status: str | None = None
    created_at: str | None = None


@dataclass(frozen=True, slots=True)
class McpCallTrace:
    """Structured MCP tool invocation extracted from ``call_mcp_tool``."""

    server_name: str
    tool_name: str
    arguments: dict[str, Any] | list[Any] | str | None = None
    raw_arguments: str | None = None
    output: str | None = None
    step_index: int | None = None
    created_at: str | None = None


@dataclass(frozen=True, slots=True)
class TurnTrace:
    """Inter-turn reasoning, tool calls, and MCP invocations for one turn."""

    thinking: tuple[str, ...] = ()
    tool_calls: tuple[ToolCallTrace, ...] = ()
    mcp_calls: tuple[McpCallTrace, ...] = ()


@dataclass(frozen=True, slots=True)
class ConversationTurn:
    """One user-to-assistant turn joined with ``turns.sqlite3`` metadata."""

    turn_index: int
    user_step_index: int | None = None
    assistant_step_index: int | None = None
    user_created_at: str | None = None
    assistant_created_at: str | None = None
    user_input: str = ""
    sent_response: str = ""
    assistant_response: str = ""
    model: str | None = None
    input_tokens: int = 0
    cache_read_tokens: int = 0
    output_tokens: int = 0
    turn_id: str | None = None
    turn_status: str | None = None
    turn_file_path: str | None = None
    trace: TurnTrace = field(default_factory=TurnTrace)


@dataclass(frozen=True, slots=True)
class ConversationSummary:
    """Summary metadata for a single Antigravity brain conversation."""

    conversation_id: str
    transcript_path: str
    is_subagent: bool = False
    parent_conversation_id: str | None = None
    subagent_role: str | None = None
    subagent_type: str | None = None
    title: str = ""
    created_at: str | None = None
    updated_at: str | None = None
    model: str | None = None
    turn_count: int = 0
    active_entries: int = 0
    pruned_entries: int = 0
    input_tokens: int = 0
    cache_read_tokens: int = 0
    output_tokens: int = 0
    artifacts: tuple[str, ...] = ()
    subagent_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ConversationDetail:
    """Full conversation summary and ordered turns with Turn Traces."""

    summary: ConversationSummary
    turns: tuple[ConversationTurn, ...] = ()


@dataclass(frozen=True, slots=True)
class SubagentNode:
    """Tree node representing a parent conversation and its spawned subagents."""

    conversation_id: str
    parent_conversation_id: str | None = None
    role: str | None = None
    type_name: str | None = None
    model: str | None = None
    turn_count: int = 0
    pruned_entries: int = 0
    input_tokens: int = 0
    cache_read_tokens: int = 0
    output_tokens: int = 0
    children: tuple[SubagentNode, ...] = ()


@dataclass(frozen=True, slots=True)
class _DbTurnRow:
    turn_id: str
    status: str
    file_path: str
    input_preview: str
    created_at: str
    updated_at: str
    committed_at: str | None


@dataclass(frozen=True, slots=True)
class _SubagentLink:
    parent_id: str
    child_id: str
    role: str | None = None
    type_name: str | None = None


@dataclass(frozen=True, slots=True)
class _ParsedConversation:
    summary: ConversationSummary
    turns: tuple[ConversationTurn, ...]
    subagent_links: tuple[_SubagentLink, ...]


def to_dict(value: Any) -> Any:
    """Convert dataclasses, tuples, and Paths into JSON-serializable structures."""
    if is_dataclass(value) and not isinstance(value, type):
        return {k: to_dict(v) for k, v in asdict(value).items()}
    if isinstance(value, dict):
        return {str(k): to_dict(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_dict(item) for item in value]
    if isinstance(value, Path):
        return value.as_posix()
    return value


def _org_link(target: str, label: str) -> str:
    return "[" + "[" + target + "][" + label + "]" + "]"


def _opt_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    return value if isinstance(value, int) else None


def _opt_str(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _parse_iso_epoch(value: str | None) -> float | None:
    if not value:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(cleaned).timestamp()
    except ValueError:
        return None


def _resolve_transcript_path(conv_dir: Path) -> Path | None:
    logs_dir = conv_dir / ".system_generated" / "logs"
    for name in ("transcript_full.jsonl", "transcript.jsonl"):
        candidate = logs_dir / name
        if candidate.is_file():
            return candidate
    return None


def _discover_artifacts(conv_dir: Path) -> tuple[str, ...]:
    artifacts: list[str] = []
    if not conv_dir.is_dir():
        return ()
    for path in conv_dir.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(conv_dir)
        if ".system_generated" in rel.parts:
            continue
        if path.suffix.lower() in {".md", ".org"}:
            artifacts.append(rel.as_posix())
    artifacts.sort()
    return tuple(artifacts)


def _read_turn_file_input(file_path_str: str) -> str | None:
    path = Path(file_path_str)
    if not path.is_file():
        return None
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None

    in_input = False
    lines: list[str] = []
    for raw_line in text.splitlines():
        if in_input:
            if _TOP_HEADING_RE.match(raw_line):
                break
            lines.append(raw_line)
            continue
        heading_match = _TOP_HEADING_RE.match(raw_line)
        if heading_match and heading_match.group(1).strip() == "Input":
            in_input = True
    extracted = "\n".join(lines).strip()
    return extracted if extracted else None


def _load_db_turns_readonly(
    session_id: str,
    *,
    cache_dir: Path | None = None,
) -> list[_DbTurnRow]:
    db_path = default_turns_db_path(cache_dir)
    if not db_path.is_file():
        return []
    uri = f"file:{db_path.resolve()}?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=3.0)
    except sqlite3.Error:
        return []
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            """
            SELECT turn_id, status, file_path, input_preview,
                   created_at, updated_at, committed_at
            FROM turns
            WHERE session_id = ?
            ORDER BY turn_seq ASC, created_at ASC
            """,
            (session_id,),
        ).fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()

    return [
        _DbTurnRow(
            turn_id=str(row["turn_id"]),
            status=str(row["status"]),
            file_path=str(row["file_path"]),
            input_preview=str(row["input_preview"] or ""),
            created_at=str(row["created_at"] or ""),
            updated_at=str(row["updated_at"] or ""),
            committed_at=(
                str(row["committed_at"]) if row["committed_at"] is not None else None
            ),
        )
        for row in rows
    ]


def _match_db_turn(
    user_created_at: str | None,
    db_rows: list[_DbTurnRow],
    used_indices: set[int],
) -> _DbTurnRow | None:
    if not db_rows:
        return None
    user_epoch = _parse_iso_epoch(user_created_at)
    if user_epoch is None:
        return None

    best_idx: int | None = None
    best_delta: float | None = None
    for idx, row in enumerate(db_rows):
        if idx in used_indices:
            continue
        db_epoch = _parse_iso_epoch(
            row.committed_at or row.updated_at or row.created_at
        )
        if db_epoch is None:
            continue
        delta = abs(db_epoch - user_epoch)
        if delta <= _TIMESTAMP_MATCH_WINDOW_SECONDS and (
            best_delta is None or delta < best_delta
        ):
            best_delta = delta
            best_idx = idx

    if best_idx is None:
        return None
    used_indices.add(best_idx)
    return db_rows[best_idx]


def _parse_mcp_call(
    args: dict[str, Any],
    *,
    step_index: int | None,
    created_at: str | None,
) -> McpCallTrace:
    server_name = str(args.get("ServerName") or args.get("server_name") or "")
    tool_name = str(args.get("ToolName") or args.get("tool_name") or "")
    raw_val = args.get("Arguments") if "Arguments" in args else args.get("arguments")
    parsed_args: dict[str, Any] | list[Any] | str | None = None
    raw_arguments: str | None = None
    if isinstance(raw_val, (dict, list)):
        parsed_args = raw_val
        raw_arguments = json.dumps(raw_val, ensure_ascii=False)
    elif isinstance(raw_val, str):
        raw_arguments = raw_val
        try:
            decoded = json.loads(raw_val)
        except json.JSONDecodeError:
            parsed_args = raw_val
        else:
            parsed_args = (
                decoded if isinstance(decoded, (dict, list, str)) else raw_val
            )
    elif raw_val is not None:
        raw_arguments = str(raw_val)
        parsed_args = raw_arguments

    return McpCallTrace(
        server_name=server_name,
        tool_name=tool_name,
        arguments=parsed_args,
        raw_arguments=raw_arguments,
        step_index=step_index,
        created_at=created_at,
    )


def _extract_subagent_id(output: str | None) -> str | None:
    if not output:
        return None
    try:
        parsed = json.loads(output)
    except json.JSONDecodeError:
        parsed = None
    if isinstance(parsed, dict):
        conv_id = parsed.get("conversationId")
        if isinstance(conv_id, str) and conv_id.strip():
            return conv_id.strip()
    match = _CONVERSATION_ID_RE.search(output)
    return match.group(1) if match else None


def _is_user_turn_start(raw_obj: dict[str, Any]) -> bool:
    entry_type = raw_obj.get("type")
    source = raw_obj.get("source")
    if entry_type == "SYSTEM_MESSAGE" or source in {"SYSTEM", "SYSTEM_SDK"}:
        return False
    return entry_type == "USER_INPUT" or source in {"USER", "USER_EXPLICIT"}


def _make_title(turns: tuple[ConversationTurn, ...], conversation_id: str) -> str:
    for turn in turns:
        candidate = (turn.sent_response or turn.user_input).strip()
        if candidate:
            first_line = " ".join(candidate.splitlines()[0].split())
            return first_line[:80] if len(first_line) > 80 else first_line
    return conversation_id


def _parse_conversation(
    conv_dir: Path,
    *,
    cache_dir: Path | None = None,
) -> _ParsedConversation | None:
    conversation_id = conv_dir.name
    transcript_path = _resolve_transcript_path(conv_dir)
    if transcript_path is None:
        return None

    try:
        raw_lines = transcript_path.read_text(
            encoding="utf-8", errors="replace"
        ).splitlines()
    except OSError:
        return None

    parse_result = parse_transcript_lines(raw_lines, conversation_id=conversation_id)
    active_line_numbers = {entry.line_number for entry in parse_result.entries}
    active_raw: list[dict[str, Any]] = []
    for line_no, raw_line in enumerate(raw_lines, start=1):
        if line_no not in active_line_numbers:
            continue
        stripped = raw_line.strip()
        if not stripped:
            continue
        try:
            obj = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            active_raw.append(obj)

    is_user_conv = is_user_conversation_transcript(raw_lines)
    artifacts = _discover_artifacts(conv_dir)
    db_rows = _load_db_turns_readonly(conversation_id, cache_dir=cache_dir)
    used_db_indices: set[int] = set()

    total_input_tokens = 0
    total_cache_read_tokens = 0
    total_output_tokens = 0
    latest_model: str | None = None
    created_at: str | None = None
    updated_at: str | None = None

    for obj in active_raw:
        ts = _opt_str(obj.get("created_at"))
        if ts is not None:
            if created_at is None:
                created_at = ts
            updated_at = ts
        mdl = _opt_str(obj.get("model"))
        if mdl is not None:
            latest_model = mdl
        total_input_tokens += _opt_int(obj.get("input_tokens")) or 0
        total_cache_read_tokens += _opt_int(obj.get("cache_read_tokens")) or 0
        total_output_tokens += _opt_int(obj.get("output_tokens")) or 0

    turns: list[ConversationTurn] = []
    subagent_links: list[_SubagentLink] = []

    # Group active entries into user-initiated turns.
    current_user: dict[str, Any] | None = None
    current_span: list[dict[str, Any]] = []
    spans: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
    for obj in active_raw:
        if _is_user_turn_start(obj):
            if current_user is not None:
                spans.append((current_user, current_span))
            current_user = obj
            current_span = []
        elif current_user is not None:
            current_span.append(obj)
    if current_user is not None:
        spans.append((current_user, current_span))

    # Also scan all active entries for invoke_subagent even outside user spans.
    all_pending: list[tuple[int, dict[str, Any]]] = []
    for obj in active_raw:
        if obj.get("source") == MODEL_SOURCE and isinstance(
            obj.get("tool_calls"), list
        ):
            for idx, tc in enumerate(obj["tool_calls"]):
                if isinstance(tc, dict) and tc.get("name") == "invoke_subagent":
                    all_pending.append((idx, tc))
                elif isinstance(tc, dict):
                    all_pending.append((-1, tc))
        elif (
            obj.get("source") == MODEL_SOURCE
            and obj.get("type") == "GENERIC"
            and all_pending
        ):
            tag, tc = all_pending.pop(0)
            if tag >= 0:
                child_id = _extract_subagent_id(_opt_str(obj.get("content")))
                if child_id:
                    raw_args = tc.get("args")
                    tc_args: dict[str, Any] = (
                        raw_args if isinstance(raw_args, dict) else {}
                    )
                    subagent_links.append(
                        _SubagentLink(
                            parent_id=conversation_id,
                            child_id=child_id,
                            role=_opt_str(tc_args.get("Role"))
                            or _opt_str(tc_args.get("role")),
                            type_name=_opt_str(tc_args.get("TypeName"))
                            or _opt_str(tc_args.get("type_name")),
                        )
                    )

    for turn_index, (user_obj, span) in enumerate(spans, start=1):
        user_text = _opt_str(user_obj.get("content")) or ""
        user_created_at = _opt_str(user_obj.get("created_at"))
        user_step = _opt_int(user_obj.get("step_index"))

        thinking_blocks: list[str] = []
        tool_traces: list[ToolCallTrace] = []
        mcp_traces: list[McpCallTrace] = []
        pending_tc_indices: list[tuple[int, int | None]] = []

        assistant_response = ""
        assistant_step: int | None = None
        assistant_created_at: str | None = None
        turn_model: str | None = None
        turn_in = 0
        turn_cache = 0
        turn_out = 0

        for obj in span:
            if obj.get("source") != MODEL_SOURCE:
                continue
            step_idx = _opt_int(obj.get("step_index"))
            obj_created = _opt_str(obj.get("created_at"))
            obj_status = _opt_str(obj.get("status"))
            obj_model = _opt_str(obj.get("model"))
            if obj_model is not None:
                turn_model = obj_model
            turn_in += _opt_int(obj.get("input_tokens")) or 0
            turn_cache += _opt_int(obj.get("cache_read_tokens")) or 0
            turn_out += _opt_int(obj.get("output_tokens")) or 0

            thinking = _opt_str(obj.get("thinking"))
            if thinking is not None:
                thinking_blocks.append(thinking)

            raw_tcs = obj.get("tool_calls")
            if isinstance(raw_tcs, list):
                for tc in raw_tcs:
                    if not isinstance(tc, dict):
                        continue
                    tc_name = str(tc.get("name") or "")
                    tc_args = (
                        dict(tc["args"]) if isinstance(tc.get("args"), dict) else {}
                    )
                    tc_idx = len(tool_traces)
                    tool_traces.append(
                        ToolCallTrace(
                            name=tc_name,
                            args=tc_args,
                            step_index=step_idx,
                            status=obj_status,
                            created_at=obj_created,
                        )
                    )
                    mcp_idx: int | None = None
                    if tc_name == "call_mcp_tool":
                        mcp_idx = len(mcp_traces)
                        mcp_traces.append(
                            _parse_mcp_call(
                                tc_args,
                                step_index=step_idx,
                                created_at=obj_created,
                            )
                        )
                    pending_tc_indices.append((tc_idx, mcp_idx))

            if obj.get("type") == "GENERIC" and pending_tc_indices:
                tc_idx, mcp_idx = pending_tc_indices.pop(0)
                out_text = _opt_str(obj.get("content"))
                prior_tc = tool_traces[tc_idx]
                tool_traces[tc_idx] = ToolCallTrace(
                    name=prior_tc.name,
                    args=prior_tc.args,
                    output=out_text,
                    step_index=prior_tc.step_index,
                    output_step_index=step_idx,
                    status=obj_status or prior_tc.status,
                    created_at=prior_tc.created_at,
                )
                if mcp_idx is not None:
                    prior_mcp = mcp_traces[mcp_idx]
                    mcp_traces[mcp_idx] = McpCallTrace(
                        server_name=prior_mcp.server_name,
                        tool_name=prior_mcp.tool_name,
                        arguments=prior_mcp.arguments,
                        raw_arguments=prior_mcp.raw_arguments,
                        output=out_text,
                        step_index=prior_mcp.step_index,
                        created_at=prior_mcp.created_at,
                    )

            if is_visible_assistant_entry(obj):
                assistant_response = str(obj["content"])
                assistant_step = step_idx
                assistant_created_at = obj_created

        db_match = _match_db_turn(user_created_at, db_rows, used_db_indices)
        turn_id: str | None = None
        turn_status: str | None = None
        turn_file_path: str | None = None
        sent_response = user_text
        if db_match is not None:
            turn_id = db_match.turn_id
            turn_status = db_match.status
            turn_file_path = db_match.file_path
            file_input = _read_turn_file_input(db_match.file_path)
            if file_input is not None:
                sent_response = file_input
            elif db_match.input_preview:
                sent_response = db_match.input_preview

        turns.append(
            ConversationTurn(
                turn_index=turn_index,
                user_step_index=user_step,
                assistant_step_index=assistant_step,
                user_created_at=user_created_at,
                assistant_created_at=assistant_created_at,
                user_input=user_text,
                sent_response=sent_response,
                assistant_response=assistant_response,
                model=turn_model,
                input_tokens=turn_in,
                cache_read_tokens=turn_cache,
                output_tokens=turn_out,
                turn_id=turn_id,
                turn_status=turn_status,
                turn_file_path=turn_file_path,
                trace=TurnTrace(
                    thinking=tuple(thinking_blocks),
                    tool_calls=tuple(tool_traces),
                    mcp_calls=tuple(mcp_traces),
                ),
            )
        )

    turns_tuple = tuple(turns)
    summary = ConversationSummary(
        conversation_id=conversation_id,
        transcript_path=transcript_path.as_posix(),
        is_subagent=not is_user_conv,
        title=_make_title(turns_tuple, conversation_id),
        created_at=created_at,
        updated_at=updated_at,
        model=latest_model,
        turn_count=len(turns_tuple),
        active_entries=len(parse_result.entries),
        pruned_entries=len(parse_result.pruned_entries),
        input_tokens=total_input_tokens,
        cache_read_tokens=total_cache_read_tokens,
        output_tokens=total_output_tokens,
        artifacts=artifacts,
        subagent_ids=tuple(link.child_id for link in subagent_links),
    )
    return _ParsedConversation(
        summary=summary,
        turns=turns_tuple,
        subagent_links=tuple(subagent_links),
    )


def _scan_brain(
    brain_dir: Path | None = None,
    *,
    cache_dir: Path | None = None,
) -> dict[str, _ParsedConversation]:
    root = brain_dir if brain_dir is not None else default_brain_dir()
    if not root.is_dir():
        return {}

    raw_parsed: dict[str, _ParsedConversation] = {}
    parent_links: dict[str, _SubagentLink] = {}
    for entry in root.iterdir():
        if not entry.is_dir():
            continue
        parsed = _parse_conversation(entry, cache_dir=cache_dir)
        if parsed is None:
            continue
        raw_parsed[entry.name] = parsed
        for link in parsed.subagent_links:
            parent_links[link.child_id] = link

    enriched: dict[str, _ParsedConversation] = {}
    for conv_id, parsed in raw_parsed.items():
        parent_link = parent_links.get(conv_id)
        if parent_link is not None:
            s = parsed.summary
            updated_summary = ConversationSummary(
                conversation_id=s.conversation_id,
                transcript_path=s.transcript_path,
                is_subagent=True,
                parent_conversation_id=parent_link.parent_id,
                subagent_role=parent_link.role,
                subagent_type=parent_link.type_name,
                title=s.title,
                created_at=s.created_at,
                updated_at=s.updated_at,
                model=s.model,
                turn_count=s.turn_count,
                active_entries=s.active_entries,
                pruned_entries=s.pruned_entries,
                input_tokens=s.input_tokens,
                cache_read_tokens=s.cache_read_tokens,
                output_tokens=s.output_tokens,
                artifacts=s.artifacts,
                subagent_ids=s.subagent_ids,
            )
            enriched[conv_id] = _ParsedConversation(
                summary=updated_summary,
                turns=parsed.turns,
                subagent_links=parsed.subagent_links,
            )
        else:
            enriched[conv_id] = parsed
    return enriched


def list_conversations(
    brain_dir: Path | None = None,
    *,
    cache_dir: Path | None = None,
    limit: int | None = None,
    include_subagents: bool = False,
) -> tuple[ConversationSummary, ...]:
    """List discovered conversations sorted by most recent activity."""
    conversations = _scan_brain(brain_dir, cache_dir=cache_dir)
    summaries = [
        item.summary
        for item in conversations.values()
        if include_subagents or not item.summary.is_subagent
    ]
    summaries.sort(
        key=lambda s: (s.updated_at or "", s.conversation_id),
        reverse=True,
    )
    if limit is not None and limit >= 0:
        summaries = summaries[:limit]
    return tuple(summaries)


def load_conversation_detail(
    conversation_id: str,
    *,
    brain_dir: Path | None = None,
    cache_dir: Path | None = None,
) -> ConversationDetail | None:
    """Load full summary, turns, and Turn Traces for ``conversation_id``."""
    conversations = _scan_brain(brain_dir, cache_dir=cache_dir)
    parsed = conversations.get(conversation_id)
    if parsed is None:
        return None
    return ConversationDetail(summary=parsed.summary, turns=parsed.turns)


def build_subagent_tree(
    conversation_id: str | None = None,
    *,
    brain_dir: Path | None = None,
    cache_dir: Path | None = None,
) -> tuple[SubagentNode, ...]:
    """Build parent/subagent hierarchy trees from discovered conversations."""
    conversations = _scan_brain(brain_dir, cache_dir=cache_dir)
    if not conversations:
        return ()

    def _build_node(cid: str, visited: set[str]) -> SubagentNode:
        parsed = conversations.get(cid)
        if parsed is None:
            return SubagentNode(conversation_id=cid)
        s = parsed.summary
        next_visited = visited | {cid}
        children: list[SubagentNode] = []
        for child_id in s.subagent_ids:
            if child_id in next_visited:
                continue
            children.append(_build_node(child_id, next_visited))
        return SubagentNode(
            conversation_id=s.conversation_id,
            parent_conversation_id=s.parent_conversation_id,
            role=s.subagent_role,
            type_name=s.subagent_type,
            model=s.model,
            turn_count=s.turn_count,
            pruned_entries=s.pruned_entries,
            input_tokens=s.input_tokens,
            cache_read_tokens=s.cache_read_tokens,
            output_tokens=s.output_tokens,
            children=tuple(children),
        )

    if conversation_id is not None:
        if conversation_id not in conversations:
            return ()
        return (_build_node(conversation_id, set()),)

    roots = [
        item.summary.conversation_id
        for item in conversations.values()
        if item.summary.parent_conversation_id is None
    ]
    roots.sort(
        key=lambda cid: (
            conversations[cid].summary.updated_at or "",
            cid,
        ),
        reverse=True,
    )
    return tuple(_build_node(cid, set()) for cid in roots)


def format_conversation_list_org(summaries: Sequence[ConversationSummary]) -> str:
    """Render conversation summaries as an Org-mode document."""
    lines: list[str] = ["#+TITLE: Antigravity Brain Conversations", ""]
    if not summaries:
        lines.append("No conversations found.")
        return "\n".join(lines) + "\n"

    for s in summaries:
        heading_title = s.title or s.conversation_id
        lines.append(f"* {heading_title}")
        lines.append(":PROPERTIES:")
        lines.append(f":CONVERSATION_ID: {s.conversation_id}")
        lines.append(
            f":TRANSCRIPT: {_org_link('file:' + s.transcript_path, 'transcript')}"
        )
        lines.append(f":IS_SUBAGENT: {'true' if s.is_subagent else 'false'}")
        if s.parent_conversation_id:
            lines.append(f":PARENT_CONVERSATION_ID: {s.parent_conversation_id}")
        if s.model:
            lines.append(f":MODEL: {s.model}")
        if s.updated_at:
            lines.append(f":UPDATED_AT: {s.updated_at}")
        lines.append(f":TURN_COUNT: {s.turn_count}")
        lines.append(f":ACTIVE_ENTRIES: {s.active_entries}")
        lines.append(f":PRUNED_ENTRIES: {s.pruned_entries}")
        lines.append(
            f":TOKENS: in={s.input_tokens} cache={s.cache_read_tokens} "
            f"out={s.output_tokens}"
        )
        lines.append(":END:")
        if s.artifacts:
            lines.append("- Artifacts: " + ", ".join(s.artifacts))
        if s.subagent_ids:
            lines.append("- Subagents: " + ", ".join(s.subagent_ids))
        lines.append("")
    return "\n".join(lines)


def format_conversation_detail_org(
    detail: ConversationDetail,
    *,
    include_traces: bool = True,
) -> str:
    """Render a full conversation detail and optional Turn Traces as Org-mode."""
    s = detail.summary
    lines: list[str] = [
        f"#+TITLE: Conversation {s.conversation_id}",
        "",
        f"* {s.title or s.conversation_id}",
        ":PROPERTIES:",
        f":CONVERSATION_ID: {s.conversation_id}",
        f":TRANSCRIPT: {_org_link('file:' + s.transcript_path, 'transcript')}",
        f":IS_SUBAGENT: {'true' if s.is_subagent else 'false'}",
    ]
    if s.parent_conversation_id:
        lines.append(f":PARENT_CONVERSATION_ID: {s.parent_conversation_id}")
    if s.model:
        lines.append(f":MODEL: {s.model}")
    if s.created_at:
        lines.append(f":CREATED_AT: {s.created_at}")
    if s.updated_at:
        lines.append(f":UPDATED_AT: {s.updated_at}")
    lines.append(f":ACTIVE_ENTRIES: {s.active_entries}")
    lines.append(f":PRUNED_ENTRIES: {s.pruned_entries}")
    lines.append(
        f":TOKENS: in={s.input_tokens} cache={s.cache_read_tokens} "
        f"out={s.output_tokens}"
    )
    lines.append(":END:")

    if s.artifacts:
        lines.append("** Artifacts")
        for artifact in s.artifacts:
            lines.append(f"- {artifact}")

    for turn in detail.turns:
        lines.append(f"** Turn {turn.turn_index}")
        lines.append(":PROPERTIES:")
        if turn.turn_id:
            lines.append(f":TURN_ID: {turn.turn_id}")
        if turn.turn_status:
            lines.append(f":TURN_STATUS: {turn.turn_status}")
        if turn.turn_file_path:
            lines.append(
                f":TURN_FILE: {_org_link('file:' + turn.turn_file_path, 'turn.org')}"
            )
        if turn.model:
            lines.append(f":MODEL: {turn.model}")
        lines.append(
            f":TOKENS: in={turn.input_tokens} cache={turn.cache_read_tokens} "
            f"out={turn.output_tokens}"
        )
        lines.append(":END:")
        lines.append("*** Sent Response")
        lines.append(turn.sent_response or "(empty)")
        if include_traces and (
            turn.trace.thinking or turn.trace.tool_calls or turn.trace.mcp_calls
        ):
            lines.append("*** Turn Trace")
            for idx, thought in enumerate(turn.trace.thinking, start=1):
                lines.append(f"**** Thinking {idx}")
                lines.append(thought)
            for tc in turn.trace.tool_calls:
                lines.append(f"**** Tool Call: {tc.name}")
                lines.append(f"- Args: {json.dumps(tc.args, ensure_ascii=False)}")
                if tc.output is not None:
                    lines.append(f"- Output: {tc.output}")
            for mcp in turn.trace.mcp_calls:
                lines.append(f"**** MCP Call: {mcp.server_name}/{mcp.tool_name}")
                if mcp.arguments is not None:
                    arg_repr = (
                        json.dumps(mcp.arguments, ensure_ascii=False)
                        if isinstance(mcp.arguments, (dict, list))
                        else str(mcp.arguments)
                    )
                    lines.append(f"- Arguments: {arg_repr}")
                if mcp.output is not None:
                    lines.append(f"- Output: {mcp.output}")
        lines.append("*** Assistant Response")
        lines.append(turn.assistant_response or "(empty)")

    lines.append("")
    return "\n".join(lines)


def _append_subagent_org(
    lines: list[str],
    node: SubagentNode,
    level: int,
) -> None:
    stars = "*" * level
    role_suffix = f" ({node.role})" if node.role else ""
    lines.append(f"{stars} {node.conversation_id}{role_suffix}")
    lines.append(":PROPERTIES:")
    lines.append(f":CONVERSATION_ID: {node.conversation_id}")
    if node.parent_conversation_id:
        lines.append(f":PARENT_CONVERSATION_ID: {node.parent_conversation_id}")
    if node.role:
        lines.append(f":ROLE: {node.role}")
    if node.type_name:
        lines.append(f":TYPE_NAME: {node.type_name}")
    if node.model:
        lines.append(f":MODEL: {node.model}")
    lines.append(f":TURN_COUNT: {node.turn_count}")
    lines.append(f":PRUNED_ENTRIES: {node.pruned_entries}")
    lines.append(
        f":TOKENS: in={node.input_tokens} cache={node.cache_read_tokens} "
        f"out={node.output_tokens}"
    )
    lines.append(":END:")
    for child in node.children:
        _append_subagent_org(lines, child, level + 1)


def format_subagent_tree_org(nodes: Sequence[SubagentNode]) -> str:
    """Render parent/subagent hierarchies as an Org-mode tree."""
    lines: list[str] = ["#+TITLE: Antigravity Subagent Tree", ""]
    if not nodes:
        lines.append("No conversations found.")
        return "\n".join(lines) + "\n"
    for node in nodes:
        _append_subagent_org(lines, node, 1)
    lines.append("")
    return "\n".join(lines)


__all__ = [
    "ConversationDetail",
    "ConversationSummary",
    "ConversationTurn",
    "McpCallTrace",
    "SubagentNode",
    "ToolCallTrace",
    "TurnTrace",
    "build_subagent_tree",
    "format_conversation_detail_org",
    "format_conversation_list_org",
    "format_subagent_tree_org",
    "list_conversations",
    "load_conversation_detail",
    "to_dict",
]
# harnesses-agy-brain ends here
