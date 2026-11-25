"""Unit tests for IR tree traversal, pruning, plain_text, and raw invalidation."""

from agent_doc_transforms.ir.nodes import (
    Bold,
    Document,
    FootnoteReference,
    Headline,
    HorizontalRule,
    Keyword,
    LineBreak,
    Link,
    NodeProperty,
    Paragraph,
    PropertyDrawer,
    QuoteBlock,
    RawBlock,
    SrcBlock,
    Table,
    TableCell,
    TableRow,
    Text,
)
from agent_doc_transforms.ir.traversal import (
    filter_nodes,
    find_all,
    plain_text,
    transform,
    walk,
)


def test_walk_find_all_filter_nodes_descend_pruning() -> None:
    sub_para = Paragraph(children=(Text("Inside H2"),))
    sub_headline = Headline(level=2, title=(Text("Sub"),), children=(sub_para,))
    h1_para = Paragraph(children=(Text("Inside H1"),))
    h1 = Headline(
        level=1,
        title=(Text("Top"),),
        children=(h1_para, SrcBlock(language="python", body="x = 1"), sub_headline),
    )
    root_para = Paragraph(children=(Text("Root"),))
    doc = Document(children=(h1, root_para))

    walked = list(walk(doc, descend=lambda n: not isinstance(n, Headline)))
    assert walked == [doc, h1, root_para, Text("Root")]

    found_paras = find_all(
        doc, Paragraph, descend=lambda n: not isinstance(n, Headline)
    )
    assert found_paras == [root_para]

    found_texts = filter_nodes(
        doc,
        lambda n: isinstance(n, Text),
        descend=lambda n: not isinstance(n, Headline),
    )
    assert found_texts == [Text("Root")]


def test_plain_text_deep_nesting_iterative_no_recursion_error() -> None:
    depth = 2600

    # Deep block nesting.
    block: QuoteBlock | Paragraph = Paragraph(children=(Text("leaf"),))
    for _ in range(depth):
        block = QuoteBlock(children=(block,))
    doc = Document(children=(block,))
    assert plain_text(doc) == "leaf"

    # Deep inline nesting.
    inline: Bold | Text = Text("inline-leaf")
    for _ in range(depth):
        inline = Bold(children=(inline,))
    para = Paragraph(children=(inline,))
    assert plain_text(para) == "inline-leaf"


def test_plain_text_covers_all_node_types_and_secondary_string() -> None:
    assert plain_text((Text("a"), Bold(children=(Text("b"),)))) == "ab"
    assert plain_text(LineBreak()) == "\n"
    assert plain_text(FootnoteReference("fn1")) == "[fn:fn1]"
    assert plain_text(Link(target="https://example.com", label="lbl")) == "lbl"
    assert (
        plain_text(Link(target="https://example.com", label=(Text("x"), Text("y"))))
        == "xy"
    )
    assert (
        plain_text(Link(target="https://example.com", label=()))
        == "https://example.com"
    )
    assert plain_text(HorizontalRule()) == ""
    assert plain_text(Keyword("TITLE", "Doc")) == "Doc"
    assert plain_text(SrcBlock(language="py", body="pass")) == "pass"
    assert plain_text(RawBlock(content="raw", kind="raw")) == "raw"

    headline = Headline(
        level=1,
        title=(Text("Head"),),
        properties=PropertyDrawer(properties=(NodeProperty("ID", "123"),)),
        children=(Paragraph(children=(Text("Body"),)),),
    )
    assert plain_text(headline) == "Head\n123\nBody"


def test_transform_invalidates_table_and_link_raw_cache() -> None:
    table = Table(
        style="table.el",
        raw="+---+\n| a |\n+---+",
        rows=(TableRow(cells=(TableCell(content=(Text("a"),)),)),),
    )
    assert transform(table, lambda n: n) is table

    rewritten_table = transform(
        table,
        lambda n: Text("b") if isinstance(n, Text) and n.value == "a" else n,
    )
    assert isinstance(rewritten_table, Table)
    assert rewritten_table.raw == ""
    assert plain_text(rewritten_table) == "b"

    link = Link(
        target="https://example.com",
        label=(Text("old"),),
        raw="old-raw",
    )
    assert transform(link, lambda n: n) is link

    rewritten_link = transform(
        link,
        lambda n: Text("new") if isinstance(n, Text) and n.value == "old" else n,
    )
    assert isinstance(rewritten_link, Link)
    assert rewritten_link.raw == ""
    assert rewritten_link.label == (Text("new"),)

    str_link = Link(target="https://example.com", label="old", raw="old-raw")
    assert transform(str_link, lambda n: n) is str_link
