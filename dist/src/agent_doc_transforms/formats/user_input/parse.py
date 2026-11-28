# [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/agent-doc-transforms.org::user-input-parse][user-input-parse]]
"""Fault-tolerant parser for unstructured user drafts and Org-mode drafts."""

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from agent_doc_transforms.formats.user_input.schema import (
    ParsedUserInput,
    UserInputOptions,
)
from agent_doc_transforms.ir import (
    Document,
    Headline,
    Paragraph,
    RawBlock,
    SrcBlock,
    Text,
    shift_headlines,
)

if TYPE_CHECKING:
    from agent_doc_transforms.formats.user_input.schema import (
        UserInputKind,
        VerbatimBlockKind,
    )
    from agent_doc_transforms.ir import BlockElement, SecondaryString

_ORG_HEADING_RE = re.compile(r"^(\*+)[ \t]+(.*)$")
_VERBATIM_BEGIN_RE = re.compile(
    r"^[ \t]*#\+begin_(?P<kind>src|example|verbatim)\b(?P<rest>.*)$",
    re.IGNORECASE,
)
_VERBATIM_END_RE = re.compile(
    r"^[ \t]*#\+end_(?P<kind>src|example|verbatim)\b",
    re.IGNORECASE,
)


@dataclass(slots=True)
class _OpenHeadline:
    """Mutable stack frame used while assembling nested Headline nodes."""

    level: int
    title: SecondaryString
    children: list[BlockElement]


def _normalize_kind(raw_kind: str) -> VerbatimBlockKind | None:
    lowered = raw_kind.lower()
    if lowered == "src":
        return "src"
    if lowered == "example":
        return "example"
    if lowered == "verbatim":
        return "verbatim"
    return None


def _split_src_header(rest: str) -> tuple[str, str]:
    """Extract (language, parameters) from text following '#+begin_src'."""
    stripped = rest.strip()
    if not stripped:
        return ("", "")
    parts = stripped.split(None, 1)
    first = parts[0]
    if first.startswith((":", "-")):
        return ("", stripped)
    params = parts[1].strip() if len(parts) > 1 else ""
    return (first, params)


def _normalize_lines(text: str, *, strip_outer_whitespace: bool = False) -> list[str]:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    if strip_outer_whitespace:
        normalized = normalized.strip()
    if not normalized:
        return []
    return normalized.split("\n")


def is_org_formatted(text: str, *, preserve_verbatim: bool = True) -> bool:
    """Return True if TEXT contains Org headings outside verbatim/src blocks."""
    block_kind: VerbatimBlockKind | None = None
    for line in _normalize_lines(text):
        if preserve_verbatim:
            if block_kind is None:
                begin_match = _VERBATIM_BEGIN_RE.match(line)
                if begin_match is not None:
                    block_kind = _normalize_kind(begin_match.group("kind"))
                    continue
            else:
                end_match = _VERBATIM_END_RE.match(line)
                if (
                    end_match is not None
                    and _normalize_kind(end_match.group("kind")) == block_kind
                ):
                    block_kind = None
                continue
        if _ORG_HEADING_RE.match(line) is not None:
            return True
    return False


def detect_user_input_kind(
    text: str,
    *,
    preserve_verbatim: bool = True,
) -> UserInputKind:
    """Classify user draft TEXT as 'org' or 'plain'."""
    if is_org_formatted(text, preserve_verbatim=preserve_verbatim):
        return "org"
    return "plain"


