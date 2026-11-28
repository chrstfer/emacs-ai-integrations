# [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/agent-doc-transforms.org::gfm-parse][gfm-parse]]
"""Pure zero-I/O GitHub Flavored Markdown parser producing canonical IR nodes."""

import re
from dataclasses import replace
from typing import TYPE_CHECKING

from agent_doc_transforms.formats.gfm.schema import GfmParseOptions, TableElOptions
from agent_doc_transforms.formats.gfm.table_el import render_document_tables_as_table_el
from agent_doc_transforms.ir import (
    Bold,
    CheckboxState,
    Document,
    Headline,
    HorizontalRule,
    Italic,
    Link,
    ListItem,
    Paragraph,
    PlainList,
    QuoteBlock,
    SrcBlock,
    StrikeThrough,
    Table,
    TableCell,
    TableRow,
    Text,
    Verbatim,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from agent_doc_transforms.ir import BlockElement, InlineObject, SecondaryString

_FENCE_OPEN_RE = re.compile(r"^([ \t]{0,3})(`{3,}|~{3,})[ \t]*([^\s`~]*).*$")
_HEADING_RE = re.compile(r"^[ \t]{0,3}(#{1,6})[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*$")
_HEADING_EMPTY_RE = re.compile(r"^[ \t]{0,3}(#{1,6})[ \t]*$")
_HR_RE = re.compile(r"^[ \t]{0,3}(?:(?:\*[ \t]*){3,}|(?:-[ \t]*){3,}|(?:_[ \t]*){3,})$")
_BLOCKQUOTE_RE = re.compile(r"^[ \t]{0,3}> ?(.*)$")
_TABLE_SEP_RE = re.compile(
    r"^[ \t]*\|?[ \t]*:?-+:?[ \t]*(?:\|[ \t]*:?-+:?[ \t]*)+\|?[ \t]*$"
    r"|^[ \t]*\|[ \t]*:?-+:?[ \t]*\|[ \t]*$"
)
_UNORDERED_LIST_RE = re.compile(r"^([ \t]*)([-*+])[ \t]+(.*)$")
_ORDERED_LIST_RE = re.compile(r"^([ \t]*)(\d+)[.)][ \t]+(.*)$")
_TASK_BOX_RE = re.compile(r"^\[([ xX])\](?:[ \t]+(.*)|$)$")

_FILE_URL_LINE_RE = re.compile(r"^file://(/.*?)#L(\d+)(?:-L\d+)?$")
_FILE_URL_RE = re.compile(r"^file://(/.*)$")

_BOLD_ITALIC_RE = re.compile(r"(?<!\*)\*\*\*(?!\s)(.+?)(?<!\s)\*\*\*(?!\*)")
_BOLD_STAR_RE = re.compile(r"(?<!\*)\*\*(?!\s)(.+?)(?<!\s)\*\*(?!\*)")
_BOLD_UNDER_RE = re.compile(r"(?<![\w\\])__(?!\s)(.+?)(?<!\s)__(?!\w)")
_STRIKE_RE = re.compile(r"(?<!~)~~(?!\s)(.+?)(?<!\s)~~(?!~)")
_ITALIC_STAR_RE = re.compile(r"(?<!\*)\*(?!\s)(.+?)(?<!\s)\*(?!\*)")
_ITALIC_UNDER_RE = re.compile(r"(?<![\w\\])_(?!\s)(.+?)(?<!\s)_(?!\w)")
_TOKEN_RE = re.compile(r"\x00GFMTOK(\d+)\x00")


def _coalesce_inlines(nodes: Sequence[InlineObject]) -> SecondaryString:
    """Merge adjacent Text nodes and drop empty Text spans."""
    out: list[InlineObject] = []
    for node in nodes:
        if isinstance(node, Text):
            if not node.value:
                continue
            if out and isinstance(out[-1], Text):
                out[-1] = Text(value=out[-1].value + node.value)
            else:
                out.append(node)
        else:
            out.append(node)
    return tuple(out)


def _normalize_link_target(raw_target: str, options: GfmParseOptions) -> str:
    """Unwrap <...> targets, strip optional titles, and normalize file:// anchors."""
    target = raw_target.strip()
    if target.startswith("<") and ">" in target:
        target = target[1 : target.index(">")]
    else:
        parts = target.split(None, 1)
        target = parts[0] if parts else target

    if options.normalize_file_links:
        line_match = _FILE_URL_LINE_RE.match(target)
        if line_match:
            return f"file:{line_match.group(1)}::{line_match.group(2)}"
        file_match = _FILE_URL_RE.match(target)
        if file_match:
            return f"file:{file_match.group(1)}"

    return target


def _extract_code_spans(text: str, tokens: list[InlineObject]) -> str:
    """Replace closed multi-backtick spans with protected Verbatim tokens."""
    out: list[str] = []
    i = 0
    length = len(text)
    while i < length:
        if text[i] != "`":
            out.append(text[i])
            i += 1
            continue

        tick_end = i
        while tick_end < length and text[tick_end] == "`":
            tick_end += 1
        fence_len = tick_end - i

        search = tick_end
        found = -1
        while search < length:
            pos = text.find("`", search)
            if pos == -1:
                break
            close_end = pos
            while close_end < length and text[close_end] == "`":
                close_end += 1
            if close_end - pos == fence_len:
                found = pos
                break
            search = close_end

        if found == -1:
            out.append(text[i:tick_end])
            i = tick_end
            continue

        inner = text[tick_end:found]
        if (
            len(inner) >= 2
            and inner.startswith(" ")
            and inner.endswith(" ")
            and inner.strip(" ") != ""
        ):
            inner = inner[1:-1]

        tok_id = len(tokens)
        tokens.append(Verbatim(value=inner))
        out.append(f"\x00GFMTOK{tok_id}\x00")
        i = found + fence_len

    return "".join(out)


def _extract_links(
    text: str, tokens: list[InlineObject], options: GfmParseOptions
) -> str:
    """Replace Markdown links and images with protected Link tokens."""
    out: list[str] = []
    i = 0
    length = len(text)
    while i < length:
        is_image = text[i] == "!" and i + 1 < length and text[i + 1] == "["
        if text[i] != "[" and not is_image:
            out.append(text[i])
            i += 1
            continue

        bracket_start = i + 1 if is_image else i
        depth = 0
        j = bracket_start
        label_end = -1
        while j < length:
            ch = text[j]
            if ch == "\\" and j + 1 < length:
                j += 2
                continue
            if ch == "[":
                depth += 1
            elif ch == "]":
                depth -= 1
                if depth == 0:
                    label_end = j
                    break
            j += 1

        if label_end == -1 or label_end + 1 >= length or text[label_end + 1] != "(":
            out.append(text[i])
            i += 1
            continue

        paren_start = label_end + 1
        pdepth = 0
        k = paren_start
        url_end = -1
        while k < length:
            ch = text[k]
            if ch == "\\" and k + 1 < length:
                k += 2
                continue
            if ch == "(":
                pdepth += 1
            elif ch == ")":
                pdepth -= 1
                if pdepth == 0:
                    url_end = k
                    break
            k += 1

        if url_end == -1:
            out.append(text[i])
            i += 1
            continue

        raw_label = text[bracket_start + 1 : label_end]
        raw_target = text[paren_start + 1 : url_end]
        target = _normalize_link_target(raw_target, options)
        parsed_label = _parse_emphasis_and_restore(raw_label, tokens)

        tok_id = len(tokens)
        tokens.append(Link(target=target, label=parsed_label or None))
        out.append(f"\x00GFMTOK{tok_id}\x00")
        i = url_end + 1

    return "".join(out)


def _restore_tokens(text: str, tokens: list[InlineObject]) -> SecondaryString:
    """Expand placeholder tokens and plain segments into a coalesced SecondaryString."""
    if not text:
        return ()
    nodes: list[InlineObject] = []
    last = 0
    for matched in _TOKEN_RE.finditer(text):
        if matched.start() > last:
            nodes.append(Text(value=text[last : matched.start()]))
        nodes.append(tokens[int(matched.group(1))])
        last = matched.end()
    if last < len(text):
        nodes.append(Text(value=text[last:]))
    return _coalesce_inlines(nodes)


def _parse_emphasis_and_restore(
    text: str, tokens: list[InlineObject]
) -> SecondaryString:
    """Parse GFM emphasis/strikethrough recursively and restore protected tokens."""
    if not text:
        return ()

    def stash(node: InlineObject) -> str:
        tok_id = len(tokens)
        tokens.append(node)
        return f"\x00GFMTOK{tok_id}\x00"

    work = _BOLD_ITALIC_RE.sub(
        lambda m: stash(
            Bold(
                children=(
                    Italic(children=_parse_emphasis_and_restore(m.group(1), tokens)),
                )
            )
        ),
        text,
    )
    work = _BOLD_STAR_RE.sub(
        lambda m: stash(Bold(children=_parse_emphasis_and_restore(m.group(1), tokens))),
        work,
    )
    work = _BOLD_UNDER_RE.sub(
        lambda m: stash(Bold(children=_parse_emphasis_and_restore(m.group(1), tokens))),
        work,
    )
    work = _STRIKE_RE.sub(
        lambda m: stash(
            StrikeThrough(children=_parse_emphasis_and_restore(m.group(1), tokens))
        ),
        work,
    )
    work = _ITALIC_STAR_RE.sub(
        lambda m: stash(
            Italic(children=_parse_emphasis_and_restore(m.group(1), tokens))
        ),
        work,
    )
    work = _ITALIC_UNDER_RE.sub(
        lambda m: stash(
            Italic(children=_parse_emphasis_and_restore(m.group(1), tokens))
        ),
        work,
    )
    return _restore_tokens(work, tokens)


def parse_gfm_inline(
    text: str, options: GfmParseOptions | None = None
) -> SecondaryString:
    """Parse inline GFM markup into an IR ``SecondaryString``."""
    if not text:
        return ()
    opts = options or GfmParseOptions()
    tokens: list[InlineObject] = []
    work = _extract_code_spans(text, tokens)
    work = _extract_links(work, tokens, opts)
    return _parse_emphasis_and_restore(work, tokens)


def _split_table_row(line: str) -> list[str]:
    """Split a GFM pipe table row on unescaped pipes outside backtick spans."""
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|") and not stripped.endswith(r"\|"):
        stripped = stripped[:-1]

    cells: list[str] = []
    buf: list[str] = []
    fence_len = 0
    i = 0
    length = len(stripped)
    while i < length:
        ch = stripped[i]
        if ch == "\\" and i + 1 < length and stripped[i + 1] == "|":
            buf.append("|")
            i += 2
            continue
        if ch == "`":
            tick_end = i
            while tick_end < length and stripped[tick_end] == "`":
                tick_end += 1
            run_len = tick_end - i
            if fence_len == 0:
                # Only enter a code span if a matching closing run exists on the row.
                search = tick_end
                has_close = False
                while search < length:
                    pos = stripped.find("`", search)
                    if pos == -1:
                        break
                    close_end = pos
                    while close_end < length and stripped[close_end] == "`":
                        close_end += 1
                    if close_end - pos == run_len:
                        has_close = True
                        break
                    search = close_end
                if has_close:
                    fence_len = run_len
            elif run_len == fence_len:
                fence_len = 0
            buf.append(stripped[i:tick_end])
            i = tick_end
            continue
        if ch == "|" and fence_len == 0:
            cells.append("".join(buf).strip())
            buf.clear()
            i += 1
            continue
        buf.append(ch)
        i += 1
    cells.append("".join(buf).strip())
    return cells


def _indent_width(indent: str) -> int:
    """Return expanded indentation column count (tab = 4 spaces)."""
    return len(indent.replace("\t", "    "))


def _match_list_line(line: str) -> tuple[int, str, bool, str] | None:
    """Return ``(indent_width, bullet, ordered, body)`` if ``line`` is a list item."""
    ul_match = _UNORDERED_LIST_RE.match(line)
    if ul_match:
        indent, _, body = ul_match.groups()
        return _indent_width(indent), "-", False, body
    ol_match = _ORDERED_LIST_RE.match(line)
    if ol_match:
        indent, number, body = ol_match.groups()
        return _indent_width(indent), f"{number}.", True, body
    return None


def _is_list_line(line: str) -> bool:
    return bool(_UNORDERED_LIST_RE.match(line) or _ORDERED_LIST_RE.match(line))


def _match_fence_open(line: str) -> tuple[str, str, str] | None:
    """Return ``(indent, fence_chars, lang)`` if ``line`` opens a valid code fence."""
    match = _FENCE_OPEN_RE.match(line)
    if not match:
        return None
    indent, fence_chars, lang = match.groups()
    if fence_chars[0] == "`" and "`" in line[match.end(2) :]:
        return None
    return indent, fence_chars, lang


def _split_collapsed_table_segments(line: str, *, min_spaces: int) -> list[str]:
    """Split a collapsed pipe-table line on ``|<spaces>|`` boundaries outside code."""
    stripped = line.strip()
    segments: list[str] = []
    start = 0
    fence_len = 0
    i = 0
    length = len(stripped)
    while i < length:
        ch = stripped[i]
        if ch == "\\" and i + 1 < length:
            i += 2
            continue
        if ch == "`":
            tick_end = i
            while tick_end < length and stripped[tick_end] == "`":
                tick_end += 1
            run_len = tick_end - i
            if fence_len == 0:
                search = tick_end
                has_close = False
                while search < length:
                    pos = stripped.find("`", search)
                    if pos == -1:
                        break
                    close_end = pos
                    while close_end < length and stripped[close_end] == "`":
                        close_end += 1
                    if close_end - pos == run_len:
                        has_close = True
                        break
                    search = close_end
                if has_close:
                    fence_len = run_len
            elif run_len == fence_len:
                fence_len = 0
            i = tick_end
            continue
        if ch == "|" and fence_len == 0:
            ws_idx = i + 1
            while ws_idx < length and stripped[ws_idx] in (" ", "\t"):
                ws_idx += 1
            if (
                ws_idx - (i + 1) >= min_spaces
                and ws_idx < length
                and stripped[ws_idx] == "|"
            ):
                segments.append(stripped[start : i + 1])
                start = ws_idx
                i = ws_idx
                continue
        i += 1
    segments.append(stripped[start:])
    return segments


def _expand_collapsed_pipe_table_line(line: str) -> list[str] | None:
    """Expand a collapsed single-line GFM pipe table into multi-line row strings."""
    stripped = line.strip()
    if not (stripped.startswith("|") and stripped.endswith("|")):
        return None
    for min_spaces in (2, 1):
        segments = _split_collapsed_table_segments(stripped, min_spaces=min_spaces)
        if len(segments) >= 2 and _TABLE_SEP_RE.match(segments[1]):
            return segments
    return None


def _is_block_boundary(
    lines: list[str], idx: int, *, parse_tables: bool = True
) -> bool:
    """Return True if ``lines[idx]`` begins a non-paragraph GFM block."""
    line = lines[idx]
    if not line.strip():
        return True
    if _match_fence_open(line):
        return True
    if _HEADING_RE.match(line) or _HEADING_EMPTY_RE.match(line):
        return True
    if _HR_RE.match(line):
        return True
    if _BLOCKQUOTE_RE.match(line):
        return True
    if _is_list_line(line):
        return True
    if parse_tables and "|" in line:
        if idx + 1 < len(lines) and _TABLE_SEP_RE.match(lines[idx + 1]):
            return True
        if _expand_collapsed_pipe_table_line(line) is not None:
            return True
    return False


def _min_heading_level(lines: list[str]) -> int:
    """Find shallowest ATX heading level outside fenced code blocks."""
    min_level: int | None = None
    in_fence_re: re.Pattern[str] | None = None
    for line in lines:
        if in_fence_re is not None:
            if in_fence_re.match(line):
                in_fence_re = None
            continue
        fence_match = _match_fence_open(line)
        if fence_match:
            _, fence_chars, _ = fence_match
            in_fence_re = re.compile(
                rf"^[ \t]{{0,3}}{re.escape(fence_chars[0])}"
                rf"{{{len(fence_chars)},}}[ \t]*$"
            )
            continue
        heading_match = _HEADING_RE.match(line) or _HEADING_EMPTY_RE.match(line)
        if heading_match:
            lvl = len(heading_match.group(1))
            if min_level is None or lvl < min_level:
                min_level = lvl
    return min_level if min_level is not None else 1


def _parse_plain_list(
    lines: list[str],
    start_idx: int,
    total: int,
    options: GfmParseOptions,
) -> tuple[PlainList, int]:
    """Parse an ordered or unordered list (including task items and nested lists)."""
    first = _match_list_line(lines[start_idx])
    assert first is not None
    base_indent, _, is_ordered, _ = first

    items: list[ListItem] = []
    i = start_idx

    while i < total:
        parsed = _match_list_line(lines[i])
        if parsed is None:
            break
        ind, bullet, item_ordered, body = parsed
        if ind < base_indent or item_ordered != is_ordered:
            break
        if ind > base_indent:
            break

        checkbox: CheckboxState | None = None
        if options.parse_task_lists:
            box_match = _TASK_BOX_RE.match(body)
            if box_match:
                checkbox = "on" if box_match.group(1).lower() == "x" else "off"
                body = box_match.group(2) or ""

        para_parts: list[str] = [body.strip()] if body.strip() else []
        i += 1
        while i < total and not _is_block_boundary(
            lines, i, parse_tables=options.parse_tables
        ):
            para_parts.append(lines[i].strip())
            i += 1

        item_children: list[BlockElement] = []
        if para_parts:
            inlines = parse_gfm_inline(" ".join(para_parts), options)
            if inlines:
                item_children.append(Paragraph(children=inlines))

        while i < total:
            cur = lines[i]
            if not cur.strip():
                lookahead = i + 1
                while lookahead < total and not lines[lookahead].strip():
                    lookahead += 1
                if lookahead >= total:
                    i = lookahead
                    break
                next_list = _match_list_line(lines[lookahead])
                if next_list is not None:
                    next_ind, _, next_ordered, _ = next_list
                    if next_ind > base_indent:
                        i = lookahead
                        continue
                    if next_ind == base_indent and next_ordered == is_ordered:
                        i = lookahead
                        break
                break

            sub_list_info = _match_list_line(cur)
            if sub_list_info is not None and sub_list_info[0] > base_indent:
                sub_list, i = _parse_plain_list(lines, i, total, options)
                item_children.append(sub_list)
                continue

            break

        items.append(
            ListItem(
                bullet=bullet,
                checkbox=checkbox,
                children=tuple(item_children),
            )
        )

    return PlainList(ordered=is_ordered, items=tuple(items)), i


def _build_table_block(
    raw_rows: list[list[str]], options: GfmParseOptions
) -> Table:
    """Build a canonical org-style ``Table`` from parsed string rows."""
    col_count = max(len(r) for r in raw_rows)
    ir_rows: list[TableRow] = []
    for row_idx, raw_row in enumerate(raw_rows):
        padded = raw_row + [""] * (col_count - len(raw_row))
        cells = tuple(
            TableCell(content=parse_gfm_inline(cell, options) if cell else ())
            for cell in padded
        )
        ir_rows.append(TableRow(cells=cells, is_header=(row_idx == 0)))
    return Table(rows=tuple(ir_rows), style="org")


def _parse_document_blocks(lines: list[str], options: GfmParseOptions) -> Document:
    """Parse GFM lines into a hierarchical ``Document`` (with org-style tables)."""
    level_reduction = (
        max(0, _min_heading_level(lines) - 1) if options.normalize_heading_levels else 0
    )

    root_children: list[BlockElement] = []
    # Stack entries: (level, title, mutable_children_list)
    heading_stack: list[tuple[int, SecondaryString, list[BlockElement]]] = []

    def append_block(block: BlockElement) -> None:
        if heading_stack:
            heading_stack[-1][2].append(block)
        else:
            root_children.append(block)

    def close_headings_to(target_level: int) -> None:
        while heading_stack and heading_stack[-1][0] >= target_level:
            lvl, title, children = heading_stack.pop()
            closed = Headline(level=lvl, title=title, children=tuple(children))
            append_block(closed)

    i = 0
    total = len(lines)

    while i < total:
        line = lines[i]
        if not line.strip():
            i += 1
            continue

        fence_match = _match_fence_open(line)
        if fence_match:
            _, fence_chars, lang = fence_match
            fence_char = fence_chars[0]
            fence_len = len(fence_chars)
            close_re = re.compile(
                rf"^[ \t]{{0,3}}{re.escape(fence_char)}{{{fence_len},}}[ \t]*$"
            )
            code_lines: list[str] = []
            i += 1
            while i < total and not close_re.match(lines[i]):
                code_lines.append(lines[i])
                i += 1
            if i < total:
                i += 1
            append_block(SrcBlock(language=lang, body="\n".join(code_lines)))
            continue

        heading_match = _HEADING_RE.match(line) or _HEADING_EMPTY_RE.match(line)
        if heading_match:
            hashes = heading_match.group(1)
            raw_title = heading_match.group(2) if heading_match.lastindex == 2 else ""
            normalized = max(1, len(hashes) - level_reduction)
            level = max(1, normalized + options.heading_level_shift)
            close_headings_to(level)
            heading_stack.append((level, parse_gfm_inline(raw_title, options), []))
            i += 1
            continue

        if _HR_RE.match(line):
            if not options.strip_horizontal_rules:
                append_block(HorizontalRule())
            i += 1
            continue

        if _BLOCKQUOTE_RE.match(line):
            quote_lines: list[str] = []
            while i < total:
                qmatch = _BLOCKQUOTE_RE.match(lines[i])
                if not qmatch:
                    break
                quote_lines.append(qmatch.group(1))
                i += 1
            inner_opts = replace(
                options,
                normalize_heading_levels=False,
                heading_level_shift=0,
                table_style="org",
            )
            inner_doc = _parse_document_blocks(quote_lines, inner_opts)
            append_block(QuoteBlock(children=inner_doc.children))
            continue

        if options.parse_tables and "|" in line:
            if i + 1 < total and _TABLE_SEP_RE.match(lines[i + 1]):
                raw_rows: list[list[str]] = [_split_table_row(line)]
                i += 2
                while i < total and "|" in lines[i] and lines[i].strip():
                    raw_rows.append(_split_table_row(lines[i]))
                    i += 1
                append_block(_build_table_block(raw_rows, options))
                continue
            collapsed_rows = _expand_collapsed_pipe_table_line(line)
            if collapsed_rows is not None:
                raw_rows = [
                    _split_table_row(collapsed_rows[0]),
                    *(_split_table_row(row) for row in collapsed_rows[2:]),
                ]
                i += 1
                while i < total and "|" in lines[i] and lines[i].strip():
                    raw_rows.append(_split_table_row(lines[i]))
                    i += 1
                append_block(_build_table_block(raw_rows, options))
                continue

        if _is_list_line(line):
            plain_list, i = _parse_plain_list(lines, i, total, options)
            append_block(plain_list)
            continue

        para_parts: list[str] = []
        while i < total and not _is_block_boundary(
            lines, i, parse_tables=options.parse_tables
        ):
            para_parts.append(lines[i].strip())
            i += 1
        joined = " ".join(part for part in para_parts if part)
        if joined:
            inlines = parse_gfm_inline(joined, options)
            if inlines:
                append_block(Paragraph(children=inlines))

    close_headings_to(1)
    return Document(children=tuple(root_children))


def parse_gfm(text: str, options: GfmParseOptions | None = None) -> Document:
    """Parse a GitHub Flavored Markdown document into a canonical IR ``Document``."""
    opts = options or GfmParseOptions()
    doc = _parse_document_blocks(text.splitlines(), opts)
    if opts.table_style == "table.el":
        table_el_opts = TableElOptions(
            max_table_width=opts.max_table_width,
            extract_overflow_links=opts.extract_overflow_table_links,
        )
        return render_document_tables_as_table_el(doc, table_el_opts)
    return doc


__all__ = [
    "parse_gfm",
    "parse_gfm_inline",
]
# gfm-parse ends here
