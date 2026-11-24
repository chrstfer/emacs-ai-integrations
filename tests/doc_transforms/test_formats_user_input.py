"""Unit tests for the formats/user_input fault-tolerant draft parser slice."""

from dataclasses import FrozenInstanceError

import pytest
from agent_doc_transforms.formats.user_input import (
    ParsedUserInput,
    UserInputOptions,
    detect_user_input_kind,
    is_org_formatted,
    parse_user_input,
    parse_user_input_result,
    shift_user_input,
)
from agent_doc_transforms.ir import (
    Document,
    Headline,
    Paragraph,
    RawBlock,
    SrcBlock,
    Text,
    find_all,
)


def test_is_org_formatted_and_detect_kind() -> None:
    plain_cases = [
        "",
        "   \n\t\n",
        "Just plain prose.\nSecond line.",
        "*bold* word and **double** emphasis",
        "  * indented bullet is not a column-0 heading",
        "*\nNo space after star",
        "#+begin_src org\n* Not a heading\n#+end_src",
        "  #+BEGIN_EXAMPLE\n** Not a heading\n  #+END_EXAMPLE",
        "#+begin_verbatim\n* Literal star\n#+end_verbatim",
        "#+begin_src org\n#+end_example\n* Still inside src\n#+end_src",
        "#+begin_example\n* Unclosed block hides heading",
    ]
    for case in plain_cases:
        assert is_org_formatted(case) is False
        assert detect_user_input_kind(case) == "plain"

    org_cases = [
        "* Heading",
        "Preamble\n\n** Subheading\tWith Tab",
        "#+begin_src python\n* comment\n#+end_src\n* Real Heading",
    ]
    for case in org_cases:
        assert is_org_formatted(case) is True
        assert detect_user_input_kind(case) == "org"

    fenced = "#+begin_src org\n* Inside src\n#+end_src"
    assert is_org_formatted(fenced, preserve_verbatim=False) is True
    assert detect_user_input_kind(fenced, preserve_verbatim=False) == "org"


def test_plain_prose_preserves_literal_org_tokens_and_newlines() -> None:
    link_target = "[https://example.org/docs]"
    link_label = "[Example Docs]"
    bracket_link = f"[{link_target}{link_label}]"
    draft = (
        "  First *bold* /path/to/file =verb= ~code~ +strike+\r\n"
        "- bullet item and [fn:1] and [unclosed bracket\r"
        f":PROPERTIES: #+TITLE: Ignored {bracket_link}\n"
        "\n"
        "Second paragraph stays separate.\n"
    )
    result = parse_user_input_result(draft)

    assert result.kind == "plain"
    assert result.heading_count == 0
    assert result.verbatim_block_count == 0
    assert result.has_unclosed_blocks is False
    assert result.document == Document(
        children=(
            Paragraph(
                children=(
                    Text(
                        "  First *bold* /path/to/file =verb= ~code~ +strike+\n"
                        "- bullet item and [fn:1] and [unclosed bracket\n"
                        f":PROPERTIES: #+TITLE: Ignored {bracket_link}"
                    ),
                )
            ),
            Paragraph(children=(Text("Second paragraph stays separate."),)),
        )
    )


def test_nested_org_subtrees_and_mixed_preamble() -> None:
    draft = (
        "Preamble text.\n\n"
        "* Top\n"
        "Top body.\n"
        "** Child\n"
        "*** Grandchild\n"
        "* Sibling\n"
        "*** Jumped\n"
        "** Recovered\n"
        "* "
    )
    result = parse_user_input_result(draft)

    assert result.kind == "org"
    assert result.heading_count == 7
    assert result.verbatim_block_count == 0
    assert result.has_unclosed_blocks is False

    children = result.document.children
    assert len(children) == 4
    assert children[0] == Paragraph(children=(Text("Preamble text."),))

    top = children[1]
    assert isinstance(top, Headline)
    assert top.level == 1
    assert top.title == (Text("Top"),)
    assert top.children[0] == Paragraph(children=(Text("Top body."),))
    child = top.children[1]
    assert isinstance(child, Headline)
    assert child.level == 2
    assert child.title == (Text("Child"),)
    grandchild = child.children[0]
    assert isinstance(grandchild, Headline)
    assert grandchild.level == 3
    assert grandchild.title == (Text("Grandchild"),)

    sibling = children[2]
    assert isinstance(sibling, Headline)
    assert sibling.level == 1
    assert sibling.title == (Text("Sibling"),)
    assert [
        (h.level, h.title) for h in sibling.children if isinstance(h, Headline)
    ] == [
        (3, (Text("Jumped"),)),
        (2, (Text("Recovered"),)),
    ]

    empty_heading = children[3]
    assert empty_heading == Headline(level=1, title=(), children=())

    disabled_headings = parse_user_input_result(
        "  \n* Not treated as heading\n  ",
        UserInputOptions(detect_org_headings=False, strip_outer_whitespace=True),
    )
    assert disabled_headings.kind == "plain"
    assert disabled_headings.heading_count == 0
    assert disabled_headings.document == Document(
        children=(Paragraph(children=(Text("* Not treated as heading"),)),)
    )


