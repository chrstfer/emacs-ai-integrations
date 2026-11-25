"""Unit tests for the GFM parser and table.el layout vertical slice."""

import shutil
import subprocess
from typing import TYPE_CHECKING

import pytest
from agent_doc_transforms.formats.gfm import (
    GfmParseOptions,
    TableElOptions,
    TableElRenderResult,
    allocate_table_el_widths,
    parse_gfm,
    parse_gfm_inline,
    render_document_tables_as_table_el,
    render_table_el,
    wrap_table_el_cell,
)
from agent_doc_transforms.ir import (
    Bold,
    Code,
    Document,
    FootnoteDefinition,
    FootnoteReference,
    Headline,
    HorizontalRule,
    Italic,
    Link,
    ListItem,
    Paragraph,
    PlainList,
    QuoteBlock,
    Section,
    SrcBlock,
    StrikeThrough,
    Table,
    TableCell,
    TableRow,
    Text,
    Verbatim,
    find_all,
    plain_text,
)

if TYPE_CHECKING:
    from pathlib import Path


def test_schema_validation_bounds() -> None:
    with pytest.raises(ValueError, match="max_table_width"):
        GfmParseOptions(max_table_width=0)
    with pytest.raises(ValueError, match="max_table_width"):
        TableElOptions(max_table_width=-5)
    with pytest.raises(ValueError, match="min_column_floor"):
        TableElOptions(min_column_floor=0)
    with pytest.raises(ValueError, match="footnote_prefix"):
        TableElOptions(footnote_prefix="")
    with pytest.raises(ValueError, match="footnote_prefix"):
        TableElOptions(footnote_prefix="   ")
    with pytest.raises(ValueError, match="footnote_prefix"):
        TableElOptions(footnote_prefix="bad[1]")
    with pytest.raises(ValueError, match="next_footnote_index"):
        TableElRenderResult(table=Table(), footnotes=(), next_footnote_index=0)


def test_inline_multi_backtick_code_spans_and_unclosed() -> None:
    assert parse_gfm_inline("") == ()
    nodes = parse_gfm_inline(
        "Use `x` and ``a `b` c`` and `` padded `` and ``   `` and `unclosed"
    )
    assert nodes == (
        Text("Use "),
        Verbatim("x"),
        Text(" and "),
        Verbatim("a `b` c"),
        Text(" and "),
        Verbatim("padded"),
        Text(" and "),
        Verbatim("   "),
        Text(" and `unclosed"),
    )


def test_inline_links_images_and_file_url_normalization() -> None:
    md = (
        "Read [CONTEXT.org](file:///home/user/proj/CONTEXT.org) "
        'and [spec](file:///home/user/proj/spec.py#L10-L25 "Spec Title") '
        "and [Wiki](https://en.wikipedia.org/wiki/Emacs_(editor)) "
        "and ![Logo](<https://example.com/a (1).png>) "
        "and [](https://example.com/empty) "
        "and [**bold** `code` [nested]](https://example.com/n)."
    )
    nodes = parse_gfm_inline(md)
    links = [node for node in nodes if isinstance(node, Link)]
    assert len(links) == 6
    assert links[0] == Link(
        target="file:/home/user/proj/CONTEXT.org",
        label=(Text("CONTEXT.org"),),
    )
    assert links[1] == Link(
        target="file:/home/user/proj/spec.py::10",
        label=(Text("spec"),),
    )
    assert links[2] == Link(
        target="https://en.wikipedia.org/wiki/Emacs_(editor)",
        label=(Text("Wiki"),),
    )
    assert links[3] == Link(
        target="https://example.com/a (1).png",
        label=(Text("Logo"),),
    )
    assert links[4] == Link(
        target="https://example.com/empty",
        label=None,
    )
    assert links[5] == Link(
        target="https://example.com/n",
        label=(
            Bold(children=(Text("bold"),)),
            Text(" "),
            Verbatim("code"),
            Text(" [nested]"),
        ),
    )

    raw_nodes = parse_gfm_inline(
        "[spec](file:///tmp/a.py#L42)",
        GfmParseOptions(normalize_file_links=False),
    )
    assert raw_nodes == (Link(target="file:///tmp/a.py#L42", label=(Text("spec"),)),)


