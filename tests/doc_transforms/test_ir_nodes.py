"""Unit tests for canonical IR AST nodes and pure functional tree traversal."""

from dataclasses import FrozenInstanceError, replace

import pytest
from agent_doc_transforms.ir import (
    Bold,
    Code,
    Document,
    FootnoteDefinition,
    FootnoteReference,
    Headline,
    HorizontalRule,
    IRNode,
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
    filter_nodes,
    find_all,
    iter_children,
    map_headlines,
    map_nodes,
    plain_text,
    shift_headlines,
    transform,
    walk,
)


def _build_rich_document() -> Document:
    """Build a representative document exercising every IR node category."""
    table = Table(
        style="table.el",
        rows=(
            TableRow(
                is_header=True,
                cells=(
                    TableCell(content=(Text("Col A"),)),
                    TableCell(content=(Text("Col B"),)),
                ),
            ),
            TableRow(
                cells=(
                    TableCell(content=(Code("x"),)),
                    TableCell(
                        content=(
                            Text("See "),
                            FootnoteReference(label="tbl-1"),
                        )
                    ),
                ),
            ),
        ),
    )
    plain_list = PlainList(
        ordered=False,
        items=(
            ListItem(
                bullet="-",
                checkbox="on",
                tag=(Bold(children=(Text("Term"),)),),
                children=(Paragraph(children=(Text("Description"),)),),
            ),
            ListItem(
                bullet="-",
                checkbox="off",
                children=(
                    Paragraph(
                        children=(
                            Italic(children=(Text("Pending"),)),
                            LineBreak(),
                            StrikeThrough(children=(Text("old"),)),
                        )
                    ),
                ),
            ),
        ),
    )
    child_headline = Headline(
        level=2,
        title=(
            Text("Inspect "),
            Code("ir/nodes.py"),
            Text(" "),
            Link(
                target="file:///tmp/nodes.py",
                label=(Text("nodes"),),
                raw="[[file:///tmp/nodes.py][nodes]]",
            ),
        ),
        tags=("ir", "core"),
        properties=PropertyDrawer(
            properties=(NodeProperty(key="ID", value="h-2"),),
        ),
        children=(
            SrcBlock(
                language="python",
                body="* Not a headline\nprint('hi')",
                parameters=":results output",
            ),
            QuoteBlock(children=(Paragraph(children=(Verbatim("quoted"),)),)),
            HorizontalRule(),
            RawBlock(content="# raw comment", kind="comment"),
        ),
    )
    root_headline = Headline(
        level=1,
        title=(Text("Overview"),),
        children=(
            Section(children=(plain_list, table)),
            child_headline,
        ),
    )
    return Document(
        keywords=(Keyword(key="TITLE", value="Spec"),),
        properties=PropertyDrawer(
            properties=(NodeProperty(key="CATEGORY", value="arch"),),
        ),
        children=(root_headline,),
        footnotes=(
            FootnoteDefinition(
                label="tbl-1",
                content=(
                    Paragraph(
                        children=(
                            Link(
                                target="https://example.com/spec",
                                label="Spec Link",
                            ),
                        )
                    ),
                ),
            ),
        ),
    )


def test_nodes_are_frozen_slotted_and_hashable() -> None:
    text = Text("hello")
    headline = Headline(
        level=1,
        title=(text, Bold(children=(Text("world"),))),
        tags=("a",),
    )
    with pytest.raises(FrozenInstanceError):
        text.value = "mutated"  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        headline.level = 2  # type: ignore[misc]
    with pytest.raises(AttributeError):
        text.extra = 1  # type: ignore[attr-defined]
    assert hash(headline) == hash(
        Headline(
            level=1, title=(Text("hello"), Bold(children=(Text("world"),))), tags=("a",)
        )
    )


def test_headline_validates_positive_level() -> None:
    with pytest.raises(ValueError, match="level must be >= 1"):
        Headline(level=0, title=(Text("bad"),))
    with pytest.raises(ValueError, match="level must be >= 1"):
        Headline(level=-2, title=(Text("bad"),))


