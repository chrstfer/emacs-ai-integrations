# [[file:../../../agent-doc-transforms.org::*=staging=][=staging=:1]]
"""Org-mode staging buffer renderer for Antigravity CLI editor sessions."""

import re
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from agent_org_documents.markdown_to_org import ConvertOptions, markdown_to_org
from agent_org_documents.transcript import default_cache_dir

if TYPE_CHECKING:
    from pathlib import Path

    from agent_org_documents.transcript import AssistantMessage

_ORG_HEADING_RE = re.compile(r"^(\*+)([ \t]+.*)$")
_ORG_VERBATIM_BEGIN_RE = re.compile(
    r"^[ \t]*#\+begin_(?:src|example|verbatim)\b", re.IGNORECASE
)
_ORG_VERBATIM_END_RE = re.compile(
    r"^[ \t]*#\+end_(?:src|example|verbatim)\b", re.IGNORECASE
)
_SLUG_UNSAFE_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _slugify(value: str, fallback: str = "session") -> str:
    cleaned = _SLUG_UNSAFE_RE.sub("-", value.strip()).strip("-")
    return cleaned[:48] if cleaned else fallback


def default_edits_dir(cache_dir: Path | None = None) -> Path:
    """Return the persistent edits directory under the project cache root."""
    root = cache_dir if cache_dir is not None else default_cache_dir()
    return root / "edits"


def create_edit_file_path(
    cwd: Path,
    *,
    conversation_id: str | None = None,
    cache_dir: Path | None = None,
    timestamp: datetime | None = None,
) -> Path:
    """Build a descriptive persistent staging `.org` path under `edits/`."""
    edits_dir = default_edits_dir(cache_dir)
    project_slug = _slugify(cwd.resolve().name, fallback="workspace")
    ts = (timestamp or datetime.now(UTC)).strftime("%Y%m%d-%H%M%S")
    conv_short = (
        _slugify(conversation_id[:8], fallback="no-conv")
        if conversation_id
        else "no-conv"
    )
    base_name = f"ai-integration-agy-{project_slug}-{ts}-{conv_short}"
    candidate = edits_dir / f"{base_name}.org"
    suffix = 1
    while candidate.exists():
        candidate = edits_dir / f"{base_name}-{suffix}.org"
        suffix += 1
    return candidate


def is_org_formatted(text: str) -> bool:
    """Return True if TEXT contains Org-mode headings outside verbatim/src blocks."""
    in_block = False
    for line in text.splitlines():
        if not in_block and _ORG_VERBATIM_BEGIN_RE.match(line):
            in_block = True
            continue
        if in_block:
            if _ORG_VERBATIM_END_RE.match(line):
                in_block = False
            continue
        if _ORG_HEADING_RE.match(line):
            return True
    return False


def increase_org_heading_levels(text: str, delta: int = 1) -> str:
    """Increase Org-mode heading levels in TEXT by DELTA outside verbatim blocks."""
    if delta <= 0 or not text:
        return text
    prefix = "*" * delta
    in_block = False
    out: list[str] = []
    for line in text.splitlines():
        if not in_block and _ORG_VERBATIM_BEGIN_RE.match(line):
            in_block = True
            out.append(line)
            continue
        if in_block:
            if _ORG_VERBATIM_END_RE.match(line):
                in_block = False
            out.append(line)
            continue
        match = _ORG_HEADING_RE.match(line)
        if match:
            out.append(f"{prefix}{match.group(1)}{match.group(2)}")
        else:
            out.append(line)
    return "\n".join(out)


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


def find_input_body_line(rendered_org: str, input_heading: str = "Input") -> int:
    """Return the 1-based line number of the body immediately below `* Input`."""
    target = f"* {input_heading}"
    lines = rendered_org.splitlines()
    for idx, line in enumerate(lines, start=1):
        if line.rstrip() == target:
            return idx + 1
    return max(1, len(lines))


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
        "# -*- coding: utf-8; -*-",
        "#+TITLE: Antigravity Input",
        "#+STARTUP: show2levels hidedrawers",
        f"#+AI_INTEGRATION_TARGET: {target_file}",
        f"#+AI_INTEGRATION_CWD: {cwd}",
        "",
        "* Last Agent Message",
        *_build_property_drawer(message),
    ]

    has_nested_subheadings = False
    if message is not None:
        converted = markdown_to_org(message.content, opts).rstrip()
        if converted:
            parts.append(converted)
            has_nested_subheadings = any(
                line.startswith("**") for line in converted.splitlines()
            )
    else:
        parts.append("(No previous assistant message found for this session.)")

    if has_nested_subheadings:
        parts.extend(["", ""])
    else:
        parts.append("")

    parts.append("* Input")
    if draft_text:
        prepared_draft = draft_text.rstrip("\n")
        if is_org_formatted(prepared_draft):
            prepared_draft = increase_org_heading_levels(prepared_draft, delta=1)
        parts.append(prepared_draft)
    else:
        parts.append("")

    return "\n".join(parts) + "\n"
# =staging=:1 ends here
