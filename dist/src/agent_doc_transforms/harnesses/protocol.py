# [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/agent-doc-transforms.org::harnesses-protocol][harnesses-protocol]]
"""Runtime-checkable protocol for AI coding harness session adapters."""

from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from pathlib import Path

    from agent_doc_transforms.formats.agy_transcript import TranscriptAssistantMessage


@runtime_checkable
class HarnessAdapter(Protocol):
    """Minimal seam for resolving harness sessions and reading assistant replies."""

    @property
    def harness_name(self) -> str:
        """Canonical lowercase identifier for this harness (for example, 'agy')."""
        ...

    def resolve_session(
        self,
        cwd: Path,
        *,
        cache_dir: Path | None = None,
        session_key: str | None = None,
    ) -> tuple[Path, str | None] | None:
        """Resolve the active transcript path and conversation ID for ``cwd``."""
        ...

    def read_last_message(
        self,
        transcript_path: Path,
        *,
        conversation_id: str | None = None,
    ) -> TranscriptAssistantMessage | None:
        """Read the latest visible assistant message from ``transcript_path``."""
        ...


__all__ = ["HarnessAdapter"]
# harnesses-protocol ends here
