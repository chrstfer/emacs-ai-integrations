# [[file:../../../agent-doc-transforms.org::*=markdown_to_org=][=markdown_to_org=:1]]
"""Zero-dependency Markdown-to-Org converter tailored for LLM output."""

import re
import textwrap
from dataclasses import dataclass
from typing import Literal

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
_GRILLING_Q_RE = re.compile(
    r"^(?:❓|❔|\[\?\])?[ \t]*(?:\*\*|\*)?(Q\d+)(?:\*\*|\*)?"
    r"[ \t]*(?:[-–—:][ \t]*)?(.*)$"
)
_GRILLING_REC_RE = re.compile(r"^(?:➡️|➡|→|->)[ \t]*(.*)$")
_MD_LINK_PLAIN_RE = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_MD_CODE_PLAIN_RE = re.compile(r"`+([^`]+)`+")
_MD_EMPH_PLAIN_RE = re.compile(r"(?:\*\*\*|\*\*|__|~~|\*|(?<![\w])_|_(?!\w))")
_EMOJI_MAP: tuple[tuple[str, str], ...] = (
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
_ORG_LINK_DESC_PAT = r"(?:[^\[\]\n]|\[[^\[\]\n]*\])+"
_ORG_LINK_PAT = (
    r"\[" r"\[" r"[^\[\]\n]+" rf"(?:\]" r"\[" rf"{_ORG_LINK_DESC_PAT})?" r"\]" r"\]"
)
_ORG_VERBATIM_PAT = r"(?<![\w=])=(?!\s)[^=\n]+?(?<!\s)=(?![\w=])"
_ORG_FOOTNOTE_REF_PAT = r"\[fn:[^\]\s]+\]"
_ORG_LINK_RE = re.compile(_ORG_LINK_PAT)
_ORG_FOOTNOTE_REF_RE = re.compile(_ORG_FOOTNOTE_REF_PAT)
_CELL_LINK_SCAN_RE = re.compile(rf"({_ORG_VERBATIM_PAT})|({_ORG_LINK_PAT})")
_CELL_CHUNK_RE = re.compile(
    rf"(?:{_ORG_LINK_PAT}|{_ORG_VERBATIM_PAT}|{_ORG_FOOTNOTE_REF_PAT}|\S)+"
)


@dataclass(frozen=True, slots=True)
class ConvertOptions:
    """Configuration options for Markdown-to-Org conversion."""

    heading_level_shift: int = 1
    normalize_heading_levels: bool = True
    strip_horizontal_rules: bool = True
    escape_org_code_lines: bool = True
    normalize_file_links: bool = True
    replace_emojis: bool = True
    transform_grilling_questions: bool = True
    grilling_preview_max_chars: int = 60
    table_format: Literal["org", "table.el"] = "org"
    max_table_width: int | None = 116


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


@dataclass(frozen=True, slots=True)
class _FootnoteBlock:
    lines: tuple[str, ...]


@dataclass(slots=True)
class _FootnoteCounter:
    next_index: int = 1

    def peek_ref(self) -> str:
        return f"[fn:tbl-{self.next_index}]"

    def allocate_ref(self) -> str:
        ref = self.peek_ref()
        self.next_index += 1
        return ref


type _Block = (
    _HeadingBlock | _ParagraphBlock | _ListBlock | _RawBlock | _FootnoteBlock
)


def escape_org_block_line(line: str) -> str:
    """Comma-escape lines that Org-mode would parse as headings or keywords."""
    return _ORG_ESCAPE_LINE_RE.sub(r"\1,\2", line)


def replace_emojis_with_idiomatic(text: str) -> str:
    """Replace emojis with idiomatic ASCII/Org tokens and strip residual pictographs."""
    out = text
    for emoji, replacement in _EMOJI_MAP:
        if emoji in out:
            out = out.replace(emoji, replacement)
    out = _UNICODE_EMOJI_RE.sub("", out)
    out = re.sub(r"[ \t]{2,}", " ", out)
    return out.strip() if text.strip() != out and out.startswith(" ") else out


def _strip_markdown_formatting(text: str) -> str:
    """Strip inline Markdown syntax to produce plain heading preview text."""
    plain = _MD_LINK_PLAIN_RE.sub(r"\1", text)
    plain = _MD_CODE_PLAIN_RE.sub(r"\1", plain)
    plain = _MD_EMPH_PLAIN_RE.sub("", plain)
    plain = replace_emojis_with_idiomatic(plain)
    return re.sub(r"\s+", " ", plain).strip()


def _truncate_preview(text: str, max_chars: int) -> str:
    """Truncate plain text cleanly at a word boundary within max_chars."""
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    cutoff = max(1, max_chars - 3)
    sliced = text[:cutoff].rstrip()
    if " " in sliced and len(text) > cutoff and text[cutoff] != " ":
        sliced = sliced.rsplit(" ", 1)[0].rstrip(" ,;:-")
    return f"{sliced}..."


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
    work = replace_emojis_with_idiomatic(text) if opts.replace_emojis else text
    tokens: list[str] = []
    work = _extract_code_spans(work, tokens)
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


def _allocate_table_el_widths(
    natural_widths: list[int], max_table_width: int | None
) -> list[int]:
    """Allocate per-column content widths within max_table_width."""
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

    # Lock columns whose natural width already fits within an equal share.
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

    # Distribute remaining budget proportionally above a sensible minimum floor.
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
    """Wrap cell text to width while keeping Org bracket links intact.

    Verbatim spans stay intact when they fit within width and hard-wrap cleanly
    if they exceed width. Oversized Org bracket links stay intact on their own
    line so their syntax is never corrupted; the caller widens that column
    uniformly across all rows and borders. Ticket gfm-tbl-04 hooks in before
    wrapping to extract overflowing Org bracket links into footnotes.
    """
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

        if (
            len(chunk) <= width
            or _ORG_LINK_RE.search(chunk)
            or _ORG_FOOTNOTE_REF_RE.search(chunk)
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


def _extract_overflow_links_in_cell(
    cell: str, max_width: int, counter: _FootnoteCounter
) -> tuple[str, list[str]]:
    """Replace overflowing non-verbatim Org links in a cell with [fn:tbl-N] refs."""
    extracted: list[str] = []

    def replace_match(match: re.Match[str]) -> str:
        if match.lastindex == 1:
            return match.group(1)
        link_text = match.group(2)
        if len(link_text) > max_width and len(link_text) > len(counter.peek_ref()):
            ref = counter.allocate_ref()
            extracted.append(f"{ref} {link_text}")
            return ref
        return link_text

    updated = _CELL_LINK_SCAN_RE.sub(replace_match, cell)
    return updated, extracted


def _render_table_el(
    rows: list[list[str]],
    options: ConvertOptions,
    footnote_counter: _FootnoteCounter | None = None,
) -> tuple[list[str], list[str]]:
    """Render parsed GFM table rows into a closed Emacs ``table.el`` ASCII grid."""
    converted_rows = [[convert_inline(cell, options) for cell in row] for row in rows]
    col_count = max(len(r) for r in converted_rows)
    padded_rows = [r + [""] * (col_count - len(r)) for r in converted_rows]
    overhead = 3 * col_count + 1
    counter = (
        footnote_counter if footnote_counter is not None else _FootnoteCounter()
    )
    footnotes: list[str] = []

    if options.max_table_width is not None:
        while True:
            natural_widths = [
                max(1, *(len(row[col]) for row in padded_rows))
                for col in range(col_count)
            ]
            if sum(natural_widths) + overhead <= options.max_table_width:
                break
            target_widths = _allocate_table_el_widths(
                natural_widths, options.max_table_width
            )
            extracted_any = False
            for row in padded_rows:
                for col in range(col_count):
                    updated_cell, cell_footnotes = _extract_overflow_links_in_cell(
                        row[col], target_widths[col], counter
                    )
                    if cell_footnotes:
                        row[col] = updated_cell
                        footnotes.extend(cell_footnotes)
                        extracted_any = True
            if not extracted_any:
                break

    natural_widths = [
        max(1, *(len(row[col]) for row in padded_rows)) for col in range(col_count)
    ]
    needs_wrap = (
        options.max_table_width is not None
        and sum(natural_widths) + overhead > options.max_table_width
    )

    if not needs_wrap:
        wrapped_rows = [[[cell] for cell in row] for row in padded_rows]
        widths = natural_widths
    else:
        target_widths = _allocate_table_el_widths(
            natural_widths, options.max_table_width
        )
        wrapped_rows = [
            [
                _wrap_table_el_cell(row[col], target_widths[col])
                for col in range(col_count)
            ]
            for row in padded_rows
        ]
        widths = [
            max(1, *(len(line) for row in wrapped_rows for line in row[col]))
            for col in range(col_count)
        ]
        # If an intact Org link or footnote ref widened a column beyond
        # target_widths, re-wrap that column so sibling rows stay aligned.
        for col in range(col_count):
            if widths[col] > target_widths[col]:
                for row_idx, row in enumerate(padded_rows):
                    wrapped_rows[row_idx][col] = _wrap_table_el_cell(
                        row[col], widths[col]
                    )
                widths[col] = max(
                    1, *(len(line) for row in wrapped_rows for line in row[col])
                )

    border = "+" + "+".join("-" * (w + 2) for w in widths) + "+"
    output: list[str] = [border]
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
            output.append(f"| {inner} |")
        output.append(border)
    return output, footnotes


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


def _parse_blocks(
    lines: list[str],
    options: ConvertOptions,
    *,
    footnote_counter: _FootnoteCounter | None = None,
) -> list[_Block]:
    """Parse Markdown lines into structured Org blocks."""
    level_reduction = (
        max(0, _min_heading_level(lines) - 1) if options.normalize_heading_levels else 0
    )
    blocks: list[_Block] = []
    current_heading_level = max(1, options.heading_level_shift)
    counter = footnote_counter if footnote_counter is not None else _FootnoteCounter()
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
            current_heading_level = level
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
            inner_org = _emit_blocks(
                _parse_blocks(quote_lines, options, footnote_counter=counter)
            )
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
            if options.table_format == "table.el":
                rendered_table, table_footnotes = _render_table_el(
                    table_rows, options, counter
                )
            else:
                rendered_table = _render_org_table(table_rows, options)
                table_footnotes = []
            blocks.append(_RawBlock(tuple(rendered_table)))
            if table_footnotes:
                blocks.append(_FootnoteBlock(tuple(table_footnotes)))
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
        if not joined:
            continue

        q_match = (
            _GRILLING_Q_RE.match(joined)
            if options.transform_grilling_questions
            else None
        )
        if q_match and q_match.group(2).strip():
            q_id = q_match.group(1)
            q_body_raw = q_match.group(2).strip()
            answer_raw: str | None = None

            lookahead = i
            while lookahead < total and not lines[lookahead].strip():
                lookahead += 1
            if lookahead < total and _GRILLING_REC_RE.match(lines[lookahead].strip()):
                rec_parts: list[str] = []
                while lookahead < total and not _is_block_boundary(lines, lookahead):
                    rec_parts.append(lines[lookahead].strip())
                    lookahead += 1
                rec_joined = " ".join(part for part in rec_parts if part)
                rec_match = _GRILLING_REC_RE.match(rec_joined)
                if rec_match:
                    answer_raw = rec_match.group(1).strip()
                    i = lookahead

            preview = _truncate_preview(
                _strip_markdown_formatting(q_body_raw),
                options.grilling_preview_max_chars,
            )
            q_level = current_heading_level + 1
            blocks.append(_HeadingBlock(level=q_level, title=f"*{q_id}* - {preview}"))
            blocks.append(_HeadingBlock(level=q_level + 1, title="Q"))
            blocks.append(_ParagraphBlock(convert_inline(q_body_raw, options)))
            blocks.append(_HeadingBlock(level=q_level + 1, title="A"))
            if answer_raw:
                blocks.append(_ParagraphBlock(convert_inline(answer_raw, options)))
            continue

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
                if isinstance(prev_block, _FootnoteBlock):
                    out.extend(["", ""])
                else:
                    out.append("")
            if isinstance(block, _ParagraphBlock):
                out.append(block.text)
            elif isinstance(block, _ListBlock):
                out.extend(block.items)
            elif isinstance(block, _RawBlock | _FootnoteBlock):
                out.extend(block.lines)
        prev_block = block

    return "\n".join(out)


def markdown_to_org(text: str, options: ConvertOptions | None = None) -> str:
    """Convert a Markdown document string into structured Org-mode text."""
    opts = options or ConvertOptions()
    blocks = _parse_blocks(text.splitlines(), opts)
    return _emit_blocks(blocks)
# =markdown_to_org=:1 ends here
