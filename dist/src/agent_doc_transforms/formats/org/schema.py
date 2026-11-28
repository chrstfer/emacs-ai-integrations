# [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/agent-doc-transforms.org::org-schema][org-schema]]
"""Org-mode format options, syntax constants, and block-escaping helpers."""

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from agent_doc_transforms.ir.nodes import TableStyle

# Detangle-safe bracket link delimiters (avoid raw double-bracket literals).
ORG_LINK_OPEN: str = "[" + "["
ORG_LINK_MID: str = "]" + "["
ORG_LINK_CLOSE: str = "]" + "]"

ORG_BRACKET_LINK_RE: re.Pattern[str] = re.compile(
    r"\[" r"\[" r"([^\[\]\n]+?)" r"(?:\]" r"\[" r"([^\[\]\n]*?))?" r"\]" r"\]"
)

ORG_ESCAPE_LINE_RE: re.Pattern[str] = re.compile(r"^([ \t]*)(,*(\*|#\+))")
ORG_UNESCAPE_LINE_RE: re.Pattern[str] = re.compile(r"^([ \t]*),(,*(\*|#\+))")


def escape_org_block_line(line: str) -> str:
    """Comma-escape lines that Org-mode would parse as headings or keywords."""
    return ORG_ESCAPE_LINE_RE.sub(r"\1,\2", line)


def unescape_org_block_line(line: str) -> str:
    """Reverse one level of Org-mode comma-escaping inside source/quote blocks."""
    return ORG_UNESCAPE_LINE_RE.sub(r"\1\2", line)


def format_org_link(target: str, label: str | None = None) -> str:
    """Format an Org bracket link without embedding raw double-bracket literals."""
    if label:
        return f"{ORG_LINK_OPEN}{target}{ORG_LINK_MID}{label}{ORG_LINK_CLOSE}"
    return f"{ORG_LINK_OPEN}{target}{ORG_LINK_CLOSE}"


@dataclass(frozen=True, slots=True)
class OrgParseOptions:
    """Configuration options for the Org-mode parser."""

    todo_keywords: tuple[str, ...] = ("TODO", "DONE")
    unescape_src_lines: bool = True
    parse_inline_markup: bool = True
    wrap_sections: bool = False
    extract_document_footnotes: bool = True
    parse_bare_urls: bool = False
    preserve_comments_as_raw: bool = True


@dataclass(frozen=True, slots=True)
class OrgEmitStyle:
    """Formatting and layout options for the Org-mode emitter."""

    sibling_heading_blank_lines: int = 1
    shallower_heading_blank_lines: int = 2
    parent_body_to_child_blank_lines: int = 1
    escape_src_lines: bool = True
    escape_quote_lines: bool = True
    strip_horizontal_rules: bool = False
    lowercase_blocks: bool = True
    org_table_min_col_width: int = 3
    table_style: TableStyle | None = None
    max_table_width: int | None = None
    list_indent_step: int = 2
    normalize_star_list_bullets: bool = True
    trailing_newline: bool = False
    prefer_raw_links: bool = False
    emit_empty_property_drawers: bool = True


__all__ = [
    "ORG_BRACKET_LINK_RE",
    "ORG_ESCAPE_LINE_RE",
    "ORG_LINK_CLOSE",
    "ORG_LINK_MID",
    "ORG_LINK_OPEN",
    "ORG_UNESCAPE_LINE_RE",
    "OrgEmitStyle",
    "OrgParseOptions",
    "escape_org_block_line",
    "format_org_link",
    "unescape_org_block_line",
]
# org-schema ends here
