"""Unit tests for the Org-mode vertical-slice parser (formats/org/parse.py)."""

from pathlib import Path

from agent_doc_transforms.formats.org import (
    ORG_BRACKET_LINK_RE,
    OrgParseOptions,
    format_org_link,
    parse_org,
    parse_org_inline,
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
    find_all,
    plain_text,
    shift_headlines,
    transform,
    walk,
)


def test_parse_document_keywords_comments_and_property_drawer() -> None:
    org_text = (
        "# -*- coding: utf-8; -*-\n"
        ":PROPERTIES:\n"
        ":CATEGORY: arch\n"
        ":END:\n"
        "#+TITLE: Agent Spec\n"
        "#+title: Normalized Case\n"
        "#+STARTUP: show2levels hidedrawers\n"
        "\n"
        "Lead paragraph.\n"
    )
    doc = parse_org(org_text)
    assert isinstance(doc, Document)
    assert doc.properties == PropertyDrawer(
        properties=(NodeProperty(key="CATEGORY", value="arch"),)
    )
    assert doc.keywords == (
        Keyword(key="TITLE", value="Agent Spec"),
        Keyword(key="TITLE", value="Normalized Case"),
        Keyword(key="STARTUP", value="show2levels hidedrawers"),
    )
    assert doc.children == (
        RawBlock(content="# -*- coding: utf-8; -*-", kind="comment"),
        Paragraph(children=(Text("Lead paragraph."),)),
    )


def test_parse_headlines_hierarchy_todo_priority_tags_and_drawers() -> None:
    org_text = (
        "* TODO [#A] Root *Title* :work:core:\n"
        ":PROPERTIES:\n"
        ":ID: h-1\n"
        ":EMPTY:\n"
        ":END:\n"
        "Root body\n"
        "** DONE Sub: Title with Colon\n"
        "*** [#B] Deep Child :deep:\n"
        "* Sibling\n"
    )
    doc = parse_org(org_text)
    assert len(doc.children) == 2
    root = doc.children[0]
    assert isinstance(root, Headline)
    assert root.level == 1
    assert root.todo_keyword == "TODO"
    assert root.priority == "A"
    assert root.tags == ("work", "core")
    assert root.title == (Text("Root "), Bold(children=(Text("Title"),)))
    assert root.properties is not None
    assert root.properties.get("id") == "h-1"
    assert root.properties.get("EMPTY") == ""

    assert isinstance(root.children[0], Paragraph)
    sub = root.children[1]
    assert isinstance(sub, Headline)
    assert sub.level == 2
    assert sub.todo_keyword == "DONE"
    assert sub.tags == ()
    assert plain_text(sub.title) == "Sub: Title with Colon"

    deep = sub.children[0]
    assert isinstance(deep, Headline)
    assert deep.level == 3
    assert deep.priority == "B"
    assert deep.tags == ("deep",)

    sibling = doc.children[1]
    assert isinstance(sibling, Headline)
    assert sibling.level == 1
    assert plain_text(sibling.title) == "Sibling"


def test_parse_headlines_wrap_sections_option() -> None:
    org_text = "Intro\n\n* Parent\nParent body\n** Child\nChild body\n"
    doc = parse_org(org_text, OrgParseOptions(wrap_sections=True))
    assert isinstance(doc.children[0], Section)
    assert doc.children[0].children == (Paragraph(children=(Text("Intro"),)),)
    parent = doc.children[1]
    assert isinstance(parent, Headline)
    assert isinstance(parent.children[0], Section)
    assert parent.children[0].children == (Paragraph(children=(Text("Parent body"),)),)
    assert isinstance(parent.children[1], Headline)


