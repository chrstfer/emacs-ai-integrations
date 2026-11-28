# [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/agent-doc-transforms.org::org-emit][org-emit]]
"""Org-mode vertical-slice layout emitter for canonical IR AST nodes."""

import re
import textwrap
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, assert_never

from agent_doc_transforms.formats.org.schema import (
    ORG_BRACKET_LINK_RE,
    OrgEmitStyle,
    escape_org_block_line,
    format_org_link,
)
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

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

type _UnitKind = Literal["headline", "keyword", "body"]
type _PrevKind = Literal["preamble", "headline", "keyword", "body"] | None

_ORG_VERBATIM_SPAN_PAT = r"(?<![\w=])=(?!\s)[^=\n]+?(?<!\s)=(?![\w=])"
_CELL_CHUNK_RE = re.compile(
    rf"(?:{ORG_BRACKET_LINK_RE.pattern}|{_ORG_VERBATIM_SPAN_PAT}|\S)+"
)


@dataclass(frozen=True, slots=True)
class _EmittedUnit:
    kind: _UnitKind
    lines: tuple[str, ...]
    level: int = 0


def _emit_inline_node(
    node: InlineObject,
    style: OrgEmitStyle,
    *,
    multiline: bool,
) -> str:
    match node:
        case Text():
            return node.value
        case Bold():
            inner = emit_org_inline(node.children, style, multiline=multiline)
            return f"*{inner}*" if node.children else ""
        case Italic():
            inner = emit_org_inline(node.children, style, multiline=multiline)
            return f"/{inner}/" if node.children else ""
        case StrikeThrough():
            inner = emit_org_inline(node.children, style, multiline=multiline)
            return f"+{inner}+" if node.children else ""
        case Code():
            return f"~{node.value}~"
        case Verbatim():
            return f"={node.value}="
        case FootnoteReference():
            return f"[fn:{node.label}]"
        case LineBreak():
            return "\\\\\n" if multiline else " "
        case Link():
            if style.prefer_raw_links and node.raw:
                return node.raw
            label_str: str | None
            if node.label is None:
                label_str = None
            elif isinstance(node.label, str):
                label_str = node.label or None
            else:
                rendered = emit_org_inline(node.label, style, multiline=False)
                label_str = rendered or None
            return format_org_link(node.target, label_str)
        case _:
            assert_never(node)


def emit_org_inline(
    inlines: SecondaryString | InlineObject,
    style: OrgEmitStyle | None = None,
    *,
    multiline: bool = True,
) -> str:
    """Serialize an inline IR object or SecondaryString into Org-mode markup."""
    eff_style = style or OrgEmitStyle()
    if isinstance(inlines, tuple):
        return "".join(
            _emit_inline_node(item, eff_style, multiline=multiline) for item in inlines
        )
    return _emit_inline_node(inlines, eff_style, multiline=multiline)


def _format_node_property(prop: NodeProperty) -> str:
    return f":{prop.key}: {prop.value}" if prop.value else f":{prop.key}:"


def _format_property_drawer(
    drawer: PropertyDrawer,
    style: OrgEmitStyle,
) -> list[str]:
    if not drawer.properties and not style.emit_empty_property_drawers:
        return []
    return [
        ":PROPERTIES:",
        *(_format_node_property(p) for p in drawer.properties),
        ":END:",
    ]


def _format_keyword(kw: Keyword) -> str:
    return f"#+{kw.key}: {kw.value}" if kw.value else f"#+{kw.key}:"


def _format_headline_line(headline: Headline, style: OrgEmitStyle) -> str:
    stars = "*" * headline.level
    todo = f" {headline.todo_keyword}" if headline.todo_keyword else ""
    prio = ""
    if headline.priority:
        clean_prio = headline.priority.removeprefix("[#").removesuffix("]")
        if clean_prio:
            prio = f" [#{clean_prio}]"
    title_str = emit_org_inline(headline.title, style, multiline=False)
    title = f" {title_str}" if title_str else ""
    tags = f" :{':'.join(headline.tags)}:" if headline.tags else ""
    return f"{stars}{todo}{prio}{title}{tags}"


def _flatten_sections(blocks: Iterable[BlockElement]) -> Iterator[BlockElement]:
    for block in blocks:
        if isinstance(block, Section):
            yield from _flatten_sections(block.children)
        else:
            yield block


