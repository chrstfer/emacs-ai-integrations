# [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/agent-doc-transforms.org::storage-turn-files][storage-turn-files]]
"""Atomic turn Org file I/O (0600) and metadata extraction."""

import os
import re
import secrets
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

_KEYWORD_RE = re.compile(r"^#\+([A-Za-z0-9_]+):[ \t]*(.*)$")
_PROPERTY_RE = re.compile(r"^:([A-Za-z0-9_]+):[ \t]*(.*)$")
_TOP_HEADING_RE = re.compile(r"^\*[ \t]+(.*)$")


@dataclass(frozen=True, slots=True)
class TurnFileMetadata:
    """Metadata extracted from a canonical on-disk Org turn file."""

    file_path: Path
    turn_id: str | None = None
    session_id: str | None = None
    parent_turn_id: str | None = None
    turn_seq: int | None = None
    cwd: str | None = None
    model: str | None = None
    step_index: int | None = None
    status: str | None = None
    created_at: str | None = None
    transcript_path: str | None = None
    input_preview: str = ""


def write_turn_file_atomic(path: Path, content: str) -> None:
    """Atomically write the canonical turn '.org' file with mode 0600."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(
        f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp"
    )
    fd = os.open(
        tmp_path,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL,
        0o600,
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        tmp_path.chmod(0o600)
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def _parse_int(value: str | None) -> int | None:
    if value is None:
        return None
    try:
        return int(value.strip())
    except ValueError:
        return None


def make_input_preview(text: str, *, max_len: int = 160) -> str:
    """Collapse whitespace and truncate input text for index preview."""
    return " ".join(text.split())[:max_len]


def parse_turn_file_metadata(path: Path) -> TurnFileMetadata:
    """Parse turn metadata and `* Input` preview from a canonical Org turn file."""
    text = path.read_text(encoding="utf-8", errors="replace")
    keywords: dict[str, str] = {}
    props: dict[str, str] = {}

    in_properties = False
    seen_properties = False
    in_input = False
    input_lines: list[str] = []

    for raw_line in text.splitlines():
        stripped = raw_line.strip()

        if in_input:
            if _TOP_HEADING_RE.match(raw_line):
                in_input = False
            else:
                input_lines.append(raw_line)
                continue

        kw_match = _KEYWORD_RE.match(raw_line)
        if kw_match:
            keywords[kw_match.group(1).upper()] = kw_match.group(2).strip()
            continue

        if not seen_properties and stripped == ":PROPERTIES:":
            in_properties = True
            seen_properties = True
            continue

        if in_properties:
            if stripped == ":END:":
                in_properties = False
                continue
            prop_match = _PROPERTY_RE.match(stripped)
            if prop_match:
                props[prop_match.group(1).upper()] = prop_match.group(2).strip()
            continue

        heading_match = _TOP_HEADING_RE.match(raw_line)
        if heading_match and heading_match.group(1).strip() == "Input":
            in_input = True

    turn_id = props.get("TURN_ID") or keywords.get("AI_INTEGRATION_TURN_ID") or None
    session_id = (
        props.get("SESSION_ID") or keywords.get("AI_INTEGRATION_SESSION_ID") or None
    )
    parent_turn_id = props.get("PARENT_TURN_ID") or None
    turn_seq = _parse_int(props.get("TURN_SEQ"))
    cwd = keywords.get("AI_INTEGRATION_CWD") or None
    model = props.get("MODEL") or None
    step_index = _parse_int(props.get("STEP_INDEX"))
    status = props.get("STATUS") or None
    created_at = props.get("CREATED_AT") or None
    transcript_path = props.get("TRANSCRIPT_PATH") or None
    input_preview = make_input_preview("\n".join(input_lines))

    return TurnFileMetadata(
        file_path=path,
        turn_id=turn_id,
        session_id=session_id,
        parent_turn_id=parent_turn_id,
        turn_seq=turn_seq,
        cwd=cwd,
        model=model,
        step_index=step_index,
        status=status,
        created_at=created_at,
        transcript_path=transcript_path,
        input_preview=input_preview,
    )
# storage-turn-files ends here
