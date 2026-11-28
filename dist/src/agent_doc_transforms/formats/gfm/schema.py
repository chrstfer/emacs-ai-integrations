# [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/agent-doc-transforms.org::gfm-schema][gfm-schema]]
"""Configuration options and result types for the GFM parser and table.el renderer."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from agent_doc_transforms.ir import FootnoteDefinition, Table, TableStyle


@dataclass(frozen=True, slots=True)
class GfmParseOptions:
    """Configuration options for parsing GitHub Flavored Markdown into IR."""

    normalize_heading_levels: bool = False
    heading_level_shift: int = 0
    strip_horizontal_rules: bool = False
    normalize_file_links: bool = True
    parse_tables: bool = True
    parse_task_lists: bool = True
    table_style: TableStyle = "org"
    max_table_width: int | None = 116
    extract_overflow_table_links: bool = True

    def __post_init__(self) -> None:
        if self.max_table_width is not None and self.max_table_width < 1:
            msg = f"max_table_width must be >= 1 or None, got {self.max_table_width}"
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class TableElOptions:
    """Configuration options for width-aware table.el grid rendering."""

    max_table_width: int | None = 116
    extract_overflow_links: bool = True
    footnote_prefix: str = "tbl"
    min_column_floor: int = 4

    def __post_init__(self) -> None:
        if self.max_table_width is not None and self.max_table_width < 1:
            msg = f"max_table_width must be >= 1 or None, got {self.max_table_width}"
            raise ValueError(msg)
        if self.min_column_floor < 1:
            msg = f"min_column_floor must be >= 1, got {self.min_column_floor}"
            raise ValueError(msg)
        if (
            not self.footnote_prefix
            or not self.footnote_prefix.strip()
            or any(ch.isspace() or ch in "[]" for ch in self.footnote_prefix)
        ):
            msg = (
                "footnote_prefix must be a non-empty token, "
                f"got {self.footnote_prefix!r}"
            )
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class TableElRenderResult:
    """Rendered table.el table node paired with extracted link footnotes."""

    table: Table
    footnotes: tuple[FootnoteDefinition, ...]
    next_footnote_index: int

    def __post_init__(self) -> None:
        if self.next_footnote_index < 1:
            msg = f"next_footnote_index must be >= 1, got {self.next_footnote_index}"
            raise ValueError(msg)


__all__ = [
    "GfmParseOptions",
    "TableElOptions",
    "TableElRenderResult",
]
# gfm-schema ends here
