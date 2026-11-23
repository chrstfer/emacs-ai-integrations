# [[file:../../../agent-doc-transforms.org::*=cli=][=cli=:1]]
"""CLI entry points for agent-org-documents Python helpers."""

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from agent_org_documents.markdown_to_org import ConvertOptions, markdown_to_org
from agent_org_documents.staging import (
    create_edit_file_path,
    find_input_body_line,
    render_staging_org,
)
from agent_org_documents.transcript import (
    extract_last_assistant_message,
    resolve_transcript_path,
    update_cache_from_payload,
)


def _read_stdin_json() -> dict[str, Any] | None:
    raw = sys.stdin.read().strip()
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _cmd_prepare_staging(args: argparse.Namespace) -> int:
    target_file = Path(args.target).resolve()
    cwd = Path(args.cwd).resolve() if args.cwd else Path.cwd().resolve()
    cache_dir = Path(args.cache_dir).expanduser() if args.cache_dir else None
    brain_dir = Path(args.brain_dir).expanduser() if args.brain_dir else None

    draft_text = ""
    if target_file.is_file():
        draft_text = target_file.read_text(encoding="utf-8", errors="replace")

    message = None
    conv_id: str | None = None
    if args.transcript:
        message = extract_last_assistant_message(Path(args.transcript).expanduser())
        conv_id = message.conversation_id if message else None
    else:
        resolved = resolve_transcript_path(
            cwd,
            cache_dir=cache_dir,
            brain_dir=brain_dir,
            session_key=args.session_key,
        )
        if resolved is not None:
            tpath, conv_id = resolved
            message = extract_last_assistant_message(tpath, conversation_id=conv_id)

    if args.output:
        output_file = Path(args.output).resolve()
    else:
        output_file = create_edit_file_path(
            cwd, conversation_id=conv_id, cache_dir=cache_dir
        )

    rendered = render_staging_org(
        target_file=target_file,
        cwd=cwd,
        draft_text=draft_text,
        message=message,
    )
    output_file.parent.mkdir(parents=True, exist_ok=True)
    output_file.write_text(rendered, encoding="utf-8")
    output_file.chmod(0o600)
    input_line = find_input_body_line(rendered)
    if args.print_edit_meta:
        sys.stdout.write(f"{output_file}\t{input_line}\n")
    elif args.print_input_line:
        sys.stdout.write(f"{input_line}\n")
    return 0


def _cmd_cache_hook(args: argparse.Namespace) -> int:
    cache_dir = Path(args.cache_dir).expanduser() if args.cache_dir else None
    payload = _read_stdin_json()
    if payload is not None:
        update_cache_from_payload(
            payload,
            cache_dir=cache_dir,
            source="hook",
            session_key=args.session_key,
        )
    sys.stdout.write("{}\n")
    return 0


def _cmd_cache_statusline(args: argparse.Namespace) -> int:
    cache_dir = Path(args.cache_dir).expanduser() if args.cache_dir else None
    payload = _read_stdin_json()
    if payload is not None:
        update_cache_from_payload(
            payload,
            cache_dir=cache_dir,
            source="statusline",
            session_key=args.session_key,
        )
    return 0


def _cmd_convert_md(args: argparse.Namespace) -> int:
    if args.file:
        source = Path(args.file).read_text(encoding="utf-8")
    else:
        source = sys.stdin.read()
    opts = ConvertOptions(heading_level_shift=args.shift)
    sys.stdout.write(markdown_to_org(source, opts) + "\n")
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Create the top-level argument parser."""
    parser = argparse.ArgumentParser(
        prog="agent-org-documents",
        description="Helpers for Antigravity CLI Emacs external editor integration.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    prep = sub.add_parser(
        "prepare-staging",
        help="Build the Org-mode staging buffer from agy's temp file and transcript.",
    )
    prep.add_argument(
        "--target", required=True, help="Path to agy temporary .txt file."
    )
    prep.add_argument(
        "--output",
        help="Optional explicit output staging .org path (defaults to cache edits/).",
    )
    prep.add_argument("--cwd", help="Working directory of the agy session.")
    prep.add_argument("--transcript", help="Explicit transcript JSONL path override.")
    prep.add_argument("--cache-dir", help="Override transcript cache directory.")
    prep.add_argument("--brain-dir", help="Override agy brain directory.")
    prep.add_argument("--session-key", help="Explicit terminal/pane session key.")
    prep.add_argument(
        "--print-input-line",
        action="store_true",
        help="Print the 1-based line number of the `* Input` body to stdout.",
    )
    prep.add_argument(
        "--print-edit-meta",
        action="store_true",
        help="Print `<edit_path>\\t<input_line>` to stdout.",
    )
    prep.set_defaults(func=_cmd_prepare_staging)

    hook = sub.add_parser(
        "cache-hook",
        help="Update transcript cache from an agy hook JSON payload on stdin.",
    )
    hook.add_argument("--cache-dir", help="Override transcript cache directory.")
    hook.add_argument("--session-key", help="Explicit terminal/pane session key.")
    hook.set_defaults(func=_cmd_cache_hook)

    status = sub.add_parser(
        "cache-statusline",
        help="Update transcript cache from an agy statusLine JSON payload on stdin.",
    )
    status.add_argument("--cache-dir", help="Override transcript cache directory.")
    status.add_argument("--session-key", help="Explicit terminal/pane session key.")
    status.set_defaults(func=_cmd_cache_statusline)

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
    conv.set_defaults(func=_cmd_convert_md)

    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    for stream in (sys.stdin, sys.stdout):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")
    parser = build_parser()
    args = parser.parse_args(argv)
    handler = args.func
    return int(handler(args))


if __name__ == "__main__":
    raise SystemExit(main())
# =cli=:1 ends here
