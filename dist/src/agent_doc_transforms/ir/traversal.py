# [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/agent-doc-transforms.org::ir-traversal][ir-traversal]]
"""Pure functional tree traversal and immutable rewrite helpers for IR nodes."""

from dataclasses import replace
from typing import TYPE_CHECKING, Literal, assert_never, overload

from agent_doc_transforms.ir.nodes import (
    BLOCK_NODE_TYPES,
    INLINE_NODE_TYPES,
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
    SecondaryString,
    Section,
    SrcBlock,
    StrikeThrough,
    Table,
    TableCell,
    TableRow,
    Text,
    Verbatim,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

type TransformOrder = Literal["bottom_up", "top_down"]


def iter_children(node: IRNode) -> Iterator[IRNode]:
    """Yield direct child IR nodes of ``node`` in canonical document order."""
    match node:
        case Document():
            yield from node.keywords
            if node.properties is not None:
                yield node.properties
            yield from node.children
            yield from node.footnotes
        case Headline():
            yield from node.title
            if node.properties is not None:
                yield node.properties
            yield from node.children
        case Section() | QuoteBlock():
            yield from node.children
        case Paragraph():
            yield from node.children
        case PropertyDrawer():
            yield from node.properties
        case PlainList():
            yield from node.items
        case ListItem():
            yield from node.tag
            yield from node.children
        case Table():
            yield from node.rows
        case TableRow():
            yield from node.cells
        case TableCell():
            yield from node.content
        case FootnoteDefinition():
            yield from node.content
        case Bold() | Italic() | StrikeThrough():
            yield from node.children
        case Link():
            if isinstance(node.label, tuple):
                yield from node.label
        case (
            Text()
            | Code()
            | Verbatim()
            | FootnoteReference()
            | LineBreak()
            | NodeProperty()
            | Keyword()
            | SrcBlock()
            | HorizontalRule()
            | RawBlock()
        ):
            return
        case _:
            assert_never(node)


def walk(
    node: IRNode,
    descend: Callable[[IRNode], bool] | None = None,
) -> Iterator[IRNode]:
    """Yield ``node`` and all descendants in pre-order depth-first order."""
    stack: list[IRNode] = [node]
    while stack:
        current = stack.pop()
        yield current
        if descend is not None and not descend(current):
            continue
        children = list(iter_children(current))
        if children:
            stack.extend(reversed(children))


def find_all[T: IRNode](
    node: IRNode,
    node_type: type[T],
    descend: Callable[[IRNode], bool] | None = None,
) -> list[T]:
    """Return all nodes matching ``node_type`` in pre-order depth-first order."""
    return [
        item for item in walk(node, descend=descend) if isinstance(item, node_type)
    ]


def filter_nodes(
    node: IRNode,
    predicate: Callable[[IRNode], bool],
    descend: Callable[[IRNode], bool] | None = None,
) -> list[IRNode]:
    """Return all nodes satisfying ``predicate`` in pre-order depth-first order."""
    return [item for item in walk(node, descend=descend) if predicate(item)]


def _expect_node[T: IRNode](
    result: IRNode,
    expected: type[T] | tuple[type[T], ...],
    context: str,
) -> T:
    if isinstance(result, expected):
        return result
    msg = f"Transform produced incompatible node {type(result).__name__} for {context}"
    raise TypeError(msg)


def _transform_tuple[T: IRNode](
    items: tuple[T, ...],
    fn: Callable[[IRNode], IRNode],
    order: TransformOrder,
    expected: type[T] | tuple[type[T], ...],
    context: str,
) -> tuple[T, ...]:
    if not items:
        return items
    changed = False
    out: list[T] = []
    for item in items:
        rewritten = _expect_node(transform(item, fn, order=order), expected, context)
        if rewritten is not item:
            changed = True
        out.append(rewritten)
    return tuple(out) if changed else items


def _transform_optional[T: IRNode](
    item: T | None,
    fn: Callable[[IRNode], IRNode],
    order: TransformOrder,
    expected: type[T],
    context: str,
) -> T | None:
    if item is None:
        return None
    return _expect_node(transform(item, fn, order=order), expected, context)


def _rewrite_children(
    node: IRNode,
    fn: Callable[[IRNode], IRNode],
    order: TransformOrder,
) -> IRNode:
    match node:
        case Document():
            new_keywords = _transform_tuple(
                node.keywords, fn, order, Keyword, "Document.keywords"
            )
            new_properties = _transform_optional(
                node.properties, fn, order, PropertyDrawer, "Document.properties"
            )
            new_children = _transform_tuple(
                node.children, fn, order, BLOCK_NODE_TYPES, "Document.children"
            )
            new_footnotes = _transform_tuple(
                node.footnotes, fn, order, FootnoteDefinition, "Document.footnotes"
            )
            if (
                new_keywords is node.keywords
                and new_properties is node.properties
                and new_children is node.children
                and new_footnotes is node.footnotes
            ):
                return node
            return replace(
                node,
                keywords=new_keywords,
                properties=new_properties,
                children=new_children,
                footnotes=new_footnotes,
            )
        case Headline():
            new_title = _transform_tuple(
                node.title, fn, order, INLINE_NODE_TYPES, "Headline.title"
            )
            new_properties = _transform_optional(
                node.properties, fn, order, PropertyDrawer, "Headline.properties"
            )
            new_children = _transform_tuple(
                node.children, fn, order, BLOCK_NODE_TYPES, "Headline.children"
            )
            if (
                new_title is node.title
                and new_properties is node.properties
                and new_children is node.children
            ):
                return node
            return replace(
                node,
                title=new_title,
                properties=new_properties,
                children=new_children,
            )
        case Section() | QuoteBlock():
            new_children = _transform_tuple(
                node.children,
                fn,
                order,
                BLOCK_NODE_TYPES,
                f"{type(node).__name__}.children",
            )
            if new_children is node.children:
                return node
            return replace(node, children=new_children)
        case Paragraph():
            new_inlines = _transform_tuple(
                node.children, fn, order, INLINE_NODE_TYPES, "Paragraph.children"
            )
            if new_inlines is node.children:
                return node
            return replace(node, children=new_inlines)
        case PropertyDrawer():
            new_props = _transform_tuple(
                node.properties, fn, order, NodeProperty, "PropertyDrawer.properties"
            )
            if new_props is node.properties:
                return node
            return replace(node, properties=new_props)
        case PlainList():
            new_items = _transform_tuple(
                node.items, fn, order, ListItem, "PlainList.items"
            )
            if new_items is node.items:
                return node
            return replace(node, items=new_items)
        case ListItem():
            new_tag = _transform_tuple(
                node.tag, fn, order, INLINE_NODE_TYPES, "ListItem.tag"
            )
            new_children = _transform_tuple(
                node.children, fn, order, BLOCK_NODE_TYPES, "ListItem.children"
            )
            if new_tag is node.tag and new_children is node.children:
                return node
            return replace(node, tag=new_tag, children=new_children)
        case Table():
            new_rows = _transform_tuple(node.rows, fn, order, TableRow, "Table.rows")
            if new_rows is node.rows:
                return node
            return replace(node, rows=new_rows, raw="")
        case TableRow():
            new_cells = _transform_tuple(
                node.cells, fn, order, TableCell, "TableRow.cells"
            )
            if new_cells is node.cells:
                return node
            return replace(node, cells=new_cells)
        case TableCell():
            new_content = _transform_tuple(
                node.content, fn, order, INLINE_NODE_TYPES, "TableCell.content"
            )
            if new_content is node.content:
                return node
            return replace(node, content=new_content)
        case FootnoteDefinition():
            new_blocks = _transform_tuple(
                node.content,
                fn,
                order,
                BLOCK_NODE_TYPES,
                "FootnoteDefinition.content",
            )
            if new_blocks is node.content:
                return node
            return replace(node, content=new_blocks)
        case Bold() | Italic() | StrikeThrough():
            new_inlines = _transform_tuple(
                node.children,
                fn,
                order,
                INLINE_NODE_TYPES,
                f"{type(node).__name__}.children",
            )
            if new_inlines is node.children:
                return node
            return replace(node, children=new_inlines)
        case Link():
            if not isinstance(node.label, tuple):
                return node
            new_label = _transform_tuple(
                node.label, fn, order, INLINE_NODE_TYPES, "Link.label"
            )
            if new_label is node.label:
                return node
            return replace(node, label=new_label, raw="")
        case (
            Text()
            | Code()
            | Verbatim()
            | FootnoteReference()
            | LineBreak()
            | NodeProperty()
            | Keyword()
            | SrcBlock()
            | HorizontalRule()
            | RawBlock()
        ):
            return node
        case _:
            assert_never(node)


def transform(
    node: IRNode,
    fn: Callable[[IRNode], IRNode],
    *,
    order: TransformOrder = "bottom_up",
) -> IRNode:
    """Immutably rewrite ``node`` using ``fn``, preserving identity when unchanged."""
    if order == "top_down":
        rewritten = fn(node)
        return _rewrite_children(rewritten, fn, order)
    rebuilt = _rewrite_children(node, fn, order)
    return fn(rebuilt)


@overload
def map_nodes[T: IRNode](
    node: Document,
    node_type: type[T],
    fn: Callable[[T], T],
    *,
    order: TransformOrder = "bottom_up",
) -> Document: ...


@overload
def map_nodes[T: IRNode](
    node: IRNode,
    node_type: type[T],
    fn: Callable[[T], T],
    *,
    order: TransformOrder = "bottom_up",
) -> IRNode: ...


def map_nodes[T: IRNode](
    node: IRNode,
    node_type: type[T],
    fn: Callable[[T], T],
    *,
    order: TransformOrder = "bottom_up",
) -> IRNode:
    """Rewrite every descendant matching ``node_type`` using ``fn``."""

    def _apply(current: IRNode) -> IRNode:
        if isinstance(current, node_type):
            return fn(current)
        return current

    result = transform(node, _apply, order=order)
    if isinstance(node, Document):
        return _expect_node(result, Document, "map_nodes root")
    return result


@overload
def map_headlines(
    doc: Document,
    fn: Callable[[Headline], Headline],
    *,
    order: TransformOrder = "bottom_up",
) -> Document: ...


@overload
def map_headlines(
    doc: Headline,
    fn: Callable[[Headline], Headline],
    *,
    order: TransformOrder = "bottom_up",
) -> Headline: ...


@overload
def map_headlines(
    doc: IRNode,
    fn: Callable[[Headline], Headline],
    *,
    order: TransformOrder = "bottom_up",
) -> IRNode: ...


def map_headlines(
    doc: IRNode,
    fn: Callable[[Headline], Headline],
    *,
    order: TransformOrder = "bottom_up",
) -> IRNode:
    """Immutably transform every ``Headline`` in ``doc`` via ``fn``."""
    result = map_nodes(doc, Headline, fn, order=order)
    if isinstance(doc, Headline):
        return _expect_node(result, Headline, "map_headlines root")
    return result


@overload
def shift_headlines(
    doc: Document,
    delta: int,
    *,
    min_level: int = 1,
) -> Document: ...


@overload
def shift_headlines(
    doc: Headline,
    delta: int,
    *,
    min_level: int = 1,
) -> Headline: ...


def shift_headlines(
    doc: Document | Headline,
    delta: int,
    *,
    min_level: int = 1,
) -> Document | Headline:
    """Shift all headline levels by ``delta``, clamping at ``min_level`` (>= 1)."""
    if min_level < 1:
        msg = f"min_level must be >= 1, got {min_level}"
        raise ValueError(msg)
    if delta == 0:
        return doc

    def _shift(headline: Headline) -> Headline:
        new_level = max(min_level, headline.level + delta)
        if new_level == headline.level:
            return headline
        return replace(headline, level=new_level)

    return map_headlines(doc, _shift)


type _PlainTextFrame = (
    tuple[Literal["eval"], IRNode | SecondaryString]
    | tuple[Literal["join"], Literal["", "\n"], int]
)


def plain_text(node: IRNode | SecondaryString) -> str:
    """Extract concatenated plain text from an inline sequence or IR node."""
    stack: list[_PlainTextFrame] = [("eval", node)]
    results: list[str] = []

    while stack:
        frame = stack.pop()
        if frame[0] == "join":
            _, sep, count = frame
            chunk = results[-count:]
            del results[-count:]
            if sep == "":
                results.append("".join(chunk))
            else:
                results.append("\n".join(part for part in chunk if part))
            continue

        item = frame[1]
        if isinstance(item, tuple):
            if not item:
                results.append("")
            else:
                stack.append(("join", "", len(item)))
                for child in reversed(item):
                    stack.append(("eval", child))
            continue

        match item:
            case Text() | Code() | Verbatim():
                results.append(item.value)
            case LineBreak():
                results.append("\n")
            case FootnoteReference():
                results.append(f"[fn:{item.label}]")
            case Link():
                if isinstance(item.label, str):
                    results.append(item.label)
                elif isinstance(item.label, tuple) and item.label:
                    stack.append(("join", "", len(item.label)))
                    for child in reversed(item.label):
                        stack.append(("eval", child))
                else:
                    results.append(item.target)
            case Bold() | Italic() | StrikeThrough() | Paragraph():
                if not item.children:
                    results.append("")
                else:
                    stack.append(("join", "", len(item.children)))
                    for child in reversed(item.children):
                        stack.append(("eval", child))
            case Headline():
                parts: list[IRNode | SecondaryString] = [item.title]
                if item.properties is not None:
                    parts.append(item.properties)
                parts.extend(item.children)
                stack.append(("join", "\n", len(parts)))
                for part in reversed(parts):
                    stack.append(("eval", part))
            case TableCell():
                if not item.content:
                    results.append("")
                else:
                    stack.append(("join", "", len(item.content)))
                    for child in reversed(item.content):
                        stack.append(("eval", child))
            case SrcBlock():
                results.append(item.body)
            case RawBlock():
                results.append(item.content)
            case Keyword() | NodeProperty():
                results.append(item.value)
            case HorizontalRule():
                results.append("")
            case (
                Document()
                | Section()
                | PropertyDrawer()
                | QuoteBlock()
                | PlainList()
                | ListItem()
                | Table()
                | TableRow()
                | FootnoteDefinition()
            ):
                children = list(iter_children(item))
                if not children:
                    results.append("")
                else:
                    stack.append(("join", "\n", len(children)))
                    for block_child in reversed(children):
                        stack.append(("eval", block_child))
            case _:
                assert_never(item)

    return results[0]


__all__ = [
    "TransformOrder",
    "filter_nodes",
    "find_all",
    "iter_children",
    "map_headlines",
    "map_nodes",
    "plain_text",
    "shift_headlines",
    "transform",
    "walk",
]
# ir-traversal ends here
