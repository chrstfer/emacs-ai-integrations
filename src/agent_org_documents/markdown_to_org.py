# [[file:../../agent-org-documents.org::*=markdown_to_org=][=markdown_to_org=:1]]
"""Zero-dependency Markdown-to-Org converter tailored for LLM output."""

import re
from dataclasses import dataclass

_FENCE_OPEN_RE = re.compile(r"^([ \t]{0,3})(`{3,}|~{3,})[ \t]*([^\s`~]*).*$")
_HEADING_RE = re.compile(r"^[ \t]{0,3}(#{1,6})[ \t]+(.*?)[ \t]*#*[ \t]*$")
_HR_RE = re.compile(r"^[ \t]{0,3}(?:(?:\*[ \t]*){3,}|(?:-[ \t]*){3,}|(?:_[ \t]*){3,})$")
_BLOCKQUOTE_RE = re.compile(r"^[ \t]{0,3}> ?(.*)$")
_TABLE_SEP_RE = re.compile(
    r"^[ \t]*\|?[ \t]*:?-{3,}:?[ \t]*(?:\|[ \t]*:?-{3,}:?[ \t]*)+\|?[ \t]*$"
    r"|^[ \t]*\|[ \t]*:?-{3,}:?[ \t]*\|[ \t]*$"
)
_UNORDERED_LIST_RE = re.compile(r"^([ \t]*)([-*+])[ \t]+(.*)$")
_ORDERED_LIST_RE = re.compile(r"^([ \t]*)(\d+)[.)][ \t]+(.*)$")
_TASK_BOX_RE = re.compile(r"^\[([ xX])\][ \t]+(.*)$")
_BOLD_LEAD_OUTSIDE_RE = re.compile(
    r"^(?:\*\*([^*]+?)\*\*|__([^_]+?)__)[ \t]*:[ \t]*(.*)$"
)
_BOLD_LEAD_INSIDE_RE = re.compile(
    r"^(?:\*\*([^*]+?):[ \t]*\*\*|__([^_]+?):[ \t]*__)[ \t]*(.*)$"
)
_ORG_ESCAPE_LINE_RE = re.compile(r"^([ \t]*)(,*(\*|#\+))")
_FILE_URL_LINE_RE = re.compile(r"^file://(/.*?)#L(\d+)(?:-L\d+)?$")
_FILE_URL_RE = re.compile(r"^file://(/.*)$")

_BOLD_ITALIC_RE = re.compile(r"(?<!\*)\*\*\*(?!\s)(.+?)(?<!\s)\*\*\*(?!\*)")
_BOLD_STAR_RE = re.compile(r"(?<!\*)\*\*(?!\s)(.+?)(?<!\s)\*\*(?!\*)")
_BOLD_UNDER_RE = re.compile(r"(?<![\w\\])__(?!\s)(.+?)(?<!\s)__(?!\w)")
_STRIKE_RE = re.compile(r"(?<!~)~~(?!\s)(.+?)(?<!\s)~~(?!~)")
_ITALIC_STAR_RE = re.compile(r"(?<!\*)\*(?!\s)(.+?)(?<!\s)\*(?!\*)")
_ITALIC_UNDER_RE = re.compile(r"(?<![\w\\])_(?!\s)(.+?)(?<!\s)_(?!\w)")
_TOKEN_RE = re.compile(r"\x00ORGTOK(\d+)\x00")


@dataclass(frozen=True, slots=True)
class ConvertOptions:
    """Configuration options for Markdown-to-Org conversion."""

    heading_level_shift: int = 1
    normalize_heading_levels: bool = True
    strip_horizontal_rules: bool = True
    escape_org_code_lines: bool = True
    normalize_file_links: bool = True


@dataclass(frozen=True, slots=True)
class _HeadingBlock:
    level: int
    title: str


@dataclass(frozen=True, slots=True)
class _ParagraphBlock:
    text: str


@dataclass(frozen=True, slots=True)
class _ListBlock:
    items: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _RawBlock:
    lines: tuple[str, ...]


type _Block = _HeadingBlock | _ParagraphBlock | _ListBlock | _RawBlock