def test_inline_emphasis_snake_case_and_math_preservation() -> None:
    nodes = parse_gfm_inline(
        "***both*** **bold** __underbold__ *it* _underit_ ~~del~~ "
        "**outer *inner* `tick`** snake_case_ident 2 * 3 * 4"
    )
    assert nodes == (
        Bold(children=(Italic(children=(Text("both"),)),)),
        Text(" "),
        Bold(children=(Text("bold"),)),
        Text(" "),
        Bold(children=(Text("underbold"),)),
        Text(" "),
        Italic(children=(Text("it"),)),
        Text(" "),
        Italic(children=(Text("underit"),)),
        Text(" "),
        StrikeThrough(children=(Text("del"),)),
        Text(" "),
        Bold(
            children=(
                Text("outer "),
                Italic(children=(Text("inner"),)),
                Text(" "),
                Verbatim("tick"),
            )
        ),
        Text(" snake_case_ident 2 * 3 * 4"),
    )


def test_fenced_code_blocks_unclosed_and_inline_triple_ticks() -> None:
    md = (
        "```python title=demo\n"
        "# Heading comment inside code\n"
        "* Not an Org heading\n"
        "#+TITLE: Raw\n"
        "```\n\n"
        "```inline_span``` starts a paragraph.\n\n"
        "~~~bash\n"
        "echo 'unclosed at eof'"
    )
    doc = parse_gfm(md)
    assert len(doc.children) == 3
    assert doc.children[0] == SrcBlock(
        language="python",
        body="# Heading comment inside code\n* Not an Org heading\n#+TITLE: Raw",
    )
    assert doc.children[1] == Paragraph(
        children=(
            Verbatim("inline_span"),
            Text(" starts a paragraph."),
        )
    )
    assert doc.children[2] == SrcBlock(
        language="bash",
        body="echo 'unclosed at eof'",
    )


def test_headings_hierarchy_normalization_and_shift() -> None:
    md = (
        "Preamble line 1\n"
        "Preamble line 2.\n\n"
        "```sh\n"
        "# comment ignored by normalization\n"
        "```\n\n"
        "### Top One ###\n"
        "Intro under top one.\n\n"
        "#### Sub C#\n"
        "Sub body.\n\n"
        "### Sibling Two\n"
        "Sibling body."
    )
    doc = parse_gfm(
        md,
        GfmParseOptions(normalize_heading_levels=True, heading_level_shift=1),
    )
    # Preamble paragraph + fenced block precede first headline.
    assert isinstance(doc.children[0], Paragraph)
    assert plain_text(doc.children[0]) == "Preamble line 1 Preamble line 2."
    assert isinstance(doc.children[1], SrcBlock)

    # Shallowest heading outside fence was level 3 -> normalized to 1, shifted +1 -> 2.
    top1 = doc.children[2]
    assert isinstance(top1, Headline)
    assert top1.level == 2
    assert plain_text(top1.title) == "Top One"
    assert len(top1.children) == 2
    assert isinstance(top1.children[0], Paragraph)

    sub = top1.children[1]
    assert isinstance(sub, Headline)
    assert sub.level == 3
    assert plain_text(sub.title) == "Sub C#"
    assert len(sub.children) == 1

    top2 = doc.children[3]
    assert isinstance(top2, Headline)
    assert top2.level == 2
    assert plain_text(top2.title) == "Sibling Two"

    # Negative shift clamps safely at level >= 1.
    clamped = parse_gfm("# Top", GfmParseOptions(heading_level_shift=-5))
    assert isinstance(clamped.children[0], Headline)
    assert clamped.children[0].level == 1