def test_property_drawer_helpers_are_case_insensitive() -> None:
    drawer = PropertyDrawer(
        properties=(
            NodeProperty(key="ID", value="adt-02"),
            NodeProperty(key="FEATURE_SLUG", value="agent-doc-transforms"),
        )
    )
    assert drawer.get("id") == "adt-02"
    assert drawer.get("Feature_Slug") == "agent-doc-transforms"
    assert drawer.get("MISSING", "fallback") == "fallback"
    assert drawer.as_dict() == {
        "ID": "adt-02",
        "FEATURE_SLUG": "agent-doc-transforms",
    }


def test_secondary_string_headline_title_and_plain_text() -> None:
    headline = Headline(
        level=2,
        title=(
            Text("Use "),
            Code("table.el"),
            Text(" with "),
            Link(target="https://example.org", label=(Bold(children=(Text("Org"),)),)),
        ),
    )
    assert len(headline.title) == 4
    assert plain_text(headline) == "Use table.el with Org"
    assert plain_text(headline.title) == "Use table.el with Org"
    assert plain_text(Link(target="https://example.org")) == "https://example.org"
    assert plain_text(Link(target="https://example.org", label="Docs")) == "Docs"


def test_iter_children_and_walk_preorder() -> None:
    p1 = Paragraph(children=(Text("first"),))
    p2 = Paragraph(children=(Text("second"),))
    h1 = Headline(level=1, title=(Text("H1"),), children=(p1, p2))
    doc = Document(keywords=(Keyword("TITLE", "T"),), children=(h1,))

    assert list(iter_children(doc)) == [Keyword("TITLE", "T"), h1]
    assert list(iter_children(h1)) == [Text("H1"), p1, p2]
    assert list(iter_children(Text("leaf"))) == []

    visited = list(walk(doc))
    assert visited == [
        doc,
        Keyword("TITLE", "T"),
        h1,
        Text("H1"),
        p1,
        Text("first"),
        p2,
        Text("second"),
    ]


def test_find_all_and_filter_nodes_traverse_entire_document() -> None:
    doc = _build_rich_document()

    headlines = find_all(doc, Headline)
    assert [h.level for h in headlines] == [1, 2]

    links = find_all(doc, Link)
    assert [link.target for link in links] == [
        "file:///tmp/nodes.py",
        "https://example.com/spec",
    ]

    props = find_all(doc, NodeProperty)
    assert [(p.key, p.value) for p in props] == [
        ("CATEGORY", "arch"),
        ("ID", "h-2"),
    ]

    refs = find_all(doc, FootnoteReference)
    assert [r.label for r in refs] == ["tbl-1"]

    defs = find_all(doc, FootnoteDefinition)
    assert [d.label for d in defs] == ["tbl-1"]

    tables = find_all(doc, Table)
    assert len(tables) == 1
    assert tables[0].style == "table.el"

    checked_items = filter_nodes(
        doc,
        lambda node: isinstance(node, ListItem) and node.checkbox == "on",
    )
    assert len(checked_items) == 1


def test_transform_preserves_identity_when_unchanged() -> None:
    doc = _build_rich_document()
    same_bottom = transform(doc, lambda node: node)
    same_top = transform(doc, lambda node: node, order="top_down")
    assert same_bottom is doc
    assert same_top is doc