def test_parse_malformed_drawers_and_unclosed_blocks_fault_tolerant() -> None:
    unclosed_link = "[" + "[unclosed"
    org_text = (
        "* First\n"
        ":PROPERTIES:\n"
        ":ID: dangling\n"
        "* Second\n"
        ":LOGBOOK:\n"
        "- Note taken\n"
        ":END:\n"
        "\n"
        f"Broken *bold and {unclosed_link}\n"
        "\n"
        "#+begin_src python\n"
        "x = 1\n"
    )
    doc = parse_org(org_text)
    assert len(doc.children) == 2
    first = doc.children[0]
    second = doc.children[1]
    assert isinstance(first, Headline)
    assert first.properties is None
    assert isinstance(first.children[0], Paragraph)

    assert isinstance(second, Headline)
    assert isinstance(second.children[0], RawBlock)
    assert second.children[0].kind == "drawer"
    assert ":LOGBOOK:" in second.children[0].content

    assert isinstance(second.children[1], Paragraph)
    assert second.children[1].children == (Text(f"Broken *bold and {unclosed_link}"),)

    assert isinstance(second.children[2], SrcBlock)
    assert second.children[2].language == "python"
    assert second.children[2].body == "x = 1"


def test_parse_src_block_parameters_and_comma_unescaping() -> None:
    org_text = (
        "#+begin_src python :results output\n"
        ",* Not a heading\n"
        ",#+TITLE: Not a keyword\n"
        ",,* Escaped comma\n"
        "  ,* Indented star\n"
        ",plain text\n"
        "#+end_src\n"
        "\n"
        "#+begin_src :exports both\n"
        "echo hi\n"
        "#+end_src\n"
        "\n"
        "#+begin_src\n"
        "raw\n"
        "#+end_src\n"
    )
    doc = parse_org(org_text)
    b1, b2, b3 = doc.children
    assert b1 == SrcBlock(
        language="python",
        parameters=":results output",
        body=(
            "* Not a heading\n"
            "#+TITLE: Not a keyword\n"
            ",* Escaped comma\n"
            "  * Indented star\n"
            ",plain text"
        ),
    )
    assert b2 == SrcBlock(language="", parameters=":exports both", body="echo hi")
    assert b3 == SrcBlock(language="", parameters="", body="raw")

    doc_raw = parse_org(org_text, OrgParseOptions(unescape_src_lines=False))
    raw_b1 = doc_raw.children[0]
    assert isinstance(raw_b1, SrcBlock)
    assert raw_b1.body.startswith(",* Not a heading")


def test_parse_quote_raw_blocks_and_horizontal_rule() -> None:
    org_text = (
        "#+begin_quote\n"
        "Quoted paragraph.\n"
        "\n"
        "- item one\n"
        "\n"
        ",* Escaped subheading\n"
        "#+end_quote\n"
        "\n"
        "-----\n"
        "\n"
        "#+begin_example\n"
        ",* example star\n"
        "#+end_example\n"
        "\n"
        "#+begin_verbatim\n"
        "=literal=\n"
        "#+end_verbatim\n"
        "\n"
        "# raw comment\n"
    )
    doc = parse_org(org_text)
    quote, hr, ex, verb, comment = doc.children
    assert isinstance(quote, QuoteBlock)
    assert isinstance(quote.children[0], Paragraph)
    assert isinstance(quote.children[1], PlainList)
    assert isinstance(quote.children[2], Headline)
    assert hr == HorizontalRule()
    assert isinstance(ex, RawBlock)
    assert ex.kind == "example"
    assert "* example star" in ex.content
    assert isinstance(verb, RawBlock)
    assert verb.kind == "verbatim"
    assert "=literal=" in verb.content
    assert comment == RawBlock(content="# raw comment", kind="comment")