def test_horizontal_rules_and_blockquotes() -> None:
    md = (
        "---\n\n"
        "> Quoted **text** with `cmd`\n"
        "> - Nested bullet\n"
        "> > Deep quote\n\n"
        "***\n\n"
        "___"
    )
    doc = parse_gfm(md)
    assert isinstance(doc.children[0], HorizontalRule)
    assert isinstance(doc.children[1], QuoteBlock)
    assert isinstance(doc.children[2], HorizontalRule)
    assert isinstance(doc.children[3], HorizontalRule)

    quote = doc.children[1]
    assert isinstance(quote.children[0], Paragraph)
    assert isinstance(quote.children[1], PlainList)
    assert isinstance(quote.children[2], QuoteBlock)

    stripped = parse_gfm(md, GfmParseOptions(strip_horizontal_rules=True))
    assert len(stripped.children) == 1
    assert isinstance(stripped.children[0], QuoteBlock)


def test_lists_task_items_continuations_and_nesting() -> None:
    md = (
        "- [ ] Open task\n"
        "  continues on next line\n"
        "  - [x] Nested done\n"
        "  - [X] Nested upper\n"
        "\n"
        "* **Bold Lead**: Kept as Bold inside Paragraph\n"
        "1. First ordered\n"
        "2) Second ordered\n\n"
        "Trailing paragraph."
    )
    doc = parse_gfm(md)
    assert len(doc.children) == 3
    ul = doc.children[0]
    assert isinstance(ul, PlainList)
    assert ul.ordered is False
    assert len(ul.items) == 2

    first_item = ul.items[0]
    assert first_item.bullet == "-"
    assert first_item.checkbox == "off"
    assert isinstance(first_item.children[0], Paragraph)
    assert plain_text(first_item.children[0]) == "Open task continues on next line"
    nested = first_item.children[1]
    assert isinstance(nested, PlainList)
    assert nested.items[0].checkbox == "on"
    assert nested.items[1].checkbox == "on"

    second_item = ul.items[1]
    assert second_item.tag == ()
    assert second_item.children[0] == Paragraph(
        children=(
            Bold(children=(Text("Bold Lead"),)),
            Text(": Kept as Bold inside Paragraph"),
        )
    )

    ol = doc.children[1]
    assert isinstance(ol, PlainList)
    assert ol.ordered is True
    assert [item.bullet for item in ol.items] == ["1.", "2."]

    assert isinstance(doc.children[2], Paragraph)

    # Disabling task list parsing keeps [ ] in paragraph text.
    no_tasks = parse_gfm("- [ ] Raw", GfmParseOptions(parse_task_lists=False))
    no_task_list = no_tasks.children[0]
    assert isinstance(no_task_list, PlainList)
    assert no_task_list.items[0].checkbox is None
    assert plain_text(no_task_list.items[0].children[0]) == "[ ] Raw"


def test_gfm_pipe_tables_escaped_pipes_backticks_and_uneven_rows() -> None:
    md = (
        "| Col \\| One | `a | b` | ``c | `d` | e`` |\n"
        "| :--- | :-: | -: |\n"
        "| **val** |\n"
        "| 1 | 2 | 3 |"
    )
    doc = parse_gfm(md)
    assert len(doc.children) == 1
    table = doc.children[0]
    assert isinstance(table, Table)
    assert table.style == "org"
    assert len(table.rows) == 3
    assert table.rows[0].is_header is True
    assert [plain_text(c) for c in table.rows[0].cells] == [
        "Col | One",
        "a | b",
        "c | `d` | e",
    ]
    assert table.rows[1].is_header is False
    assert len(table.rows[1].cells) == 3
    assert table.rows[1].cells[0].content == (Bold(children=(Text("val"),)),)
    assert table.rows[1].cells[1].content == ()
    assert table.rows[1].cells[2].content == ()

    # Single-hyphen separator line also recognized; parse_tables=False disables.
    single_dash = "| A | B |\n| - | - |\n| 1 | 2 |"
    assert isinstance(parse_gfm(single_dash).children[0], Table)
    disabled = parse_gfm(single_dash, GfmParseOptions(parse_tables=False))
    assert isinstance(disabled.children[0], Paragraph)