def escape_org_block_line(line: str) -> str:
    """Comma-escape lines that Org-mode would parse as headings or keywords."""
    return _ORG_ESCAPE_LINE_RE.sub(r"\1,\2", line)


def _normalize_link_target(raw_target: str, options: ConvertOptions) -> str:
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


def _extract_code_spans(text: str, tokens: list[str]) -> str:
    """Replace backtick code spans with Org =verbatim= placeholders."""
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
        tokens.append(f"={inner}=")
        out.append(f"\x00ORGTOK{tok_id}\x00")
        i = found + fence_len

    return "".join(out)


def _extract_links(text: str, tokens: list[str], options: ConvertOptions) -> str:
    """Replace Markdown links and images with Org bracket-link placeholders."""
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
        rendered_label = _convert_emphasis(raw_label, tokens)

        open_link = "[" "["
        mid_link = "]" "["
        close_link = "]" "]"
        org_link = (
            f"{open_link}{target}{mid_link}{rendered_label}{close_link}"
            if rendered_label
            else f"{open_link}{target}{close_link}"
        )
        tok_id = len(tokens)
        tokens.append(org_link)
        out.append(f"\x00ORGTOK{tok_id}\x00")
        i = url_end + 1

    return "".join(out)


def _convert_emphasis(text: str, tokens: list[str]) -> str:
    """Convert bold, italic, and strikethrough markup while protecting results."""

    def stash(rendered: str) -> str:
        tok_id = len(tokens)
        tokens.append(rendered)
        return f"\x00ORGTOK{tok_id}\x00"

    text = _BOLD_ITALIC_RE.sub(lambda m: stash(f"*/{m.group(1)}/*"), text)
    text = _BOLD_STAR_RE.sub(lambda m: stash(f"*{m.group(1)}*"), text)
    text = _BOLD_UNDER_RE.sub(lambda m: stash(f"*{m.group(1)}*"), text)
    text = _STRIKE_RE.sub(lambda m: stash(f"+{m.group(1)}+"), text)
    text = _ITALIC_STAR_RE.sub(lambda m: stash(f"/{m.group(1)}/"), text)
    text = _ITALIC_UNDER_RE.sub(lambda m: stash(f"/{m.group(1)}/"), text)
    return text


def _restore_tokens(text: str, tokens: list[str]) -> str:
    """Recursively expand placeholder tokens back to rendered Org text."""
    while "\x00ORGTOK" in text:
        text = _TOKEN_RE.sub(lambda m: tokens[int(m.group(1))], text)
    return text


def convert_inline(text: str, options: ConvertOptions | None = None) -> str:
    """Convert inline Markdown syntax to Org-mode syntax."""
    opts = options or ConvertOptions()
    tokens: list[str] = []
    work = _extract_code_spans(text, tokens)
    work = _extract_links(work, tokens, opts)
    work = _convert_emphasis(work, tokens)
    return _restore_tokens(work, tokens)


def _split_table_row(line: str) -> list[str]:
    """Split a Markdown table row on pipes outside backtick spans."""
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|") and not stripped.endswith(r"\|"):
        stripped = stripped[:-1]

    cells: list[str] = []
    buf: list[str] = []
    in_code = False
    i = 0
    length = len(stripped)
    while i < length:
        ch = stripped[i]
        if ch == "\\" and i + 1 < length and stripped[i + 1] == "|":
            buf.append("|")
            i += 2
            continue
        if ch == "`":
            in_code = not in_code
            buf.append(ch)
            i += 1
            continue
        if ch == "|" and not in_code:
            cells.append("".join(buf).strip())
            buf.clear()
            i += 1
            continue
        buf.append(ch)
        i += 1
    cells.append("".join(buf).strip())
    return cells


def _render_org_table(rows: list[list[str]], options: ConvertOptions) -> list[str]:
    """Render parsed GFM table rows into an aligned Org-mode table."""
    converted_rows = [[convert_inline(cell, options) for cell in row] for row in rows]
    col_count = max(len(r) for r in converted_rows)
    padded_rows = [r + [""] * (col_count - len(r)) for r in converted_rows]
    widths = [
        max(3, *(len(row[col]) for row in padded_rows)) for col in range(col_count)
    ]

    def format_row(row: list[str]) -> str:
        inner = " | ".join(cell.ljust(widths[idx]) for idx, cell in enumerate(row))
        return f"| {inner} |"

    separator = "|" + "+".join("-" * (w + 2) for w in widths) + "|"
    output = [format_row(padded_rows[0]), separator]
    for body_row in padded_rows[1:]:
        output.append(format_row(body_row))
    return output