def test_parse_plain_lists_checkboxes_description_tags_and_nesting() -> None:
    org_text = (
        "- [X] *Term* :: Checked description\n"
        "  - Sub one\n"
        "  * Star bullet\n"
        "+ [ ] Unchecked\n"
        "- [-] Partial :: \n"
        "- Empty ::\n"
        "\n"
        "\n"
        "1. First ordered\n"
        "2) Second ordered\n"
    )
    doc = parse_org(org_text)
    assert len(doc.children) == 2
    ul, ol = doc.children
    assert isinstance(ul, PlainList)
    assert not ul.ordered
    assert len(ul.items) == 4

    item0 = ul.items[0]
    assert item0.bullet == "-"
    assert item0.checkbox == "on"
    assert item0.tag == (Bold(children=(Text("Term"),)),)
    assert item0.children[0] == Paragraph(children=(Text("Checked description"),))
    nested = item0.children[1]
    assert isinstance(nested, PlainList)
    assert len(nested.items) == 2
    assert nested.items[0].bullet == "-"
    assert nested.items[1].bullet == "*"

    assert ul.items[1] == ListItem(
        bullet="+",
        checkbox="off",
        tag=(),
        children=(Paragraph(children=(Text("Unchecked"),)),),
    )
    assert ul.items[2] == ListItem(
        bullet="-",
        checkbox="trans",
        tag=(Text("Partial"),),
        children=(),
    )
    assert ul.items[3] == ListItem(
        bullet="-",
        checkbox=None,
        tag=(Text("Empty"),),
        children=(),
    )

    assert isinstance(ol, PlainList)
    assert ol.ordered
    assert ol.items[0].bullet == "1."
    assert ol.items[1].bullet == "2)"


def test_parse_org_pipe_tables_and_table_el_grids() -> None:
    link_str = format_org_link("https://example.com", "Site")
    org_text = (
        "| Col A | Col B |\n"
        "|-------+-------|\n"
        "| ~x~   | =y=   |\n"
        "\n"
        "| bare  | row   |\n"
        "\n"
        "+-------+-------+\n"
        "| Alpha | Beta  |\n"
        "| row 1 | cont  |\n"
        "+-------+-------+\n"
        f"| *ok*  | {link_str[:4]}  |\n"
        f"|       | {link_str[4:]} |\n"
        "+-------+-------+\n"
        "\n"
        "+---+---+\n"
        "Unclosed border fallback.\n"
    )
    doc = parse_org(org_text)
    t_org, t_bare, t_el, fallback = doc.children

    assert isinstance(t_org, Table)
    assert t_org.style == "org"
    assert t_org.rows[0].is_header
    assert t_org.rows[1].is_rule
    assert t_org.rows[2].cells == (
        TableCell(content=(Code("x"),)),
        TableCell(content=(Verbatim("y"),)),
    )

    assert isinstance(t_bare, Table)
    assert not t_bare.rows[0].is_header

    assert isinstance(t_el, Table)
    assert t_el.style == "table.el"
    assert "+-------+-------+" in t_el.raw
    assert len(t_el.rows) == 2
    assert t_el.rows[0] == TableRow(
        cells=(
            TableCell(content=(Text("Alpha row 1"),)),
            TableCell(content=(Text("Beta cont"),)),
        )
    )
    assert t_el.rows[1].cells[0] == TableCell(content=(Bold(children=(Text("ok"),)),))
    assert isinstance(fallback, Paragraph)


def test_parse_footnotes_inline_and_definitions() -> None:
    url = "https://example.com/spec"
    org_text = (
        "* Details\n"
        "See cell[fn:tbl-1] for reference.\n"
        "\n"
        f"[fn:tbl-1] {format_org_link(url, 'Spec')}\n"
    )
    doc = parse_org(org_text)
    assert doc.footnotes == (
        FootnoteDefinition(
            label="tbl-1",
            content=(
                Paragraph(
                    children=(
                        Link(
                            target=url,
                            label=(Text("Spec"),),
                            raw=format_org_link(url, "Spec"),
                        ),
                    )
                ),
            ),
        ),
    )
    refs = find_all(doc, FootnoteReference)
    assert refs == [FootnoteReference(label="tbl-1")]

    doc_inline = parse_org(org_text, OrgParseOptions(extract_document_footnotes=False))
    assert doc_inline.footnotes == ()
    assert find_all(doc_inline, FootnoteDefinition) == list(doc.footnotes)


