# [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/agent-doc-transforms.org::user-input-schema][user-input-schema]]
"""Schema types and options for fault-tolerant user-draft parsing."""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from agent_doc_transforms.ir import Document

type UserInputKind = Literal["plain", "org"]
type VerbatimBlockKind = Literal["src", "example", "verbatim"]


@dataclass(frozen=True, slots=True)
class UserInputOptions:
    """Configuration options for parsing and shifting user draft input."""

    heading_shift: int = 0
    min_level: int = 1
    detect_org_headings: bool = True
    preserve_verbatim: bool = True
    strip_outer_whitespace: bool = False

    def __post_init__(self) -> None:
        if self.min_level < 1:
            msg = f"min_level must be >= 1, got {self.min_level}"
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class ParsedUserInput:
    """Result of parsing a user draft including classification and block counts."""

    kind: UserInputKind
    document: Document
    heading_count: int = 0
    verbatim_block_count: int = 0
    has_unclosed_blocks: bool = False


__all__ = [
    "ParsedUserInput",
    "UserInputKind",
    "UserInputOptions",
    "VerbatimBlockKind",
]
# user-input-schema ends here
