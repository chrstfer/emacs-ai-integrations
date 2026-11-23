"""Unit tests for the pure-Python Markdown-to-Org converter."""

from agent_org_documents.markdown_to_org import ConvertOptions, markdown_to_org


def test_heading_level_shift() -> None:
    md = "# H1\n## H2\n### H3 with `code` and **bold**"
    org = markdown_to_org(md)
    assert org == "** H1\n*** H2\n**** H3 with =code= and *bold*"


def test_heading_level_shift_custom() -> None:
    md = "# Top\n## Sub"
    org = markdown_to_org(md, ConvertOptions(heading_level_shift=2))
    assert org == "*** Top\n**** Sub"


def test_fenced_code_blocks_and_org_escaping() -> None:
    md = (
        "```org\n"
        "* Heading inside block\n"
        "#+TITLE: Example\n"
        ",* Already escaped\n"
        "plain line\n"
        "```\n"
        "\n"
        "~~~python\n"
        "x = 1 * 2\n"
        "~~~"
    )
    org = markdown_to_org(md)
    assert org == (
        "#+begin_src org\n"
        ",* Heading inside block\n"
        ",#+TITLE: Example\n"
        ",,* Already escaped\n"
        "plain line\n"
        "#+end_src\n"
        "\n"
        "#+begin_src python\n"
        "x = 1 * 2\n"
        "#+end_src"
    )


def test_inline_emphasis_and_code_protection() -> None:
    md = (
        "Use `my_var_name` and ``code with `tick` inside`` with "
        "**bold**, *italic*, _under_, ~~old~~, and ***both***.\n"
        "Keep snake_case_ident and 2 * 3 * 4 untouched."
    )
    org = markdown_to_org(md)
    assert org == (
        "Use =my_var_name= and =code with `tick` inside= with "
        "*bold*, /italic/, /under/, +old+, and */both/*.\n"
        "Keep snake_case_ident and 2 * 3 * 4 untouched."
    )


def test_markdown_links_and_file_urls() -> None:
    md = (
        "Read [CONTEXT.org](file:///home/user/proj/CONTEXT.org) "
        "and [spec](file:///home/user/proj/spec.py#L10-L25) "
        "and [Wiki](https://en.wikipedia.org/wiki/Emacs_(editor))."
    )
    org = markdown_to_org(md)
    assert org == (
        "Read [[file:/home/user/proj/CONTEXT.org][CONTEXT.org]] "
        "and [[file:/home/user/proj/spec.py::10][spec]] "
        "and [[https://en.wikipedia.org/wiki/Emacs_(editor)][Wiki]]."
    )


def test_gfm_table_conversion() -> None:
    md = (
        "| Tool | Version | Notes |\n"
        "| :--- | :---: | ---: |\n"
        "| `emacs` | 31.1 | **native** |\n"
        "| `uv` | 0.12 | fast |\n"
    )
    org = markdown_to_org(md)
    lines = org.splitlines()
    assert lines[0].startswith("| Tool")
    assert lines[1].startswith("|---")
    assert "+" in lines[1]
    assert "=emacs=" in lines[2]
    assert "*native*" in lines[2]
    assert "=uv=" in lines[3]


def test_blockquote_hr_and_task_lists() -> None:
    md = (
        "> Quoted **line** with `cmd`\n"
        "> * Nested bullet\n"
        "\n"
        "---\n"
        "\n"
        "- [ ] Open item\n"
        "- [x] Done item\n"
        "* Star bullet"
    )
    org = markdown_to_org(md)
    assert org == (
        "#+begin_quote\n"
        "Quoted *line* with =cmd=\n"
        "- Nested bullet\n"
        "#+end_quote\n"
        "\n"
        "-----\n"
        "\n"
        "- [ ] Open item\n"
        "- [X] Done item\n"
        "- Star bullet"
    )


def test_bold_leadin_lists_unordered_and_ordered() -> None:
    md = (
        "- **Package Name**: Use `my-ai-integration`.\n"
        "- **Colon Inside:** Works cleanly too.\n"
        "1. **Step One**: Run `uv sync`.\n"
        "2. **Step Two:** Check **output**.\n"
        "  - [ ] **Nested `cmd`**: Execute test.\n"
        "- **Empty Rest**:"
    )
    org = markdown_to_org(md)
    assert org == (
        "- Package Name :: Use =my-ai-integration=.\n"
        "- Colon Inside :: Works cleanly too.\n"
        "1. Step One :: Run =uv sync=.\n"
        "2. Step Two :: Check *output*.\n"
        "  - [ ] Nested =cmd= :: Execute test.\n"
        "- Empty Rest ::"
    )
