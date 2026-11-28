# [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/agent-doc-transforms.org::org-parse][org-parse]]
"""Org-mode vertical-slice parser targeting canonical IR AST nodes."""

import re
from dataclasses import dataclass, field

from agent_doc_transforms.formats.org.schema import (
    ORG_BRACKET_LINK_RE,
    ORG_LINK_OPEN,
    OrgParseOptions,
    unescape_org_block_line,
)
from agent_doc_transforms.ir.nodes import (
    BlockElement,
    Bold,
    CheckboxState,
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

_HEADLINE_RE = re.compile(r"^(\*+)[ \t]+(.*)$")
_HEADLINE_ONLY_TAGS_RE = re.compile(r"^(:(?:[A-Za-z0-9_@#%]+:)+)[ \t]*$")
_HEADLINE_END_TAGS_RE = re.compile(r"^(.*?)[ \t]+(:(?:[A-Za-z0-9_@#%]+:)+)[ \t]*$")
_HEADLINE_PRIORITY_RE = re.compile(r"^\[#([A-Za-z0-9])\](?:[ \t]+(.*)|$)$")

_KEYWORD_RE = re.compile(r"^[ \t]*#\+([A-Za-z0-9_-]+):[ \t]*(.*)$")
_BEGIN_BLOCK_RE = re.compile(
    r"^[ \t]*#\+begin_([A-Za-z0-9_-]+)(?:[ \t]+(.*?))?[ \t]*$",
    re.IGNORECASE,
)
_COMMENT_LINE_RE = re.compile(r"^[ \t]*#(?:[ \t].*|)$")
_HR_RE = re.compile(r"^[ \t]*-{5,}[ \t]*$")

_PROPERTIES_START_RE = re.compile(r"^[ \t]*:PROPERTIES:[ \t]*$", re.IGNORECASE)
_DRAWER_START_RE = re.compile(r"^[ \t]*:([A-Za-z0-9_-]+):[ \t]*$")
_DRAWER_END_RE = re.compile(r"^[ \t]*:END:[ \t]*$", re.IGNORECASE)
_NODE_PROPERTY_RE = re.compile(r"^[ \t]*:([^:\s]+):(?:[ \t]*(.*?))?[ \t]*$")

_TABLE_EL_BORDER_RE = re.compile(r"^[ \t]*\+(?:-+\+)+[ \t]*$")
_TABLE_EL_ROW_RE = re.compile(r"^[ \t]*\|.*\|[ \t]*$")
_ORG_TABLE_LINE_RE = re.compile(r"^[ \t]*\|.*$")
_ORG_TABLE_RULE_RE = re.compile(r"^[ \t]*\|[-+| \t]*$")

_UNORDERED_LIST_RE = re.compile(r"^([ \t]*)([-+])(?:[ \t]+(.*)|[ \t]*)$")
_INDENTED_STAR_LIST_RE = re.compile(r"^([ \t]+)(\*)(?:[ \t]+(.*)|[ \t]*)$")
_STAR_LIST_RE = re.compile(r"^([ \t]*)(\*)(?:[ \t]+(.*)|[ \t]*)$")
_ORDERED_LIST_RE = re.compile(r"^([ \t]*)(\d+[.)])(?:[ \t]+(.*)|[ \t]*)$")
_CHECKBOX_RE = re.compile(r"^\[( |X|x|-)\](?:[ \t]+(.*)|$)$")

_FOOTNOTE_DEF_RE = re.compile(r"^\[fn:([A-Za-z0-9_-]+)\](?:[ \t]+(.*)|[ \t]*)$")
_FOOTNOTE_REF_RE = re.compile(r"\[fn:([A-Za-z0-9_-]+)\]")
_LINE_BREAK_RE = re.compile(r"\\\\[ \t]*(?:\n|$)")
_TRAILING_BREAK_RE = re.compile(r"\\\\[ \t]*$")
_BARE_URL_RE = re.compile(r"https?://[^\s<>()\[\]]+")

_PRE_BOUNDARY_CHARS = frozenset(" \t\n\r-('\"{")
_POST_BOUNDARY_CHARS = frozenset(" \t\n\r-.,;:!?')}\"[")


@dataclass
class _HeadlineBuilder:
    level: int
    title: SecondaryString
    tags: tuple[str, ...]
    properties: PropertyDrawer | None
    todo_keyword: str | None
    priority: str | None
    children: list[BlockElement] = field(default_factory=list)


def _coalesce_inlines(nodes: list[InlineObject]) -> SecondaryString:
    out: list[InlineObject] = []
    for node in nodes:
        if isinstance(node, Text):
            if not node.value:
                continue
            if out and isinstance(out[-1], Text):
                out[-1] = Text(out[-1].value + node.value)
            else:
                out.append(node)
        else:
            out.append(node)
    return tuple(out)


def _find_verbatim_close(text: str, start: int, delim: str) -> int | None:
    n = len(text)
    if start + 1 >= n or text[start + 1].isspace():
        return None
    j = start + 2
    while j < n:
        if text[j] == "\n" and j + 1 < n and text[j + 1] == "\n":
            return None
        if (
            text[j] == delim
            and not text[j - 1].isspace()
            and (j + 1 == n or text[j + 1] in _POST_BOUNDARY_CHARS)
        ):
            return j
        j += 1
    return None


def _find_emphasis_close(text: str, start: int, delim: str) -> int | None:
    n = len(text)
    if start + 1 >= n or text[start + 1].isspace():
        return None
    j = start + 2
    while j < n:
        if text[j] == "\n" and j + 1 < n and text[j + 1] == "\n":
            return None
        if text.startswith(ORG_LINK_OPEN, j):
            link_match = ORG_BRACKET_LINK_RE.match(text, j)
            if link_match is not None:
                j = link_match.end()
                continue
        if (
            text[j] in ("=", "~")
            and text[j] != delim
            and (j == 0 or text[j - 1] in _PRE_BOUNDARY_CHARS)
        ):
            verb_close = _find_verbatim_close(text, j, text[j])
            if verb_close is not None:
                j = verb_close + 1
                continue
        if (
            text[j] == delim
            and not text[j - 1].isspace()
            and (j + 1 == n or text[j + 1] in _POST_BOUNDARY_CHARS)
        ):
            return j
        j += 1
    return None


def parse_org_inline(
    text: str,
    options: OrgParseOptions | None = None,
) -> SecondaryString:
    """Parse an Org-mode inline fragment into a tuple of InlineObject nodes."""
    if not text:
        return ()
    opts = options or OrgParseOptions()
    if not opts.parse_inline_markup:
        return (Text(text),)

    out: list[InlineObject] = []
    buf: list[str] = []
    i = 0
    n = len(text)

    def flush_text() -> None:
        if buf:
            out.append(Text("".join(buf)))
            buf.clear()

    while i < n:
        ch = text[i]

        if ch == "\\":
            lb_match = _LINE_BREAK_RE.match(text, i)
            if lb_match is not None:
                flush_text()
                out.append(LineBreak())
                i = lb_match.end()
                continue

        if text.startswith(ORG_LINK_OPEN, i):
            link_match = ORG_BRACKET_LINK_RE.match(text, i)
            if link_match is not None:
                target = link_match.group(1)
                label_raw = link_match.group(2)
                raw = link_match.group(0)
                label: SecondaryString | None = (
                    parse_org_inline(label_raw, opts) if label_raw else None
                )
                flush_text()
                out.append(Link(target=target, label=label, raw=raw))
                i = link_match.end()
                continue

        if ch == "[" and text.startswith("[fn:", i):
            fn_match = _FOOTNOTE_REF_RE.match(text, i)
            if fn_match is not None:
                flush_text()
                out.append(FootnoteReference(label=fn_match.group(1)))
                i = fn_match.end()
                continue

        if opts.parse_bare_urls and ch == "h" and text[i : i + 4] == "http":
            url_match = _BARE_URL_RE.match(text, i)
            if url_match is not None and (i == 0 or text[i - 1] in _PRE_BOUNDARY_CHARS):
                url = url_match.group(0).rstrip(".,;:!?")
                if url:
                    flush_text()
                    out.append(Link(target=url, label=None, raw=url))
                    i += len(url)
                    continue

        if ch in ("=", "~") and (i == 0 or text[i - 1] in _PRE_BOUNDARY_CHARS):
            close_idx = _find_verbatim_close(text, i, ch)
            if close_idx is not None:
                inner = text[i + 1 : close_idx]
                flush_text()
                out.append(Verbatim(inner) if ch == "=" else Code(inner))
                i = close_idx + 1
                continue

        if ch in ("*", "/", "+") and (i == 0 or text[i - 1] in _PRE_BOUNDARY_CHARS):
            close_idx = _find_emphasis_close(text, i, ch)
            if close_idx is not None:
                inner_nodes = parse_org_inline(text[i + 1 : close_idx], opts)
                flush_text()
                if ch == "*":
                    out.append(Bold(children=inner_nodes))
                elif ch == "/":
                    out.append(Italic(children=inner_nodes))
                else:
                    out.append(StrikeThrough(children=inner_nodes))
                i = close_idx + 1
                continue

        buf.append(ch)
        i += 1

    flush_text()
    return _coalesce_inlines(out)


def _indent_width(indent: str) -> int:
    return len(indent.expandtabs(8))


def _match_list_starter(
    line: str,
    *,
    allow_col0_star: bool = False,
) -> tuple[int, str, bool, str] | None:
    """Return (indent_width, bullet, ordered, rest_text) or None."""
    ul_match = _UNORDERED_LIST_RE.match(line)
    if ul_match is not None:
        indent, bullet, body = ul_match.groups()
        rest = body or ""
        if rest.startswith("-") and bullet == "-":
            return None
        return (_indent_width(indent), bullet, False, rest)

    star_re = _STAR_LIST_RE if allow_col0_star else _INDENTED_STAR_LIST_RE
    star_match = star_re.match(line)
    if star_match is not None:
        indent, bullet, body = star_match.groups()
        return (_indent_width(indent), bullet, False, body or "")

    ol_match = _ORDERED_LIST_RE.match(line)
    if ol_match is not None:
        indent, bullet, body = ol_match.groups()
        return (_indent_width(indent), bullet, True, body or "")

    return None


def _split_description_tag(text: str) -> tuple[str, str]:
    """Split first-line item text on ' :: ' outside verbatim/code/bracket links."""
    i = 0
    n = len(text)
    while i < n:
        if text.startswith(ORG_LINK_OPEN, i):
            link_match = ORG_BRACKET_LINK_RE.match(text, i)
            if link_match is not None:
                i = link_match.end()
                continue
        if text[i] in ("=", "~") and (i == 0 or text[i - 1] in _PRE_BOUNDARY_CHARS):
            close_idx = _find_verbatim_close(text, i, text[i])
            if close_idx is not None:
                i = close_idx + 1
                continue
        if text[i : i + 4] == " :: ":
            return (text[:i].strip(), text[i + 4 :].lstrip())
        if text[i : i + 3] == " ::" and i + 3 == n:
            return (text[:i].strip(), "")
        i += 1
    return ("", text)


def _split_org_table_row(line: str) -> list[str]:
    """Split an Org pipe table line into stripped cell strings."""
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|") and not stripped.endswith("\\|"):
        stripped = stripped[:-1]

    cells: list[str] = []
    buf: list[str] = []
    i = 0
    n = len(stripped)
    while i < n:
        ch = stripped[i]
        if ch == "\\" and i + 1 < n and stripped[i + 1] == "|":
            buf.append("|")
            i += 2
            continue
        if stripped.startswith(ORG_LINK_OPEN, i):
            link_match = ORG_BRACKET_LINK_RE.match(stripped, i)
            if link_match is not None:
                buf.append(link_match.group(0))
                i = link_match.end()
                continue
        if ch in ("=", "~") and (i == 0 or stripped[i - 1] in _PRE_BOUNDARY_CHARS):
            close_idx = _find_verbatim_close(stripped, i, ch)
            if close_idx is not None:
                buf.append(stripped[i : close_idx + 1])
                i = close_idx + 1
                continue
        if ch == "|":
            cells.append("".join(buf).strip())
            buf.clear()
            i += 1
            continue
        buf.append(ch)
        i += 1
    cells.append("".join(buf).strip())
    return cells


def _try_parse_property_drawer(
    lines: list[str],
    start: int,
) -> tuple[PropertyDrawer, int] | None:
    """Parse a closed :PROPERTIES: ... :END: drawer before next headline or EOF."""
    if not _PROPERTIES_START_RE.match(lines[start]):
        return None
    end_idx: int | None = None
    for idx in range(start + 1, len(lines)):
        if _HEADLINE_RE.match(lines[idx]):
            return None
        if _DRAWER_END_RE.match(lines[idx]):
            end_idx = idx
            break
    if end_idx is None:
        return None

    props: list[NodeProperty] = []
    for idx in range(start + 1, end_idx):
        prop_match = _NODE_PROPERTY_RE.match(lines[idx])
        if prop_match is not None:
            key, val = prop_match.groups()
            props.append(NodeProperty(key=key, value=(val or "").strip()))
    return (PropertyDrawer(properties=tuple(props)), end_idx + 1)


def _try_parse_raw_drawer(
    lines: list[str],
    start: int,
) -> tuple[RawBlock, int] | None:
    """Parse a non-PROPERTIES drawer :NAME: ... :END: before next headline or EOF."""
    drawer_match = _DRAWER_START_RE.match(lines[start])
    if drawer_match is None:
        return None
    name = drawer_match.group(1).upper()
    if name in ("PROPERTIES", "END"):
        return None

    end_idx: int | None = None
    for idx in range(start + 1, len(lines)):
        if _HEADLINE_RE.match(lines[idx]):
            return None
        if _DRAWER_END_RE.match(lines[idx]):
            end_idx = idx
            break
    if end_idx is None:
        return None

    return (
        RawBlock(content="\n".join(lines[start : end_idx + 1]), kind="drawer"),
        end_idx + 1,
    )


def _parse_headline_header(
    line: str,
    options: OrgParseOptions,
) -> tuple[int, SecondaryString, tuple[str, ...], str | None, str | None]:
    m = _HEADLINE_RE.match(line)
    assert m is not None
    stars, rest = m.groups()
    level = len(stars)

    tags: tuple[str, ...] = ()
    only_tags = _HEADLINE_ONLY_TAGS_RE.match(rest)
    if only_tags is not None:
        tags = tuple(t for t in only_tags.group(1).split(":") if t)
        rest = ""
    else:
        end_tags = _HEADLINE_END_TAGS_RE.match(rest)
        if end_tags is not None:
            rest = end_tags.group(1)
            tags = tuple(t for t in end_tags.group(2).split(":") if t)

    rest = rest.lstrip()
    todo_keyword: str | None = None
    if rest:
        parts = rest.split(None, 1)
        if parts[0] in options.todo_keywords:
            todo_keyword = parts[0]
            rest = parts[1].lstrip() if len(parts) > 1 else ""

    priority: str | None = None
    if rest:
        prio_match = _HEADLINE_PRIORITY_RE.match(rest)
        if prio_match is not None:
            priority = prio_match.group(1)
            rest = (prio_match.group(2) or "").lstrip()

    title_str = rest.strip()
    title = parse_org_inline(title_str, options) if title_str else ()
    return (level, title, tags, todo_keyword, priority)


def _try_parse_table_el(
    lines: list[str],
    start: int,
    options: OrgParseOptions,
) -> tuple[Table, int] | None:
    """Parse a closed table.el +---+ grid if well-formed, else return None."""
    if not _TABLE_EL_BORDER_RE.match(lines[start]):
        return None
    total = len(lines)
    idx = start
    raw_lines: list[str] = []
    has_row = False
    while idx < total:
        cur = lines[idx]
        if _TABLE_EL_BORDER_RE.match(cur):
            raw_lines.append(cur)
            idx += 1
        elif _TABLE_EL_ROW_RE.match(cur):
            raw_lines.append(cur)
            has_row = True
            idx += 1
        else:
            break

    if not has_row or len(raw_lines) < 3:
        return None
    if not _TABLE_EL_BORDER_RE.match(raw_lines[-1]):
        return None

    border_stripped = raw_lines[0].strip()
    plus_positions = [pos for pos, ch in enumerate(border_stripped) if ch == "+"]
    col_count = max(0, len(plus_positions) - 1)

    def split_physical_row(row_line: str) -> list[str]:
        s = row_line.strip()
        if (
            col_count > 0
            and len(s) == len(border_stripped)
            and all(s[pos] == "|" for pos in plus_positions)
        ):
            return [
                s[plus_positions[c] + 1 : plus_positions[c + 1]].strip()
                for c in range(col_count)
            ]
        return _split_org_table_row(s)

    logical_rows: list[TableRow] = []
    current_group: list[list[str]] = []

    def flush_group() -> None:
        if not current_group:
            return
        max_cols = max(len(r) for r in current_group)
        cells: list[TableCell] = []
        for col in range(max_cols):
            parts = [r[col] for r in current_group if col < len(r) and r[col] != ""]
            joined = " ".join(parts)
            content = parse_org_inline(joined, options) if joined else ()
            cells.append(TableCell(content=content))
        logical_rows.append(TableRow(cells=tuple(cells), is_header=False))
        current_group.clear()

    for rline in raw_lines:
        if _TABLE_EL_BORDER_RE.match(rline):
            flush_group()
        else:
            current_group.append(split_physical_row(rline))
    flush_group()

    return (
        Table(rows=tuple(logical_rows), style="table.el", raw="\n".join(raw_lines)),
        idx,
    )


def _parse_org_table(
    lines: list[str],
    start: int,
    options: OrgParseOptions,
) -> tuple[Table, int]:
    total = len(lines)
    idx = start
    raw_entries: list[tuple[bool, list[str]]] = []
    while idx < total and _ORG_TABLE_LINE_RE.match(lines[idx]):
        cur = lines[idx]
        if _ORG_TABLE_RULE_RE.match(cur) and "-" in cur:
            raw_entries.append((True, []))
        else:
            raw_entries.append((False, _split_org_table_row(cur)))
        idx += 1

    first_rule_idx = next(
        (pos for pos, (is_rule, _) in enumerate(raw_entries) if is_rule),
        None,
    )
    rows: list[TableRow] = []
    for pos, (is_rule, cell_strs) in enumerate(raw_entries):
        if is_rule:
            rows.append(TableRow(cells=(), is_header=False, is_rule=True))
        else:
            is_header = first_rule_idx is not None and pos < first_rule_idx
            cells = tuple(
                TableCell(
                    content=parse_org_inline(c, options) if c else (),
                )
                for c in cell_strs
            )
            rows.append(TableRow(cells=cells, is_header=is_header, is_rule=False))
    return (Table(rows=tuple(rows), style="org", raw=""), idx)


def _is_valid_table_el_start(lines: list[str], idx: int) -> bool:
    if not _TABLE_EL_BORDER_RE.match(lines[idx]):
        return False
    has_row = False
    last_is_border = True
    for pos in range(idx + 1, len(lines)):
        cur = lines[pos]
        if _TABLE_EL_BORDER_RE.match(cur):
            last_is_border = True
        elif _TABLE_EL_ROW_RE.match(cur):
            has_row = True
            last_is_border = False
        else:
            break
    return has_row and last_is_border


def _is_block_boundary(
    lines: list[str],
    idx: int,
    *,
    in_list_item: bool = False,
) -> bool:
    line = lines[idx]
    if not line.strip():
        return True
    if not in_list_item and _HEADLINE_RE.match(line):
        return True
    if _BEGIN_BLOCK_RE.match(line):
        return True
    if _KEYWORD_RE.match(line):
        return True
    if _COMMENT_LINE_RE.match(line):
        return True
    if _HR_RE.match(line):
        return True
    if _FOOTNOTE_DEF_RE.match(line):
        return True
    if _is_valid_table_el_start(lines, idx):
        return True
    if _ORG_TABLE_LINE_RE.match(line):
        return True
    if _match_list_starter(line, allow_col0_star=in_list_item) is not None:
        return True
    if _PROPERTIES_START_RE.match(line) and _try_parse_property_drawer(lines, idx):
        return True
    return bool(_DRAWER_START_RE.match(line) and _try_parse_raw_drawer(lines, idx))


def _parse_plain_list(
    lines: list[str],
    start: int,
    options: OrgParseOptions,
    *,
    allow_col0_star: bool = False,
) -> tuple[PlainList, int]:
    starter = _match_list_starter(lines[start], allow_col0_star=allow_col0_star)
    assert starter is not None
    base_indent, _, ordered, _ = starter
    total = len(lines)
    idx = start
    items: list[ListItem] = []

    sub_options = OrgParseOptions(
        todo_keywords=options.todo_keywords,
        unescape_src_lines=options.unescape_src_lines,
        parse_inline_markup=options.parse_inline_markup,
        wrap_sections=False,
        extract_document_footnotes=False,
        parse_bare_urls=options.parse_bare_urls,
        preserve_comments_as_raw=options.preserve_comments_as_raw,
    )

    while idx < total:
        cur = lines[idx]
        if not cur.strip():
            # At most one blank line may appear between list items.
            if idx + 1 < total and lines[idx + 1].strip():
                next_starter = _match_list_starter(
                    lines[idx + 1], allow_col0_star=allow_col0_star
                )
                if (
                    next_starter is not None
                    and next_starter[0] == base_indent
                    and next_starter[2] == ordered
                ):
                    idx += 1
                    continue
            break

        item_starter = _match_list_starter(cur, allow_col0_star=allow_col0_star)
        if (
            item_starter is None
            or item_starter[0] != base_indent
            or item_starter[2] != ordered
        ):
            break

        _, bullet, _, rest = item_starter
        checkbox: CheckboxState | None = None
        cb_match = _CHECKBOX_RE.match(rest)
        if cb_match is not None:
            mark, after_cb = cb_match.groups()
            checkbox = "off" if mark == " " else ("trans" if mark == "-" else "on")
            rest = after_cb or ""

        tag_text = ""
        if not ordered:
            tag_text, rest = _split_description_tag(rest)

        tag: SecondaryString = parse_org_inline(tag_text, options) if tag_text else ()

        content_indent = base_indent + len(bullet) + 1
        body_lines: list[str] = [rest] if rest else []
        idx += 1

        while idx < total:
            line = lines[idx]
            if not line.strip():
                if idx + 1 < total and lines[idx + 1].strip():
                    next_line = lines[idx + 1]
                    if (
                        not allow_col0_star and _HEADLINE_RE.match(next_line)
                    ) or _FOOTNOTE_DEF_RE.match(next_line):
                        break
                    next_indent = _indent_width(
                        next_line[: len(next_line) - len(next_line.lstrip(" \t"))]
                    )
                    if next_indent > base_indent:
                        body_lines.append("")
                        idx += 1
                        continue
                break

            if (
                not allow_col0_star and _HEADLINE_RE.match(line)
            ) or _FOOTNOTE_DEF_RE.match(line):
                break

            leading = len(line) - len(line.lstrip(" \t"))
            line_indent = _indent_width(line[:leading])
            if line_indent <= base_indent:
                break

            expanded = line.expandtabs(8)
            strip_cols = min(content_indent, len(expanded) - len(expanded.lstrip(" ")))
            body_lines.append(expanded[strip_cols:])
            idx += 1

        item_children: tuple[BlockElement, ...] = ()
        if body_lines:
            _, _, parsed_children, _ = _parse_document_parts(
                body_lines, sub_options, allow_preamble=False, in_list_item=True
            )
            item_children = tuple(parsed_children)

        items.append(
            ListItem(
                bullet=bullet,
                checkbox=checkbox,
                tag=tag,
                children=item_children,
            )
        )

    return (PlainList(ordered=ordered, items=tuple(items)), idx)


def _wrap_leading_section(
    blocks: list[BlockElement],
    wrap_sections: bool,
) -> tuple[BlockElement, ...]:
    if not wrap_sections or not blocks:
        return tuple(blocks)
    first_headline = next(
        (i for i, b in enumerate(blocks) if isinstance(b, Headline)),
        len(blocks),
    )
    if first_headline == 0:
        return tuple(blocks)
    leading = tuple(blocks[:first_headline])
    trailing = tuple(blocks[first_headline:])
    return (Section(children=leading), *trailing)


def _parse_document_parts(
    lines: list[str],
    options: OrgParseOptions,
    *,
    allow_preamble: bool = True,
    in_list_item: bool = False,
) -> tuple[
    list[Keyword],
    PropertyDrawer | None,
    list[BlockElement],
    list[FootnoteDefinition],
]:
    total = len(lines)
    idx = 0
    in_preamble = allow_preamble
    doc_keywords: list[Keyword] = []
    doc_properties: PropertyDrawer | None = None
    root_blocks: list[BlockElement] = []
    doc_footnotes: list[FootnoteDefinition] = []
    stack: list[_HeadlineBuilder] = []

    sub_options = OrgParseOptions(
        todo_keywords=options.todo_keywords,
        unescape_src_lines=options.unescape_src_lines,
        parse_inline_markup=options.parse_inline_markup,
        wrap_sections=False,
        extract_document_footnotes=False,
        parse_bare_urls=options.parse_bare_urls,
        preserve_comments_as_raw=options.preserve_comments_as_raw,
    )

    def current_container() -> list[BlockElement]:
        return stack[-1].children if stack else root_blocks

    def finalize_top() -> None:
        builder = stack.pop()
        headline = Headline(
            level=builder.level,
            title=builder.title,
            tags=builder.tags,
            properties=builder.properties,
            children=_wrap_leading_section(builder.children, options.wrap_sections),
            todo_keyword=builder.todo_keyword,
            priority=builder.priority,
        )
        current_container().append(headline)

    while idx < total:
        line = lines[idx]

        if not line.strip():
            idx += 1
            continue

        # 1. Headline
        if not in_list_item and _HEADLINE_RE.match(line):
            in_preamble = False
            level, title, tags, todo_kw, priority = _parse_headline_header(
                line, options
            )
            while stack and stack[-1].level >= level:
                finalize_top()
            idx += 1
            props: PropertyDrawer | None = None
            if idx < total and _PROPERTIES_START_RE.match(lines[idx]):
                parsed_props = _try_parse_property_drawer(lines, idx)
                if parsed_props is not None:
                    props, idx = parsed_props
            stack.append(
                _HeadlineBuilder(
                    level=level,
                    title=title,
                    tags=tags,
                    properties=props,
                    todo_keyword=todo_kw,
                    priority=priority,
                )
            )
            continue

        # 2. Greater / verbatim blocks (#+begin_<kind>)
        begin_match = _BEGIN_BLOCK_RE.match(line)
        if begin_match is not None:
            in_preamble = False
            kind_raw, args_raw = begin_match.groups()
            kind = kind_raw.lower()
            args = (args_raw or "").strip()
            end_re = re.compile(
                rf"^[ \t]*#\+end_{re.escape(kind_raw)}[ \t]*$",
                re.IGNORECASE,
            )
            body_lines: list[str] = []
            start_idx = idx
            idx += 1
            depth = 1
            while idx < total:
                cur_line = lines[idx]
                if kind == "quote":
                    nested = _BEGIN_BLOCK_RE.match(cur_line)
                    if nested is not None and nested.group(1).lower() == "quote":
                        depth += 1
                    elif end_re.match(cur_line):
                        depth -= 1
                        if depth == 0:
                            idx += 1
                            break
                elif end_re.match(cur_line):
                    idx += 1
                    break
                body_lines.append(cur_line)
                idx += 1

            if kind == "src":
                language = ""
                parameters = ""
                if args:
                    parts = args.split(None, 1)
                    if parts[0].startswith(":"):
                        parameters = args
                    else:
                        language = parts[0]
                        parameters = parts[1].strip() if len(parts) > 1 else ""
                if options.unescape_src_lines:
                    body_lines = [unescape_org_block_line(ln) for ln in body_lines]
                current_container().append(
                    SrcBlock(
                        language=language,
                        body="\n".join(body_lines),
                        parameters=parameters,
                    )
                )
            elif kind == "quote":
                if options.unescape_src_lines:
                    body_lines = [unescape_org_block_line(ln) for ln in body_lines]
                _, _, quote_children, _ = _parse_document_parts(
                    body_lines, sub_options, allow_preamble=False
                )
                current_container().append(QuoteBlock(children=tuple(quote_children)))
            else:
                if kind in ("example", "verbatim") and options.unescape_src_lines:
                    body_lines = [unescape_org_block_line(ln) for ln in body_lines]
                end_line = (
                    lines[idx - 1]
                    if idx <= total and end_re.match(lines[idx - 1])
                    else f"#+end_{kind}"
                )
                raw_content = "\n".join([lines[start_idx], *body_lines, end_line])
                current_container().append(RawBlock(content=raw_content, kind=kind))
            continue

        # 3. #+KEY: value keywords (must come after #+begin_ check)
        kw_match = _KEYWORD_RE.match(line)
        if kw_match is not None:
            key, val = kw_match.groups()
            kw = Keyword(key=key.upper(), value=val.rstrip())
            if in_preamble:
                doc_keywords.append(kw)
            else:
                current_container().append(kw)
            idx += 1
            continue

        # 4. Comment lines (# ...) — preserve preamble state for coding cookies
        if _COMMENT_LINE_RE.match(line):
            comment_lines = [line]
            idx += 1
            while idx < total and _COMMENT_LINE_RE.match(lines[idx]):
                comment_lines.append(lines[idx])
                idx += 1
            if options.preserve_comments_as_raw:
                current_container().append(
                    RawBlock(content="\n".join(comment_lines), kind="comment")
                )
            continue

        # 5. :PROPERTIES: drawer
        if _PROPERTIES_START_RE.match(line):
            parsed_props = _try_parse_property_drawer(lines, idx)
            if parsed_props is not None:
                drawer, idx = parsed_props
                if in_preamble and doc_properties is None:
                    doc_properties = drawer
                else:
                    in_preamble = False
                    current_container().append(drawer)
                continue

        # 6. Non-PROPERTIES drawer (:LOGBOOK: etc.)
        if _DRAWER_START_RE.match(line):
            parsed_drawer = _try_parse_raw_drawer(lines, idx)
            if parsed_drawer is not None:
                in_preamble = False
                raw_drawer, idx = parsed_drawer
                current_container().append(raw_drawer)
                continue

        in_preamble = False

        # 7. Horizontal rule
        if _HR_RE.match(line):
            current_container().append(HorizontalRule())
            idx += 1
            continue

        # 8. Footnote definition at column 0
        fn_match = _FOOTNOTE_DEF_RE.match(line)
        if fn_match is not None:
            label, first_rest = fn_match.groups()
            fn_lines: list[str] = [first_rest] if first_rest else []
            idx += 1
            blank_run = 0
            while idx < total:
                cur_fn = lines[idx]
                if not cur_fn.strip():
                    blank_run += 1
                    if blank_run >= 2:
                        break
                    fn_lines.append("")
                    idx += 1
                    continue
                if (
                    _HEADLINE_RE.match(cur_fn)
                    or _FOOTNOTE_DEF_RE.match(cur_fn)
                    or _HR_RE.match(cur_fn)
                ):
                    break
                blank_run = 0
                fn_lines.append(cur_fn)
                idx += 1
            while fn_lines and not fn_lines[-1].strip():
                fn_lines.pop()
            _, _, fn_blocks, _ = _parse_document_parts(
                fn_lines, sub_options, allow_preamble=False
            )
            fn_node = FootnoteDefinition(label=label, content=tuple(fn_blocks))
            if options.extract_document_footnotes:
                doc_footnotes.append(fn_node)
            else:
                current_container().append(fn_node)
            continue

        # 9. table.el grid
        if _TABLE_EL_BORDER_RE.match(line):
            parsed_tel = _try_parse_table_el(lines, idx, options)
            if parsed_tel is not None:
                tbl, idx = parsed_tel
                current_container().append(tbl)
                continue

        # 10. Org pipe table
        if _ORG_TABLE_LINE_RE.match(line):
            tbl, idx = _parse_org_table(lines, idx, options)
            current_container().append(tbl)
            continue

        # 11. Plain list
        if _match_list_starter(line, allow_col0_star=in_list_item) is not None:
            plist, idx = _parse_plain_list(
                lines, idx, options, allow_col0_star=in_list_item
            )
            current_container().append(plist)
            continue

        # 12. Paragraph (contiguous non-boundary lines)
        para_lines: list[str] = [line.strip()]
        idx += 1
        while idx < total and not _is_block_boundary(
            lines, idx, in_list_item=in_list_item
        ):
            para_lines.append(lines[idx].strip())
            idx += 1

        joined_parts: list[str] = []
        for pos, part in enumerate(para_lines):
            if not part:
                continue
            joined_parts.append(part)
            if pos + 1 < len(para_lines):
                joined_parts.append("\n" if _TRAILING_BREAK_RE.search(part) else " ")
        para_text = "".join(joined_parts)
        if para_text:
            current_container().append(
                Paragraph(children=parse_org_inline(para_text, options))
            )

    while stack:
        finalize_top()

    return (doc_keywords, doc_properties, root_blocks, doc_footnotes)


def parse_org(
    text: str,
    options: OrgParseOptions | None = None,
) -> Document:
    """Parse an Org-mode document string into a canonical IR Document."""
    opts = options or OrgParseOptions()
    if not text:
        return Document()
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = (
        normalized[:-1].split("\n")
        if normalized.endswith("\n")
        else normalized.split("\n")
    )
    keywords, properties, blocks, footnotes = _parse_document_parts(
        lines, opts, allow_preamble=True
    )
    children = _wrap_leading_section(blocks, opts.wrap_sections)
    return Document(
        keywords=tuple(keywords),
        properties=properties,
        children=children,
        footnotes=tuple(footnotes),
    )


__all__ = ["parse_org", "parse_org_inline"]
# org-parse ends here
