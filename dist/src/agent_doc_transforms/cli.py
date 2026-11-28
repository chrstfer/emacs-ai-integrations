# [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/agent-doc-transforms.org::cli][cli]]
"""CLI entry points for agent_doc_transforms."""

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Literal

try:
    import argcomplete  # type: ignore[import-not-found]
except ImportError:
    argcomplete = None


def _read_stdin_json() -> dict[str, Any] | None:
    raw = sys.stdin.read().strip()
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _normalize_max_width(value: int) -> int | None:
    if value == 0:
        return None
    if value < 0:
        msg = f"max-table-width must be >= 0, got {value}"
        raise ValueError(msg)
    return value


def _parse_table_format(raw: str) -> Literal["org", "table.el"]:
    if raw == "table.el":
        return "table.el"
    return "org"


def _cmd_prepare_staging(args: argparse.Namespace) -> int:
    from agent_doc_transforms.formats.agy_transcript import (
        extract_conversation_id_from_path,
    )
    from agent_doc_transforms.harnesses import AgyHarnessAdapter
    from agent_doc_transforms.pipelines import prepare_staging_for_profile

    target_file = Path(args.target).resolve()
    cwd = Path(args.cwd).resolve() if args.cwd else Path.cwd().resolve()
    cache_dir = Path(args.cache_dir).expanduser() if args.cache_dir else None
    brain_dir = Path(args.brain_dir).expanduser() if args.brain_dir else None
    max_width = _normalize_max_width(int(args.max_table_width))
    table_format = _parse_table_format(str(args.table_format))

    draft_text = ""
    if target_file.is_file():
        draft_text = target_file.read_text(encoding="utf-8", errors="replace")

    adapter = AgyHarnessAdapter()
    message = None
    conv_id: str | None = None
    transcript_path: Path | None = None
    if args.transcript:
        transcript_path = Path(args.transcript).expanduser()
        message = adapter.read_last_message(transcript_path)
        conv_id = (
            message.conversation_id
            if message is not None
            else extract_conversation_id_from_path(transcript_path.as_posix())
        )
    else:
        resolved = adapter.resolve_session(
            cwd,
            cache_dir=cache_dir,
            brain_dir=brain_dir,
            session_key=args.session_key,
        )
        if resolved is not None:
            transcript_path, conv_id = resolved
            message = adapter.read_last_message(
                transcript_path,
                conversation_id=conv_id,
            )

    prepared = prepare_staging_for_profile(
        target_file=target_file,
        cwd=cwd,
        draft_text=draft_text,
        message=message,
        conversation_id=conv_id,
        transcript_path=transcript_path,
        output_file=Path(args.output) if args.output else None,
        cache_dir=cache_dir,
        harness=adapter.harness_name,
        explicit_profile=str(args.profile),
        table_format=table_format,
        max_table_width=max_width,
    )
    if args.print_profile_meta:
        sys.stdout.write(
            f"{prepared.profile}\t{prepared.open_file}\t{prepared.input_line}\n"
        )
    elif args.print_edit_meta:
        sys.stdout.write(f"{prepared.open_file}\t{prepared.input_line}\n")
    elif args.print_input_line:
        sys.stdout.write(f"{prepared.input_line}\n")
    return 0


def _cmd_convert_md(args: argparse.Namespace) -> int:
    from agent_doc_transforms.pipelines import (
        PipelineContext,
        markdown_to_org_pipeline,
    )

    if args.file:
        source = Path(args.file).read_text(encoding="utf-8")
    else:
        source = sys.stdin.read()
    max_width = _normalize_max_width(int(args.max_table_width))
    table_format = _parse_table_format(str(args.table_format))
    ctx = PipelineContext(
        heading_level_shift=int(args.shift),
        table_format=table_format,
        max_table_width=max_width,
    )
    sys.stdout.write(markdown_to_org_pipeline(source, ctx) + "\n")
    return 0


def _cmd_cache_hook(args: argparse.Namespace) -> int:
    from agent_doc_transforms.storage.cache import update_cache_from_payload

    cache_dir = Path(args.cache_dir).expanduser() if args.cache_dir else None
    payload = _read_stdin_json()
    if payload is not None:
        update_cache_from_payload(
            payload,
            cache_dir=cache_dir,
            harness=str(args.harness),
            source="hook",
            session_key=args.session_key,
        )
    sys.stdout.write("{}\n")
    return 0


def _cmd_cache_statusline(args: argparse.Namespace) -> int:
    from agent_doc_transforms.storage.cache import update_cache_from_payload

    cache_dir = Path(args.cache_dir).expanduser() if args.cache_dir else None
    payload = _read_stdin_json()
    if payload is not None:
        update_cache_from_payload(
            payload,
            cache_dir=cache_dir,
            harness=str(args.harness),
            source="statusline",
            session_key=args.session_key,
        )
    return 0