def test_allocate_table_el_widths_and_wrap_cell() -> None:
    # Fits without shrinking
    assert allocate_table_el_widths([5, 10], 50) == [5, 10]
    assert allocate_table_el_widths([5, 100], None) == [5, 100]
    assert allocate_table_el_widths([], 40) == []

    # Locks narrow column, distributes remainder proportionally
    widths = allocate_table_el_widths([4, 40, 80], 60, min_column_floor=4)
    assert widths[0] == 4
    assert sum(widths) + (3 * 3 + 1) <= 60
    assert widths[2] > widths[1] >= 4

    # Extreme tiny budget falls back to 1
    assert allocate_table_el_widths([10, 10, 10], 10) == [1, 1, 1]

    with pytest.raises(ValueError, match="min_column_floor"):
        allocate_table_el_widths([4], 20, min_column_floor=0)
    with pytest.raises(ValueError, match="max_table_width"):
        allocate_table_el_widths([4], 0)
    with pytest.raises(ValueError, match="width"):
        wrap_table_el_cell("abc", 0)

    # Keeps verbatim, code, Org bracket links, and [fn:tbl-1] atomic
    open_l = "[" + "["
    mid_l = "]" + "["
    close_l = "]" + "]"
    org_link = f"{open_l}https://example.com/a{mid_l}My Link{close_l}"
    wrapped_link = wrap_table_el_cell(f"See {org_link} now", 15)
    assert org_link in wrapped_link
    assert wrap_table_el_cell("Run =uv run= and ~git status~", 12) == [
        "Run =uv run=",
        "and",
        "~git status~",
    ]
    assert wrap_table_el_cell("See [fn:tbl-10]", 6) == ["See", "[fn:tbl-10]"]
    assert wrap_table_el_cell("   ", 10) == [""]


def test_render_table_el_grid_invariants_and_overflow_link_extraction() -> None:
    long_url = "https://example.com/very/long/path/to/documentation/reference.html"
    short_url = "https://a.co"
    md = (
        "| Item | Reference |\n"
        "| --- | --- |\n"
        f"| Short | [Go]({short_url}) |\n"
        f"| Long | **See** [Guide Docs]({long_url}) now |\n"
    )
    doc = parse_gfm(
        md,
        GfmParseOptions(
            table_style="table.el",
            max_table_width=45,
            extract_overflow_table_links=True,
        ),
    )
    table = doc.children[0]
    assert isinstance(table, Table)
    assert table.style == "table.el"

    lines = table.raw.splitlines()
    assert len({len(line) for line in lines}) == 1
    assert lines[0].startswith("+") and lines[0].endswith("+")
    assert "+===+" not in table.raw
    assert len(lines[0]) <= 45

    # Short link remained inline; long link extracted to [fn:tbl-1].
    open_l = "[" + "["
    mid_l = "]" + "["
    close_l = "]" + "]"
    assert f"{open_l}{short_url}{mid_l}Go{close_l}" in table.raw
    assert "[fn:tbl-1]" in table.raw
    assert long_url not in table.raw
    assert FootnoteReference(label="tbl-1") in table.rows[2].cells[1].content

    assert doc.footnotes == (
        FootnoteDefinition(
            label="tbl-1",
            content=(
                Paragraph(
                    children=(Link(target=long_url, label=(Text("Guide Docs"),)),)
                ),
            ),
        ),
    )

    # When extraction is disabled, overflowing Org link stays intact and widens grid.
    no_extract = parse_gfm(
        md,
        GfmParseOptions(
            table_style="table.el",
            max_table_width=45,
            extract_overflow_table_links=False,
        ),
    )
    no_ext_tbl = no_extract.children[0]
    assert isinstance(no_ext_tbl, Table)
    assert no_extract.footnotes == ()
    assert len({len(line) for line in no_ext_tbl.raw.splitlines()}) == 1
    assert f"{open_l}{long_url}{mid_l}Guide Docs{close_l}" in no_ext_tbl.raw


