# [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/agent-doc-transforms.org::pipelines][pipelines]]
"""Composable middleware IR AST engine and Primary Document Templates."""

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal, Protocol, runtime_checkable

from agent_doc_transforms.formats.agy_transcript import (
    TranscriptAssistantMessage,
    assistant_message_to_property_drawer,
    extract_conversation_id_from_path,
)
from agent_doc_transforms.formats.gfm import (
    GfmParseOptions,
    TableElOptions,
    parse_gfm,
    render_document_tables_as_table_el,
)
from agent_doc_transforms.formats.org import (
    OrgEmitStyle,
    emit_org,
    emit_org_block,
)
from agent_doc_transforms.formats.user_input import (
    UserInputOptions,
    parse_user_input_result,
)
from agent_doc_transforms.ir import Document
from agent_doc_transforms.ir.transforms import (
    TransformOptions,
    build_transform_pipeline,
)
from agent_doc_transforms.storage.db import (
    TurnLineage,
    next_turn_lineage,
    upsert_turn_index,
)
from agent_doc_transforms.storage.paths import (
    create_turn_file_path,
    default_turns_db_path,
    generate_turn_id,
    harness_cache_dir,
    sanitize_session_id,
    slugify,
)
from agent_doc_transforms.storage.turn_files import write_turn_file_atomic

if TYPE_CHECKING:
    from pathlib import Path

type DocumentProfileKind = Literal[
    "chat-turn",
    "artifact-org",
    "artifact-md",
    "passthrough",
]
type TableFormatKind = Literal["org", "table.el"]
type Middleware = Callable[[Document, PipelineContext], Document]

_VALID_PROFILES: frozenset[str] = frozenset(
    {"chat-turn", "artifact-org", "artifact-md", "passthrough"}
)
_PASSTHROUGH_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".py",
        ".el",
        ".sh",
        ".bash",
        ".zsh",
        ".json",
        ".jsonl",
        ".toml",
        ".yaml",
        ".yml",
        ".rs",
        ".ts",
        ".tsx",
        ".js",
        ".jsx",
        ".c",
        ".h",
        ".cpp",
        ".go",
        ".sql",
        ".css",
        ".html",
    }
)
_PASSTHROUGH_BASENAMES: frozenset[str] = frozenset(
    {"git-rebase-todo", "Makefile", "Dockerfile"}
)
_ORG_TOPMATTER_PREFIXES: tuple[str, ...] = ("#+title:", "#+property:", "# -*-")
_YAML_FRONTMATTER_RE = re.compile(
    r"^---\r?\n.*?\r?\n---(?:\r?\n|\Z)",
    re.DOTALL,
)


@dataclass(frozen=True, slots=True)
class PipelineContext:
    """Configuration and metadata threaded through middleware stages."""

    target_file: Path | None = None
    cwd: Path | None = None
    harness: str = "agy"
    profile: DocumentProfileKind = "chat-turn"
    heading_level_shift: int = 1
    normalize_heading_levels: bool = True
    min_heading_level: int = 1
    strip_horizontal_rules: bool = True
    replace_emojis: bool = True
    transform_grilling_questions: bool = True
    grilling_preview_max_chars: int = 60
    normalize_description_lists: bool = True
    canonicalize_whitespace: bool = True
    table_format: TableFormatKind = "org"
    max_table_width: int | None = 116
    extract_overflow_table_links: bool = True
    trailing_newline: bool = False
    metadata: Mapping[str, object] = field(default_factory=dict)

    def to_transform_options(self) -> TransformOptions:
        """Build ``TransformOptions`` matching this pipeline context."""
        return TransformOptions(
            normalize_heading_levels=self.normalize_heading_levels,
            heading_level_shift=self.heading_level_shift,
            min_heading_level=self.min_heading_level,
            strip_horizontal_rules=self.strip_horizontal_rules,
            replace_emojis=self.replace_emojis,
            transform_grilling_questions=self.transform_grilling_questions,
            grilling_preview_max_chars=self.grilling_preview_max_chars,
            normalize_description_lists=self.normalize_description_lists,
            canonicalize_whitespace=self.canonicalize_whitespace,
        )


@dataclass(frozen=True, slots=True)
class MiddlewareStage:
    """Named pure IR-to-IR middleware step."""

    name: str
    fn: Middleware


@dataclass(frozen=True, slots=True)
class DocumentPipeline:
    """Ordered sequence of named ``MiddlewareStage`` transformations."""

    name: str
    stages: tuple[MiddlewareStage, ...]

    def run(self, doc: Document, ctx: PipelineContext) -> Document:
        """Execute all middleware stages left-to-right."""
        current = doc
        for stage in self.stages:
            current = stage.fn(current, ctx)
        return current