def _allocate_table_el_widths(
    natural_widths: list[int],
    max_table_width: int | None,
) -> list[int]:
    col_count = len(natural_widths)
    if col_count == 0:
        return []
    overhead = 3 * col_count + 1
    if max_table_width is None or sum(natural_widths) + overhead <= max_table_width:
        return list(natural_widths)

    budget = max_table_width - overhead
    if budget <= col_count:
        return [1] * col_count

    allocated = [0] * col_count
    remaining = list(range(col_count))
    remaining_budget = budget

    while remaining:
        rem_count = len(remaining)
        narrow = [
            idx
            for idx in remaining
            if natural_widths[idx] * rem_count <= remaining_budget
        ]
        if not narrow:
            break
        for idx in narrow:
            allocated[idx] = natural_widths[idx]
            remaining_budget -= natural_widths[idx]
        remaining = [idx for idx in remaining if allocated[idx] == 0]

    if not remaining:
        return allocated

    min_floor = 4
    floors = {idx: min(natural_widths[idx], min_floor) for idx in remaining}
    if sum(floors.values()) > remaining_budget:
        floors = {idx: 1 for idx in remaining}

    extra_budget = remaining_budget - sum(floors.values())
    excess = {idx: natural_widths[idx] - floors[idx] for idx in remaining}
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
        if allocated[idx] < natural_widths[idx]:
            allocated[idx] += 1

    return allocated


def _wrap_table_el_cell(cell: str, width: int) -> list[str]:
    stripped = cell.strip()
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
        if len(chunk) <= width or ORG_BRACKET_LINK_RE.search(chunk):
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


def _render_table_lines(table: Table, style: OrgEmitStyle) -> list[str]:
    effective_style = style.table_style or table.style
    if effective_style == "table.el":
        if (
            table.style == "table.el"
            and table.raw.strip()
            and style.table_style in (None, "table.el")
        ):
            return table.raw.rstrip("\n").split("\n")

        data_rows = [
            [
                emit_org_inline(cell.content, style, multiline=False)
                for cell in row.cells
            ]
            for row in table.rows
            if not row.is_rule
        ]
        if not data_rows:
            return []
        col_count = max(len(r) for r in data_rows)
        if col_count == 0:
            return []
        padded = [r + [""] * (col_count - len(r)) for r in data_rows]
        natural_widths = [
            max(1, *(len(row[col]) for row in padded)) for col in range(col_count)
        ]

        overhead = 3 * col_count + 1
        needs_wrap = (
            style.max_table_width is not None
            and sum(natural_widths) + overhead > style.max_table_width
        )
        if not needs_wrap:
            wrapped_rows = [[[cell] for cell in row] for row in padded]
            widths = natural_widths
        else:
            target_widths = _allocate_table_el_widths(
                natural_widths, style.max_table_width
            )
            wrapped_rows = [
                [
                    _wrap_table_el_cell(row[col], target_widths[col])
                    for col in range(col_count)
                ]
                for row in padded
            ]
            widths = [
                max(1, *(len(line) for row in wrapped_rows for line in row[col]))
                for col in range(col_count)
            ]
            for col in range(col_count):
                if widths[col] > target_widths[col]:
                    for row_idx, row in enumerate(padded):
                        wrapped_rows[row_idx][col] = _wrap_table_el_cell(
                            row[col], widths[col]
                        )
                    widths[col] = max(
                        1, *(len(line) for row in wrapped_rows for line in row[col])
                    )

        border = "+" + "+".join("-" * (w + 2) for w in widths) + "+"
        out: list[str] = [border]
        for wrapped_row in wrapped_rows:
            row_height = max(len(cell_lines) for cell_lines in wrapped_row)
            for line_idx in range(row_height):
                cells = [
                    wrapped_row[col][line_idx]
                    if line_idx < len(wrapped_row[col])
                    else ""
                    for col in range(col_count)
                ]
                inner = " | ".join(
                    cell.ljust(widths[idx]) for idx, cell in enumerate(cells)
                )
                out.append(f"| {inner} |")
            out.append(border)
        return out

    # Org pipe table
    rendered_cells: list[tuple[bool, bool, list[str]]] = []
    col_count = 0
    for table_row in table.rows:
        if table_row.is_rule:
            rendered_cells.append((True, False, []))
        else:
            row_strs = [
                emit_org_inline(cell.content, style, multiline=False)
                for cell in table_row.cells
            ]
            col_count = max(col_count, len(row_strs))
            rendered_cells.append((False, table_row.is_header, row_strs))

    if col_count == 0:
        return []

    widths = [style.org_table_min_col_width] * col_count
    for is_rule, _, row_strs in rendered_cells:
        if not is_rule:
            for col_idx, cell_str in enumerate(row_strs):
                widths[col_idx] = max(widths[col_idx], len(cell_str))

    separator = "|" + "+".join("-" * (w + 2) for w in widths) + "|"
    out_org: list[str] = []
    total_rows = len(rendered_cells)
    for idx, (is_rule, is_header, row_strs) in enumerate(rendered_cells):
        if is_rule:
            out_org.append(separator)
        else:
            padded_row = row_strs + [""] * (col_count - len(row_strs))
            inner = " | ".join(padded_row[c].ljust(widths[c]) for c in range(col_count))
            out_org.append(f"| {inner} |")
            if is_header:
                next_is_rule_or_header = idx + 1 < total_rows and (
                    rendered_cells[idx + 1][0] or rendered_cells[idx + 1][1]
                )
                if not next_is_rule_or_header:
                    out_org.append(separator)
    return out_org


