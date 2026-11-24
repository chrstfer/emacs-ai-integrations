"""Unit tests for the pure-Python Markdown-to-Org converter."""

import shutil
import subprocess
from typing import TYPE_CHECKING

import pytest
from agent_org_documents.markdown_to_org import (
    ConvertOptions,
    markdown_to_org,
    replace_emojis_with_idiomatic,
)

if TYPE_CHECKING:
    from pathlib import Path


def test_heading_level_normalization_and_shift() -> None:
    md = "### Summary\n\n#### Details with `code` and **bold**"
    org = markdown_to_org(md)
    # Lowest heading is level 3 -> reduced by 2 to level 1, shifted +1 -> ** and ***
    assert org == "** Summary\n*** Details with =code= and *bold*"


def test_heading_level_shift_custom() -> None:
    md = "# Top\n## Sub"
    org = markdown_to_org(md, ConvertOptions(heading_level_shift=2))
    assert org == "*** Top\n**** Sub"


def test_subtree_spacing_rules() -> None:
    md = (
        "# Parent Empty\n"
        "\n"
        "## Child One\n"
        "\n"
        "Child one body.\n"
        "\n"
        "## Child Two\n"
        "\n"
        "Child two body.\n"
        "\n"
        "# Next Top\n"
        "\n"
        "Top body.\n"
        "\n"
        "# Sibling Top\n"
        "\n"
        "Sibling body.\n"
    )
    org = markdown_to_org(md)
    expected = (
        "** Parent Empty\n"
        "*** Child One\n"
        "Child one body.\n"
        "\n"
        "*** Child Two\n"
        "Child two body.\n"
        "\n"
        "\n"
        "** Next Top\n"
        "Top body.\n"
        "\n"
        "** Sibling Top\n"
        "Sibling body."
    )
    assert org == expected


def test_horizontal_rules_and_extra_space_removed() -> None:
    md = "# Section 1\n\nFirst paragraph.\n\n---\n\n***\n\nSecond paragraph."
    org = markdown_to_org(md)
    assert org == "** Section 1\nFirst paragraph.\n\nSecond paragraph."