@runtime_checkable
class Enricher(Protocol):
    """Optional post-transform IR enricher hook (S9)."""

    @property
    def name(self) -> str:
        """Human-readable enricher stage identifier."""
        ...

    def enrich(self, doc: Document, ctx: PipelineContext) -> Document:
        """Return an enriched IR ``Document``."""
        ...


@dataclass(frozen=True, slots=True)
class PreparedProfile:
    """Result of profile classification and staging buffer preparation."""

    profile: DocumentProfileKind
    open_file: Path
    input_line: int
    db_path: Path | None
    lineage: TurnLineage | None


def classify_document_profile(
    target_file: Path,
    content: str,
    *,
    explicit: str = "auto",
) -> DocumentProfileKind:
    """Classify ``target_file`` and ``content`` using 5-rule precedence."""
    if explicit != "auto":
        if explicit not in _VALID_PROFILES:
            msg = f"Invalid document profile: {explicit!r}"
            raise ValueError(msg)
        if explicit == "chat-turn":
            return "chat-turn"
        if explicit == "artifact-org":
            return "artifact-org"
        if explicit == "artifact-md":
            return "artifact-md"
        return "passthrough"

    suffix = target_file.suffix.lower()
    if suffix in _PASSTHROUGH_EXTENSIONS or target_file.name in _PASSTHROUGH_BASENAMES:
        return "passthrough"

    leading = content.lstrip("\ufeff \t\r\n")
    leading_lower = leading.lower()
    if suffix == ".org" or leading_lower.startswith(_ORG_TOPMATTER_PREFIXES):
        return "artifact-org"

    posix_path = target_file.as_posix()
    has_yaml_fm = _YAML_FRONTMATTER_RE.match(content) is not None
    if (
        suffix in {".md", ".markdown"}
        or has_yaml_fm
        or "/brain/" in posix_path
        or "brain" in target_file.parts
    ):
        return "artifact-md"

    return "chat-turn"


def split_yaml_frontmatter(text: str) -> tuple[str, str]:
    """Extract verbatim leading ``---\\n...\\n---\\n`` YAML frontmatter when present."""
    match = _YAML_FRONTMATTER_RE.match(text)
    if match is None:
        return ("", text)
    end = match.end()
    return (text[:end], text[end:])


def _build_ir_stages(
    ctx: PipelineContext,
    *,
    enrichers: Sequence[Enricher] = (),
) -> tuple[MiddlewareStage, ...]:
    stages: list[MiddlewareStage] = []
    for idx, step in enumerate(build_transform_pipeline(ctx.to_transform_options())):

        def _stage_fn(
            doc: Document,
            _ctx: PipelineContext,
            *,
            fn: Callable[[Document], Document] = step,
        ) -> Document:
            return fn(doc)

        stages.append(MiddlewareStage(name=f"ir-transform-{idx}", fn=_stage_fn))

    if ctx.table_format == "table.el":

        def _table_el_stage(doc: Document, stage_ctx: PipelineContext) -> Document:
            opts = TableElOptions(
                max_table_width=stage_ctx.max_table_width,
                extract_overflow_links=stage_ctx.extract_overflow_table_links,
            )
            return render_document_tables_as_table_el(doc, opts)

        stages.append(MiddlewareStage(name="table-el", fn=_table_el_stage))

    for enricher in enrichers:

        def _enrich_stage(
            doc: Document,
            stage_ctx: PipelineContext,
            *,
            enr: Enricher = enricher,
        ) -> Document:
            return enr.enrich(doc, stage_ctx)

        stages.append(MiddlewareStage(name=f"enrich:{enricher.name}", fn=_enrich_stage))

    return tuple(stages)


def markdown_to_org_pipeline(
    text: str,
    ctx: PipelineContext,
    *,
    enrichers: Sequence[Enricher] = (),
) -> str:
    """Convert Markdown ``text`` to Org-mode using composable IR middleware."""
    doc = parse_gfm(
        text,
        GfmParseOptions(
            table_style="org",
            max_table_width=ctx.max_table_width,
            extract_overflow_table_links=ctx.extract_overflow_table_links,
        ),
    )
    pipeline = DocumentPipeline(
        name="markdown-to-org",
        stages=_build_ir_stages(ctx, enrichers=enrichers),
    )
    transformed = pipeline.run(doc, ctx)
    return emit_org(
        transformed,
        OrgEmitStyle(
            table_style=ctx.table_format,
            max_table_width=ctx.max_table_width,
            trailing_newline=ctx.trailing_newline,
        ),
    )