def _cmd_rebuild_index(args: argparse.Namespace) -> int:
    from agent_doc_transforms.storage.db import rebuild_index_from_disk

    cache_dir = Path(args.cache_dir).expanduser() if args.cache_dir else None
    count = rebuild_index_from_disk(
        cache_dir=cache_dir,
        harness=args.harness,
    )
    sys.stdout.write(f"{count}\n")
    return 0


def _cmd_brain_list(args: argparse.Namespace) -> int:
    from agent_doc_transforms.harnesses.agy_brain import (
        format_conversation_list_org,
        list_conversations,
        to_dict,
    )

    brain_dir = Path(args.brain_dir).expanduser() if args.brain_dir else None
    cache_dir = Path(args.cache_dir).expanduser() if args.cache_dir else None
    summaries = list_conversations(
        brain_dir=brain_dir,
        cache_dir=cache_dir,
        limit=args.limit,
        include_subagents=bool(args.include_subagents),
    )
    if args.format == "org":
        sys.stdout.write(format_conversation_list_org(summaries))
    else:
        sys.stdout.write(
            json.dumps([to_dict(s) for s in summaries], indent=2, ensure_ascii=False)
            + "\n"
        )
    return 0


def _cmd_brain_show(args: argparse.Namespace) -> int:
    from agent_doc_transforms.harnesses.agy_brain import (
        format_conversation_detail_org,
        load_conversation_detail,
        to_dict,
    )

    brain_dir = Path(args.brain_dir).expanduser() if args.brain_dir else None
    cache_dir = Path(args.cache_dir).expanduser() if args.cache_dir else None
    detail = load_conversation_detail(
        str(args.conversation_id),
        brain_dir=brain_dir,
        cache_dir=cache_dir,
    )
    if detail is None:
        sys.stderr.write(f"Conversation not found: {args.conversation_id}\n")
        return 1
    include_traces = bool(args.include_traces)
    if args.format == "org":
        sys.stdout.write(
            format_conversation_detail_org(detail, include_traces=include_traces)
        )
    else:
        payload = to_dict(detail)
        if not include_traces and isinstance(payload, dict):
            for turn in payload.get("turns", []):
                if isinstance(turn, dict):
                    turn.pop("trace", None)
        sys.stdout.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    return 0


