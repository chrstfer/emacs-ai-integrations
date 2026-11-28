# [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/agent-doc-transforms.org::ir-nodes][ir-nodes]]
"""Pure immutable canonical IR AST node definitions modeled after org-element-ast.el."""

from dataclasses import dataclass
from typing import Literal

type CheckboxState = Literal["on", "off", "trans"]
type TableStyle = Literal["org", "table.el"]


# ---------------------------------------------------------------------------
# Inline Objects
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Text:
    """Plain unformatted inline text span."""

    value: str


@dataclass(frozen=True, slots=True)
class Bold:
    """Bold inline emphasis (*...*)."""

    children: tuple[InlineObject, ...] = ()


@dataclass(frozen=True, slots=True)
class Italic:
    """Italic inline emphasis (/.../)."""

    children: tuple[InlineObject, ...] = ()


@dataclass(frozen=True, slots=True)
class Code:
    """Inline verbatim code span (~...~)."""

    value: str


@dataclass(frozen=True, slots=True)
class Verbatim:
    """Inline verbatim literal span (=...=)."""

    value: str


@dataclass(frozen=True, slots=True)
class StrikeThrough:
    """Strike-through inline emphasis (+...+)."""

    children: tuple[InlineObject, ...] = ()


@dataclass(frozen=True, slots=True)
class Link:
    """Hyperlink or Org bracket link."""

    target: str
    label: tuple[InlineObject, ...] | str | None = None
    raw: str = ""


@dataclass(frozen=True, slots=True)
class FootnoteReference:
    """Inline footnote reference such as [fn:tbl-1]."""

    label: str


@dataclass(frozen=True, slots=True)
class LineBreak:
    """Explicit inline line break."""


type InlineObject = (
    Text
    | Bold
    | Italic
    | Code
    | Verbatim
    | StrikeThrough
    | Link
    | FootnoteReference
    | LineBreak
)
type SecondaryString = tuple[InlineObject, ...]


# ---------------------------------------------------------------------------
# Block Elements & Structural Nodes
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class NodeProperty:
    """Single key-value entry inside a property drawer."""

    key: str
    value: str


@dataclass(frozen=True, slots=True)
class PropertyDrawer:
    """Org-mode :PROPERTIES: ... :END: drawer."""

    properties: tuple[NodeProperty, ...] = ()

    def get(self, key: str, default: str | None = None) -> str | None:
        """Look up a property value case-insensitively per Org semantics."""
        needle = key.casefold()
        for prop in self.properties:
            if prop.key.casefold() == needle:
                return prop.value
        return default

    def as_dict(self) -> dict[str, str]:
        """Return a shallow mapping of property keys to values."""
        return {prop.key: prop.value for prop in self.properties}


@dataclass(frozen=True, slots=True)
class Keyword:
    """Affiliated or document-level #+KEY: value keyword."""

    key: str
    value: str


@dataclass(frozen=True, slots=True)
class Paragraph:
    """Block paragraph containing inline objects."""

    children: SecondaryString = ()


@dataclass(frozen=True, slots=True)
class Headline:
    """Hierarchical heading with secondary-string title, tags, drawer, and children."""

    level: int
    title: SecondaryString
    tags: tuple[str, ...] = ()
    properties: PropertyDrawer | None = None
    children: tuple[BlockElement, ...] = ()
    todo_keyword: str | None = None
    priority: str | None = None

    def __post_init__(self) -> None:
        if self.level < 1:
            msg = f"Headline level must be >= 1, got {self.level}"
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class Section:
    """Container grouping block elements preceding child headlines."""

    children: tuple[BlockElement, ...] = ()


@dataclass(frozen=True, slots=True)
class SrcBlock:
    """Verbatim source code block (#+begin_src ... #+end_src)."""

    language: str = ""
    body: str = ""
    parameters: str = ""


