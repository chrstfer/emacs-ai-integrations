# [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/agent-doc-transforms.org::gfm-table-el][gfm-table-el]]
"""Width-aware table.el ASCII grid renderer and [fn:tbl-N] link extractor."""

import re
import textwrap
from dataclasses import replace
from typing import TYPE_CHECKING, assert_never

from agent_doc_transforms.formats.gfm.schema import (
    TableElOptions,
    TableElRenderResult,
)
from agent_doc_transforms.ir import (
    Bold,
    Code,
    Document,
    FootnoteDefinition,
    FootnoteReference,
    Headline,
    Italic,
    LineBreak,
    Link,
    ListItem,
    Paragraph,
    PlainList,
    QuoteBlock,
    Section,
    StrikeThrough,
    Table,
    TableCell,
    TableRow,
    Text,
    Verbatim,
    walk,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from agent_doc_transforms.ir import BlockElement, InlineObject, SecondaryString

# Construct Org bracket-link regexes using split string literals
# so org-babel-detangle never mistakes source code for a tangled link.
_OPEN_LINK = "[" + "["
_MID_LINK = "]" + "["
_CLOSE_LINK = "]" + "]"

_ORG_LINK_PAT = r"\[" r"\[" r"[^\[\]\n]+" r"(?:\]" r"\[" r"[^\[\]\n]+)?" r"\]" r"\]"
_ORG_VERBATIM_PAT = r"(?<![\w=])=(?!\s)[^=\n]+?(?<!\s)=(?![\w=])"
_ORG_CODE_PAT = r"(?<![\w~])~(?!\s)[^~\n]+?(?<!\s)~(?![\w~])"
_ORG_FOOTNOTE_PAT = r"\[fn:[^\s\[\]]+\]"

_ORG_LINK_RE = re.compile(_ORG_LINK_PAT)
_ORG_FOOTNOTE_RE = re.compile(_ORG_FOOTNOTE_PAT)
_CELL_CHUNK_RE = re.compile(
    rf"(?:{_ORG_LINK_PAT}|{_ORG_VERBATIM_PAT}|{_ORG_CODE_PAT}|{_ORG_FOOTNOTE_PAT}|\S)+"
)


def _render_inline_object_org(node: InlineObject) -> str:
    """Render a single IR inline object to Org-mode text for cell width/grid use."""
    match node:
        case Text():
            return node.value
        case Bold():
            return f"*{_render_inline_org(node.children)}*"
        case Italic():
            return f"/{_render_inline_org(node.children)}/"
        case Code():
            return f"~{node.value}~"
        case Verbatim():
            return f"={node.value}="
        case StrikeThrough():
            return f"+{_render_inline_org(node.children)}+"
        case Link():
            if isinstance(node.label, tuple):
                label_text = _render_inline_org(node.label)
            elif isinstance(node.label, str):
                label_text = node.label
            else:
                label_text = ""
            if label_text:
                return f"{_OPEN_LINK}{node.target}{_MID_LINK}{label_text}{_CLOSE_LINK}"
            return f"{_OPEN_LINK}{node.target}{_CLOSE_LINK}"
        case FootnoteReference():
            return f"[fn:{node.label}]"
        case LineBreak():
            return " "
        case _:
            assert_never(node)


def _render_inline_org(inlines: SecondaryString) -> str:
    """Render an IR SecondaryString to Org-mode inline text."""
    return "".join(_render_inline_object_org(item) for item in inlines)


def allocate_table_el_widths(
    natural_widths: Sequence[int],
    max_table_width: int | None,
    *,
    min_column_floor: int = 4,
) -> list[int]:
    """Allocate per-column content widths within ``max_table_width``."""
    if min_column_floor < 1:
        msg = f"min_column_floor must be >= 1, got {min_column_floor}"
        raise ValueError(msg)
    if max_table_width is not None and max_table_width < 1:
        msg = f"max_table_width must be >= 1 or None, got {max_table_width}"
        raise ValueError(msg)

    col_count = len(natural_widths)
    if col_count == 0:
        return []

    widths = [max(1, w) for w in natural_widths]
    overhead = 3 * col_count + 1
    if max_table_width is None or sum(widths) + overhead <= max_table_width:
        return widths

    budget = max_table_width - overhead
    if budget <= col_count:
        return [1] * col_count

    allocated = [0] * col_count
    remaining = list(range(col_count))
    remaining_budget = budget

    # Lock columns whose natural width already fits within an equal share.
    while remaining:
        rem_count = len(remaining)
        narrow = [
            idx for idx in remaining if widths[idx] * rem_count <= remaining_budget
        ]
        if not narrow:
            break
        locked = set(narrow)
        for idx in narrow:
            allocated[idx] = widths[idx]
            remaining_budget -= widths[idx]
        remaining = [idx for idx in remaining if idx not in locked]

    if not remaining:
        return allocated

    floors = {idx: min(widths[idx], min_column_floor) for idx in remaining}
    if sum(floors.values()) > remaining_budget:
        floors = {idx: 1 for idx in remaining}

    extra_budget = remaining_budget - sum(floors.values())
    excess = {idx: widths[idx] - floors[idx] for idx in remaining}
    total_excess = sum(excess.values())

    if total_excess <= 0 or extra_budget <= 0:
        for idx in remaining:
            allocated[idx] = floors[idx]
        return allocated

    remainders: list[tuple[int, int]] = []
    used_extra = 0
    for idx in remaining:
        whole, rem = divmod(extra_budget * excess[idx], total_excess)
        allocated[idx] = floors[idx] + whole
        used_extra += whole
        remainders.append((rem, idx))

    leftover = extra_budget - used_extra
    remainders.sort(key=lambda pair: (-pair[0], pair[1]))
    for _, idx in remainders[: max(0, leftover)]:
        if allocated[idx] < widths[idx]:
            allocated[idx] += 1

    return allocated


def wrap_table_el_cell(text: str, width: int) -> list[str]:
    """Wrap cell text to ``width`` keeping links, verbatim, code, and notes atomic."""
    if width < 1:
        msg = f"width must be >= 1, got {width}"
        raise ValueError(msg)

    stripped = text.strip()
    if not stripped:
        return [""]
    if len(stripped) <= width:
        return [stripped]

    chunks = [m.group(0) for m in _CELL_CHUNK_RE.finditer(stripped)]
    if not chunks:
        return [""]

    lines: list[str] = []
    current = ""

    for chunk in chunks:
        if current and len(current) + 1 + len(chunk) <= width:
            current = f"{current} {chunk}"
            continue

        if current:
            lines.append(current)

        if (
            len(chunk) <= width
            or _ORG_LINK_RE.search(chunk)
            or _ORG_FOOTNOTE_RE.search(chunk)
        ):
            current = chunk
        else:
            wrapped = textwrap.wrap(
                chunk,
                width=width,
                break_long_words=True,
                break_on_hyphens=True,
            )
            lines.extend(wrapped[:-1])
            current = wrapped[-1] if wrapped else ""

    if current:
        lines.append(current)
    return lines or [""]


def _replace_overflow_links_in_inlines(
    inlines: SecondaryString,
    col_width: int,
    prefix: str,
    next_idx: int,
    footnotes: list[FootnoteDefinition],
) -> tuple[SecondaryString, int, bool]:
    """Replace any Link whose Org rendering exceeds ``col_width`` with a footnote."""
    out: list[InlineObject] = []
    changed = False
    for node in inlines:
        match node:
            case Link():
                rendered_link = _render_inline_object_org(node)
                if len(rendered_link) > col_width:
                    label = f"{prefix}-{next_idx}"
                    next_idx += 1
                    footnotes.append(
                        FootnoteDefinition(
                            label=label,
                            content=(Paragraph(children=(node,)),),
                        )
                    )
                    out.append(FootnoteReference(label=label))
                    changed = True
                else:
                    out.append(node)
            case Bold() | Italic() | StrikeThrough():
                new_children, next_idx, child_changed = (
                    _replace_overflow_links_in_inlines(
                        node.children,
                        col_width,
                        prefix,
                        next_idx,
                        footnotes,
                    )
                )
                if child_changed:
                    out.append(replace(node, children=new_children))
                    changed = True
                else:
                    out.append(node)
            case _:
                out.append(node)
    return (tuple(out) if changed else inlines), next_idx, changed


def render_table_el(
    table: Table,
    options: TableElOptions | None = None,
    *,
    start_footnote_index: int = 1,
) -> TableElRenderResult:
    """Render an IR ``Table`` into a closed ``+---+`` table.el ASCII grid."""
    if start_footnote_index < 1:
        msg = f"start_footnote_index must be >= 1, got {start_footnote_index}"
        raise ValueError(msg)

    opts = options or TableElOptions()
    data_rows = [row for row in table.rows if not row.is_rule]
    if not data_rows:
        return TableElRenderResult(
            table=Table(rows=table.rows, style="table.el", raw=""),
            footnotes=(),
            next_footnote_index=start_footnote_index,
        )

    col_count = max(len(row.cells) for row in data_rows)
    if col_count == 0:
        return TableElRenderResult(
            table=Table(rows=table.rows, style="table.el", raw=""),
            footnotes=(),
            next_footnote_index=start_footnote_index,
        )

    raw_text_rows = [
        [
            _render_inline_org(row.cells[col].content) if col < len(row.cells) else ""
            for col in range(col_count)
        ]
        for row in data_rows
    ]
    natural_widths = [
        max(1, *(len(row[col]) for row in raw_text_rows)) for col in range(col_count)
    ]

    overhead = 3 * col_count + 1
    needs_wrap = (
        opts.max_table_width is not None
        and sum(natural_widths) + overhead > opts.max_table_width
    )

    extracted_footnotes: list[FootnoteDefinition] = []
    next_fn_idx = start_footnote_index
    updated_table_rows: list[TableRow] = []

    if not needs_wrap:
        updated_table_rows = list(table.rows)
        wrapped_rows = [[[cell] for cell in row] for row in raw_text_rows]
        widths = natural_widths
    else:
        target_widths = allocate_table_el_widths(
            natural_widths,
            opts.max_table_width,
            min_column_floor=opts.min_column_floor,
        )
        if opts.extract_overflow_links:
            for row in table.rows:
                if row.is_rule:
                    updated_table_rows.append(row)
                    continue
                new_cells: list[TableCell] = []
                row_changed = False
                for col, cell in enumerate(row.cells):
                    new_content, next_fn_idx, cell_changed = (
                        _replace_overflow_links_in_inlines(
                            cell.content,
                            target_widths[col],
                            opts.footnote_prefix,
                            next_fn_idx,
                            extracted_footnotes,
                        )
                    )
                    if cell_changed:
                        new_cells.append(TableCell(content=new_content))
                        row_changed = True
                    else:
                        new_cells.append(cell)
                updated_table_rows.append(
                    replace(row, cells=tuple(new_cells)) if row_changed else row
                )
        else:
            updated_table_rows = list(table.rows)

        updated_data_rows = [row for row in updated_table_rows if not row.is_rule]
        recomputed_rows = [
            [
                _render_inline_org(row.cells[col].content)
                if col < len(row.cells)
                else ""
                for col in range(col_count)
            ]
            for row in updated_data_rows
        ]
        wrapped_rows = [
            [
                wrap_table_el_cell(row[col], target_widths[col])
                for col in range(col_count)
            ]
            for row in recomputed_rows
        ]
        widths = [
            max(1, *(len(line) for row in wrapped_rows for line in row[col]))
            for col in range(col_count)
        ]
        for col in range(col_count):
            if widths[col] > target_widths[col]:
                for row_idx, recomputed_row in enumerate(recomputed_rows):
                    wrapped_rows[row_idx][col] = wrap_table_el_cell(
                        recomputed_row[col], widths[col]
                    )
                widths[col] = max(
                    1, *(len(line) for row in wrapped_rows for line in row[col])
                )

    border = "+" + "+".join("-" * (w + 2) for w in widths) + "+"
    grid_lines: list[str] = [border]
    for wrapped_row in wrapped_rows:
        row_height = max(len(cell_lines) for cell_lines in wrapped_row)
        for line_idx in range(row_height):
            cells = [
                wrapped_row[col][line_idx] if line_idx < len(wrapped_row[col]) else ""
                for col in range(col_count)
            ]
            inner = " | ".join(
                cell.ljust(widths[idx]) for idx, cell in enumerate(cells)
            )
            grid_lines.append(f"| {inner} |")
        grid_lines.append(border)

    rendered_table = Table(
        rows=tuple(updated_table_rows),
        style="table.el",
        raw="\n".join(grid_lines),
    )
    return TableElRenderResult(
        table=rendered_table,
        footnotes=tuple(extracted_footnotes),
        next_footnote_index=next_fn_idx,
    )


def _next_free_footnote_index(doc: Document, prefix: str) -> int:
    """Return 1-based start index avoiding collisions with existing prefixed labels."""
    pattern = re.compile(rf"^{re.escape(prefix)}-(\d+)$")
    max_used = 0
    for fn_def in doc.footnotes:
        matched = pattern.match(fn_def.label)
        if matched:
            max_used = max(max_used, int(matched.group(1)))
    for fn_ref in walk(doc):
        if isinstance(fn_ref, FootnoteReference):
            matched = pattern.match(fn_ref.label)
            if matched:
                max_used = max(max_used, int(matched.group(1)))
    return max_used + 1


def _rewrite_block_tables(
    block: BlockElement,
    opts: TableElOptions,
    next_idx: int,
    collected_footnotes: list[FootnoteDefinition],
) -> tuple[BlockElement, int]:
    """Recursively render Table nodes inside ``block`` in document pre-order."""
    match block:
        case Table():
            res = render_table_el(block, opts, start_footnote_index=next_idx)
            collected_footnotes.extend(res.footnotes)
            return res.table, res.next_footnote_index
        case Headline() | Section() | QuoteBlock():
            new_children: list[BlockElement] = []
            changed = False
            for child in block.children:
                new_child, next_idx = _rewrite_block_tables(
                    child, opts, next_idx, collected_footnotes
                )
                if new_child is not child:
                    changed = True
                new_children.append(new_child)
            if changed:
                return replace(block, children=tuple(new_children)), next_idx
            return block, next_idx
        case PlainList():
            new_items: list[ListItem] = []
            list_changed = False
            for item in block.items:
                item_children: list[BlockElement] = []
                item_changed = False
                for child in item.children:
                    new_child, next_idx = _rewrite_block_tables(
                        child, opts, next_idx, collected_footnotes
                    )
                    if new_child is not child:
                        item_changed = True
                    item_children.append(new_child)
                if item_changed:
                    new_items.append(replace(item, children=tuple(item_children)))
                    list_changed = True
                else:
                    new_items.append(item)
            if list_changed:
                return replace(block, items=tuple(new_items)), next_idx
            return block, next_idx
        case ListItem():
            item_children = []
            item_changed = False
            for child in block.children:
                new_child, next_idx = _rewrite_block_tables(
                    child, opts, next_idx, collected_footnotes
                )
                if new_child is not child:
                    item_changed = True
                item_children.append(new_child)
            if item_changed:
                return replace(block, children=tuple(item_children)), next_idx
            return block, next_idx
        case FootnoteDefinition():
            fn_children: list[BlockElement] = []
            fn_changed = False
            for child in block.content:
                new_child, next_idx = _rewrite_block_tables(
                    child, opts, next_idx, collected_footnotes
                )
                if new_child is not child:
                    fn_changed = True
                fn_children.append(new_child)
            if fn_changed:
                return replace(block, content=tuple(fn_children)), next_idx
            return block, next_idx
        case _:
            return block, next_idx


def render_document_tables_as_table_el(
    doc: Document,
    options: TableElOptions | None = None,
) -> Document:
    """Render all tables in ``doc`` as table.el grids with document-unique footnotes."""
    opts = options or TableElOptions()
    next_idx = _next_free_footnote_index(doc, opts.footnote_prefix)
    collected_footnotes: list[FootnoteDefinition] = []

    new_children: list[BlockElement] = []
    children_changed = False
    for child in doc.children:
        new_child, next_idx = _rewrite_block_tables(
            child, opts, next_idx, collected_footnotes
        )
        if new_child is not child:
            children_changed = True
        new_children.append(new_child)

    if not children_changed and not collected_footnotes:
        return doc

    return replace(
        doc,
        children=tuple(new_children) if children_changed else doc.children,
        footnotes=doc.footnotes + tuple(collected_footnotes),
    )


__all__ = [
    "allocate_table_el_widths",
    "render_document_tables_as_table_el",
    "render_table_el",
    "wrap_table_el_cell",
]
# gfm-table-el ends here