def render_artifact_md(
    content: str,
    ctx: PipelineContext,
    *,
    enrichers: Sequence[Enricher] = (),
) -> str:
    """Render a Markdown artifact keeping YAML frontmatter verbatim at line 1."""
    frontmatter, body = split_yaml_frontmatter(content)
    artifact_ctx = replace(
        ctx,
        profile="artifact-md",
        heading_level_shift=0,
        normalize_heading_levels=False,
        transform_grilling_questions=False,
        trailing_newline=True,
    )
    org_body = markdown_to_org_pipeline(body, artifact_ctx, enrichers=enrichers)
    if frontmatter and not frontmatter.endswith("\n"):
        frontmatter = frontmatter + "\n"
    if not org_body and frontmatter:
        return frontmatter
    return f"{frontmatter}{org_body}"


def render_artifact_org(content: str) -> str:
    """Preserve Org topmatter and body verbatim with zero chat headings injected."""
    return content


def find_input_body_line(rendered_org: str, input_heading: str = "Input") -> int:
    """Return the 1-based line number of the body immediately below ``* Input``."""
    target = f"* {input_heading}"
    lines = rendered_org.splitlines()
    for idx, line in enumerate(lines, start=1):
        if line.rstrip() == target:
            return idx + 1
    return max(1, len(lines))


def _render_user_input_body(draft_text: str) -> str:
    prepared_draft = draft_text.rstrip("\n")
    if not prepared_draft:
        return ""
    parsed = parse_user_input_result(
        prepared_draft,
        UserInputOptions(heading_shift=1),
    )
    if parsed.kind == "org":
        return emit_org(parsed.document).rstrip("\n")
    return prepared_draft


def render_chat_turn(
    *,
    target_file: Path,
    cwd: Path,
    draft_text: str,
    message: TranscriptAssistantMessage | None,
    lineage: TurnLineage | None = None,
    transcript_path: Path | None = None,
    harness: str = "agy",
    table_format: TableFormatKind = "table.el",
    max_table_width: int | None = 116,
    enrichers: Sequence[Enricher] = (),
) -> str:
    """Render the canonical ``chat-turn`` Org-mode staging buffer."""
    effective_lineage = lineage or TurnLineage(
        turn_id=generate_turn_id(),
        session_id=sanitize_session_id(
            message.conversation_id if message is not None else None
        ),
        parent_turn_id=None,
        turn_seq=1,
    )
    drawer = assistant_message_to_property_drawer(
        message,
        turn_id=effective_lineage.turn_id,
        session_id=effective_lineage.session_id,
        parent_turn_id=effective_lineage.parent_turn_id,
        turn_seq=effective_lineage.turn_seq,
        transcript_path=str(transcript_path) if transcript_path is not None else None,
    )

    parts: list[str] = [
        "# -*- coding: utf-8; -*-",
        "#+TITLE: Antigravity Input",
        "#+STARTUP: show2levels hidedrawers",
        "#+AI_INTEGRATION_PROFILE: chat-turn",
        f"#+AI_INTEGRATION_TARGET: {target_file}",
        f"#+AI_INTEGRATION_CWD: {cwd}",
        f"#+AI_INTEGRATION_TURN_ID: {effective_lineage.turn_id}",
        f"#+AI_INTEGRATION_SESSION_ID: {effective_lineage.session_id}",
        "",
        "* Last Agent Message",
        emit_org_block(drawer),
    ]

    has_nested_subheadings = False
    if message is not None:
        msg_ctx = PipelineContext(
            target_file=target_file,
            cwd=cwd,
            harness=harness,
            profile="chat-turn",
            heading_level_shift=1,
            normalize_heading_levels=True,
            strip_horizontal_rules=True,
            transform_grilling_questions=True,
            normalize_description_lists=True,
            table_format=table_format,
            max_table_width=max_table_width,
        )
        converted = markdown_to_org_pipeline(
            message.content,
            msg_ctx,
            enrichers=enrichers,
        ).rstrip()
        if converted:
            parts.append(converted)
            has_nested_subheadings = any(
                line.startswith("**") for line in converted.splitlines()
            )
    else:
        parts.append("(No previous assistant message found for this session.)")

    if has_nested_subheadings:
        parts.extend(["", ""])
    else:
        parts.append("")

    parts.append("* Input")
    parts.append(_render_user_input_body(draft_text))
    return "\n".join(parts) + "\n"


def _artifact_staging_path(
    target_file: Path,
    *,
    cache_dir: Path | None,
    harness: str,
) -> Path:
    slug = slugify(target_file.stem, fallback="artifact", max_len=64)
    return harness_cache_dir(cache_dir, harness=harness) / "artifacts" / f"{slug}.org"


