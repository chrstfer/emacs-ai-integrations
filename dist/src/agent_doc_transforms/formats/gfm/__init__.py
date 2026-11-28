# [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/agent-doc-transforms.org::gfm-init][gfm-init]]
"""GitHub Flavored Markdown parser and table.el layout vertical slice."""

from agent_doc_transforms.formats.gfm.parse import parse_gfm, parse_gfm_inline
from agent_doc_transforms.formats.gfm.schema import (
    GfmParseOptions,
    TableElOptions,
    TableElRenderResult,
)
from agent_doc_transforms.formats.gfm.table_el import (
    allocate_table_el_widths,
    render_document_tables_as_table_el,
    render_table_el,
    wrap_table_el_cell,
)

__all__ = [
    "GfmParseOptions",
    "TableElOptions",
    "TableElRenderResult",
    "allocate_table_el_widths",
    "parse_gfm",
    "parse_gfm_inline",
    "render_document_tables_as_table_el",
    "render_table_el",
    "wrap_table_el_cell",
]
# gfm-init ends here
