"""Pure functional IR-to-IR document transformations."""

import re
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from agent_doc_transforms.ir.nodes import (
    BlockElement,
    Bold,
    Code,
    Document,
    FootnoteDefinition,
    FootnoteReference,
    Headline,
    HorizontalRule,
    InlineObject,
    Italic,
    Keyword,
    LineBreak,
    Link,
    ListItem,
    NodeProperty,
    Paragraph,
    PlainList,
    PropertyDrawer,
    QuoteBlock,
    RawBlock,
    SecondaryString,
    Section,
    SrcBlock,
    StrikeThrough,
    Table,
    TableCell,
    TableRow,
    Text,
    Verbatim,
)
from agent_doc_transforms.ir.traversal import (
    find_all,
    plain_text,
    shift_headlines,
    transform,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

type DocumentTransform = Callable[[Document], Document]

EMOJI_MAP: tuple[tuple[str, str], ...] = (
    ("❓", "[?]"),
    ("❔", "[?]"),
    ("➡️", "->"),
    ("➡", "->"),
    ("→", "->"),
    ("⬅️", "<-"),
    ("⬅", "<-"),
    ("←", "<-"),
    ("✅", "[X]"),
    ("✔️", "[X]"),
    ("✔", "[X]"),
    ("❌", "[FAIL]"),
    ("✖️", "[FAIL]"),
    ("✖", "[FAIL]"),
    ("⚠️", "[WARN]"),
    ("⚠", "[WARN]"),
    ("ℹ️", "[INFO]"),
    ("ℹ", "[INFO]"),
    ("💡", "[TIP]"),
    ("📌", "[NOTE]"),
    ("📍", "[NOTE]"),
    ("🔧", "[TOOL]"),
    ("🛠️", "[TOOL]"),
    ("🛠", "[TOOL]"),
    ("⚙️", "[TOOL]"),
    ("⚙", "[TOOL]"),
)

_UNICODE_EMOJI_RE = re.compile(
    r"[\U0001F300-\U0001FAFF\U00002600-\U000027BF\uFE0E\uFE0F\u200D]"
)
_MULTI_HSPACE_RE = re.compile(r"[ \t]{2,}")
_ALL_WHITESPACE_RE = re.compile(r"[ \t\r\n]+")

_GRILLING_LEAD_EMOJI_RE = re.compile(r"^(?:❓|❔|\[\?\])(.*)$", re.DOTALL)
_GRILLING_Q_TEXT_RE = re.compile(
    r"^(?:\*\*|\*)?(Q\d+)(?:\*\*|\*)?(?![A-Za-z0-9_])[ \t]*(?:([-–—:])[ \t]*)?(.*)$",
    re.DOTALL,
)
_GRILLING_Q_SEP_RE = re.compile(r"^[ \t]*([-–—:])[ \t]*(.*)$", re.DOTALL)
_GRILLING_REC_RE = re.compile(r"^(?:➡️|➡|→|->)[ \t]*(.*)$", re.DOTALL)

_DESC_COLON_OUTSIDE_RE = re.compile(r"^[ \t]*:[ \t]*(.*)$", re.DOTALL)
_DESC_COLON_INSIDE_RE = re.compile(r"^(.*?)[ \t]*:[ \t]*$", re.DOTALL)
_DESC_ARROW_TOKENS = frozenset({"->", "➡️", "➡", "→"})
_DESC_ARROW_TEXT_RE = re.compile(r"^(?:->|➡️|➡|→)(?:[ \t]+|$)(.*)$", re.DOTALL)
_DESC_QMARK_TOKENS = frozenset({"[?]", "❓", "❔"})
_DESC_QMARK_TEXT_RE = re.compile(r"^(?:\[\?\]|❓|❔)(?:[ \t]+|$)(.*)$", re.DOTALL)
_DESC_CODE_COLON_RE = re.compile(
    r"^[ \t]*(\([^)]*\))?[ \t]*:[ \t]*(.*)$", re.DOTALL
)
_DESC_TEXT_ID_COLON_RE = re.compile(
    r"^([A-Za-z0-9_.-]+(?:[ \t]*\([^)]*\))?)[ \t]*:[ \t]*(.*)$", re.DOTALL
)


@dataclass(frozen=True, slots=True)
class TransformOptions:
    """Deterministic configuration options for composable IR transform pipelines."""

    normalize_heading_levels: bool = False
    heading_level_shift: int = 0
    min_heading_level: int = 1
    strip_horizontal_rules: bool = False
    replace_emojis: bool = True
    transform_grilling_questions: bool = True
    grilling_preview_max_chars: int = 60
    normalize_description_lists: bool = True
    canonicalize_whitespace: bool = True

    def __post_init__(self) -> None:
        if self.min_heading_level < 1:
            msg = f"min_heading_level must be >= 1, got {self.min_heading_level}"
            raise ValueError(msg)
        if self.grilling_preview_max_chars < 0:
            msg = (
                "grilling_preview_max_chars must be >= 0, "
                f"got {self.grilling_preview_max_chars}"
            )
            raise ValueError(msg)

    @classmethod
    def for_markdown(cls) -> TransformOptions:
        """Return preset options matching Markdown-to-Org conversion defaults."""
        return cls(
            normalize_heading_levels=True,
            heading_level_shift=1,
            strip_horizontal_rules=True,
        )


def _identity_transform(doc: Document) -> Document:
    return doc


def compose_transforms(*transforms: DocumentTransform) -> DocumentTransform:
    """Compose ``transforms`` left-to-right into a single ``DocumentTransform``."""
    if not transforms:
        return _identity_transform
    if len(transforms) == 1:
        return transforms[0]

    steps = tuple(transforms)

    def _composed(doc: Document) -> Document:
        current = doc
        for step in steps:
            current = step(current)
        return current

    return _composed


def apply_transforms(
    doc: Document,
    transforms: Iterable[DocumentTransform],
) -> Document:
    """Apply an iterable of ``DocumentTransform`` functions sequentially."""
    current = doc
    for step in transforms:
        current = step(current)
    return current


def build_transform_pipeline(
    options: TransformOptions | None = None,
) -> tuple[DocumentTransform, ...]:
    """Build the ordered tuple of pure IR transforms for ``options``."""
    opts = options or TransformOptions()
    steps: list[DocumentTransform] = []

    if opts.strip_horizontal_rules:
        steps.append(strip_horizontal_rules)
    if opts.replace_emojis:
        steps.append(normalize_emojis)
    if opts.normalize_description_lists:
        steps.append(normalize_description_lists)
    if opts.normalize_heading_levels:
        base_level = opts.min_heading_level

        def _norm_headings(
            doc: Document,
            *,
            base: int = base_level,
        ) -> Document:
            return normalize_heading_levels(doc, base_level=base)

        steps.append(_norm_headings)
    if opts.transform_grilling_questions:
        max_chars = opts.grilling_preview_max_chars
        root_level = opts.min_heading_level

        def _grilling(
            doc: Document,
            *,
            mc: int = max_chars,
            rl: int = root_level,
        ) -> Document:
            return transform_grilling_questions(
                doc,
                preview_max_chars=mc,
                default_root_level=rl,
            )

        steps.append(_grilling)
    if opts.heading_level_shift != 0:
        delta = opts.heading_level_shift
        min_lvl = opts.min_heading_level

        def _shift(
            doc: Document,
            *,
            d: int = delta,
            ml: int = min_lvl,
        ) -> Document:
            return shift_heading_levels(doc, d, min_level=ml)

        steps.append(_shift)
    if opts.canonicalize_whitespace:
        steps.append(canonicalize_whitespace)

    return tuple(steps)


def transform_document(
    doc: Document,
    options: TransformOptions | None = None,
) -> Document:
    """Apply the canonical IR transform pipeline configured by ``options``."""
    return apply_transforms(doc, build_transform_pipeline(options))


# ---------------------------------------------------------------------------
# Heading-level transforms
# ---------------------------------------------------------------------------


def shift_heading_levels(
    doc: Document,
    delta: int,
    *,
    min_level: int = 1,
) -> Document:
    """Shift all headline levels by ``delta``, clamping at ``min_level`` (>= 1)."""
    return shift_headlines(doc, delta, min_level=min_level)


def normalize_heading_levels(
    doc: Document,
    *,
    base_level: int = 1,
) -> Document:
    """Shift all headlines so the shallowest headline starts at ``base_level``."""
    if base_level < 1:
        msg = f"base_level must be >= 1, got {base_level}"
        raise ValueError(msg)
    headlines = find_all(doc, Headline)
    if not headlines:
        return doc
    min_found = min(h.level for h in headlines)
    delta = base_level - min_found
    if delta == 0:
        return doc
    return shift_headlines(doc, delta, min_level=base_level)


# ---------------------------------------------------------------------------
# Horizontal rule stripping
# ---------------------------------------------------------------------------


def _strip_hr_from_blocks(
    blocks: tuple[BlockElement, ...],
) -> tuple[BlockElement, ...]:
    if not blocks:
        return blocks
    changed = False
    out: list[BlockElement] = []
    for block in blocks:
        if isinstance(block, HorizontalRule):
            changed = True
            continue
        rewritten = _strip_hr_from_block(block)
        if rewritten is not block:
            changed = True
        out.append(rewritten)
    return tuple(out) if changed else blocks


def _strip_hr_from_block(block: BlockElement) -> BlockElement:
    match block:
        case Headline():
            new_children = _strip_hr_from_blocks(block.children)
            return (
                block
                if new_children is block.children
                else replace(block, children=new_children)
            )
        case Section() | QuoteBlock():
            new_children = _strip_hr_from_blocks(block.children)
            return (
                block
                if new_children is block.children
                else replace(block, children=new_children)
            )
        case PlainList():
            changed = False
            new_items: list[ListItem] = []
            for item in block.items:
                new_item_children = _strip_hr_from_blocks(item.children)
                if new_item_children is not item.children:
                    changed = True
                    new_items.append(replace(item, children=new_item_children))
                else:
                    new_items.append(item)
            return replace(block, items=tuple(new_items)) if changed else block
        case ListItem():
            new_children = _strip_hr_from_blocks(block.children)
            return (
                block
                if new_children is block.children
                else replace(block, children=new_children)
            )
        case FootnoteDefinition():
            new_content = _strip_hr_from_blocks(block.content)
            return (
                block
                if new_content is block.content
                else replace(block, content=new_content)
            )
        case _:
            return block


def strip_horizontal_rules(doc: Document) -> Document:
    """Remove all ``HorizontalRule`` blocks from prose and structural containers."""
    new_children = _strip_hr_from_blocks(doc.children)
    footnotes_changed = False
    new_footnotes: list[FootnoteDefinition] = []
    for fn in doc.footnotes:
        new_fn_content = _strip_hr_from_blocks(fn.content)
        if new_fn_content is not fn.content:
            footnotes_changed = True
            new_footnotes.append(replace(fn, content=new_fn_content))
        else:
            new_footnotes.append(fn)
    if new_children is doc.children and not footnotes_changed:
        return doc
    return replace(
        doc,
        children=new_children,
        footnotes=tuple(new_footnotes) if footnotes_changed else doc.footnotes,
    )


# ---------------------------------------------------------------------------
# Emoji normalization
# ---------------------------------------------------------------------------


def replace_emojis_with_idiomatic(
    text: str,
    *,
    strip_residual: bool = True,
    strip_boundary: bool = False,
) -> str:
    """Replace emojis with idiomatic ASCII/Org tokens and optionally strip residuals."""
    out = text
    for emoji, replacement in EMOJI_MAP:
        if emoji in out:
            out = out.replace(emoji, replacement)
    if strip_residual:
        out = _UNICODE_EMOJI_RE.sub("", out)
    if out != text:
        out = _MULTI_HSPACE_RE.sub(" ", out)
    if strip_boundary:
        out = out.strip(" \t")
    return out


def _coalesce_text_nodes(items: list[InlineObject]) -> list[InlineObject]:
    """Merge adjacent ``Text`` spans, collapsing double spaces across merged seams."""
    out: list[InlineObject] = []
    for item in items:
        if isinstance(item, Text):
            if not item.value:
                continue
            if out and isinstance(out[-1], Text):
                merged = out[-1].value + item.value
                merged = _MULTI_HSPACE_RE.sub(" ", merged)
                out[-1] = Text(merged)
            else:
                out.append(item)
        else:
            out.append(item)
    return out


def _normalize_emoji_inline(
    node: InlineObject,
    *,
    strip_residual: bool,
) -> tuple[InlineObject | None, bool]:
    """Normalize emojis inside a single inline object.

    Returns ``(rewritten_or_none, changed)``.
    """
    match node:
        case Text():
            updated = replace_emojis_with_idiomatic(
                node.value, strip_residual=strip_residual, strip_boundary=False
            )
            if updated == node.value:
                return node, False
            if not updated:
                return None, True
            return Text(updated), True
        case Bold() | Italic() | StrikeThrough():
            new_children, changed = _normalize_emoji_sequence(
                node.children, strip_residual=strip_residual, trim_outer=False
            )
            if not changed:
                return node, False
            if not new_children:
                return None, True
            if (
                len(new_children) == 1
                and isinstance(new_children[0], Text)
                and new_children[0].value.strip(" \t") == ""
            ):
                return Text(" "), True
            return replace(node, children=new_children), True
        case Link():
            if isinstance(node.label, str):
                updated_label = replace_emojis_with_idiomatic(
                    node.label, strip_residual=strip_residual, strip_boundary=True
                )
                if updated_label == node.label:
                    return node, False
                return replace(node, label=updated_label), True
            if isinstance(node.label, tuple):
                new_label, changed = _normalize_emoji_sequence(
                    node.label, strip_residual=strip_residual, trim_outer=True
                )
                if not changed:
                    return node, False
                return replace(node, label=new_label), True
            return node, False
        case Code() | Verbatim() | FootnoteReference() | LineBreak():
            return node, False


def _normalize_emoji_sequence(
    inlines: SecondaryString,
    *,
    strip_residual: bool,
    trim_outer: bool,
) -> tuple[SecondaryString, bool]:
    if not inlines:
        return inlines, False

    changed = False
    first_modified = False
    last_modified = False
    rewritten: list[InlineObject] = []

    last_idx = len(inlines) - 1
    for idx, item in enumerate(inlines):
        new_item, item_changed = _normalize_emoji_inline(
            item, strip_residual=strip_residual
        )
        if item_changed:
            changed = True
            if idx == 0:
                first_modified = True
            if idx == last_idx:
                last_modified = True
        if new_item is not None:
            rewritten.append(new_item)

    if not changed:
        return inlines, False

    coalesced = _coalesce_text_nodes(rewritten)

    if trim_outer and coalesced:
        if first_modified and isinstance(coalesced[0], Text):
            trimmed = coalesced[0].value.lstrip(" \t")
            if not trimmed:
                coalesced.pop(0)
            else:
                coalesced[0] = Text(trimmed)
        if last_modified and coalesced and isinstance(coalesced[-1], Text):
            trimmed = coalesced[-1].value.rstrip(" \t")
            if not trimmed:
                coalesced.pop()
            else:
                coalesced[-1] = Text(trimmed)

    return tuple(coalesced), True


def _normalize_emojis_in_blocks(
    blocks: tuple[BlockElement, ...],
    *,
    strip_residual: bool,
) -> tuple[BlockElement, ...]:
    if not blocks:
        return blocks
    changed = False
    out: list[BlockElement] = []
    for block in blocks:
        rewritten = _normalize_emojis_in_block(block, strip_residual=strip_residual)
        if rewritten is not block:
            changed = True
        out.append(rewritten)
    return tuple(out) if changed else blocks


def _normalize_emojis_in_table(
    table: Table,
    *,
    strip_residual: bool,
) -> Table:
    rows_changed = False
    new_rows: list[TableRow] = []
    for row in table.rows:
        cells_changed = False
        new_cells: list[TableCell] = []
        for cell in row.cells:
            new_content, cell_changed = _normalize_emoji_sequence(
                cell.content, strip_residual=strip_residual, trim_outer=True
            )
            if cell_changed:
                cells_changed = True
                new_cells.append(replace(cell, content=new_content))
            else:
                new_cells.append(cell)
        if cells_changed:
            rows_changed = True
            new_rows.append(replace(row, cells=tuple(new_cells)))
        else:
            new_rows.append(row)
    if not rows_changed:
        return table
    if table.style == "table.el" and table.raw:
        return replace(table, rows=tuple(new_rows), raw="")
    return replace(table, rows=tuple(new_rows))


def _normalize_emojis_in_block(
    block: BlockElement,
    *,
    strip_residual: bool,
) -> BlockElement:
    match block:
        case Paragraph():
            new_inlines, changed = _normalize_emoji_sequence(
                block.children, strip_residual=strip_residual, trim_outer=True
            )
            return replace(block, children=new_inlines) if changed else block
        case Headline():
            new_title, title_changed = _normalize_emoji_sequence(
                block.title, strip_residual=strip_residual, trim_outer=True
            )
            new_children = _normalize_emojis_in_blocks(
                block.children, strip_residual=strip_residual
            )
            if not title_changed and new_children is block.children:
                return block
            return replace(block, title=new_title, children=new_children)
        case Section() | QuoteBlock():
            new_children = _normalize_emojis_in_blocks(
                block.children, strip_residual=strip_residual
            )
            return (
                block
                if new_children is block.children
                else replace(block, children=new_children)
            )
        case PlainList():
            items_changed = False
            new_items: list[ListItem] = []
            for item in block.items:
                rewritten = _normalize_emojis_in_block(
                    item, strip_residual=strip_residual
                )
                assert isinstance(rewritten, ListItem)
                if rewritten is not item:
                    items_changed = True
                new_items.append(rewritten)
            return replace(block, items=tuple(new_items)) if items_changed else block
        case ListItem():
            new_tag, tag_changed = _normalize_emoji_sequence(
                block.tag, strip_residual=strip_residual, trim_outer=True
            )
            new_children = _normalize_emojis_in_blocks(
                block.children, strip_residual=strip_residual
            )
            if not tag_changed and new_children is block.children:
                return block
            return replace(block, tag=new_tag, children=new_children)
        case Table():
            return _normalize_emojis_in_table(block, strip_residual=strip_residual)
        case FootnoteDefinition():
            new_content = _normalize_emojis_in_blocks(
                block.content, strip_residual=strip_residual
            )
            return (
                block
                if new_content is block.content
                else replace(block, content=new_content)
            )
        case (
            PropertyDrawer()
            | NodeProperty()
            | Keyword()
            | SrcBlock()
            | HorizontalRule()
            | RawBlock()
            | TableRow()
            | TableCell()
        ):
            return block


def normalize_emojis(doc: Document, *, strip_residual: bool = True) -> Document:
    """Normalize emojis in prose containers while leaving protected nodes intact."""
    new_children = _normalize_emojis_in_blocks(
        doc.children, strip_residual=strip_residual
    )
    footnotes_changed = False
    new_footnotes: list[FootnoteDefinition] = []
    for fn in doc.footnotes:
        new_content = _normalize_emojis_in_blocks(
            fn.content, strip_residual=strip_residual
        )
        if new_content is not fn.content:
            footnotes_changed = True
            new_footnotes.append(replace(fn, content=new_content))
        else:
            new_footnotes.append(fn)
    if new_children is doc.children and not footnotes_changed:
        return doc
    return replace(
        doc,
        children=new_children,
        footnotes=tuple(new_footnotes) if footnotes_changed else doc.footnotes,
    )


# ---------------------------------------------------------------------------
# Grilling Q/A detection & preview generation
# ---------------------------------------------------------------------------


def truncate_preview(text: str, max_chars: int) -> str:
    """Truncate plain preview text cleanly at a word boundary within ``max_chars``."""
    if max_chars < 0:
        msg = f"max_chars must be >= 0, got {max_chars}"
        raise ValueError(msg)
    if max_chars == 0 or len(text) <= max_chars:
        return text
    cutoff = max(1, max_chars - 3)
    sliced = text[:cutoff].rstrip()
    if " " in sliced and len(text) > cutoff and text[cutoff] != " ":
        sliced = sliced.rsplit(" ", 1)[0].rstrip(" ,;:-")
    return f"{sliced}..."


def _coalesce_plain_text_runs(inlines: SecondaryString) -> tuple[InlineObject, ...]:
    out: list[InlineObject] = []
    for item in inlines:
        if isinstance(item, Text):
            if not item.value:
                continue
            if out and isinstance(out[-1], Text):
                out[-1] = Text(out[-1].value + item.value)
            else:
                out.append(item)
        else:
            out.append(item)
    return tuple(out)


def _trim_leading_hspace(inlines: tuple[InlineObject, ...]) -> SecondaryString:
    items = list(inlines)
    while items and isinstance(items[0], Text):
        stripped = items[0].value.lstrip(" \t")
        if stripped:
            items[0] = Text(stripped)
            break
        items.pop(0)
    return tuple(items)


def _consume_grilling_separator(
    inlines: tuple[InlineObject, ...],
) -> SecondaryString:
    items = list(_coalesce_plain_text_runs(inlines))
    if not items:
        return ()
    if isinstance(items[0], Text):
        sep_match = _GRILLING_Q_SEP_RE.match(items[0].value)
        if sep_match is not None:
            rest = sep_match.group(2)
            if rest:
                items[0] = Text(rest)
            else:
                items.pop(0)
            return _trim_leading_hspace(tuple(items))
    return _trim_leading_hspace(tuple(items))


def _split_grilling_prefix(
    inlines: SecondaryString,
) -> tuple[str, SecondaryString] | None:
    """Extract ``(q_id, body_inlines)`` from an inline sequence starting with Q<N>."""
    coalesced = _coalesce_plain_text_runs(inlines)
    if not coalesced:
        return None

    # Consume optional leading emoji prefix (❓, ❔, [?]) outside Bold.
    idx = 0
    if isinstance(coalesced[0], Text):
        lead = coalesced[0].value.lstrip(" \t")
        emoji_match = _GRILLING_LEAD_EMOJI_RE.match(lead)
        if emoji_match is not None:
            lead = emoji_match.group(1).lstrip(" \t")
        if lead:
            coalesced = (Text(lead), *coalesced[1:])
        else:
            idx = 1

    if idx >= len(coalesced):
        return None

    head = coalesced[idx]
    tail = coalesced[idx + 1 :]

    q_id: str
    body_inlines: SecondaryString

    if isinstance(head, Text):
        q_match = _GRILLING_Q_TEXT_RE.match(head.value)
        if q_match is None:
            return None
        q_id = q_match.group(1)
        sep = q_match.group(2)
        after = q_match.group(3)
        remaining = ((Text(after),) if after else ()) + tail
        body_inlines = (
            _trim_leading_hspace(remaining)
            if sep is not None
            else _consume_grilling_separator(remaining)
        )
    elif isinstance(head, Bold):
        bold_inlines = _coalesce_plain_text_runs(head.children)
        if not bold_inlines or not isinstance(bold_inlines[0], Text):
            return None
        lead_in_bold = bold_inlines[0].value.lstrip(" \t")
        emoji_match = _GRILLING_LEAD_EMOJI_RE.match(lead_in_bold)
        if emoji_match is not None:
            lead_in_bold = emoji_match.group(1).lstrip(" \t")
        q_match = _GRILLING_Q_TEXT_RE.match(lead_in_bold)
        if q_match is None:
            return None
        q_id = q_match.group(1)
        sep = q_match.group(2)
        after_in_bold = q_match.group(3)
        rest_bold: list[InlineObject] = []
        if after_in_bold:
            rest_bold.append(Text(after_in_bold))
        rest_bold.extend(bold_inlines[1:])
        rest_bold_clean = _trim_leading_hspace(tuple(rest_bold))
        if rest_bold_clean:
            body_inlines = (Bold(children=rest_bold_clean), *tail)
        elif sep is not None:
            body_inlines = _trim_leading_hspace(tail)
        else:
            body_inlines = _consume_grilling_separator(tail)
    else:
        return None

    return q_id, body_inlines


def _split_grilling_question(
    para: Paragraph,
) -> tuple[str, SecondaryString] | None:
    """Extract ``(q_id, body_inlines)`` from a grilling question paragraph."""
    parsed = _split_grilling_prefix(para.children)
    if parsed is None:
        return None
    q_id, body_inlines = parsed
    if not plain_text(body_inlines).strip():
        return None
    return q_id, body_inlines


def _split_grilling_list_item(
    item: ListItem,
) -> (
    tuple[str, SecondaryString, SecondaryString | None, tuple[BlockElement, ...]] | None
):
    """Extract ``(q_id, q_body, a_body, extra_blocks)`` from a grilling list item."""
    q_id: str
    q_body: SecondaryString
    remaining_blocks: tuple[BlockElement, ...]

    if item.tag:
        parsed_tag = _split_grilling_prefix(item.tag)
        if parsed_tag is None:
            return None
        q_id, tag_rest = parsed_tag
        if item.children and isinstance(item.children[0], Paragraph):
            para_inlines = _coalesce_plain_text_runs(item.children[0].children)
            if tag_rest and para_inlines:
                q_body = _coalesce_plain_text_runs(
                    (*tag_rest, Text(": "), *para_inlines)
                )
            elif tag_rest:
                q_body = tag_rest
            else:
                q_body = para_inlines
            remaining_blocks = item.children[1:]
        else:
            q_body = tag_rest
            remaining_blocks = item.children
        if not plain_text(q_body).strip():
            return None
    else:
        if not item.children or not isinstance(item.children[0], Paragraph):
            return None
        parsed_q = _split_grilling_question(item.children[0])
        if parsed_q is None:
            return None
        q_id, q_body = parsed_q
        remaining_blocks = item.children[1:]

    a_body: SecondaryString | None = None
    extra_blocks = remaining_blocks
    if remaining_blocks and isinstance(remaining_blocks[0], Paragraph):
        rec_body = _split_grilling_recommendation(remaining_blocks[0])
        if rec_body is not None:
            a_body = rec_body
            extra_blocks = remaining_blocks[1:]

    return q_id, q_body, a_body, extra_blocks


def _split_grilling_recommendation(para: Paragraph) -> SecondaryString | None:
    """Extract recommendation body inlines if ``para`` starts with ``➡️`` or ``->``."""
    inlines = _coalesce_plain_text_runs(para.children)
    if not inlines or not isinstance(inlines[0], Text):
        return None
    rec_match = _GRILLING_REC_RE.match(inlines[0].value.lstrip(" \t"))
    if rec_match is None:
        return None
    rest = rec_match.group(1)
    remaining = ((Text(rest),) if rest else ()) + inlines[1:]
    return _trim_leading_hspace(remaining)


def _build_grilling_headline(
    *,
    q_id: str,
    q_body: SecondaryString,
    a_body: SecondaryString | None,
    q_level: int,
    preview_max_chars: int,
    q_extra_blocks: tuple[BlockElement, ...] = (),
) -> Headline:
    raw_preview = replace_emojis_with_idiomatic(
        plain_text(q_body), strip_residual=True, strip_boundary=True
    )
    clean_preview = _ALL_WHITESPACE_RE.sub(" ", raw_preview).strip()
    preview = truncate_preview(clean_preview, preview_max_chars)
    q_child = Headline(
        level=q_level + 1,
        title=(Text("Q"),),
        children=(Paragraph(children=q_body), *q_extra_blocks),
    )
    a_children: tuple[BlockElement, ...] = (
        (Paragraph(children=a_body),)
        if a_body is not None and plain_text(a_body).strip()
        else ()
    )
    a_child = Headline(
        level=q_level + 1,
        title=(Text("A"),),
        children=a_children,
    )
    return Headline(
        level=q_level,
        title=(Bold(children=(Text(q_id),)), Text(f" - {preview}")),
        children=(q_child, a_child),
    )


def _rewrite_grilling_plain_list(
    plain_list: PlainList,
    *,
    q_level: int,
    preview_max_chars: int,
) -> tuple[list[BlockElement], bool]:
    """Rewrite grilling items inside a ``PlainList`` into ``Headline`` subtrees."""
    changed = False
    out_blocks: list[BlockElement] = []
    pending_items: list[ListItem] = []

    for item in plain_list.items:
        parsed = _split_grilling_list_item(item)
        if parsed is None:
            pending_items.append(item)
            continue
        changed = True
        if pending_items:
            out_blocks.append(
                PlainList(ordered=plain_list.ordered, items=tuple(pending_items))
            )
            pending_items = []
        q_id, q_body, a_body, extra_blocks = parsed
        out_blocks.append(
            _build_grilling_headline(
                q_id=q_id,
                q_body=q_body,
                a_body=a_body,
                q_level=q_level,
                preview_max_chars=preview_max_chars,
                q_extra_blocks=extra_blocks,
            )
        )

    if not changed:
        return [plain_list], False
    if pending_items:
        out_blocks.append(
            PlainList(ordered=plain_list.ordered, items=tuple(pending_items))
        )
    return out_blocks, True


def _rewrite_grilling_section(
    section: Section,
    *,
    q_level: int,
    preview_max_chars: int,
) -> tuple[list[BlockElement], bool]:
    """Rewrite a ``Section``, splitting any generated grilling headlines out."""
    blocks = section.children
    if not blocks:
        return [section], False

    changed = False
    out_blocks: list[BlockElement] = []
    pending_section_blocks: list[BlockElement] = []

    i = 0
    total = len(blocks)
    while i < total:
        block = blocks[i]
        if isinstance(block, Paragraph):
            parsed_q = _split_grilling_question(block)
            if parsed_q is not None:
                changed = True
                if pending_section_blocks:
                    out_blocks.append(Section(children=tuple(pending_section_blocks)))
                    pending_section_blocks = []
                q_id, q_body = parsed_q
                a_body: SecondaryString | None = None
                if i + 1 < total and isinstance(blocks[i + 1], Paragraph):
                    next_para = blocks[i + 1]
                    assert isinstance(next_para, Paragraph)
                    rec_body = _split_grilling_recommendation(next_para)
                    if rec_body is not None:
                        a_body = rec_body
                        i += 1
                out_blocks.append(
                    _build_grilling_headline(
                        q_id=q_id,
                        q_body=q_body,
                        a_body=a_body,
                        q_level=q_level,
                        preview_max_chars=preview_max_chars,
                    )
                )
                i += 1
                continue
        elif isinstance(block, PlainList):
            list_blocks, list_changed = _rewrite_grilling_plain_list(
                block,
                q_level=q_level,
                preview_max_chars=preview_max_chars,
            )
            if list_changed:
                changed = True
                for sub_block in list_blocks:
                    if isinstance(sub_block, Headline):
                        if pending_section_blocks:
                            out_blocks.append(
                                Section(children=tuple(pending_section_blocks))
                            )
                            pending_section_blocks = []
                        out_blocks.append(sub_block)
                    else:
                        pending_section_blocks.append(sub_block)
                i += 1
                continue
        pending_section_blocks.append(block)
        i += 1

    if not changed:
        return [section], False
    if pending_section_blocks:
        out_blocks.append(Section(children=tuple(pending_section_blocks)))
    return out_blocks, True


def _rewrite_grilling_sequence(
    blocks: tuple[BlockElement, ...],
    *,
    parent_level: int | None,
    default_root_level: int,
    preview_max_chars: int,
) -> tuple[BlockElement, ...]:
    if not blocks:
        return blocks

    changed = False
    out: list[BlockElement] = []
    last_headline_level = parent_level

    i = 0
    total = len(blocks)
    while i < total:
        block = blocks[i]
        if isinstance(block, Headline):
            new_children = _rewrite_grilling_sequence(
                block.children,
                parent_level=block.level,
                default_root_level=default_root_level,
                preview_max_chars=preview_max_chars,
            )
            if new_children is not block.children:
                changed = True
                out.append(replace(block, children=new_children))
            else:
                out.append(block)
            if parent_level is None:
                last_headline_level = block.level
            i += 1
            continue

        q_level = (
            parent_level + 1
            if parent_level is not None
            else (
                last_headline_level + 1
                if last_headline_level is not None
                else default_root_level
            )
        )

        if isinstance(block, Section):
            split_items, sec_changed = _rewrite_grilling_section(
                block,
                q_level=q_level,
                preview_max_chars=preview_max_chars,
            )
            if sec_changed:
                changed = True
                out.extend(split_items)
            else:
                out.append(block)
            i += 1
            continue

        if isinstance(block, Paragraph):
            parsed_q = _split_grilling_question(block)
            if parsed_q is not None:
                changed = True
                q_id, q_body = parsed_q
                a_body: SecondaryString | None = None
                if i + 1 < total and isinstance(blocks[i + 1], Paragraph):
                    next_para = blocks[i + 1]
                    assert isinstance(next_para, Paragraph)
                    rec_body = _split_grilling_recommendation(next_para)
                    if rec_body is not None:
                        a_body = rec_body
                        i += 1
                out.append(
                    _build_grilling_headline(
                        q_id=q_id,
                        q_body=q_body,
                        a_body=a_body,
                        q_level=q_level,
                        preview_max_chars=preview_max_chars,
                    )
                )
                i += 1
                continue

        if isinstance(block, PlainList):
            list_blocks, list_changed = _rewrite_grilling_plain_list(
                block,
                q_level=q_level,
                preview_max_chars=preview_max_chars,
            )
            if list_changed:
                changed = True
                out.extend(list_blocks)
            else:
                out.append(block)
            i += 1
            continue

        out.append(block)
        i += 1

    return tuple(out) if changed else blocks


def transform_grilling_questions(
    doc: Document,
    *,
    preview_max_chars: int = 60,
    default_root_level: int = 1,
) -> Document:
    """Detect grilling Q/A paragraphs and rewrite into Q/A ``Headline`` subtrees."""
    if preview_max_chars < 0:
        msg = f"preview_max_chars must be >= 0, got {preview_max_chars}"
        raise ValueError(msg)
    if default_root_level < 1:
        msg = f"default_root_level must be >= 1, got {default_root_level}"
        raise ValueError(msg)

    new_children = _rewrite_grilling_sequence(
        doc.children,
        parent_level=None,
        default_root_level=default_root_level,
        preview_max_chars=preview_max_chars,
    )
    if new_children is doc.children:
        return doc
    return replace(doc, children=new_children)


# ---------------------------------------------------------------------------
# Description-list normalization
# ---------------------------------------------------------------------------


def _strip_outer_inline_hspace(
    inlines: tuple[InlineObject, ...],
) -> SecondaryString:
    items = list(_coalesce_plain_text_runs(inlines))
    while items and isinstance(items[0], Text):
        trimmed = items[0].value.lstrip(" \t")
        if trimmed:
            items[0] = Text(trimmed)
            break
        items.pop(0)
    while items and isinstance(items[-1], Text):
        trimmed = items[-1].value.rstrip(" \t")
        if trimmed:
            items[-1] = Text(trimmed)
            break
        items.pop()
    return tuple(items)


def _strip_leading_desc_marker(
    inlines: tuple[InlineObject, ...],
    *,
    tokens: frozenset[str],
    text_re: re.Pattern[str],
) -> tuple[tuple[InlineObject, ...], bool]:
    """Strip a leading marker token (arrow or ``[?]``) and following spaces."""
    if not inlines:
        return inlines, False
    head = inlines[0]
    if isinstance(head, (Code, Verbatim)) and head.value.strip() in tokens:
        return _trim_leading_hspace(inlines[1:]), True
    if isinstance(head, Text):
        matched = text_re.match(head.value.lstrip(" \t"))
        if matched is not None:
            rest = matched.group(1)
            remaining = ((Text(rest),) if rest else ()) + inlines[1:]
            return _trim_leading_hspace(remaining), True
    return inlines, False


def _rewrite_description_list_item(item: ListItem) -> ListItem:
    if item.tag or not item.children or not isinstance(item.children[0], Paragraph):
        return item

    para = item.children[0]
    inlines = _coalesce_plain_text_runs(para.children)
    if not inlines:
        return item

    after_arrow, had_arrow = _strip_leading_desc_marker(
        inlines, tokens=_DESC_ARROW_TOKENS, text_re=_DESC_ARROW_TEXT_RE
    )
    if had_arrow:
        if not after_arrow or not isinstance(after_arrow[0], Bold):
            return item
        inlines = after_arrow
    else:
        after_qmark, had_qmark = _strip_leading_desc_marker(
            inlines, tokens=_DESC_QMARK_TOKENS, text_re=_DESC_QMARK_TEXT_RE
        )
        if had_qmark:
            if not after_qmark:
                return item
            if isinstance(after_qmark[0], Bold):
                inlines = after_qmark
            elif (
                isinstance(after_qmark[0], (Code, Verbatim))
                and len(after_qmark) >= 2
                and isinstance(after_qmark[1], Text)
            ):
                code_match = _DESC_CODE_COLON_RE.match(after_qmark[1].value)
                if code_match is not None:
                    opt_topic = code_match.group(1)
                    rest_first = code_match.group(2)
                    tag_inlines: SecondaryString = (
                        (after_qmark[0], Text(f" {opt_topic.strip()}"))
                        if opt_topic
                        else (after_qmark[0],)
                    )
                    rest_raw = (
                        (Text(rest_first),) if rest_first else ()
                    ) + after_qmark[2:]
                    rest_inlines = _coalesce_plain_text_runs(rest_raw)
                    new_children = (
                        (Paragraph(children=rest_inlines),) if rest_inlines else ()
                    ) + item.children[1:]
                    return replace(item, tag=tag_inlines, children=new_children)
                return item
            elif isinstance(after_qmark[0], Text):
                text_match = _DESC_TEXT_ID_COLON_RE.match(after_qmark[0].value)
                if text_match is not None:
                    term = text_match.group(1).strip()
                    rest_first = text_match.group(2)
                    rest_raw = (
                        (Text(rest_first),) if rest_first else ()
                    ) + after_qmark[1:]
                    rest_inlines = _coalesce_plain_text_runs(rest_raw)
                    new_children = (
                        (Paragraph(children=rest_inlines),) if rest_inlines else ()
                    ) + item.children[1:]
                    return replace(item, tag=(Text(term),), children=new_children)
                return item
            else:
                return item

    if not isinstance(inlines[0], Bold):
        return item

    bold = inlines[0]
    bold_children = _coalesce_plain_text_runs(bold.children)
    if not bold_children:
        return item

    # Case 1: colon outside Bold (**Term**: rest)
    if len(inlines) >= 2 and isinstance(inlines[1], Text):
        out_match = _DESC_COLON_OUTSIDE_RE.match(inlines[1].value)
        if out_match is not None:
            tag_inlines = _strip_outer_inline_hspace(bold_children)
            if tag_inlines:
                rest_first = out_match.group(1)
                rest_raw = ((Text(rest_first),) if rest_first else ()) + inlines[2:]
                rest_inlines = _coalesce_plain_text_runs(rest_raw)
                new_children = (
                    (Paragraph(children=rest_inlines),) if rest_inlines else ()
                ) + item.children[1:]
                return replace(item, tag=tag_inlines, children=new_children)

    # Case 2: colon inside Bold (**Term:** rest)
    if isinstance(bold_children[-1], Text):
        in_match = _DESC_COLON_INSIDE_RE.match(bold_children[-1].value)
        if in_match is not None:
            prefix = in_match.group(1)
            raw_tag = (*bold_children[:-1], *((Text(prefix),) if prefix else ()))
            tag_inlines = _strip_outer_inline_hspace(raw_tag)
            if tag_inlines:
                rest_inlines = _trim_leading_hspace(inlines[1:])
                new_children = (
                    (Paragraph(children=rest_inlines),) if rest_inlines else ()
                ) + item.children[1:]
                return replace(item, tag=tag_inlines, children=new_children)

    return item


def normalize_description_lists(doc: Document) -> Document:
    """Convert ``**Term**: rest`` / ``**Term:** rest`` list items into tagged items."""
    result = transform(
        doc,
        lambda node: (
            _rewrite_description_list_item(node) if isinstance(node, ListItem) else node
        ),
        order="bottom_up",
    )
    assert isinstance(result, Document)
    return result


# ---------------------------------------------------------------------------
# Whitespace canonicalization
# ---------------------------------------------------------------------------


def _canonicalize_inline_node(
    node: InlineObject,
) -> tuple[list[InlineObject], bool]:
    """Canonicalize an inline node, returning ``(replacement_list, changed)``."""
    match node:
        case Text():
            collapsed = _ALL_WHITESPACE_RE.sub(" ", node.value)
            if not collapsed:
                return [], True
            if collapsed == node.value:
                return [node], False
            return [Text(collapsed)], True
        case Bold() | Italic() | StrikeThrough():
            if not node.children:
                return [], True
            # Canonicalize inner content first without trimming outer boundaries yet,
            # then lift outer boundary spaces outside the wrapper so separating
            # spaces between adjacent inline spans are never lost.
            inner_out, inner_changed = _canonicalize_inline_sequence(
                node.children, trim_outer=False
            )
            items = list(inner_out)
            lifted_left: list[InlineObject] = []
            lifted_right: list[InlineObject] = []
            lifted = False

            if items and isinstance(items[0], Text):
                val = items[0].value
                stripped_left = val.lstrip(" ")
                if len(stripped_left) != len(val):
                    lifted = True
                    lifted_left.append(Text(" "))
                    if stripped_left:
                        items[0] = Text(stripped_left)
                    else:
                        items.pop(0)

            if items and isinstance(items[-1], Text):
                val = items[-1].value
                stripped_right = val.rstrip(" ")
                if len(stripped_right) != len(val):
                    lifted = True
                    lifted_right.append(Text(" "))
                    if stripped_right:
                        items[-1] = Text(stripped_right)
                    else:
                        items.pop()

            if not inner_changed and not lifted:
                return [node], False

            if not items:
                # Wrapper became empty or whitespace-only.
                if lifted_left or lifted_right:
                    return [Text(" ")], True
                return [], True

            wrapped = replace(node, children=tuple(items))
            return [*lifted_left, wrapped, *lifted_right], True
        case Link():
            if isinstance(node.label, str):
                cleaned = _ALL_WHITESPACE_RE.sub(" ", node.label).strip(" ")
                if cleaned == node.label:
                    return [node], False
                return [replace(node, label=cleaned)], True
            if isinstance(node.label, tuple):
                new_label, label_changed = _canonicalize_inline_sequence(
                    node.label, trim_outer=True
                )
                if not label_changed:
                    return [node], False
                return [replace(node, label=new_label)], True
            return [node], False
        case Code() | Verbatim() | FootnoteReference() | LineBreak():
            return [node], False


def _canonicalize_inline_sequence(
    inlines: SecondaryString,
    *,
    trim_outer: bool,
) -> tuple[SecondaryString, bool]:
    if not inlines:
        return inlines, False

    changed = False
    expanded: list[InlineObject] = []
    for item in inlines:
        pieces, item_changed = _canonicalize_inline_node(item)
        if item_changed:
            changed = True
        expanded.extend(pieces)

    # Coalesce adjacent Text nodes and collapse merged multi-spaces.
    coalesced: list[InlineObject] = []
    for item in expanded:
        if isinstance(item, Text):
            if not item.value:
                changed = True
                continue
            if coalesced and isinstance(coalesced[-1], Text):
                changed = True
                merged = _ALL_WHITESPACE_RE.sub(" ", coalesced[-1].value + item.value)
                coalesced[-1] = Text(merged)
            else:
                coalesced.append(item)
        else:
            coalesced.append(item)

    # Trim spaces immediately adjacent to LineBreak.
    lb_trimmed: list[InlineObject] = []
    for idx, item in enumerate(coalesced):
        if isinstance(item, Text):
            val = item.value
            if idx > 0 and isinstance(coalesced[idx - 1], LineBreak):
                stripped = val.lstrip(" ")
                if stripped != val:
                    changed = True
                    val = stripped
            if idx + 1 < len(coalesced) and isinstance(coalesced[idx + 1], LineBreak):
                stripped = val.rstrip(" ")
                if stripped != val:
                    changed = True
                    val = stripped
            if not val:
                changed = True
                continue
            lb_trimmed.append(Text(val))
        else:
            lb_trimmed.append(item)

    # Coalesce again if a Text-only node next to LineBreak vanished? (LineBreak itself
    # separates siblings, so adjacent Texts can't touch across it.)
    if trim_outer and lb_trimmed:
        if isinstance(lb_trimmed[0], Text):
            stripped = lb_trimmed[0].value.lstrip(" ")
            if stripped != lb_trimmed[0].value:
                changed = True
                if stripped:
                    lb_trimmed[0] = Text(stripped)
                else:
                    lb_trimmed.pop(0)
        if lb_trimmed and isinstance(lb_trimmed[-1], Text):
            stripped = lb_trimmed[-1].value.rstrip(" ")
            if stripped != lb_trimmed[-1].value:
                changed = True
                if stripped:
                    lb_trimmed[-1] = Text(stripped)
                else:
                    lb_trimmed.pop()

    if not changed:
        return inlines, False
    return tuple(lb_trimmed), True


def _canonicalize_blocks(
    blocks: tuple[BlockElement, ...],
) -> tuple[BlockElement, ...]:
    if not blocks:
        return blocks
    changed = False
    out: list[BlockElement] = []
    for block in blocks:
        rewritten = _canonicalize_block(block)
        if rewritten is not block:
            changed = True
        if isinstance(rewritten, Paragraph) and not rewritten.children:
            changed = True
            continue
        if isinstance(rewritten, Section) and not rewritten.children:
            changed = True
            continue
        out.append(rewritten)
    return tuple(out) if changed else blocks


def _canonicalize_table(table: Table) -> Table:
    rows_changed = False
    new_rows: list[TableRow] = []
    for row in table.rows:
        cells_changed = False
        new_cells: list[TableCell] = []
        for cell in row.cells:
            new_content, cell_changed = _canonicalize_inline_sequence(
                cell.content, trim_outer=True
            )
            if cell_changed:
                cells_changed = True
                new_cells.append(replace(cell, content=new_content))
            else:
                new_cells.append(cell)
        if cells_changed:
            rows_changed = True
            new_rows.append(replace(row, cells=tuple(new_cells)))
        else:
            new_rows.append(row)
    if not rows_changed:
        return table
    if table.style == "table.el" and table.raw:
        return replace(table, rows=tuple(new_rows), raw="")
    return replace(table, rows=tuple(new_rows))


def _canonicalize_block(block: BlockElement) -> BlockElement:
    match block:
        case Paragraph():
            new_inlines, changed = _canonicalize_inline_sequence(
                block.children, trim_outer=True
            )
            return replace(block, children=new_inlines) if changed else block
        case Headline():
            new_title, title_changed = _canonicalize_inline_sequence(
                block.title, trim_outer=True
            )
            new_children = _canonicalize_blocks(block.children)
            if not title_changed and new_children is block.children:
                return block
            return replace(block, title=new_title, children=new_children)
        case Section() | QuoteBlock():
            new_children = _canonicalize_blocks(block.children)
            return (
                block
                if new_children is block.children
                else replace(block, children=new_children)
            )
        case PlainList():
            items_changed = False
            new_items: list[ListItem] = []
            for item in block.items:
                rewritten = _canonicalize_block(item)
                assert isinstance(rewritten, ListItem)
                if rewritten is not item:
                    items_changed = True
                new_items.append(rewritten)
            return replace(block, items=tuple(new_items)) if items_changed else block
        case ListItem():
            new_tag, tag_changed = _canonicalize_inline_sequence(
                block.tag, trim_outer=True
            )
            new_children = _canonicalize_blocks(block.children)
            if not tag_changed and new_children is block.children:
                return block
            return replace(block, tag=new_tag, children=new_children)
        case Table():
            return _canonicalize_table(block)
        case FootnoteDefinition():
            new_content = _canonicalize_blocks(block.content)
            return (
                block
                if new_content is block.content
                else replace(block, content=new_content)
            )
        case (
            PropertyDrawer()
            | NodeProperty()
            | Keyword()
            | SrcBlock()
            | HorizontalRule()
            | RawBlock()
            | TableRow()
            | TableCell()
        ):
            return block


def canonicalize_whitespace(doc: Document) -> Document:
    """Canonicalize prose whitespace while preserving verbatim/src/metadata nodes."""
    new_children = _canonicalize_blocks(doc.children)
    footnotes_changed = False
    new_footnotes: list[FootnoteDefinition] = []
    for fn in doc.footnotes:
        new_content = _canonicalize_blocks(fn.content)
        if new_content is not fn.content:
            footnotes_changed = True
            new_footnotes.append(replace(fn, content=new_content))
        else:
            new_footnotes.append(fn)
    if new_children is doc.children and not footnotes_changed:
        return doc
    return replace(
        doc,
        children=new_children,
        footnotes=tuple(new_footnotes) if footnotes_changed else doc.footnotes,
    )


__all__ = [
    "EMOJI_MAP",
    "DocumentTransform",
    "TransformOptions",
    "apply_transforms",
    "build_transform_pipeline",
    "canonicalize_whitespace",
    "compose_transforms",
    "normalize_description_lists",
    "normalize_emojis",
    "normalize_heading_levels",
    "replace_emojis_with_idiomatic",
    "shift_heading_levels",
    "strip_horizontal_rules",
    "transform_document",
    "transform_grilling_questions",
    "truncate_preview",
]