def test_document_unique_footnotes_across_nested_tables_and_collisions() -> None:
    long_1 = "https://example.com/first/very/long/resource/path/one"
    long_2 = "https://example.com/second/very/long/resource/path/two"
    long_3 = "https://example.com/third/very/long/resource/path/three"

    table_a = parse_gfm(
        f"| K | V |\n|---|---|\n| a | [First Link]({long_1}) |"
    ).children[0]
    table_b = parse_gfm(
        f"| K | V |\n|---|---|\n| b | [Second Link]({long_2}) |"
    ).children[0]
    table_c = parse_gfm(
        f"| K | V |\n|---|---|\n| c | [Third Link]({long_3}) |"
    ).children[0]
    assert isinstance(table_a, Table)
    assert isinstance(table_b, Table)
    assert isinstance(table_c, Table)

    doc = Document(
        children=(
            Headline(
                level=1,
                title=(Text("Sec"),),
                children=(
                    Section(children=(table_a,)),
                    QuoteBlock(children=(table_b,)),
                    PlainList(items=(ListItem(children=(table_c,)),)),
                ),
            ),
        ),
        footnotes=(
            FootnoteDefinition(
                label="tbl-2",
                content=(Paragraph(children=(Text("pre-existing"),)),),
            ),
        ),
    )
    rendered = render_document_tables_as_table_el(
        doc, TableElOptions(max_table_width=36)
    )
    rendered_tables = find_all(rendered, Table)
    assert len(rendered_tables) == 3
    assert all(tbl.style == "table.el" for tbl in rendered_tables)
    assert "[fn:tbl-3]" in rendered_tables[0].raw
    assert "[fn:tbl-4]" in rendered_tables[1].raw
    assert "[fn:tbl-5]" in rendered_tables[2].raw
    assert [fn.label for fn in rendered.footnotes] == [
        "tbl-2",
        "tbl-3",
        "tbl-4",
        "tbl-5",
    ]


def test_render_table_el_empty_and_no_wrap() -> None:
    empty = render_table_el(Table())
    assert empty.table == Table(rows=(), style="table.el", raw="")
    assert empty.footnotes == ()
    assert empty.next_footnote_index == 1

    zero_cols = render_table_el(Table(rows=(TableRow(cells=()),)))
    assert zero_cols.table.raw == ""

    long_text = "x" * 130
    wide = render_table_el(
        Table(
            rows=(
                TableRow(
                    is_header=True,
                    cells=(TableCell((Text("K"),)), TableCell((Text("V"),))),
                ),
                TableRow(
                    cells=(TableCell((Code("k"),)), TableCell((Text(long_text),))),
                ),
            )
        ),
        TableElOptions(max_table_width=None),
    )
    assert len(wide.table.raw.splitlines()) == 5
    assert "~k~" in wide.table.raw
    assert long_text in wide.table.raw