def _render_list_item_lines(
    item: ListItem,
    *,
    bullet: str,
    indent: str,
    style: OrgEmitStyle,
) -> list[str]:
    cb_map = {"on": "[X] ", "off": "[ ] ", "trans": "[-] "}
    cb = cb_map.get(item.checkbox, "") if item.checkbox is not None else ""
    tag_str = emit_org_inline(item.tag, style, multiline=False) if item.tag else ""

    flat_children = list(_flatten_sections(item.children))
    first_lines: list[str] = []
    rest_blocks: list[BlockElement] = flat_children
    if flat_children and isinstance(flat_children[0], Paragraph):
        first_text = emit_org_inline(flat_children[0].children, style, multiline=True)
        first_lines = first_text.split("\n") if first_text else []
        rest_blocks = flat_children[1:]

    cont_indent = indent + " " * (len(bullet) + 1)
    prefix = f"{indent}{bullet} {cb}"

    lines: list[str] = []
    if tag_str:
        if first_lines and first_lines[0]:
            lines.append(f"{prefix}{tag_str} :: {first_lines[0]}")
        else:
            lines.append(f"{prefix}{tag_str} ::")
    elif first_lines and first_lines[0]:
        lines.append(f"{prefix}{first_lines[0]}")
    else:
        lines.append(prefix.rstrip())

    for extra in first_lines[1:]:
        lines.append(f"{cont_indent}{extra}" if extra else "")

    has_first_body = bool(first_lines and first_lines[0])
    for block_idx, block in enumerate(rest_blocks):
        if isinstance(block, PlainList):
            lines.extend(
                _render_plain_list_lines(
                    block,
                    indent=indent + " " * style.list_indent_step,
                    style=style,
                )
            )
            continue
        if has_first_body or block_idx > 0:
            lines.append("")
        rendered = _render_single_block_lines(block, style)
        for rline in rendered:
            lines.append(f"{cont_indent}{rline}" if rline else "")
    return lines


def _render_plain_list_lines(
    plist: PlainList,
    *,
    indent: str,
    style: OrgEmitStyle,
) -> list[str]:
    lines: list[str] = []
    for idx, item in enumerate(plist.items, start=1):
        if plist.ordered:
            is_ordered_marker = bool(
                item.bullet and len(item.bullet) >= 2 and item.bullet[:-1].isdigit()
            )
            bullet = item.bullet if is_ordered_marker else f"{idx}."
        else:
            bullet = item.bullet or "-"
            if style.normalize_star_list_bullets and bullet == "*":
                bullet = "-"
        lines.extend(
            _render_list_item_lines(item, bullet=bullet, indent=indent, style=style)
        )
    return lines


def _render_src_block_lines(block: SrcBlock, style: OrgEmitStyle) -> list[str]:
    begin_kw = "#+begin_src" if style.lowercase_blocks else "#+BEGIN_SRC"
    end_kw = "#+end_src" if style.lowercase_blocks else "#+END_SRC"
    header = begin_kw
    if block.language:
        header = f"{header} {block.language}"
    if block.parameters:
        header = f"{header} {block.parameters}"
    body_lines = block.body.splitlines() if block.body else []
    if style.escape_src_lines:
        body_lines = [escape_org_block_line(ln) for ln in body_lines]
    return [header, *body_lines, end_kw]