def _convert_list_item(
    indent: str, marker: str, body: str, options: ConvertOptions
) -> str:
    """Convert an ordered or unordered list item, handling checkboxes and lead-ins."""
    checkbox = ""
    box_match = _TASK_BOX_RE.match(body)
    if box_match:
        state = "X" if box_match.group(1).lower() == "x" else " "
        checkbox = f"[{state}] "
        body = box_match.group(2)

    lead_match = _BOLD_LEAD_OUTSIDE_RE.match(body) or _BOLD_LEAD_INSIDE_RE.match(body)
    if lead_match:
        term = lead_match.group(1) or lead_match.group(2) or ""
        rest = lead_match.group(3)
        rendered_term = convert_inline(term.strip(), options)
        rendered_rest = convert_inline(rest, options)
        if rendered_rest:
            return f"{indent}{marker} {checkbox}{rendered_term} :: {rendered_rest}"
        return f"{indent}{marker} {checkbox}{rendered_term} ::"

    return f"{indent}{marker} {checkbox}{convert_inline(body, options)}"


def _is_list_line(line: str) -> bool:
    return bool(_UNORDERED_LIST_RE.match(line) or _ORDERED_LIST_RE.match(line))


def _is_block_boundary(lines: list[str], idx: int) -> bool:
    """Return True if lines[idx] begins a non-paragraph Markdown block."""
    line = lines[idx]
    if not line.strip():
        return True
    if _FENCE_OPEN_RE.match(line):
        return True
    if _HEADING_RE.match(line):
        return True
    if _HR_RE.match(line):
        return True
    if _BLOCKQUOTE_RE.match(line):
        return True
    if _is_list_line(line):
        return True
    return bool(
        "|" in line and idx + 1 < len(lines) and _TABLE_SEP_RE.match(lines[idx + 1])
    )


def _min_heading_level(lines: list[str]) -> int:
    """Find the lowest (shallowest) ATX heading level outside fenced code blocks."""
    min_level: int | None = None
    in_fence_re: re.Pattern[str] | None = None
    for line in lines:
        if in_fence_re is not None:
            if in_fence_re.match(line):
                in_fence_re = None
            continue
        fence_match = _FENCE_OPEN_RE.match(line)
        if fence_match:
            fence_chars = fence_match.group(2)
            in_fence_re = re.compile(
                rf"^[ \t]{{0,3}}{re.escape(fence_chars[0])}"
                rf"{{{len(fence_chars)},}}[ \t]*$"
            )
            continue
        heading_match = _HEADING_RE.match(line)
        if heading_match:
            lvl = len(heading_match.group(1))
            if min_level is None or lvl < min_level:
                min_level = lvl
    return min_level if min_level is not None else 1