@dataclass(frozen=True, slots=True)
class QuoteBlock:
    """Block quotation (#+begin_quote ... #+end_quote)."""

    children: tuple[BlockElement, ...] = ()


@dataclass(frozen=True, slots=True)
class HorizontalRule:
    """Horizontal rule separator (-----)."""


@dataclass(frozen=True, slots=True)
class ListItem:
    """Single item within a plain list, supporting checkboxes and description tags."""

    bullet: str = "-"
    checkbox: CheckboxState | None = None
    tag: SecondaryString = ()
    children: tuple[BlockElement, ...] = ()


@dataclass(frozen=True, slots=True)
class PlainList:
    """Ordered or unordered plain list."""

    ordered: bool = False
    items: tuple[ListItem, ...] = ()


@dataclass(frozen=True, slots=True)
class TableCell:
    """Single table cell containing inline objects."""

    content: SecondaryString = ()


@dataclass(frozen=True, slots=True)
class TableRow:
    """Single row in a table."""

    cells: tuple[TableCell, ...] = ()
    is_header: bool = False
    is_rule: bool = False


@dataclass(frozen=True, slots=True)
class Table:
    """Table block supporting native Org pipe tables and table.el ASCII grids."""

    rows: tuple[TableRow, ...] = ()
    style: TableStyle = "org"
    raw: str = ""


@dataclass(frozen=True, slots=True)
class FootnoteDefinition:
    """Block-level footnote definition ([fn:label] ...)."""

    label: str
    content: tuple[BlockElement, ...] = ()


@dataclass(frozen=True, slots=True)
class RawBlock:
    """Opaque raw block preserved without structural reinterpretation."""

    content: str
    kind: str = "raw"


type BlockElement = (
    Paragraph
    | Headline
    | Section
    | PropertyDrawer
    | NodeProperty
    | Keyword
    | SrcBlock
    | QuoteBlock
    | HorizontalRule
    | PlainList
    | ListItem
    | Table
    | TableRow
    | TableCell
    | FootnoteDefinition
    | RawBlock
)


# ---------------------------------------------------------------------------
# Root Document Container
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Document:
    """Canonical root container for a parsed document."""

    keywords: tuple[Keyword, ...] = ()
    properties: PropertyDrawer | None = None
    children: tuple[BlockElement, ...] = ()
    footnotes: tuple[FootnoteDefinition, ...] = ()


type IRNode = Document | BlockElement | InlineObject


INLINE_NODE_TYPES: tuple[type[InlineObject], ...] = (
    Text,
    Bold,
    Italic,
    Code,
    Verbatim,
    StrikeThrough,
    Link,
    FootnoteReference,
    LineBreak,
)

BLOCK_NODE_TYPES: tuple[type[BlockElement], ...] = (
    Paragraph,
    Headline,
    Section,
    PropertyDrawer,
    NodeProperty,
    Keyword,
    SrcBlock,
    QuoteBlock,
    HorizontalRule,
    PlainList,
    ListItem,
    Table,
    TableRow,
    TableCell,
    FootnoteDefinition,
    RawBlock,
)

__all__ = [
    "BLOCK_NODE_TYPES",
    "INLINE_NODE_TYPES",
    "BlockElement",
    "Bold",
    "CheckboxState",
    "Code",
    "Document",
    "FootnoteDefinition",
    "FootnoteReference",
    "Headline",
    "HorizontalRule",
    "IRNode",
    "InlineObject",
    "Italic",
    "Keyword",
    "LineBreak",
    "Link",
    "ListItem",
    "NodeProperty",
    "Paragraph",
    "PlainList",
    "PropertyDrawer",
    "QuoteBlock",
    "RawBlock",
    "SecondaryString",
    "Section",
    "SrcBlock",
    "StrikeThrough",
    "Table",
    "TableCell",
    "TableRow",
    "TableStyle",
    "Text",
    "Verbatim",
]
# ir-nodes ends here