def test_symmetric_heading_shifts_and_level_one_clamping() -> None:
    draft = (
        "* Existing Top\n"
        "Body text.\n\n"
        "** Existing Child\n"
        "#+begin_src org\n"
        "* Keep literal star in code block\n"
        "#+end_src\n"
        "*** Existing Grandchild\n"
    )
    base = parse_user_input(draft)
    assert [h.level for h in find_all(base, Headline)] == [1, 2, 3]

    shifted_up = parse_user_input(draft, UserInputOptions(heading_shift=1))
    assert [h.level for h in find_all(shifted_up, Headline)] == [2, 3, 4]
    assert find_all(shifted_up, SrcBlock) == [
        SrcBlock(
            language="org",
            body="* Keep literal star in code block",
            parameters="",
        )
    ]

    restored = shift_user_input(shifted_up, -1)
    assert restored == base

    clamped = parse_user_input(
        "* Top\n** Sub",
        UserInputOptions(heading_shift=-1),
    )
    assert [h.level for h in find_all(clamped, Headline)] == [1, 1]

    assert shift_user_input(base, 0) is base

    with pytest.raises(ValueError, match="min_level must be >= 1"):
        UserInputOptions(min_level=0)
    with pytest.raises(ValueError, match="min_level must be >= 1"):
        shift_user_input(base, 1, min_level=0)


def test_verbatim_src_example_and_unclosed_block_fault_tolerance() -> None:
    draft = (
        "* Section\n"
        "#+begin_src python -n :results output\n"
        "x = 1\n"
        "#+end_src\n"
        "#+begin_src :results output\n"
        "echo hi\n"
        "#+end_src\n"
        "#+begin_src -n\n"
        "plain\n"
        "#+end_src\n"
        "#+begin_src\n"
        "bare\n"
        "#+end_src\n"
        "  #+BEGIN_EXAMPLE\n"
        "* Not a heading\n"
        "  #+END_EXAMPLE\n"
        "#+begin_verbatim\n"
        "** Also literal\n"
        "#+end_verbatim\n"
        "#+begin_src org\n"
        "#+end_example\n"
        "* Still inside src\n"
        "#+end_src\n"
    )
    result = parse_user_input_result(draft, UserInputOptions(heading_shift=1))

    assert result.kind == "org"
    assert result.heading_count == 1
    assert result.verbatim_block_count == 7
    assert result.has_unclosed_blocks is False

    headlines = find_all(result.document, Headline)
    assert [h.level for h in headlines] == [2]

    src_blocks = find_all(result.document, SrcBlock)
    assert src_blocks == [
        SrcBlock(language="python", body="x = 1", parameters="-n :results output"),
        SrcBlock(language="", body="echo hi", parameters=":results output"),
        SrcBlock(language="", body="plain", parameters="-n"),
        SrcBlock(language="", body="bare", parameters=""),
        SrcBlock(
            language="org",
            body="#+end_example\n* Still inside src",
            parameters="",
        ),
    ]

    raw_blocks = find_all(result.document, RawBlock)
    assert raw_blocks == [
        RawBlock(
            content="  #+BEGIN_EXAMPLE\n* Not a heading\n  #+END_EXAMPLE",
            kind="example",
        ),
        RawBlock(
            content="#+begin_verbatim\n** Also literal\n#+end_verbatim",
            kind="verbatim",
        ),
    ]

    for block_kind in ("src", "example", "verbatim"):
        opener = (
            f"#+begin_{block_kind} python"
            if block_kind == "src"
            else f"#+begin_{block_kind}"
        )
        unclosed = parse_user_input_result(f"{opener}\n* Fake heading\nline 2")
        assert unclosed.kind == "plain"
        assert unclosed.heading_count == 0
        assert unclosed.verbatim_block_count == 1
        assert unclosed.has_unclosed_blocks is True
        assert unclosed.document == Document(
            children=(
                RawBlock(
                    content=f"{opener}\n* Fake heading\nline 2",
                    kind=f"unclosed_{block_kind}",
                ),
            )
        )

    no_verbatim = parse_user_input_result(
        "#+begin_example\n* Treated as heading\n#+end_example",
        UserInputOptions(preserve_verbatim=False),
    )
    assert no_verbatim.kind == "org"
    assert no_verbatim.heading_count == 1
    assert no_verbatim.verbatim_block_count == 0
    assert [h.title for h in find_all(no_verbatim.document, Headline)] == [
        (Text("Treated as heading"),),
    ]


def test_options_and_result_are_frozen_slotted_and_empty_input() -> None:
    opts = UserInputOptions()
    empty = parse_user_input_result("")
    assert empty == ParsedUserInput(
        kind="plain",
        document=Document(),
        heading_count=0,
        verbatim_block_count=0,
        has_unclosed_blocks=False,
    )

    with pytest.raises(FrozenInstanceError):
        opts.heading_shift = 2  # type: ignore[misc]
    with pytest.raises(AttributeError):
        opts.extra = 1  # type: ignore[attr-defined]
    with pytest.raises(FrozenInstanceError):
        empty.heading_count = 3  # type: ignore[misc]
    with pytest.raises(AttributeError):
        empty.extra = 1  # type: ignore[attr-defined]