def test_table_el_recognized_by_emacs_if_available(tmp_path: Path) -> None:
    if shutil.which("emacs") is None:
        pytest.skip("emacs binary not installed")

    long_url = "https://example.com/docs/very/long/path/emacs_integration_guide.html"
    md = (
        "| Tool | Notes |\n"
        "| :--- | :--- |\n"
        "| `emacs` | Verifies multi-line wrapped cells inside table.el grid |\n"
        f"| `docs` | Read [Emacs Guide]({long_url}) for details |\n"
    )
    doc = parse_gfm(
        md,
        GfmParseOptions(table_style="table.el", max_table_width=52),
    )
    table = doc.children[0]
    assert isinstance(table, Table)
    assert len({len(line) for line in table.raw.splitlines()}) == 1

    tmp_org = tmp_path / "gfm_table_el.org"
    tmp_org.write_text(table.raw + "\n", encoding="utf-8")

    elisp = """
(progn
  (require 'org)
  (require 'org-element)
  (require 'table)
  (with-temp-buffer
    (insert-file-contents (car command-line-args-left))
    (org-mode)
    (goto-char (point-min))
    (let* ((el (org-element-at-point))
           (el-type (org-element-type el))
           (tbl-type (org-element-property :type el)))
      (unless (and (eq el-type 'table) (eq tbl-type 'table.el))
        (error "Unexpected org-element: type=%S :type=%S" el-type tbl-type)))
    (search-forward "=emacs=")
    (unless (consp (table--probe-cell))
      (error "table--probe-cell failed on =emacs="))
    (search-forward "[fn:tbl-1]")
    (unless (consp (table--probe-cell))
      (error "table--probe-cell failed on [fn:tbl-1]"))
    (princ "OK table.el verified\\n")))
"""
    proc = subprocess.run(
        ["emacs", "--batch", "--eval", elisp, str(tmp_org)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Emacs failed:\nstdout={proc.stdout}\nstderr={proc.stderr}"
    )
    assert "OK table.el verified" in proc.stdout


def test_collapsed_single_line_gfm_pipe_table() -> None:
    row1 = (
        "| 1 | `foundation` | "
        "[toolchain-workspace/spec.org](file:///tmp/toolchain-workspace/spec.org) | "
        "`Cargo.toml`, `python/pyproject.toml` | none |"
    )
    row2 = (
        "| 2 | `foundation` | "
        "[udc-toml-config/spec.org](file:///tmp/udc-toml-config/spec.org) | "
        "`crates/udc-config/`, `docs/udc.example.toml` | `toolchain-workspace` |"
    )
    row3 = (
        "| 3 | `menu` | "
        "[menu-core-engine/spec.org](file:///tmp/menu-core-engine/spec.org) | "
        "`crates/udc-core/` | `toolchain-workspace` |"
    )
    md = (
        "## 2. Created AFW Features (Dependency DAG)\n"
        "| # | Category | Feature Specification | Writable Scope | Depends On |   "
        "| :-: | :--- | :--- | :--- | :--- |   "
        f"{row1}   {row2}   {row3}\n"
        "Paragraph immediately before table.\n"
        "| Col A | Col B |   | --- | --- |   | `x |   | y` | val |\n\n"
        "| Normal |   | Row without separator |"
    )
    doc = parse_gfm(md)
    assert len(doc.children) == 1

    heading = doc.children[0]
    assert isinstance(heading, Headline)
    assert len(heading.children) == 4
    tbl1 = heading.children[0]
    assert isinstance(tbl1, Table)
    assert tbl1.style == "org"
    assert len(tbl1.rows) == 4
    assert tbl1.rows[0].is_header is True
    assert [plain_text(c) for c in tbl1.rows[0].cells] == [
        "#",
        "Category",
        "Feature Specification",
        "Writable Scope",
        "Depends On",
    ]
    assert [plain_text(c) for c in tbl1.rows[1].cells] == [
        "1",
        "foundation",
        "toolchain-workspace/spec.org",
        "Cargo.toml, python/pyproject.toml",
        "none",
    ]
    link = tbl1.rows[1].cells[2].content[0]
    assert isinstance(link, Link)
    assert link.target == "file:/tmp/toolchain-workspace/spec.org"

    # Paragraph terminated cleanly before collapsed table with zero blank lines.
    para = heading.children[1]
    assert isinstance(para, Paragraph)
    assert plain_text(para) == "Paragraph immediately before table."

    # Backtick span containing |   | is not split as a row boundary; trailing
    # pipe-like text without separator stays a Paragraph.
    tbl2 = heading.children[2]
    assert isinstance(tbl2, Table)
    assert len(tbl2.rows) == 2
    assert [plain_text(c) for c in tbl2.rows[1].cells] == ["x |   | y", "val"]

    trailing = heading.children[3]
    assert isinstance(trailing, Paragraph)
    assert plain_text(trailing) == "| Normal |   | Row without separator |"