def parse_user_input_result(
    text: str,
    options: UserInputOptions | None = None,
) -> ParsedUserInput:
    """Parse a user draft into a canonical IR Document plus classification metadata."""
    opts = options if options is not None else UserInputOptions()
    lines = _normalize_lines(
        text,
        strip_outer_whitespace=opts.strip_outer_whitespace,
    )

    root_children: list[BlockElement] = []
    stack: list[_OpenHeadline] = []
    para_lines: list[str] = []

    block_kind: VerbatimBlockKind | None = None
    block_raw_lines: list[str] = []
    block_inner_lines: list[str] = []
    src_language = ""
    src_parameters = ""

    heading_count = 0
    verbatim_block_count = 0
    has_unclosed_blocks = False

    def _append_block(node: BlockElement) -> None:
        if stack:
            stack[-1].children.append(node)
        else:
            root_children.append(node)

    def _flush_paragraph() -> None:
        if para_lines:
            _append_block(Paragraph(children=(Text("\n".join(para_lines)),)))
            para_lines.clear()

    def _close_headline() -> None:
        closed = stack.pop()
        _append_block(
            Headline(
                level=closed.level,
                title=closed.title,
                children=tuple(closed.children),
            )
        )

    for line in lines:
        if block_kind is not None:
            block_raw_lines.append(line)
            end_match = _VERBATIM_END_RE.match(line)
            if (
                end_match is not None
                and _normalize_kind(end_match.group("kind")) == block_kind
            ):
                if block_kind == "src":
                    _append_block(
                        SrcBlock(
                            language=src_language,
                            body="\n".join(block_inner_lines),
                            parameters=src_parameters,
                        )
                    )
                else:
                    _append_block(
                        RawBlock(
                            content="\n".join(block_raw_lines),
                            kind=block_kind,
                        )
                    )
                block_kind = None
                block_raw_lines.clear()
                block_inner_lines.clear()
                src_language = ""
                src_parameters = ""
            else:
                block_inner_lines.append(line)
            continue

        if opts.preserve_verbatim:
            begin_match = _VERBATIM_BEGIN_RE.match(line)
            if begin_match is not None:
                matched_kind = _normalize_kind(begin_match.group("kind"))
                if matched_kind is not None:
                    _flush_paragraph()
                    verbatim_block_count += 1
                    block_kind = matched_kind
                    block_raw_lines = [line]
                    block_inner_lines = []
                    if matched_kind == "src":
                        src_language, src_parameters = _split_src_header(
                            begin_match.group("rest")
                        )
                    else:
                        src_language = ""
                        src_parameters = ""
                    continue

        if opts.detect_org_headings:
            heading_match = _ORG_HEADING_RE.match(line)
            if heading_match is not None:
                _flush_paragraph()
                stars, title_text = heading_match.groups()
                level = len(stars)
                while stack and stack[-1].level >= level:
                    _close_headline()
                title: SecondaryString = (Text(title_text),) if title_text else ()
                stack.append(_OpenHeadline(level=level, title=title, children=[]))
                heading_count += 1
                continue

        if line.strip() == "":
            _flush_paragraph()
        else:
            para_lines.append(line)

    if block_kind is not None:
        has_unclosed_blocks = True
        _append_block(
            RawBlock(
                content="\n".join(block_raw_lines),
                kind=f"unclosed_{block_kind}",
            )
        )

    _flush_paragraph()
    while stack:
        _close_headline()

    doc = Document(children=tuple(root_children))
    if opts.heading_shift != 0 and heading_count > 0:
        doc = shift_headlines(doc, opts.heading_shift, min_level=opts.min_level)

    kind: UserInputKind = "org" if heading_count > 0 else "plain"
    return ParsedUserInput(
        kind=kind,
        document=doc,
        heading_count=heading_count,
        verbatim_block_count=verbatim_block_count,
        has_unclosed_blocks=has_unclosed_blocks,
    )


def parse_user_input(
    text: str,
    options: UserInputOptions | None = None,
) -> Document:
    """Parse a user draft into a canonical IR Document."""
    return parse_user_input_result(text, options).document


def shift_user_input(
    doc: Document,
    delta: int,
    *,
    min_level: int = 1,
) -> Document:
    """Shift all headline levels in DOC by DELTA, clamping at MIN_LEVEL (>= 1)."""
    return shift_headlines(doc, delta, min_level=min_level)


__all__ = [
    "detect_user_input_kind",
    "is_org_formatted",
    "parse_user_input",
    "parse_user_input_result",
    "shift_user_input",
]
# user-input-parse ends here