def prepare_staging_for_profile(
    *,
    target_file: Path,
    cwd: Path,
    draft_text: str,
    message: TranscriptAssistantMessage | None = None,
    conversation_id: str | None = None,
    transcript_path: Path | None = None,
    output_file: Path | None = None,
    cache_dir: Path | None = None,
    harness: str = "agy",
    explicit_profile: str = "auto",
    table_format: TableFormatKind = "table.el",
    max_table_width: int | None = 116,
    timestamp: datetime | None = None,
    enrichers: Sequence[Enricher] = (),
) -> PreparedProfile:
    """Classify target profile and prepare the appropriate staging file."""
    profile = classify_document_profile(
        target_file,
        draft_text,
        explicit=explicit_profile,
    )

    if profile == "passthrough":
        return PreparedProfile(
            profile="passthrough",
            open_file=target_file,
            input_line=0,
            db_path=None,
            lineage=None,
        )

    if profile == "artifact-org":
        staged_path = (
            output_file.resolve()
            if output_file is not None
            else _artifact_staging_path(
                target_file, cache_dir=cache_dir, harness=harness
            )
        )
        write_turn_file_atomic(staged_path, render_artifact_org(draft_text))
        return PreparedProfile(
            profile="artifact-org",
            open_file=staged_path,
            input_line=1,
            db_path=None,
            lineage=None,
        )

    if profile == "artifact-md":
        staged_path = (
            output_file.resolve()
            if output_file is not None
            else _artifact_staging_path(
                target_file, cache_dir=cache_dir, harness=harness
            )
        )
        ctx = PipelineContext(
            target_file=target_file,
            cwd=cwd,
            harness=harness,
            profile="artifact-md",
            table_format=table_format,
            max_table_width=max_table_width,
        )
        rendered_md = render_artifact_md(draft_text, ctx, enrichers=enrichers)
        write_turn_file_atomic(staged_path, rendered_md)
        frontmatter, _ = split_yaml_frontmatter(draft_text)
        body_start_line = len(frontmatter.splitlines()) + 1 if frontmatter else 1
        return PreparedProfile(
            profile="artifact-md",
            open_file=staged_path,
            input_line=body_start_line,
            db_path=None,
            lineage=None,
        )

    now = timestamp or datetime.now(UTC)
    resolved_cwd = cwd.resolve()
    raw_session = (
        conversation_id
        or (message.conversation_id if message is not None else None)
        or (
            extract_conversation_id_from_path(transcript_path.as_posix())
            if transcript_path is not None
            else None
        )
    )
    session_id = sanitize_session_id(raw_session)
    db_path = default_turns_db_path(cache_dir)
    lineage = next_turn_lineage(db_path, session_id, timestamp=now)

    if output_file is not None:
        turn_path = output_file.resolve()
    else:
        turn_path = create_turn_file_path(
            resolved_cwd,
            session_id=lineage.session_id,
            turn_id=lineage.turn_id,
            cache_dir=cache_dir,
            harness=harness,
            timestamp=now,
        )

    rendered = render_chat_turn(
        target_file=target_file,
        cwd=resolved_cwd,
        draft_text=draft_text,
        message=message,
        lineage=lineage,
        transcript_path=transcript_path,
        harness=harness,
        table_format=table_format,
        max_table_width=max_table_width,
        enrichers=enrichers,
    )
    write_turn_file_atomic(turn_path, rendered)
    upsert_turn_index(
        db_path,
        lineage=lineage,
        harness=harness,
        project=resolved_cwd.name or "workspace",
        cwd=resolved_cwd,
        file_path=turn_path,
        status="open",
        model=message.model if message is not None else None,
        step_index=message.step_index if message is not None else None,
        transcript_path=transcript_path,
        draft_text=draft_text,
        timestamp=now,
    )
    return PreparedProfile(
        profile="chat-turn",
        open_file=turn_path,
        input_line=find_input_body_line(rendered),
        db_path=db_path,
        lineage=lineage,
    )


__all__ = [
    "DocumentPipeline",
    "DocumentProfileKind",
    "Enricher",
    "Middleware",
    "MiddlewareStage",
    "PipelineContext",
    "PreparedProfile",
    "TableFormatKind",
    "classify_document_profile",
    "find_input_body_line",
    "markdown_to_org_pipeline",
    "prepare_staging_for_profile",
    "render_artifact_md",
    "render_artifact_org",
    "render_chat_turn",
    "split_yaml_frontmatter",
]
# pipelines ends here