def test_transform_immutable_bottom_up_and_top_down_rewrites() -> None:
    doc = _build_rich_document()

    def _upper_text(node: IRNode) -> IRNode:
        if isinstance(node, Text):
            return replace(node, value=node.value.upper())
        return node

    rewritten = transform(doc, _upper_text)
    assert rewritten is not doc
    assert isinstance(rewritten, Document)
    # Original document remains completely untouched.
    orig_texts = [t.value for t in find_all(doc, Text)]
    new_texts = [t.value for t in find_all(rewritten, Text)]
    assert new_texts == [t.upper() for t in orig_texts]
    assert orig_texts != new_texts
    # Verbatim and SrcBlock bodies were not affected by Text rewrite.
    assert find_all(rewritten, SrcBlock) == find_all(doc, SrcBlock)
    assert find_all(rewritten, Verbatim) == find_all(doc, Verbatim)

    # Top-down sees parent before children.
    seen_order: list[str] = []

    def _record_top_down(node: IRNode) -> IRNode:
        seen_order.append(type(node).__name__)
        return node

    mini = Paragraph(children=(Bold(children=(Text("x"),)),))
    assert transform(mini, _record_top_down, order="top_down") is mini
    assert seen_order == ["Paragraph", "Bold", "Text"]

    seen_bottom: list[str] = []

    def _record_bottom_up(node: IRNode) -> IRNode:
        seen_bottom.append(type(node).__name__)
        return node

    assert transform(mini, _record_bottom_up, order="bottom_up") is mini
    assert seen_bottom == ["Text", "Bold", "Paragraph"]


def test_transform_rejects_incompatible_node_replacement() -> None:
    para = Paragraph(children=(Text("hello"),))

    def _bad_rewrite(node: IRNode) -> IRNode:
        if isinstance(node, Text):
            return HorizontalRule()
        return node

    with pytest.raises(TypeError, match="incompatible node HorizontalRule"):
        transform(para, _bad_rewrite)


def test_map_nodes_map_headlines_and_shift_headlines() -> None:
    doc = _build_rich_document()

    # Zero delta preserves exact document identity.
    assert shift_headlines(doc, 0) is doc

    shifted_up = shift_headlines(doc, 2)
    assert shifted_up is not doc
    assert [h.level for h in find_all(shifted_up, Headline)] == [3, 4]
    # SrcBlock body starting with "* Not a headline" is untouched.
    assert find_all(shifted_up, SrcBlock)[0].body == "* Not a headline\nprint('hi')"

    # Shifting down clamps at min_level (default 1).
    clamped = shift_headlines(doc, -5)
    assert [h.level for h in find_all(clamped, Headline)] == [1, 1]

    with pytest.raises(ValueError, match="min_level must be >= 1"):
        shift_headlines(doc, 1, min_level=0)

    # map_headlines works on both Document and Headline subtrees.
    tagged = map_headlines(
        doc,
        lambda h: replace(h, tags=(*h.tags, "reviewed")),
    )
    assert all("reviewed" in h.tags for h in find_all(tagged, Headline))

    sub_h = Headline(level=2, title=(Text("Sub"),))
    shifted_sub = shift_headlines(sub_h, 1)
    assert shifted_sub.level == 3

    # map_nodes rewrites a single targeted node type cleanly.
    org_tables_doc = map_nodes(
        doc,
        Table,
        lambda tbl: replace(tbl, style="org"),
    )
    assert find_all(org_tables_doc, Table)[0].style == "org"
    assert find_all(doc, Table)[0].style == "table.el"


def test_transform_rewrites_nested_drawers_links_tags_and_footnotes() -> None:
    doc = _build_rich_document()

    def _rewrite_all(node: IRNode) -> IRNode:
        if isinstance(node, NodeProperty):
            return replace(node, value=f"{node.value}-v2")
        if isinstance(node, Link) and isinstance(node.label, str):
            return replace(node, label=f"{node.label}!")
        if isinstance(node, FootnoteReference):
            return replace(node, label="tbl-99")
        return node

    updated = transform(doc, _rewrite_all)
    assert isinstance(updated, Document)
    assert updated.properties is not None
    assert updated.properties.get("CATEGORY") == "arch-v2"
    assert [(p.key, p.value) for p in find_all(updated, NodeProperty)] == [
        ("CATEGORY", "arch-v2"),
        ("ID", "h-2-v2"),
    ]
    assert [r.label for r in find_all(updated, FootnoteReference)] == ["tbl-99"]
    footnote_links = find_all(updated.footnotes[0], Link)
    assert footnote_links[0].label == "Spec Link!"
    # Original document remained immutable.
    assert doc.properties is not None
    assert doc.properties.get("CATEGORY") == "arch"
    assert "Spec" in plain_text(doc)