def test_paragraphs_joined_and_lists_separated() -> None:
    md = (
        "First sentence wraps\n"
        "onto a second line.\n"
        "\n"
        "Another paragraph starts here\n"
        "and finishes here.\n"
        "\n"
        "- Item one\n"
        "\n"
        "- Item two\n"
        "\n"
        "Trailing paragraph."
    )
    org = markdown_to_org(md)
    assert org == (
        "First sentence wraps onto a second line.\n"
        "\n"
        "Another paragraph starts here and finishes here.\n"
        "\n"
        "- Item one\n"
        "- Item two\n"
        "\n"
        "Trailing paragraph."
    )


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
        "**bold**, *italic*, _under_, ~~old~~, and ***both***.\n\n"
        "Keep snake_case_ident and 2 * 3 * 4 untouched."
    )
    org = markdown_to_org(md)
    assert org == (
        "Use =my_var_name= and =code with `tick` inside= with "
        "*bold*, /italic/, /under/, +old+, and */both/*.\n\n"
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


def test_blockquote_and_task_lists() -> None:
    md = (
        "> Quoted **line** with `cmd`\n"
        "> * Nested bullet\n"
        "\n"
        "- [ ] Open item\n"
        "- [x] Done item\n"
        "* Star bullet"
    )
    org = markdown_to_org(md)
    assert org == (
        "#+begin_quote\n"
        "Quoted *line* with =cmd=\n"
        "\n"
        "- Nested bullet\n"
        "#+end_quote\n"
        "\n"
        "- [ ] Open item\n"
        "- [X] Done item\n"
        "- Star bullet"
    )


def test_bold_leadin_lists_unordered_and_ordered() -> None:
    md = (
        "- **Package Name**: Use `ai-integration`.\n"
        "- **Colon Inside:** Works cleanly too.\n"
        "1. **Step One**: Run `uv sync`.\n"
        "2. **Step Two:** Check **output**.\n"
        "  - [ ] **Nested `cmd`**: Execute test.\n"
        "- **Empty Rest**:"
    )
    org = markdown_to_org(md)
    assert org == (
        "- Package Name :: Use =ai-integration=.\n"
        "- Colon Inside :: Works cleanly too.\n"
        "1. Step One :: Run =uv sync=.\n"
        "2. Step Two :: Check *output*.\n"
        "  - [ ] Nested =cmd= :: Execute test.\n"
        "- Empty Rest ::"
    )


def test_emoji_normalization_to_idiomatic_characters() -> None:
    assert replace_emojis_with_idiomatic("✅ Done ➡️ Next ⚠️ Warn") == (
        "[X] Done -> Next [WARN] Warn"
    )
    md = (
        "### 🚀 Status Update\n\n"
        "✅ All tests pass ➡️ ready.\n\n"
        "```text\n"
        "Keep raw emoji inside code block: 🚀\n"
        "```"
    )
    org = markdown_to_org(md)
    assert "** Status Update" in org
    assert "[X] All tests pass -> ready." in org
    assert "Keep raw emoji inside code block: 🚀" in org


def test_grilling_session_transformed_to_q_and_a_subtrees() -> None:
    md = (
        "### Grilling Round 1 / 4\n\n"
        "❓ **Q1** - **Seam Placement**: Should we keep `agy` concrete "
        "or extract a generic abstraction now?\n\n"
        "➡️ **Yes**, extract the generic abstraction.\n\n"
        "---\n\n"
        "❓ **Q2** - **Width Seam**: Use live terminal width?\n\n"
        "➡️ **Yes**, pass `--max-table-width`."
    )
    org = markdown_to_org(md)
    assert "❓" not in org
    assert "➡️" not in org
    expected = (
        "** Grilling Round 1 / 4\n"
        "*** *Q1* - Seam Placement: Should we keep agy concrete or extract...\n"
        "**** Q\n"
        "*Seam Placement*: Should we keep =agy= concrete "
        "or extract a generic abstraction now?\n"
        "\n"
        "**** A\n"
        "*Yes*, extract the generic abstraction.\n"
        "\n"
        "\n"
        "*** *Q2* - Width Seam: Use live terminal width?\n"
        "**** Q\n"
        "*Width Seam*: Use live terminal width?\n"
        "\n"
        "**** A\n"
        "*Yes*, pass =--max-table-width=."
    )
    assert org == expected


def test_gfm_table_renders_to_table_el_grid_when_enabled() -> None:
    md = (
        "| Tool | Notes |\n"
        "| :--- | :--- |\n"
        "| `emacs` | Runs **native** |\n"
        "| `uv` | Fast |"
    )
    grid = markdown_to_org(md, ConvertOptions(table_format="table.el"))
    assert grid == (
        "+---------+---------------+\n"
        "| Tool    | Notes         |\n"
        "+---------+---------------+\n"
        "| =emacs= | Runs *native* |\n"
        "+---------+---------------+\n"
        "| =uv=    | Fast          |\n"
        "+---------+---------------+"
    )
    # Default mode preserves Org pipe table format.
    pipe = markdown_to_org(md)
    assert pipe.splitlines()[0].startswith("| Tool")
    assert pipe.splitlines()[1].startswith("|---")


def test_table_el_grid_pads_uneven_rows_uniformly() -> None:
    md = "| A | B | C |\n|---|---|---|\n| 1 |\n| 2 | 3 | 4 |"
    grid = markdown_to_org(md, ConvertOptions(table_format="table.el"))
    lines = grid.splitlines()
    assert len({len(line) for line in lines}) == 1
    assert lines[0] == "+---+---+---+"
    assert lines[3] == "| 1 |   |   |"
    assert lines[-1] == "+---+---+---+"


@pytest.mark.parametrize("max_width", [60, 80])
def test_table_el_wraps_wide_cells_within_max_table_width(max_width: int) -> None:
    md = (
        "| Component | Command | Detailed Description |\n"
        "| :--- | :--- | :--- |\n"
        "| `renderer` | `uv run pytest` | Renders wide Markdown tables into "
        "closed multi-line ASCII grids without breaking inline verbatim tokens |\n"
        "| `cli` | `agy-emacs-editor` | Handles staging buffer preparation "
        "and respects terminal width budgets cleanly |\n"
    )
    grid = markdown_to_org(
        md,
        ConvertOptions(table_format="table.el", max_table_width=max_width),
    )
    lines = grid.splitlines()

    # Every physical line (rows and borders) must share identical raw length.
    line_lengths = {len(line) for line in lines}
    assert len(line_lengths) == 1
    assert next(iter(line_lengths)) <= max_width

    # Borders must strictly use +---+ (never +===+).
    border = lines[0]
    assert border.startswith("+") and border.endswith("+")
    assert "=" not in border
    assert lines[-1] == border

    # Multi-line wrapped body rows must span multiple data lines between borders.
    row_blocks: list[list[str]] = []
    current_row: list[str] = []
    for line in lines[1:]:
        if line == border:
            row_blocks.append(current_row)
            current_row = []
        else:
            current_row.append(line)
    assert len(row_blocks) == 3  # header + 2 body rows
    assert len(row_blocks[1]) > 1
    assert len(row_blocks[2]) > 1

    # Shorter cells in a multi-line row are padded with spaces on continuation lines.
    first_col_width = len(border.split("+")[1]) - 2
    assert row_blocks[1][1].startswith(f"| {' ' * first_col_width} |")

    # Inline verbatim token that fits within column width remains unbroken.
    assert any("=uv run pytest=" in line for line in row_blocks[1])


def test_table_el_max_table_width_none_disables_wrapping() -> None:
    long_desc = (
        "This single cell is deliberately much wider than one hundred twenty "
        "characters so wrapping would trigger unless max_table_width is None."
    )
    md = f"| Key | Notes |\n|---|---|\n| `k` | {long_desc} |"
    grid = markdown_to_org(
        md,
        ConvertOptions(table_format="table.el", max_table_width=None),
    )
    lines = grid.splitlines()
    # Header + 1 body row + 3 borders = exactly 5 lines (no wrapping).
    assert len(lines) == 5
    assert len({len(line) for line in lines}) == 1
    assert len(lines[0]) > 120
    assert long_desc in lines[3]


def test_table_el_hard_wraps_oversized_plain_words_and_preserves_org_links() -> None:
    md_word = (
        "| Col | Payload |\n"
        "|---|---|\n"
        "| ok | supercalifragilisticexpialidociouswordwithoutspaces |\n"
    )
    grid_word = markdown_to_org(
        md_word,
        ConvertOptions(table_format="table.el", max_table_width=36),
    )
    word_lines = grid_word.splitlines()
    assert len({len(line) for line in word_lines}) == 1
    assert len(word_lines[0]) <= 36

    # An Org link exceeding column budget stays syntactically intact and widens
    # the column uniformly across all rows and borders (seam for gfm-tbl-04).
    md_link = (
        "| Item | Reference |\n"
        "|---|---|\n"
        "| Docs | See [Guide Docs](https://example.com/long/path/guide.html) now |\n"
        "| Note | Short sibling row that uses uniform widened column width |\n"
    )
    grid_link = markdown_to_org(
        md_link,
        ConvertOptions(table_format="table.el", max_table_width=40),
    )
    link_lines = grid_link.splitlines()
    assert len({len(line) for line in link_lines}) == 1
    expected_link = "[[https://example.com/long/path/guide.html][Guide Docs]]"
    assert any(expected_link in line for line in link_lines)


def test_table_el_multiline_wrapped_grid_recognized_by_emacs(
    tmp_path: Path,
) -> None:
    if shutil.which("emacs") is None:
        pytest.skip("emacs binary not installed")

    md = (
        "| Tool | Command | Description |\n"
        "| :--- | :--- | :--- |\n"
        "| `emacs` | `table-recognize` | Verifies multi-line wrapped ASCII "
        "grid cells align cleanly under table.el and org-element |\n"
        "| `pytest` | `uv run pytest` | Runs automated validation across "
        "narrow terminal budgets |\n"
    )
    grid = markdown_to_org(
        md,
        ConvertOptions(table_format="table.el", max_table_width=64),
    )
    assert len({len(line) for line in grid.splitlines()}) == 1
    assert len(grid.splitlines()[0]) <= 64

    tmp_org = tmp_path / "wrapped_table.org"
    tmp_org.write_text(grid + "\n", encoding="utf-8")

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
    ;; Probe both the first column and a wrapped multi-line cell via table.el.
    (search-forward "=emacs=")
    (let ((cell-a (table--probe-cell)))
      (unless (and cell-a (consp cell-a))
        (error "table--probe-cell failed on first column cell")))
    (search-forward "org-element")
    (let ((cell-b (table--probe-cell)))
      (unless (and cell-b (consp cell-b))
        (error "table--probe-cell failed on wrapped continuation line"))
      (princ (format "OK type=table.el cell=%S\\n" cell-b)))))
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
    assert "OK type=table.el" in proc.stdout