def test_parse_org_inline_emphasis_code_verbatim_links_and_boundaries() -> None:
    link_labeled = format_org_link("https://example.org", "*Bold* Link")
    link_bare = format_org_link("file:///tmp/a.py")
    text = (
        "*bold* /italic/ +strike+ =verbatim= ~code~ */both/* "
        "*a /b/ =c=* "
        f"{link_labeled} {link_bare}\n"
        "First\\\\\nSecond "
        "2 * 3 * 4 snake_case_ident a/b/c"
    )
    nodes = parse_org_inline(text)
    assert nodes[0] == Bold(children=(Text("bold"),))
    assert nodes[2] == Italic(children=(Text("italic"),))
    assert nodes[4] == StrikeThrough(children=(Text("strike"),))
    assert nodes[6] == Verbatim("verbatim")
    assert nodes[8] == Code("code")
    assert nodes[10] == Bold(children=(Italic(children=(Text("both"),)),))
    assert nodes[12] == Bold(
        children=(
            Text("a "),
            Italic(children=(Text("b"),)),
            Text(" "),
            Verbatim("c"),
        )
    )
    assert nodes[14] == Link(
        target="https://example.org",
        label=(Bold(children=(Text("Bold"),)), Text(" Link")),
        raw=link_labeled,
    )
    assert nodes[16] == Link(target="file:///tmp/a.py", label=None, raw=link_bare)
    assert LineBreak() in nodes
    assert "2 * 3 * 4 snake_case_ident a/b/c" in plain_text(nodes)

    # No two adjacent Text nodes.
    for prev, curr in zip(nodes, nodes[1:], strict=False):
        assert not (isinstance(prev, Text) and isinstance(curr, Text))

    # Bare URL parsing toggle.
    bare_off = parse_org_inline("See https://example.org today.")
    assert bare_off == (Text("See https://example.org today."),)
    bare_on = parse_org_inline(
        "See https://example.org today.",
        OrgParseOptions(parse_bare_urls=True),
    )
    assert bare_on == (
        Text("See "),
        Link(target="https://example.org", label=None, raw="https://example.org"),
        Text(" today."),
    )


def test_parse_staging_org_document_and_ir_traversal_invariants() -> None:
    spec_link = format_org_link("https://example.com/ref", "Reference")
    org_text = (
        "# -*- coding: utf-8; -*-\n"
        "#+TITLE: Antigravity Input\n"
        "#+STARTUP: show2levels hidedrawers\n"
        "\n"
        "* Last Agent Message\n"
        ":PROPERTIES:\n"
        ":TURN_ID: turn-1\n"
        ":SESSION_ID: sess-1\n"
        ":END:\n"
        "** Summary\n"
        "Ready to inspect ~parse.py~ and =emit.py=.\n"
        "\n"
        "+------+------+\n"
        "| Item | Link |\n"
        "+------+------+\n"
        "| A    | [fn:tbl-1] |\n"
        "+------+------+\n"
        "\n"
        f"[fn:tbl-1] {spec_link}\n"
        "\n"
        "\n"
        "* Input\n"
        "Draft response.\n"
    )
    doc = parse_org(org_text)
    assert transform(doc, lambda node: node) is doc
    shifted = shift_headlines(doc, 1)
    assert [h.level for h in find_all(shifted, Headline)] == [2, 3, 2]
    assert len(list(walk(doc))) > 10
    assert "Ready to inspect parse.py and emit.py." in plain_text(doc)

    # Verify zero raw literal double-bracket links exist in formats/org source files.
    formats_org_dir = (
        Path(__file__).resolve().parents[2]
        / "dist"
        / "src"
        / "agent_doc_transforms"
        / "formats"
        / "org"
    )
    for py_file in sorted(formats_org_dir.glob("*.py")):
        content = py_file.read_text(encoding="utf-8")
        assert not ORG_BRACKET_LINK_RE.search(content), (
            f"Raw bracket link found in {py_file}"
        )
