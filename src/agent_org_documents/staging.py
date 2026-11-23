"""Org-mode staging buffer renderer for Antigravity CLI editor sessions."""

from typing import TYPE_CHECKING

from agent_org_documents.markdown_to_org import ConvertOptions, markdown_to_org

if TYPE_CHECKING:
    from pathlib import Path

    from agent_org_documents.transcript import AssistantMessage


def _build_property_drawer(message: AssistantMessage | None) -> list[str]:
    """Build Org :PROPERTIES: lines from assistant transcript metadata."""
    lines = [":PROPERTIES:"]
    if message is None:
        lines.append(":STATUS: unavailable")
        lines.append(":END:")
        return lines

    fields: list[tuple[str, str | int | None]] = [
        ("CONVERSATION_ID", message.conversation_id),
        ("STEP_INDEX", message.step_index),
        ("MODEL", message.model),
        ("CREATED_AT", message.created_at),
        ("STATUS", message.status),
        ("INPUT_TOKENS", message.input_tokens),
        ("CACHE_READ_TOKENS", message.cache_read_tokens),
        ("OUTPUT_TOKENS", message.output_tokens),
        ("TRANSCRIPT_PATH", str(message.transcript_path)),
    ]
    for key, value in fields:
        if value is not None:
            lines.append(f":{key}: {value}")
    lines.append(":END:")
    return lines


def render_staging_org(
    *,
    target_file: Path,
    cwd: Path,
    draft_text: str,
    message: AssistantMessage | None,
    options: ConvertOptions | None = None,
) -> str:
    """Render the staging Org-mode document for an agy external edit session."""
    opts = options or ConvertOptions()
    parts: list[str] = [
        "#+TITLE: Antigravity Input",
        f"#+MY_AI_INTEGRATION_TARGET: {target_file}",
        f"#+MY_AI_INTEGRATION_CWD: {cwd}",
        "",
        "* Last Agent Message",
        *_build_property_drawer(message),
        "",
    ]

    if message is not None:
        converted = markdown_to_org(message.content, opts).rstrip()
        parts.append(converted)
    else:
        parts.append("(No previous assistant message found for this session.)")

    parts.append("")
    parts.append("* Input")
    if draft_text:
        parts.append(draft_text.rstrip("\n"))
    else:
        parts.append("")

    return "\n".join(parts) + "\n"
