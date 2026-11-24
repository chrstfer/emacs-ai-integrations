"""Unit tests for the Org-mode vertical-slice layout emitter (formats/org/emit.py)."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from agent_doc_transforms.formats.org import (
    ORG_BRACKET_LINK_RE,
    OrgEmitStyle,
    emit_org,
    emit_org_block,
    emit_org_inline,
    format_org_link,
    parse_org,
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
    Section,
    SrcBlock,
    StrikeThrough,
    Table,
    TableCell,
    TableRow,
    Text,
    Verbatim,
)


def test_emit_subtree_and_blank_line_layout_rules() -> None:
    doc = Document(
        children=(
            Headline(
                level=1,
                title=(Text("Parent Empty"),),
                children=(
                    Headline(
                        level=2,
                        title=(Text("Child One"),),
                        children=(Paragraph(children=(Text("Body one."),)),),
                    ),
                    Headline(
                        level=2,
                        title=(Text("Child Two"),),
                        children=(Paragraph(children=(Text("Body two."),)),),
                    ),
                ),
            ),
            Headline(level=1, title=(Text("Next Top"),)),
            Headline(level=1, title=(Text("Sibling Top"),)),
        )
    )
    expected = (
        "* Parent Empty\n"
        "** Child One\n"
        "Body one.\n"
        "\n"
        "** Child Two\n"
        "Body two.\n"
        "\n"
        "\n"
        "* Next Top\n"
        "\n"
        "* Sibling Top"
    )
    assert emit_org(doc) == expected


def test_emit_parent_body_to_child_and_heading_metadata() -> None:
    doc = Document(
        children=(
            RawBlock(content="# -*- coding: utf-8; -*-", kind="comment"),
            Headline(
                level=1,
                todo_keyword="TODO",
                priority="[#A]",
                title=(Text("Task"),),
                tags=("emacs", "org"),
                properties=PropertyDrawer(
                    properties=(
                        NodeProperty(key="ID", value="t-1"),
                        NodeProperty(key="EMPTY", value=""),
                    )
                ),
                children=(
                    Section(
                        children=(
                            Paragraph(children=(Text("Intro."),)),
                            Paragraph(children=(Text("Second."),)),
                        )
                    ),
                    Headline(level=2, title=(Text("Sub"),)),
                ),
            ),
        ),
        properties=PropertyDrawer(
            properties=(NodeProperty(key="CATEGORY", value="arch"),)
        ),
        keywords=(
            Keyword(key="TITLE", value="Spec"),
            Keyword(key="STARTUP", value="overview"),
        ),
        footnotes=(
            FootnoteDefinition(
                label="tbl-1",
                content=(
                    Paragraph(
                        children=(Link(target="https://example.com", label="Example"),)
                    ),
                ),
            ),
        ),
    )
    rendered = emit_org(doc)
    expected = (
        "# -*- coding: utf-8; -*-\n"
        ":PROPERTIES:\n"
        ":CATEGORY: arch\n"
        ":END:\n"
        "#+TITLE: Spec\n"
        "#+STARTUP: overview\n"
        "\n"
        "* TODO [#A] Task :emacs:org:\n"
        ":PROPERTIES:\n"
        ":ID: t-1\n"
        ":EMPTY:\n"
        ":END:\n"
        "Intro.\n"
        "\n"
        "Second.\n"
        "\n"
        "** Sub\n"
        "\n"
        f"[fn:tbl-1] {format_org_link('https://example.com', 'Example')}"
    )
    assert rendered == expected
    assert emit_org(doc, OrgEmitStyle(trailing_newline=True)) == expected + "\n"


def test_emit_inline_all_nodes_and_detangle_safety() -> None:
    link_rich = Link(
        target="https://example.org",
        label=(Bold(children=(Text("Org"),)), Text(" Docs")),
    )
    link_str = Link(target="https://a.test", label="Alpha")
    link_bare = Link(target="https://bare.test", label=None)
    link_raw = Link(
        target="https://x.test",
        label="ignored",
        raw=format_org_link("https://x.test", "Raw"),
    )

    inlines = (
        Text("plain "),
        Bold(children=(Text("b"),)),
        Text(" "),
        Italic(children=(Text("i"),)),
        Text(" "),
        StrikeThrough(children=(Text("s"),)),
        Text(" "),
        Code("code_fn()"),
        Text(" "),
        Verbatim("=lit="),
        Text(" "),
        FootnoteReference(label="tbl-1"),
        LineBreak(),
        link_rich,
        Text(" "),
        link_str,
        Text(" "),
        link_bare,
    )
    rendered_multi = emit_org_inline(inlines, multiline=True)
    assert rendered_multi == (
        "plain *b* /i/ +s+ ~code_fn()~ ==lit== [fn:tbl-1]\\\\\n"
        f"{format_org_link('https://example.org', '*Org* Docs')} "
        f"{format_org_link('https://a.test', 'Alpha')} "
        f"{format_org_link('https://bare.test')}"
    )
    rendered_single = emit_org_inline(inlines, multiline=False)
    assert "\\\\\n" not in rendered_single
    assert "[fn:tbl-1] " in rendered_single

    assert emit_org_inline(
        link_raw, OrgEmitStyle(prefer_raw_links=True)
    ) == format_org_link("https://x.test", "Raw")

    pkg_org_dir = (
        Path(__file__).resolve().parents[2]
        / "dist"
        / "src"
        / "agent_doc_transforms"
        / "formats"
        / "org"
    )
    for py_file in sorted(pkg_org_dir.glob("*.py")):
        assert not ORG_BRACKET_LINK_RE.search(py_file.read_text(encoding="utf-8"))
    assert not ORG_BRACKET_LINK_RE.search(Path(__file__).read_text(encoding="utf-8"))


def test_emit_blocks_escaping_lists_hr_and_affiliated_keywords() -> None:
    doc = Document(
        children=(
            Keyword(key="NAME", value="tbl-main"),
            Keyword(key="CAPTION", value="Main table"),
            Table(
                style="org",
                rows=(
                    TableRow(
                        is_header=True,
                        cells=(
                            TableCell(content=(Text("A"),)),
                            TableCell(content=(Text("B"),)),
                        ),
                    ),
                    TableRow(
                        cells=(
                            TableCell(content=(Text("1"),)),
                            TableCell(content=(Text("2"),)),
                        )
                    ),
                ),
            ),
            SrcBlock(
                language="org",
                parameters=":results raw",
                body="* Heading\n#+TITLE: Foo\n,* Escaped\n  * Indented",
            ),
            QuoteBlock(
                children=(
                    Paragraph(children=(Text("* Quoted star"),)),
                    Paragraph(children=(Text("#+QUOTE_KW: val"),)),
                )
            ),
            PlainList(
                ordered=False,
                items=(
                    ListItem(
                        bullet="*",
                        checkbox="on",
                        tag=(Text("Term"),),
                        children=(
                            Paragraph(children=(Text("Desc"),)),
                            PlainList(
                                ordered=True,
                                items=(
                                    ListItem(
                                        children=(Paragraph(children=(Text("One"),)),)
                                    ),
                                    ListItem(
                                        checkbox="trans",
                                        children=(Paragraph(children=(Text("Two"),)),),
                                    ),
                                ),
                            ),
                        ),
                    ),
                    ListItem(
                        bullet="-",
                        checkbox="off",
                        tag=(Text("Empty"),),
                        children=(),
                    ),
                ),
            ),
            HorizontalRule(),
            Paragraph(children=(Text("After HR"),)),
        )
    )

    out = emit_org(doc)
    assert "#+NAME: tbl-main\n#+CAPTION: Main table\n| A   | B   |" in out
    assert "|-----+-----|" in out
    assert (
        "#+begin_src org :results raw\n"
        ",* Heading\n"
        ",#+TITLE: Foo\n"
        ",,* Escaped\n"
        "  ,* Indented\n"
        "#+end_src"
    ) in out
    assert ("#+begin_quote\n,* Quoted star\n\n,#+QUOTE_KW: val\n#+end_quote") in out
    assert ("- [X] Term :: Desc\n  1. One\n  2. [-] Two\n- [ ] Empty ::") in out
    assert "\n-----\n\nAfter HR" in out

    # Toggle escape_src_lines=False and strip_horizontal_rules=True.
    custom = emit_org(
        doc,
        OrgEmitStyle(
            escape_src_lines=False,
            escape_quote_lines=False,
            strip_horizontal_rules=True,
            lowercase_blocks=False,
        ),
    )
    assert "#+BEGIN_SRC org :results raw\n* Heading" in custom
    assert "#+BEGIN_QUOTE\n* Quoted star" in custom
    assert not any(ln.strip() == "-----" for ln in custom.splitlines())
    assert "|-----+-----|" in custom


def test_emit_tables_org_and_table_el_and_block_api() -> None:
    raw_grid = "+---+---+\n| A | B |\n+---+---+\n| 1 | 2 |\n+---+---+"
    tel_raw = Table(style="table.el", raw=raw_grid)
    assert emit_org_block(tel_raw) == raw_grid

    tel_generated = Table(
        style="table.el",
        rows=(
            TableRow(
                cells=(
                    TableCell(content=(Text("Col 1"),)),
                    TableCell(content=(Text("Long description column"),)),
                )
            ),
            TableRow(
                cells=(
                    TableCell(content=(Code("k"),)),
                    TableCell(content=(Text("val"),)),
                )
            ),
        ),
    )
    grid_out = emit_org_block(tel_generated, OrgEmitStyle(max_table_width=24))
    lines = grid_out.splitlines()
    assert lines[0].startswith("+")
    assert "+===+" not in grid_out
    assert len({len(line) for line in lines}) == 1

    # Forced style conversion table.el -> org
    org_out = emit_org_block(tel_generated, OrgEmitStyle(table_style="org"))
    assert org_out.startswith("| Col 1 |")


def test_round_trip_parse_emit_parse_and_emacs_ast_validation() -> None:
    spec_link = format_org_link("https://example.com/spec", "Spec Link")
    doc = Document(
        properties=PropertyDrawer(
            properties=(NodeProperty(key="CATEGORY", value="arch"),)
        ),
        keywords=(Keyword(key="TITLE", value="Round Trip"),),
        children=(
            Headline(
                level=1,
                todo_keyword="TODO",
                priority="A",
                title=(Text("Overview"),),
                tags=("core",),
                properties=PropertyDrawer(
                    properties=(NodeProperty(key="ID", value="h-1"),)
                ),
                children=(
                    Paragraph(
                        children=(
                            Text("Use "),
                            Code("ir.Document"),
                            Text(" and "),
                            Verbatim("=raw="),
                            Text(" "),
                            FootnoteReference(label="tbl-1"),
                            LineBreak(),
                            Text("Second line."),
                        )
                    ),
                    SrcBlock(language="python", body="* Not heading\n#+TITLE: No"),
                    Table(
                        style="table.el",
                        rows=(
                            TableRow(
                                cells=(
                                    TableCell(content=(Text("X"),)),
                                    TableCell(content=(Text("Y"),)),
                                )
                            ),
                            TableRow(
                                cells=(
                                    TableCell(content=(Text("1"),)),
                                    TableCell(content=(Text("2"),)),
                                )
                            ),
                        ),
                        raw=("+---+---+\n| X | Y |\n+---+---+\n| 1 | 2 |\n+---+---+"),
                    ),
                ),
            ),
        ),
        footnotes=(
            FootnoteDefinition(
                label="tbl-1",
                content=(
                    Paragraph(
                        children=(
                            Link(
                                target="https://example.com/spec",
                                label=(Text("Spec Link"),),
                                raw=spec_link,
                            ),
                        )
                    ),
                ),
            ),
        ),
    )
    org_text = emit_org(doc)
    reparsed = parse_org(org_text)
    assert reparsed == doc

    emacs_bin = shutil.which("emacs")
    if emacs_bin is None:
        pytest.skip("emacs binary not available")

    elisp = (
        "(progn "
        "(require 'org-element) "
        '(insert (getenv "ORG_TEST_INPUT")) '
        "(org-mode) "
        "(let* ((ast (org-element-parse-buffer)) "
        "(types (org-element-map ast "
        "'(property-drawer src-block table line-break footnote-definition) "
        "(lambda (el) (list (org-element-type el) "
        "(org-element-property :type el)))))) "
        "(princ (prin1-to-string types))))"
    )
    proc = subprocess.run(
        [emacs_bin, "--batch", "-Q", "--eval", elisp],
        env={**os.environ, "ORG_TEST_INPUT": org_text + "\n"},
        capture_output=True,
        text=True,
        check=True,
    )
    stdout = proc.stdout
    assert "property-drawer" in stdout
    assert "src-block" in stdout
    assert "table.el" in stdout
    assert "line-break" in stdout
    assert "footnote-definition" in stdout