def _cmd_brain_tree(args: argparse.Namespace) -> int:
    from agent_doc_transforms.harnesses.agy_brain import (
        build_subagent_tree,
        format_subagent_tree_org,
        to_dict,
    )

    brain_dir = Path(args.brain_dir).expanduser() if args.brain_dir else None
    cache_dir = Path(args.cache_dir).expanduser() if args.cache_dir else None
    tree = build_subagent_tree(
        args.conversation_id,
        brain_dir=brain_dir,
        cache_dir=cache_dir,
    )
    if args.format == "org":
        sys.stdout.write(format_subagent_tree_org(tree))
    else:
        sys.stdout.write(
            json.dumps([to_dict(node) for node in tree], indent=2, ensure_ascii=False)
            + "\n"
        )
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Create the top-level argument parser for ``agent_doc_transforms``."""
    parser = argparse.ArgumentParser(
        prog="agent-doc-transforms",
        description="Document transformation and staging CLI for Emacs AI tools.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    prep = sub.add_parser(
        "prepare-staging",
        help="Classify target and prepare an Org-mode staging buffer.",
    )
    prep.add_argument(
        "--target", required=True, help="Path to target file or temp prompt."
    )
    prep.add_argument(
        "--output",
        help="Optional explicit output path override.",
    )
    prep.add_argument("--cwd", help="Working directory of the harness session.")
    prep.add_argument("--transcript", help="Explicit transcript JSONL path override.")
    prep.add_argument(
        "--cache-dir",
        help="Override unified AI integration cache root directory.",
    )
    prep.add_argument("--brain-dir", help="Override agy brain directory.")
    prep.add_argument("--session-key", help="Explicit terminal/pane session key.")
    prep.add_argument(
        "--profile",
        choices=["auto", "chat-turn", "artifact-org", "artifact-md", "passthrough"],
        default="auto",
        help="Document profile override (default: auto).",
    )
    prep.add_argument(
        "--table-format",
        choices=["org", "table.el"],
        default="table.el",
        help="Table rendering format for chat turns (default: table.el).",
    )
    prep.add_argument(
        "--max-table-width",
        type=int,
        default=116,
        help="Maximum table.el grid width; 0 disables wrapping (default: 116).",
    )
    prep.add_argument(
        "--print-input-line",
        action="store_true",
        help="Print the 1-based input line number to stdout.",
    )
    prep.add_argument(
        "--print-edit-meta",
        action="store_true",
        help="Print `<open_file>\\t<input_line>` to stdout.",
    )
    prep.add_argument(
        "--print-profile-meta",
        action="store_true",
        help="Print `<profile>\\t<open_file>\\t<input_line>` to stdout.",
    )
    prep.set_defaults(func=_cmd_prepare_staging)

    conv = sub.add_parser(
        "convert-md",
        help="Convert Markdown from a file or stdin into Org-mode on stdout.",
    )
    conv.add_argument("file", nargs="?", help="Optional Markdown file path.")
    conv.add_argument(
        "--shift",
        type=int,
        default=1,
        help="Heading level shift applied to Markdown headings (default: 1).",
    )
    conv.add_argument(
        "--table-format",
        choices=["org", "table.el"],
        default="org",
        help="Table rendering format (default: org).",
    )
    conv.add_argument(
        "--max-table-width",
        type=int,
        default=116,
        help="Maximum table.el grid width; 0 disables wrapping (default: 116).",
    )
    conv.set_defaults(func=_cmd_convert_md)

    hook = sub.add_parser(
        "cache-hook",
        help="Update transcript cache from a hook JSON payload on stdin.",
    )
    hook.add_argument(
        "--cache-dir",
        help="Override unified AI integration cache root directory.",
    )
    hook.add_argument("--session-key", help="Explicit terminal/pane session key.")
    hook.add_argument("--harness", default="agy", help="Harness name (default: agy).")
    hook.set_defaults(func=_cmd_cache_hook)

    status = sub.add_parser(
        "cache-statusline",
        help="Update transcript cache from a statusLine JSON payload on stdin.",
    )
    status.add_argument(
        "--cache-dir",
        help="Override unified AI integration cache root directory.",
    )
    status.add_argument("--session-key", help="Explicit terminal/pane session key.")
    status.add_argument("--harness", default="agy", help="Harness name (default: agy).")
    status.set_defaults(func=_cmd_cache_statusline)

    rebuild = sub.add_parser(
        "rebuild-index",
        help="Rebuild turns.sqlite3 from turn Org files on disk.",
    )
    rebuild.add_argument(
        "--cache-dir",
        help="Override unified AI integration cache root directory.",
    )
    rebuild.add_argument(
        "--harness",
        default=None,
        help="Optional harness name filter.",
    )
    rebuild.set_defaults(func=_cmd_rebuild_index)

    brain = sub.add_parser(
        "brain",
        help="Explore Antigravity brain conversations, Turn Traces, and subagents.",
    )
    brain_sub = brain.add_subparsers(dest="brain_command", required=True)

    brain_list = brain_sub.add_parser(
        "list",
        help="List discovered conversations.",
    )
    brain_list.add_argument(
        "--format",
        choices=["json", "org"],
        default="json",
        help="Output format (default: json).",
    )
    brain_list.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Maximum number of conversations to list.",
    )
    brain_list.add_argument(
        "--include-subagents",
        action="store_true",
        help="Include subagent conversations in the listing.",
    )
    brain_list.add_argument("--brain-dir", help="Override agy brain directory.")
    brain_list.add_argument(
        "--cache-dir",
        help="Override unified AI integration cache root directory.",
    )
    brain_list.set_defaults(func=_cmd_brain_list)

    brain_show = brain_sub.add_parser(
        "show",
        help="Show a single conversation with joined sent responses.",
    )
    brain_show.add_argument("conversation_id", help="Conversation ID to inspect.")
    brain_show.add_argument(
        "--format",
        choices=["json", "org"],
        default="json",
        help="Output format (default: json).",
    )
    brain_show.add_argument(
        "--include-traces",
        action="store_true",
        help="Include inter-turn thinking, tool_calls, and MCP Turn Traces.",
    )
    brain_show.add_argument("--brain-dir", help="Override agy brain directory.")
    brain_show.add_argument(
        "--cache-dir",
        help="Override unified AI integration cache root directory.",
    )
    brain_show.set_defaults(func=_cmd_brain_show)

    brain_tree = brain_sub.add_parser(
        "tree",
        help="Show parent/subagent hierarchy trees.",
    )
    brain_tree.add_argument(
        "conversation_id",
        nargs="?",
        default=None,
        help="Optional root conversation ID.",
    )
    brain_tree.add_argument(
        "--format",
        choices=["json", "org"],
        default="json",
        help="Output format (default: json).",
    )
    brain_tree.add_argument("--brain-dir", help="Override agy brain directory.")
    brain_tree.add_argument(
        "--cache-dir",
        help="Override unified AI integration cache root directory.",
    )
    brain_tree.set_defaults(func=_cmd_brain_tree)

    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    for stream in (sys.stdin, sys.stdout):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")

    parser = build_parser()
    if argcomplete is not None:
        argcomplete.autocomplete(parser)
    args = parser.parse_args(argv)
    handler = args.func
    return int(handler(args))


__all__ = ["build_parser", "main"]
# cli ends here