def _render_quote_block_lines(block: QuoteBlock, style: OrgEmitStyle) -> list[str]:
    begin_kw = "#+begin_quote" if style.lowercase_blocks else "#+BEGIN_QUOTE"
    end_kw = "#+end_quote" if style.lowercase_blocks else "#+END_QUOTE"
    inner_units = list(_iter_block_units(block.children, style))
    inner_lines = _assemble_units(inner_units, style, initial_prev=None)
    if style.escape_quote_lines:
        inner_lines = [escape_org_block_line(ln) for ln in inner_lines]
    return [begin_kw, *inner_lines, end_kw]


def _render_footnote_def_lines(
    fn: FootnoteDefinition,
    style: OrgEmitStyle,
) -> list[str]:
    flat = list(_flatten_sections(fn.content))
    if not flat:
        return [f"[fn:{fn.label}]"]
    if isinstance(flat[0], Paragraph):
        first_text = emit_org_inline(flat[0].children, style, multiline=True)
        head_line = (
            f"[fn:{fn.label}] {first_text}" if first_text else f"[fn:{fn.label}]"
        )
        out = head_line.split("\n")
        if len(flat) > 1:
            rest_units = list(_iter_block_units(flat[1:], style))
            out.append("")
            out.extend(_assemble_units(rest_units, style, initial_prev=None))
        return out
    rest_units = list(_iter_block_units(flat, style))
    return [f"[fn:{fn.label}]", *_assemble_units(rest_units, style, initial_prev=None)]


def _render_raw_block_lines(block: RawBlock, style: OrgEmitStyle) -> list[str]:
    raw_lines = block.content.split("\n") if block.content else []
    if block.kind in ("example", "verbatim"):
        begin_prefix = f"#+begin_{block.kind}"
        if raw_lines and raw_lines[0].lstrip().lower().startswith(begin_prefix):
            if style.escape_src_lines and len(raw_lines) >= 2:
                end_prefix = f"#+end_{block.kind}"
                end_is_closing = raw_lines[-1].lstrip().lower().startswith(end_prefix)
                inner_slice = raw_lines[1:-1] if end_is_closing else raw_lines[1:]
                escaped = [escape_org_block_line(ln) for ln in inner_slice]
                return (
                    [raw_lines[0], *escaped, raw_lines[-1]]
                    if end_is_closing
                    else [raw_lines[0], *escaped]
                )
            return raw_lines
        tag = block.kind if style.lowercase_blocks else block.kind.upper()
        begin_tag = f"#+begin_{tag}" if style.lowercase_blocks else f"#+BEGIN_{tag}"
        end_tag = f"#+end_{tag}" if style.lowercase_blocks else f"#+END_{tag}"
        inner = (
            [escape_org_block_line(ln) for ln in raw_lines]
            if style.escape_src_lines
            else raw_lines
        )
        return [begin_tag, *inner, end_tag]
    return raw_lines


def _render_single_block_lines(
    block: BlockElement,
    style: OrgEmitStyle,
) -> list[str]:
    match block:
        case Paragraph():
            text = emit_org_inline(block.children, style, multiline=True)
            return text.split("\n") if text else [""]
        case Keyword():
            return [_format_keyword(block)]
        case PropertyDrawer():
            return _format_property_drawer(block, style)
        case NodeProperty():
            return [_format_node_property(block)]
        case SrcBlock():
            return _render_src_block_lines(block, style)
        case QuoteBlock():
            return _render_quote_block_lines(block, style)
        case HorizontalRule():
            return [] if style.strip_horizontal_rules else ["-----"]
        case PlainList():
            return _render_plain_list_lines(block, indent="", style=style)
        case ListItem():
            return _render_list_item_lines(
                block, bullet=block.bullet or "-", indent="", style=style
            )
        case Table():
            return _render_table_lines(block, style)
        case TableRow():
            if block.is_rule:
                return ["|---+---|"]
            cells = [
                emit_org_inline(c.content, style, multiline=False) for c in block.cells
            ]
            return [f"| {' | '.join(cells)} |"] if cells else []
        case TableCell():
            return [emit_org_inline(block.content, style, multiline=False)]
        case FootnoteDefinition():
            return _render_footnote_def_lines(block, style)
        case RawBlock():
            return _render_raw_block_lines(block, style)
        case Headline() | Section():
            units = list(_iter_block_units((block,), style))
            return _assemble_units(units, style, initial_prev=None)
        case _:
            assert_never(block)


