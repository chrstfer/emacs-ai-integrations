# [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/agent-doc-transforms.org::agy-tr-schema][agy-tr-schema]]
"""Typed schema definitions for pure Antigravity JSONL transcript parsing."""

from dataclasses import dataclass

MODEL_SOURCE = "MODEL"
PLANNER_RESPONSE_TYPE = "PLANNER_RESPONSE"
TOOL_CALL_PATH_KEYS: tuple[str, ...] = ("Path", "path", "file_path", "Cwd", "cwd")
DEFAULT_IGNORED_PREFIXES: tuple[str, ...] = ("/tmp",)


@dataclass(frozen=True, slots=True)
class AgyTranscriptParseOptions:
    """Configuration options controlling pure JSONL transcript parsing."""

    conversation_id: str | None = None
    extract_tool_paths: bool = True


@dataclass(frozen=True, slots=True)
class ToolCallPath:
    """Normalized absolute path candidate extracted from a transcript tool call."""

    path: str
    arg_key: str
    tool_name: str | None = None
    step_index: int | None = None
    line_number: int | None = None


@dataclass(frozen=True, slots=True)
class TranscriptAssistantMessage:
    """Visible MODEL PLANNER_RESPONSE message and token/model metadata."""

    content: str
    conversation_id: str | None = None
    step_index: int | None = None
    model: str | None = None
    created_at: str | None = None
    status: str | None = None
    input_tokens: int | None = None
    cache_read_tokens: int | None = None
    output_tokens: int | None = None


@dataclass(frozen=True, slots=True)
class TranscriptEntry:
    """Single parsed JSON object record from an Antigravity JSONL transcript."""

    line_number: int
    source: str | None = None
    entry_type: str | None = None
    step_index: int | None = None
    model: str | None = None
    created_at: str | None = None
    status: str | None = None
    content: str | None = None
    input_tokens: int | None = None
    cache_read_tokens: int | None = None
    output_tokens: int | None = None
    tool_call_paths: tuple[ToolCallPath, ...] = ()
    is_visible_assistant: bool = False


@dataclass(frozen=True, slots=True)
class WorkspaceOwnershipScore:
    """Majority-vote ownership score of tool-call paths against a target cwd."""

    target_cwd: str
    matching_paths: int
    total_paths: int
    ignored_paths: int
    owns_workspace: bool


@dataclass(frozen=True, slots=True)
class TranscriptParseResult:
    """Aggregate result of parsing an Antigravity JSONL transcript stream."""

    entries: tuple[TranscriptEntry, ...] = ()
    assistant_messages: tuple[TranscriptAssistantMessage, ...] = ()
    last_assistant_message: TranscriptAssistantMessage | None = None
    tool_call_paths: tuple[ToolCallPath, ...] = ()
    total_lines: int = 0
    parsed_entries: int = 0
    blank_lines: int = 0
    malformed_lines: int = 0
    non_dict_lines: int = 0
    pruned_entries: tuple[TranscriptEntry, ...] = ()


__all__ = [
    "DEFAULT_IGNORED_PREFIXES",
    "MODEL_SOURCE",
    "PLANNER_RESPONSE_TYPE",
    "TOOL_CALL_PATH_KEYS",
    "AgyTranscriptParseOptions",
    "ToolCallPath",
    "TranscriptAssistantMessage",
    "TranscriptEntry",
    "TranscriptParseResult",
    "WorkspaceOwnershipScore",
]
# agy-tr-schema ends here
