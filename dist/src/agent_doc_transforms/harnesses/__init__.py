# [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/agent-doc-transforms.org::harnesses-init][harnesses-init]]
"""Harness adapters for AI CLI session discovery and transcript reading."""

from agent_doc_transforms.harnesses.agy import (
    AgyHarnessAdapter,
    default_brain_dir,
    prefer_full_transcript,
)
from agent_doc_transforms.harnesses.agy_brain import (
    ConversationDetail,
    ConversationSummary,
    ConversationTurn,
    McpCallTrace,
    SubagentNode,
    ToolCallTrace,
    TurnTrace,
    build_subagent_tree,
    format_conversation_detail_org,
    format_conversation_list_org,
    format_subagent_tree_org,
    list_conversations,
    load_conversation_detail,
    to_dict,
)
from agent_doc_transforms.harnesses.protocol import HarnessAdapter

__all__ = [
    "AgyHarnessAdapter",
    "ConversationDetail",
    "ConversationSummary",
    "ConversationTurn",
    "HarnessAdapter",
    "McpCallTrace",
    "SubagentNode",
    "ToolCallTrace",
    "TurnTrace",
    "build_subagent_tree",
    "default_brain_dir",
    "format_conversation_detail_org",
    "format_conversation_list_org",
    "format_subagent_tree_org",
    "list_conversations",
    "load_conversation_detail",
    "prefer_full_transcript",
    "to_dict",
]
# harnesses-init ends here