def _iter_block_units(
    blocks: Iterable[BlockElement],
    style: OrgEmitStyle,
) -> Iterator[_EmittedUnit]:
    for block in _flatten_sections(blocks):
        if isinstance(block, HorizontalRule) and style.strip_horizontal_rules:
            continue
        if (
            isinstance(block, PropertyDrawer)
            and not block.properties
            and not style.emit_empty_property_drawers
        ):
            continue
        if isinstance(block, Headline):
            head_lines = [_format_headline_line(block, style)]
            if block.properties is not None:
                head_lines.extend(_format_property_drawer(block.properties, style))
            yield _EmittedUnit(
                kind="headline", lines=tuple(head_lines), level=block.level
            )
            yield from _iter_block_units(block.children, style)
            continue
        if isinstance(block, Keyword):
            yield _EmittedUnit(kind="keyword", lines=(_format_keyword(block),))
            continue
        rendered = _render_single_block_lines(block, style)
        if rendered:
            yield _EmittedUnit(kind="body", lines=tuple(rendered))


def _assemble_units(
    units: Iterable[_EmittedUnit],
    style: OrgEmitStyle,
    *,
    initial_prev: _PrevKind,
) -> list[str]:
    out: list[str] = []
    prev_kind: _PrevKind = initial_prev
    last_heading_level: int | None = None

    for unit in units:
        blank_count = 0
        if prev_kind is not None:
            if unit.kind == "headline":
                if prev_kind == "preamble":
                    blank_count = 1
                elif (
                    prev_kind == "headline"
                    and last_heading_level is not None
                    and unit.level > last_heading_level
                ):
                    blank_count = 0
                elif (
                    last_heading_level is not None and unit.level == last_heading_level
                ):
                    blank_count = style.sibling_heading_blank_lines
                elif last_heading_level is not None and unit.level < last_heading_level:
                    blank_count = style.shallower_heading_blank_lines
                elif last_heading_level is not None and unit.level > last_heading_level:
                    blank_count = style.parent_body_to_child_blank_lines
                else:
                    blank_count = 1
            elif unit.kind == "keyword":
                blank_count = 0 if prev_kind in ("headline", "keyword") else 1
            else:  # unit.kind == "body"
                blank_count = 0 if prev_kind in ("headline", "keyword") else 1

        if blank_count > 0:
            out.extend([""] * blank_count)
        out.extend(unit.lines)

        prev_kind = unit.kind
        if unit.kind == "headline":
            last_heading_level = unit.level

    return out


def emit_org_block(
    node: BlockElement,
    style: OrgEmitStyle | None = None,
) -> str:
    """Serialize a single canonical IR BlockElement into Org-mode text."""
    eff_style = style or OrgEmitStyle()
    return "\n".join(_render_single_block_lines(node, eff_style))


def emit_org(
    doc: Document,
    style: OrgEmitStyle | None = None,
) -> str:
    """Serialize a canonical IR Document into UTF-8 Org-mode text."""
    eff_style = style or OrgEmitStyle()
    preamble_lines: list[str] = []
    remaining_children: tuple[BlockElement, ...] = doc.children

    if (
        remaining_children
        and isinstance(remaining_children[0], RawBlock)
        and remaining_children[0].kind == "comment"
        and remaining_children[0].content.lstrip().startswith("# -*-")
    ):
        preamble_lines.extend(remaining_children[0].content.split("\n"))
        remaining_children = remaining_children[1:]

    if doc.properties is not None:
        preamble_lines.extend(_format_property_drawer(doc.properties, eff_style))

    for kw in doc.keywords:
        preamble_lines.append(_format_keyword(kw))

    initial_prev: _PrevKind = "preamble" if preamble_lines else None
    body_units = list(_iter_block_units(remaining_children, eff_style))
    body_lines = _assemble_units(body_units, eff_style, initial_prev=initial_prev)

    all_lines: list[str] = [*preamble_lines, *body_lines]

    if doc.footnotes:
        if all_lines:
            all_lines.append("")
        for idx, fn in enumerate(doc.footnotes):
            if idx > 0:
                all_lines.append("")
            all_lines.extend(_render_footnote_def_lines(fn, eff_style))

    result = "\n".join(all_lines)
    if eff_style.trailing_newline and result and not result.endswith("\n"):
        result += "\n"
    return result


__all__ = ["emit_org", "emit_org_block", "emit_org_inline"]
# org-emit ends here