def _parse_blocks(lines: list[str], options: ConvertOptions) -> list[_Block]:
    """Parse Markdown lines into structured Org blocks."""
    level_reduction = (
        max(0, _min_heading_level(lines) - 1) if options.normalize_heading_levels else 0
    )
    blocks: list[_Block] = []
    i = 0
    total = len(lines)

    while i < total:
        line = lines[i]
        if not line.strip():
            i += 1
            continue

        fence_match = _FENCE_OPEN_RE.match(line)
        if fence_match:
            indent, fence_chars, lang = fence_match.groups()
            fence_char = fence_chars[0]
            fence_len = len(fence_chars)
            close_re = re.compile(
                rf"^[ \t]{{0,3}}{re.escape(fence_char)}{{{fence_len},}}[ \t]*$"
            )
            header = f"{indent}#+begin_src {lang}" if lang else f"{indent}#+begin_src"
            code_lines = [header]
            i += 1
            while i < total and not close_re.match(lines[i]):
                code_line = lines[i]
                if options.escape_org_code_lines:
                    code_line = escape_org_block_line(code_line)
                code_lines.append(code_line)
                i += 1
            code_lines.append(f"{indent}#+end_src")
            if i < total:
                i += 1
            blocks.append(_RawBlock(tuple(code_lines)))
            continue

        heading_match = _HEADING_RE.match(line)
        if heading_match:
            hashes, title = heading_match.groups()
            normalized = max(1, len(hashes) - level_reduction)
            level = normalized + options.heading_level_shift
            blocks.append(
                _HeadingBlock(level=level, title=convert_inline(title, options))
            )
            i += 1
            continue

        if _HR_RE.match(line):
            if not options.strip_horizontal_rules:
                blocks.append(_RawBlock(("-----",)))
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
            inner_org = markdown_to_org("\n".join(quote_lines), options)
            rendered_quote = ["#+begin_quote"]
            for qline in inner_org.splitlines():
                if options.escape_org_code_lines:
                    qline = escape_org_block_line(qline)
                rendered_quote.append(qline)
            rendered_quote.append("#+end_quote")
            blocks.append(_RawBlock(tuple(rendered_quote)))
            continue

        if "|" in line and i + 1 < total and _TABLE_SEP_RE.match(lines[i + 1]):
            table_rows: list[list[str]] = [_split_table_row(line)]
            i += 2
            while i < total and "|" in lines[i] and lines[i].strip():
                table_rows.append(_split_table_row(lines[i]))
                i += 1
            blocks.append(_RawBlock(tuple(_render_org_table(table_rows, options))))
            continue

        if _is_list_line(line):
            items: list[str] = []
            while i < total:
                cur = lines[i]
                ul_match = _UNORDERED_LIST_RE.match(cur)
                if ul_match:
                    indent, _, body = ul_match.groups()
                    items.append(_convert_list_item(indent, "-", body, options))
                    i += 1
                    continue
                ol_match = _ORDERED_LIST_RE.match(cur)
                if ol_match:
                    indent, number, body = ol_match.groups()
                    items.append(
                        _convert_list_item(indent, f"{number}.", body, options)
                    )
                    i += 1
                    continue
                if not cur.strip():
                    lookahead = i + 1
                    while lookahead < total and not lines[lookahead].strip():
                        lookahead += 1
                    if lookahead < total and _is_list_line(lines[lookahead]):
                        i = lookahead
                        continue
                break
            blocks.append(_ListBlock(tuple(items)))
            continue

        para_parts: list[str] = []
        while i < total and not _is_block_boundary(lines, i):
            para_parts.append(lines[i].strip())
            i += 1
        joined = " ".join(part for part in para_parts if part)
        if joined:
            blocks.append(_ParagraphBlock(convert_inline(joined, options)))

    return blocks


def _emit_blocks(blocks: list[_Block]) -> str:
    """Emit structured Org blocks following subtree and spacing invariants."""
    out: list[str] = []
    prev_block: _Block | None = None
    last_heading_level: int | None = None

    for block in blocks:
        if isinstance(block, _HeadingBlock):
            if prev_block is not None:
                if (
                    isinstance(prev_block, _HeadingBlock)
                    and block.level > prev_block.level
                ):
                    pass
                elif (
                    last_heading_level is not None
                    and block.level == last_heading_level
                ):
                    out.append("")
                elif last_heading_level is not None:
                    out.extend(["", ""])
                else:
                    out.append("")
            out.append(f"{'*' * block.level} {block.title}")
            last_heading_level = block.level
        else:
            if prev_block is not None and not isinstance(prev_block, _HeadingBlock):
                out.append("")
            if isinstance(block, _ParagraphBlock):
                out.append(block.text)
            elif isinstance(block, _ListBlock):
                out.extend(block.items)
            elif isinstance(block, _RawBlock):
                out.extend(block.lines)
        prev_block = block

    return "\n".join(out)


def markdown_to_org(text: str, options: ConvertOptions | None = None) -> str:
    """Convert a Markdown document string into structured Org-mode text."""
    opts = options or ConvertOptions()
    blocks = _parse_blocks(text.splitlines(), opts)
    return _emit_blocks(blocks)
# =markdown_to_org=:1 ends here
