"""Unit tests for pure functional IR-to-IR document transformations."""

from dataclasses import FrozenInstanceError, replace

import pytest
from agent_doc_transforms.ir.nodes import (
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
from agent_doc_transforms.ir.transforms import (
    EMOJI_MAP,
    TransformOptions,
    apply_transforms,
    build_transform_pipeline,
    canonicalize_whitespace,
    compose_transforms,
    normalize_description_lists,
    normalize_emojis,
    normalize_heading_levels,
    replace_emojis_with_idiomatic,
    shift_heading_levels,
    strip_horizontal_rules,
    transform_document,
    transform_grilling_questions,
    truncate_preview,
)
from agent_doc_transforms.ir.traversal import find_all, plain_text


def test_transform_options_defaults_immutability_and_bounds() -> None:
    opts = TransformOptions()
    assert opts.normalize_heading_levels is False
    assert opts.heading_level_shift == 0
    assert opts.min_heading_level == 1
    assert opts.strip_horizontal_rules is False
    assert opts.replace_emojis is True
    assert opts.transform_grilling_questions is True
    assert opts.grilling_preview_max_chars == 60
    assert opts.normalize_description_lists is True
    assert opts.canonicalize_whitespace is True

    with pytest.raises(FrozenInstanceError):
        opts.heading_level_shift = 2  # type: ignore[misc]
    with pytest.raises(AttributeError):
        opts.extra = True  # type: ignore[attr-defined]
    assert hash(opts) == hash(TransformOptions())

    md_opts = TransformOptions.for_markdown()
    assert md_opts.normalize_heading_levels is True
    assert md_opts.heading_level_shift == 1
    assert md_opts.strip_horizontal_rules is True

    with pytest.raises(ValueError, match="min_heading_level must be >= 1"):
        TransformOptions(min_heading_level=0)
    with pytest.raises(ValueError, match="min_heading_level must be >= 1"):
        TransformOptions(min_heading_level=-3)
    with pytest.raises(ValueError, match="grilling_preview_max_chars must be >= 0"):
        TransformOptions(grilling_preview_max_chars=-1)


def test_compose_apply_and_noop_identity_preservation() -> None:
    doc = Document(
        keywords=(Keyword("TITLE", "Clean"),),
        children=(
            Headline(
                level=1,
                title=(Text("Overview"),),
                children=(Paragraph(children=(Text("Already canonical."),)),),
            ),
        ),
    )

    # Empty composition and disabled pipeline preserve exact document identity.
    assert compose_transforms()(doc) is doc
    assert apply_transforms(doc, ()) is doc
    assert transform_document(doc) is doc

    disabled = TransformOptions(
        normalize_heading_levels=False,
        heading_level_shift=0,
        strip_horizontal_rules=False,
        replace_emojis=False,
        transform_grilling_questions=False,
        normalize_description_lists=False,
        canonicalize_whitespace=False,
    )
    assert build_transform_pipeline(disabled) == ()
    assert transform_document(doc, disabled) is doc
    assert transform_document(Document()) is not None
    empty = Document()
    assert transform_document(empty) is empty

    # Left-to-right composition order verified.
    def _append_a(d: Document) -> Document:
        return replace(d, children=(*d.children, Paragraph((Text("A"),))))

    def _append_b(d: Document) -> Document:
        return replace(d, children=(*d.children, Paragraph((Text("B"),))))

    composed = compose_transforms(_append_a, _append_b)
    out = composed(Document())
    assert [plain_text(p) for p in out.children] == ["A", "B"]
    assert apply_transforms(Document(), [_append_b, _append_a]) != out


@pytest.mark.parametrize(("emoji", "expected"), EMOJI_MAP)
def test_all_emoji_map_entries_replace_idiomatically(emoji: str, expected: str) -> None:
    assert len(EMOJI_MAP) == 26
    assert (
        replace_emojis_with_idiomatic(f"Status {emoji} ok") == f"Status {expected} ok"
    )


def test_emoji_map_longest_match_ordering() -> None:
    # Multi-codepoint emojis with \ufe0f must match before their 1-codepoint base,
    # leaving no stray variation selector when strip_residual=False.
    assert (
        replace_emojis_with_idiomatic(
            "➡️ ⬅️ ✔️ ✖️ ⚠️ ℹ️ 🛠️ ⚙️",
            strip_residual=False,
        )
        == "-> <- [X] [FAIL] [WARN] [INFO] [TOOL] [TOOL]"
    )


def test_emoji_normalization_edge_cases_and_protected_nodes() -> None:
    assert (
        replace_emojis_with_idiomatic("✅ Done ➡️ Next ⚠️ Warn")
        == "[X] Done -> Next [WARN] Warn"
    )
    assert replace_emojis_with_idiomatic("🚀 Status Update") == " Status Update"
    assert (
        replace_emojis_with_idiomatic("🚀 Status Update", strip_boundary=True)
        == "Status Update"
    )
    assert (
        replace_emojis_with_idiomatic("🚀 Status", strip_residual=False) == "🚀 Status"
    )
    assert replace_emojis_with_idiomatic("  keep   spaces  ") == "  keep   spaces  "

    table_raw = "+-------+\n| ✅ ok |\n+-------+"
    doc = Document(
        keywords=(Keyword("ICON", "🚀 keep"),),
        properties=PropertyDrawer(properties=(NodeProperty("EMOJI", "✅ keep"),)),
        children=(
            Headline(level=1, title=(Text("🚀 Status Update"),)),
            Paragraph(
                children=(
                    Text("Check "),
                    Bold(children=(Text("🚀"),)),
                    Text(" now and "),
                    Bold(children=(Text(" 🚀 "),)),
                    Text("later and "),
                    Verbatim("  ✅  raw  "),
                    Text(" "),
                    Code("  ❓  raw  "),
                    Text(" "),
                    Link(
                        target="https://example.com/🚀",
                        label="✅ Docs",
                    ),
                    Text(" "),
                    Link(
                        target="https://example.com/✅",
                        label=(Text("🚀 "), Bold(children=(Text("Guide"),))),
                    ),
                    Text(" "),
                    StrikeThrough(children=(Text("  old   🚀  "),)),
                    Text(" "),
                    FootnoteReference("🚀-ref"),
                )
            ),
            SrcBlock(language="text", body="Keep raw emoji inside code block: 🚀 ✅"),
            RawBlock(content="# Keep raw emoji: ❓ ➡️", kind="comment"),
            Table(
                style="table.el",
                raw=table_raw,
                rows=(
                    TableRow(
                        cells=(TableCell(content=(Text("✅ ok"),)),),
                    ),
                ),
            ),
        ),
        footnotes=(
            FootnoteDefinition(
                label="🚀-ref",
                content=(Paragraph(children=(Text("💡 Tip"),)),),
            ),
        ),
    )

    normalized = normalize_emojis(doc)
    assert normalized is not doc
    # Original remained immutable.
    assert find_all(doc, Headline)[0].title == (Text("🚀 Status Update"),)

    assert find_all(normalized, Headline)[0].title == (Text("Status Update"),)
    para = find_all(normalized, Paragraph)[0]
    assert plain_text(para).startswith(
        "Check now and later and   ✅  raw     ❓  raw   "
        "[X] Docs Guide  old  [fn:🚀-ref]"
    )

    links = find_all(normalized, Link)
    assert links[0] == Link(target="https://example.com/🚀", label="[X] Docs")
    assert links[1] == Link(
        target="https://example.com/✅",
        label=(Bold(children=(Text("Guide"),)),),
    )

    # Protected nodes and labels untouched.
    assert normalized.keywords == (Keyword("ICON", "🚀 keep"),)
    assert normalized.properties == PropertyDrawer(
        properties=(NodeProperty("EMOJI", "✅ keep"),)
    )
    assert find_all(normalized, SrcBlock)[0].body == (
        "Keep raw emoji inside code block: 🚀 ✅"
    )
    assert find_all(normalized, RawBlock)[0].content == "# Keep raw emoji: ❓ ➡️"
    assert find_all(normalized, Verbatim)[0] == Verbatim("  ✅  raw  ")
    assert find_all(normalized, Code)[0] == Code("  ❓  raw  ")
    assert find_all(normalized, FootnoteReference)[0] == FootnoteReference("🚀-ref")
    assert normalized.footnotes[0].label == "🚀-ref"
    assert plain_text(normalized.footnotes[0]) == "[TIP] Tip"

    # Modified table.el clears stale raw string.
    tbl = find_all(normalized, Table)[0]
    assert tbl.raw == ""
    assert plain_text(tbl.rows[0].cells[0]) == "[X] ok"

    # Unchanged document preserves identity.
    clean = Document(children=(Paragraph(children=(Text("No emojis here."),)),))
    assert normalize_emojis(clean) is clean


def test_heading_normalization_and_shifting() -> None:
    doc = Document(
        children=(
            Headline(
                level=3,
                title=(Text("Summary"),),
                children=(
                    Headline(
                        level=4,
                        title=(Text("Details"),),
                        children=(
                            SrcBlock(language="org", body="* Not a heading\n** Sub"),
                        ),
                    ),
                ),
            ),
        )
    )

    normalized = normalize_heading_levels(doc)
    assert [h.level for h in find_all(normalized, Headline)] == [1, 2]
    # Already normalized preserves identity.
    assert normalize_heading_levels(normalized) is normalized

    # Custom base_level shifts upward when shallowest < base_level.
    raised = normalize_heading_levels(normalized, base_level=2)
    assert [h.level for h in find_all(raised, Headline)] == [2, 3]

    # Shift zero preserves identity; negative clamps cleanly at min_level.
    assert shift_heading_levels(doc, 0) is doc
    clamped = shift_heading_levels(normalized, -5, min_level=1)
    assert [h.level for h in find_all(clamped, Headline)] == [1, 1]
    assert clamped is not normalized

    # SrcBlock untouched.
    assert find_all(normalized, SrcBlock)[0].body == "* Not a heading\n** Sub"

    # Headless document is a safe no-op returning exact identity.
    headless = Document(children=(Paragraph(children=(Text("Plain"),)),))
    assert normalize_heading_levels(headless) is headless
    assert shift_heading_levels(headless, 2) is headless

    # Markdown preset: ### / #### -> ** / ***.
    md_out = transform_document(doc, TransformOptions.for_markdown())
    assert [h.level for h in find_all(md_out, Headline)] == [2, 3]

    with pytest.raises(ValueError, match="base_level must be >= 1"):
        normalize_heading_levels(doc, base_level=0)
    with pytest.raises(ValueError, match="min_level must be >= 1"):
        shift_heading_levels(doc, 1, min_level=0)


def test_truncate_preview_boundaries() -> None:
    text = (
        "Seam Placement: Should we keep agy concrete or extract "
        "a generic abstraction now?"
    )
    assert (
        truncate_preview(text, 60)
        == "Seam Placement: Should we keep agy concrete or extract..."
    )
    assert truncate_preview("Exact sixty", 11) == "Exact sixty"
    assert truncate_preview(text, 0) == text
    assert truncate_preview("Supercalifragilistic", 10) == "Superca..."
    assert truncate_preview("Alpha, beta gamma", 11) == "Alpha..."

    with pytest.raises(ValueError, match="max_chars must be >= 0"):
        truncate_preview("abc", -1)


def test_grilling_qa_parity_multi_inline_and_section_splitting() -> None:
    doc = Document(
        children=(
            Headline(
                level=3,
                title=(Text("Grilling Round 1 / 4"),),
                children=(
                    Section(
                        children=(
                            Paragraph(children=(Text("Intro context."),)),
                            Paragraph(
                                children=(
                                    Text("❓ "),
                                    Bold(children=(Text("Q1"),)),
                                    Text(" - "),
                                    Bold(children=(Text("Seam Placement"),)),
                                    Text(": Should we keep "),
                                    Verbatim("agy"),
                                    Text(
                                        " concrete or extract "
                                        "a generic abstraction now?"
                                    ),
                                )
                            ),
                            Paragraph(
                                children=(
                                    Text("➡️ "),
                                    Bold(children=(Text("Yes"),)),
                                    Text(", extract the generic abstraction."),
                                )
                            ),
                            HorizontalRule(),
                            Paragraph(
                                children=(
                                    Text("[?] "),
                                    Bold(children=(Text("Q2"),)),
                                    Text(": "),
                                    Code("width"),
                                    Text(" seam with "),
                                    Link(target="https://example.org", label="docs"),
                                    Text("?"),
                                )
                            ),
                            Paragraph(
                                children=(
                                    Text("-> "),
                                    Bold(children=(Text("Yes"),)),
                                    Text(", pass "),
                                    Code("--max-table-width"),
                                    Text("."),
                                )
                            ),
                        )
                    ),
                ),
            ),
        )
    )

    out = transform_document(doc, TransformOptions.for_markdown())
    headlines = find_all(out, Headline)
    # Parent (level 2), Q1 (3) -> Q (4), A (4), Q2 (3) -> Q (4), A (4).
    assert [h.level for h in headlines] == [2, 3, 4, 4, 3, 4, 4]
    assert headlines[0].title == (Text("Grilling Round 1 / 4"),)
    # Section contains ONLY Intro context, no Headline inside Section!
    sections = find_all(out, Section)
    assert len(sections) == 1
    assert [type(b) for b in sections[0].children] == [Paragraph]
    assert plain_text(sections[0]) == "Intro context."

    q1 = headlines[1]
    assert q1.title == (
        Bold(children=(Text("Q1"),)),
        Text(" - Seam Placement: Should we keep agy concrete or extract..."),
    )
    assert q1.children[0].title == (Text("Q"),)  # type: ignore[union-attr]
    q1_para = q1.children[0].children[0]  # type: ignore[union-attr]
    assert isinstance(q1_para, Paragraph)
    assert Bold(children=(Text("Seam Placement"),)) in q1_para.children
    assert Verbatim("agy") in q1_para.children

    a1_para = q1.children[1].children[0]  # type: ignore[union-attr]
    assert isinstance(a1_para, Paragraph)
    assert a1_para.children == (
        Bold(children=(Text("Yes"),)),
        Text(", extract the generic abstraction."),
    )

    q2 = headlines[4]
    assert q2.title == (
        Bold(children=(Text("Q2"),)),
        Text(" - width seam with docs?"),
    )
    q2_para = q2.children[0].children[0]  # type: ignore[union-attr]
    assert isinstance(q2_para, Paragraph)
    assert Code("width") in q2_para.children
    assert Link(target="https://example.org", label="docs") in q2_para.children

    # Idempotent on second pass.
    assert transform_grilling_questions(out) is out


def test_grilling_qa_edge_cases_and_protected_containers() -> None:
    doc = Document(
        children=(
            # Root-level Q1 without recommendation.
            Paragraph(
                children=(
                    Text("❔ "),
                    Bold(children=(Text("Q1"),)),
                    Text(" — Choose backend?"),
                )
            ),
            # Empty-body Q2 must NOT be transformed.
            Paragraph(children=(Text("❓ "), Bold(children=(Text("Q2"),)))),
            Paragraph(children=(Text("❓ Q3:   "),)),
            # Non-matching code/italic prefixes must NOT be transformed.
            Paragraph(children=(Code("Q4 - ignore"),)),
            Paragraph(children=(Italic(children=(Text("Q5 - ignore"),)),)),
            # Protected blocks must NOT be transformed.
            SrcBlock(language="markdown", body="❓ **Q6** - inside src\n\n➡️ answer"),
            RawBlock(content="❓ Q7 - inside raw", kind="raw"),
            QuoteBlock(children=(Paragraph(children=(Text("❓ Q8 - inside quote"),)),)),
            PlainList(
                items=(
                    ListItem(
                        children=(Paragraph(children=(Text("Regular list item"),)),)
                    ),
                )
            ),
            Table(
                rows=(
                    TableRow(
                        cells=(TableCell(content=(Text("❓ Q10 - inside cell"),)),)
                    ),
                )
            ),
        )
    )

    out = transform_grilling_questions(doc, default_root_level=1)
    headlines = find_all(out, Headline)
    assert [h.level for h in headlines] == [1, 2, 2]
    assert headlines[0].title == (
        Bold(children=(Text("Q1"),)),
        Text(" - Choose backend?"),
    )
    assert headlines[1].title == (Text("Q"),)
    assert headlines[2].title == (Text("A"),)
    assert headlines[2].children == ()

    # None of Q2..Q10 became headlines.
    assert len(headlines) == 3
    assert find_all(out, SrcBlock)[0].body == "❓ **Q6** - inside src\n\n➡️ answer"
    assert find_all(out, RawBlock)[0].content == "❓ Q7 - inside raw"
    assert plain_text(find_all(out, QuoteBlock)[0]) == "❓ Q8 - inside quote"

    with pytest.raises(ValueError, match="preview_max_chars must be >= 0"):
        transform_grilling_questions(doc, preview_max_chars=-1)
    with pytest.raises(ValueError, match="default_root_level must be >= 1"):
        transform_grilling_questions(doc, default_root_level=0)


def test_description_list_normalization_variants_and_idempotency() -> None:
    nested_sublist = PlainList(
        ordered=False,
        items=(
            ListItem(
                bullet="-",
                checkbox="off",
                children=(
                    Paragraph(
                        children=(
                            Bold(children=(Text("Nested "), Code("cmd"))),
                            Text(": Execute test."),
                        )
                    ),
                ),
            ),
        ),
    )
    doc = Document(
        children=(
            PlainList(
                ordered=False,
                items=(
                    ListItem(
                        bullet="-",
                        children=(
                            Paragraph(
                                children=(
                                    Bold(children=(Text("Package Name"),)),
                                    Text(": Use "),
                                    Verbatim("ai-integration"),
                                    Text("."),
                                )
                            ),
                        ),
                    ),
                    ListItem(
                        bullet="-",
                        children=(
                            Paragraph(
                                children=(
                                    Bold(children=(Text("Colon Inside:"),)),
                                    Text(" Works cleanly too."),
                                )
                            ),
                        ),
                    ),
                    ListItem(
                        bullet="-",
                        checkbox="on",
                        children=(
                            Paragraph(
                                children=(
                                    Bold(children=(Text("Empty Rest"),)),
                                    Text(":"),
                                )
                            ),
                            nested_sublist,
                        ),
                    ),
                    ListItem(
                        bullet="-",
                        children=(
                            Paragraph(
                                children=(
                                    Bold(children=(Text(":"),)),
                                    Text(" Empty term stays untouched."),
                                )
                            ),
                        ),
                    ),
                    ListItem(
                        bullet="-",
                        tag=(Text("Already Tagged"),),
                        children=(
                            Paragraph(
                                children=(
                                    Bold(children=(Text("Not Rewritten"),)),
                                    Text(": Keep existing tag."),
                                )
                            ),
                        ),
                    ),
                ),
            ),
            PlainList(
                ordered=True,
                items=(
                    ListItem(
                        bullet="1.",
                        children=(
                            Paragraph(
                                children=(
                                    Bold(children=(Text("Step One:"),)),
                                    Text(" Run "),
                                    Code("uv sync"),
                                    Text("."),
                                )
                            ),
                        ),
                    ),
                ),
            ),
        )
    )

    out = normalize_description_lists(doc)
    lists = find_all(out, PlainList)
    outer_items = lists[0].items

    assert outer_items[0].tag == (Text("Package Name"),)
    assert outer_items[0].children == (
        Paragraph(
            children=(Text("Use "), Verbatim("ai-integration"), Text(".")),
        ),
    )

    assert outer_items[1].tag == (Text("Colon Inside"),)
    assert outer_items[1].children == (
        Paragraph(children=(Text("Works cleanly too."),)),
    )

    # Empty rest drops empty Paragraph while keeping checkbox and nested sublist.
    assert outer_items[2].checkbox == "on"
    assert outer_items[2].tag == (Text("Empty Rest"),)
    assert len(outer_items[2].children) == 1
    assert isinstance(outer_items[2].children[0], PlainList)
    nested_item = outer_items[2].children[0].items[0]
    assert nested_item.checkbox == "off"
    assert nested_item.tag == (Text("Nested "), Code("cmd"))
    assert nested_item.children == (Paragraph(children=(Text("Execute test."),)),)

    # Empty term (**:**) and already-tagged items untouched.
    assert outer_items[3].tag == ()
    assert outer_items[4].tag == (Text("Already Tagged"),)

    # Ordered list item converted.
    assert lists[2].items[0].bullet == "1."
    assert lists[2].items[0].tag == (Text("Step One"),)

    # Idempotent: second pass returns exact same document identity.
    assert normalize_description_lists(out) is out


def test_whitespace_canonicalization_and_horizontal_rule_stripping() -> None:
    raw_table = "+----------+\n|  a   b   |\n+----------+"
    doc = Document(
        keywords=(Keyword("TITLE", "  Keep   keyword  "),),
        properties=PropertyDrawer(properties=(NodeProperty("ID", "  keep   id  "),)),
        children=(
            Headline(
                level=1,
                title=(Text("  Heading   "), Bold(children=(Text("  One  "),))),
                children=(
                    Section(
                        children=(
                            HorizontalRule(),
                            Paragraph(children=(Text("   "), Bold(children=()))),
                        )
                    ),
                    Paragraph(
                        children=(
                            Text("  Hello "),
                            Bold(children=(Text("  world  "),)),
                            Text(" "),
                            StrikeThrough(children=(Text("  old  "),)),
                            Text(" "),
                            Italic(children=(Text("   "),)),
                            Text("  \n  again  "),
                            LineBreak(),
                            Text("   next   line   "),
                            Code("  keep   code  "),
                            Text(" and "),
                            Verbatim("  keep   verbatim  "),
                            Text(" "),
                            Link(
                                target="https://example.com/a%20%20b",
                                label="  My   Link  ",
                            ),
                        )
                    ),
                ),
            ),
            SrcBlock(language="python", body="x  =  1\n\n  y  =  2\n"),
            RawBlock(content="  raw   spaces  \n  keep  ", kind="raw"),
            Table(
                style="table.el",
                raw=raw_table,
                rows=(
                    TableRow(
                        cells=(TableCell(content=(Text("  a   b  "),)),),
                    ),
                ),
            ),
        ),
        footnotes=(
            FootnoteDefinition(
                label="fn-1",
                content=(
                    HorizontalRule(),
                    Paragraph(children=(Text("  Note   text  "),)),
                ),
            ),
        ),
    )

    stripped = strip_horizontal_rules(doc)
    assert find_all(stripped, HorizontalRule) == []
    assert strip_horizontal_rules(stripped) is stripped

    canon = canonicalize_whitespace(stripped)
    assert canon is not stripped
    assert canonicalize_whitespace(canon) is canon

    # Empty Section & empty Paragraph dropped.
    assert find_all(canon, Section) == []

    headline = find_all(canon, Headline)[0]
    assert headline.title == (Text("Heading "), Bold(children=(Text("One"),)))

    para = find_all(canon, Paragraph)[0]
    assert para.children == (
        Text("Hello "),
        Bold(children=(Text("world"),)),
        Text(" "),
        StrikeThrough(children=(Text("old"),)),
        Text(" again"),
        LineBreak(),
        Text("next line "),
        Code("  keep   code  "),
        Text(" and "),
        Verbatim("  keep   verbatim  "),
        Text(" "),
        Link(target="https://example.com/a%20%20b", label="My Link"),
    )

    # Protected metadata/literal nodes and footnote label preserved.
    assert canon.keywords == (Keyword("TITLE", "  Keep   keyword  "),)
    assert canon.properties == PropertyDrawer(
        properties=(NodeProperty("ID", "  keep   id  "),)
    )
    assert find_all(canon, SrcBlock)[0].body == "x  =  1\n\n  y  =  2\n"
    assert find_all(canon, RawBlock)[0].content == "  raw   spaces  \n  keep  "
    assert canon.footnotes[0].label == "fn-1"
    assert plain_text(canon.footnotes[0]) == "Note text"

    # Modified table.el clears raw cache.
    tbl = find_all(canon, Table)[0]
    assert tbl.raw == ""
    assert tbl.rows[0].cells[0].content == (Text("a b"),)


def test_full_pipeline_idempotency_on_rich_document() -> None:
    doc = Document(
        children=(
            Headline(
                level=3,
                title=(Text("🚀  Sprint   Notes"),),
                children=(
                    Section(
                        children=(
                            HorizontalRule(),
                            PlainList(
                                items=(
                                    ListItem(
                                        children=(
                                            Paragraph(
                                                children=(
                                                    Bold(children=(Text("Status"),)),
                                                    Text(": ✅   Passing  "),
                                                )
                                            ),
                                        )
                                    ),
                                )
                            ),
                            Paragraph(
                                children=(
                                    Text("❓ "),
                                    Bold(children=(Text("Q1"),)),
                                    Text(" - Should we ship "),
                                    Code("ir/transforms.py"),
                                    Text(" now?"),
                                )
                            ),
                            Paragraph(
                                children=(
                                    Text("➡️ "),
                                    Bold(children=(Text("Yes"),)),
                                    Text(", ship it."),
                                )
                            ),
                        )
                    ),
                ),
            ),
        )
    )

    opts = TransformOptions.for_markdown()
    once = transform_document(doc, opts)
    twice = transform_document(once, opts)
    assert once == twice
    # Second pass after normalization is a pure no-op except normalize/shift balance
    # (already at base 1? No: for_markdown has min_heading_level=1 and shift=+1,
    # so normalize brings 2->1 and shift brings 1->2, yielding exact equality).
    assert once == twice
    assert [h.level for h in find_all(once, Headline)] == [2, 3, 4, 4]
    assert find_all(once, ListItem)[0].tag == (Text("Status"),)
    assert plain_text(find_all(once, ListItem)[0].children[0]) == "[X] Passing"


def test_grilling_numbered_and_bulleted_qa_lists() -> None:
    q2_item = ListItem(
        bullet="1.",
        children=(
            Paragraph(
                children=(
                    Bold(children=(Text("Q2 (Rust + Python Seam)"),)),
                    Text(": Do you prefer "),
                    Bold(children=(Text("Option B"),)),
                    Text(" or "),
                    Bold(children=(Text("Option A"),)),
                    Text("?"),
                )
            ),
        ),
    )
    q3_item = ListItem(
        bullet="2.",
        children=(
            Paragraph(
                children=(
                    Bold(children=(Text("Q3 (Wayland Rendering Stack)"),)),
                    Text(": Do you want "),
                    Code("smithay-client-toolkit"),
                    Text("?"),
                )
            ),
            Paragraph(
                children=(
                    Text("-> "),
                    Bold(children=(Text("Rust Option 1"),)),
                    Text("."),
                )
            ),
        ),
    )
    other_item = ListItem(
        bullet="3.",
        children=(Paragraph(children=(Text("Non-grilling follow-up item."),)),),
    )
    doc = Document(
        children=(
            Headline(
                level=2,
                title=(Text("Next Decisions Needed to Lock Down the Plan"),),
                children=(
                    Section(
                        children=(
                            Paragraph(children=(Text("Context before list."),)),
                            PlainList(
                                ordered=True,
                                items=(q2_item, q3_item, other_item),
                            ),
                        )
                    ),
                ),
            ),
        )
    )

    out = transform_document(doc, TransformOptions())
    headlines = find_all(out, Headline)
    # Parent (2), Q2 (3) -> Q (4), A (4), Q3 (3) -> Q (4), A (4).
    assert [h.level for h in headlines] == [2, 3, 4, 4, 3, 4, 4]
    assert headlines[1].title == (
        Bold(children=(Text("Q2"),)),
        Text(" - (Rust + Python Seam): Do you prefer Option B or Option A?"),
    )
    assert headlines[2].title == (Text("Q"),)
    assert plain_text(headlines[2].children[0]) == (
        "(Rust + Python Seam): Do you prefer Option B or Option A?"
    )
    assert headlines[3].title == (Text("A"),)
    assert headlines[3].children == ()

    assert headlines[4].title == (
        Bold(children=(Text("Q3"),)),
        Text(" - (Wayland Rendering Stack): Do you want..."),
    )
    assert plain_text(headlines[6].children[0]) == "Rust Option 1."

    # Non-grilling item stayed in a PlainList inside a trailing Section.
    remaining_lists = find_all(out, PlainList)
    assert len(remaining_lists) == 1
    assert remaining_lists[0].ordered is True
    assert len(remaining_lists[0].items) == 1
    assert plain_text(remaining_lists[0].items[0]) == "Non-grilling follow-up item."

    # Idempotent on second pass.
    assert transform_document(out, TransformOptions()) is out


def test_description_list_leading_arrows_and_question_markers() -> None:
    doc = Document(
        children=(
            PlainList(
                ordered=False,
                items=(
                    ListItem(
                        bullet="-",
                        children=(
                            Paragraph(
                                children=(
                                    Bold(
                                        children=(
                                            Text("Option A (Fast)"),
                                        )
                                    ),
                                    Text(": First option."),
                                )
                            ),
                        ),
                    ),
                    ListItem(
                        bullet="-",
                        children=(
                            Paragraph(
                                children=(
                                    Text("-> "),
                                    Bold(
                                        children=(
                                            Text("Option B (Recommended)"),
                                        )
                                    ),
                                    Text(": Second option."),
                                )
                            ),
                        ),
                    ),
                    ListItem(
                        bullet="-",
                        children=(
                            Paragraph(
                                children=(
                                    Code("->"),
                                    Text(" "),
                                    Bold(
                                        children=(
                                            Text("Option C (Fallback)"),
                                        )
                                    ),
                                    Text(": Third option."),
                                )
                            ),
                        ),
                    ),
                    ListItem(
                        bullet="-",
                        children=(
                            Paragraph(
                                children=(
                                    Text("➡️ "),
                                    Bold(
                                        children=(
                                            Text("Option D (Alt)"),
                                        )
                                    ),
                                    Text(": Fourth option."),
                                )
                            ),
                        ),
                    ),
                    ListItem(
                        bullet="-",
                        children=(
                            Paragraph(
                                children=(
                                    Verbatim("->"),
                                    Text(" "),
                                    Bold(
                                        children=(
                                            Text("Option E (Extra)"),
                                        )
                                    ),
                                    Text(": Fifth option."),
                                )
                            ),
                        ),
                    ),
                    ListItem(
                        bullet="-",
                        children=(
                            Paragraph(
                                children=(
                                    Text("[?] "),
                                    Bold(children=(Text("L1 (Topic)"),)),
                                    Text(": Question one."),
                                )
                            ),
                        ),
                    ),
                    ListItem(
                        bullet="-",
                        children=(
                            Paragraph(
                                children=(
                                    Code("[?]"),
                                    Text(" "),
                                    Bold(children=(Text("L2 (Topic):"),)),
                                    Text(" Question two."),
                                )
                            ),
                        ),
                    ),
                    ListItem(
                        bullet="-",
                        children=(
                            Paragraph(
                                children=(
                                    Verbatim("[?]"),
                                    Text(" "),
                                    Code("L3"),
                                    Text(" (Topic): Question three."),
                                )
                            ),
                        ),
                    ),
                    ListItem(
                        bullet="-",
                        children=(
                            Paragraph(
                                children=(
                                    Text("[?] L4 (Topic): Question four."),
                                )
                            ),
                        ),
                    ),
                    ListItem(
                        bullet="-",
                        children=(
                            Paragraph(
                                children=(
                                    Text("-> Plain arrow without bold stays untagged."),
                                )
                            ),
                        ),
                    ),
                ),
            ),
        )
    )

    out = normalize_description_lists(doc)
    items = find_all(out, PlainList)[0].items
    assert items[0].tag == (Text("Option A (Fast)"),)
    assert items[1].tag == (Text("Option B (Recommended)"),)
    assert items[2].tag == (Text("Option C (Fallback)"),)
    assert items[3].tag == (Text("Option D (Alt)"),)
    assert items[4].tag == (Text("Option E (Extra)"),)
    assert items[5].tag == (Text("L1 (Topic)"),)
    assert items[6].tag == (Text("L2 (Topic)"),)
    assert items[7].tag == (Code("L3"), Text(" (Topic)"))
    assert items[8].tag == (Text("L4 (Topic)"),)
    assert items[9].tag == ()
    assert plain_text(items[5].children[0]) == "Question one."
    assert plain_text(items[7].children[0]) == "Question three."
    assert plain_text(items[8].children[0]) == "Question four."
    assert normalize_description_lists(out) is out
