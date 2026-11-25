"""Tests for composable pipelines, DocumentProfile, CLI, and _agents contract."""

import importlib.resources
import io
import json
import runpy
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from agent_doc_transforms.cli import main
from agent_doc_transforms.formats.agy_transcript import TranscriptAssistantMessage
from agent_doc_transforms.ir import Document, Paragraph, Text
from agent_doc_transforms.pipelines import (
    DocumentPipeline,
    Enricher,
    MiddlewareStage,
    PipelineContext,
    classify_document_profile,
    find_input_body_line,
    markdown_to_org_pipeline,
    prepare_staging_for_profile,
    render_artifact_md,
    render_artifact_org,
    render_chat_turn,
    split_yaml_frontmatter,
)
from agent_doc_transforms.storage import TurnLineage, open_turns_db


class _TagEnricher:
    """Test Enricher verifying S9 optional hook."""

    @property
    def name(self) -> str:
        return "tag-enricher"

    def enrich(self, doc: Document, ctx: PipelineContext) -> Document:
        del ctx
        return Document(
            children=(*doc.children, Paragraph(children=(Text("ENRICHED"),))),
            keywords=doc.keywords,
            properties=doc.properties,
            footnotes=doc.footnotes,
        )


def test_pipeline_middleware_and_enricher_hook() -> None:
    enricher = _TagEnricher()
    assert isinstance(enricher, Enricher)

    def _append_stage(doc: Document, ctx: PipelineContext) -> Document:
        del ctx
        return Document(children=(*doc.children, Paragraph(children=(Text("STAGE"),))))

    pipeline = DocumentPipeline(
        name="custom",
        stages=(MiddlewareStage(name="append", fn=_append_stage),),
    )
    res = pipeline.run(Document(), PipelineContext())
    assert len(res.children) == 1

    out = markdown_to_org_pipeline(
        "Hello",
        PipelineContext(),
        enrichers=(enricher,),
    )
    assert "Hello" in out
    assert "ENRICHED" in out


def test_classify_document_profile_precedence() -> None:
    # 1. Explicit override wins over everything
    assert (
        classify_document_profile(Path("script.py"), "x = 1", explicit="chat-turn")
        == "chat-turn"
    )
    with pytest.raises(ValueError, match="Invalid document profile"):
        classify_document_profile(Path("a.txt"), "", explicit="unknown")

    # 2. Passthrough extensions and special basenames
    for name in (
        "app.py",
        "init.el",
        "run.sh",
        "cfg.toml",
        "data.json",
        "git-rebase-todo",
        "Makefile",
        "Dockerfile",
    ):
        assert classify_document_profile(Path(name), "#+TITLE: Ignore") == "passthrough"

    # 3. Org suffix or Org topmatter
    assert classify_document_profile(Path("notes.org"), "plain") == "artifact-org"
    assert (
        classify_document_profile(Path("/tmp/brain/x/plan.org"), "---\na: 1\n---\n")
        == "artifact-org"
    )
    assert classify_document_profile(Path("draft.txt"), "#+TITLE: My Doc\n") == (
        "artifact-org"
    )
    assert classify_document_profile(Path("draft.txt"), "# -*- mode: org -*-\n") == (
        "artifact-org"
    )

    # 4. Markdown suffix, YAML frontmatter, or /brain/ path
    assert classify_document_profile(Path("README.md"), "# Hi") == "artifact-md"
    assert classify_document_profile(Path("spec.markdown"), "Text") == "artifact-md"
    assert (
        classify_document_profile(Path("draft.txt"), "---\ntitle: X\n---\n# Hi")
        == "artifact-md"
    )
    assert (
        classify_document_profile(Path("/tmp/brain/conv-1/task.txt"), "Do thing")
        == "artifact-md"
    )

    # 5. Default fallback -> chat-turn
    assert classify_document_profile(Path("/tmp/agy-prompt.txt"), "Fix bug") == (
        "chat-turn"
    )


def test_split_yaml_frontmatter() -> None:
    text = "---\ntitle: Plan\nstatus: draft\n---\n# Section\nBody"
    fm, body = split_yaml_frontmatter(text)
    assert fm == "---\ntitle: Plan\nstatus: draft\n---\n"
    assert body == "# Section\nBody"

    assert split_yaml_frontmatter("# No FM\nBody") == ("", "# No FM\nBody")


def test_render_artifact_md_preserves_frontmatter_and_headings() -> None:
    src = (
        "---\n"
        "title: Artifact\n"
        "---\n"
        "# Top Heading\n\n"
        "Q1: Should this stay a paragraph?\n\n"
        "## Child\n"
    )
    rendered = render_artifact_md(src, PipelineContext())
    assert rendered.startswith("---\ntitle: Artifact\n---\n* Top Heading\n")
    assert "** Child" in rendered
    assert "* Last Agent Message" not in rendered
    assert "* Input" not in rendered
    assert "** Q1:" not in rendered


def test_render_artifact_org_preserves_verbatim() -> None:
    src = "#+TITLE: Spec\n\n* Section\nBody text.\n"
    assert render_artifact_org(src) == src


def test_render_chat_turn_with_table_el_grilling_and_user_input(
    tmp_path: Path,
) -> None:
    msg = TranscriptAssistantMessage(
        content=(
            "### Summary\n\n"
            "- **Status**: Ready with `code`.\n\n"
            "Q1: Pick an option\n"
            "-> Recommended: Option A\n\n"
            "| Column A | Column B |\n"
            "| --- | --- |\n"
            "| [Link](https://example.com/very/long/path/for/footnote) | Value |\n"
        ),
        conversation_id="conv-77",
        step_index=9,
        model="gemini-test",
    )
    lineage = TurnLineage(
        turn_id="20261124-010203-abcdef",
        session_id="conv-77",
        parent_turn_id=None,
        turn_seq=1,
    )
    rendered = render_chat_turn(
        target_file=tmp_path / "prompt.txt",
        cwd=tmp_path / "proj",
        draft_text="* User Heading\n#+begin_src org\n* Literal\n#+end_src",
        message=msg,
        lineage=lineage,
        transcript_path=tmp_path / "transcript_full.jsonl",
        table_format="table.el",
        max_table_width=40,
    )

    assert "#+AI_INTEGRATION_PROFILE: chat-turn" in rendered
    assert "* Last Agent Message\n:PROPERTIES:" in rendered
    assert ":TURN_ID: 20261124-010203-abcdef" in rendered
    assert ":SESSION_ID: conv-77" in rendered
    assert "** Summary" in rendered
    assert "- Status :: Ready with =code=." in rendered
    assert "[fn:tbl-1]" in rendered
    assert "+--" in rendered
    assert (
        "* Input\n** User Heading\n#+begin_src org\n,* Literal\n#+end_src" in rendered
    )

    line_no = find_input_body_line(rendered)
    assert rendered.splitlines()[line_no - 1] == "** User Heading"


def test_prepare_staging_for_profile_all_four_profiles(tmp_path: Path) -> None:
    cache_dir = tmp_path / "cache"
    cwd = tmp_path / "repo"
    cwd.mkdir()

    # 1. passthrough: zero staging file, zero SQLite write
    py_file = cwd / "main.py"
    py_file.write_text("print('hi')\n", encoding="utf-8")
    p_pass = prepare_staging_for_profile(
        target_file=py_file,
        cwd=cwd,
        draft_text="print('hi')\n",
        cache_dir=cache_dir,
    )
    assert p_pass.profile == "passthrough"
    assert p_pass.open_file == py_file
    assert p_pass.input_line == 0
    assert p_pass.db_path is None
    assert p_pass.lineage is None
    assert not (cache_dir / "turns.sqlite3").exists()
    assert not (cache_dir / "agy").exists()

    # 2. artifact-org: 0600 staged copy under artifacts/, zero SQLite write
    org_file = cwd / "notes.org"
    org_content = "#+TITLE: Notes\n\n* Top\nBody\n"
    p_org = prepare_staging_for_profile(
        target_file=org_file,
        cwd=cwd,
        draft_text=org_content,
        cache_dir=cache_dir,
    )
    assert p_org.profile == "artifact-org"
    assert p_org.open_file.parent == cache_dir / "agy" / "artifacts"
    assert stat.S_IMODE(p_org.open_file.stat().st_mode) == 0o600
    assert p_org.input_line == 1
    assert p_org.db_path is None
    assert p_org.open_file.read_text(encoding="utf-8") == org_content
    assert not (cache_dir / "turns.sqlite3").exists()

    # 3. artifact-md: YAML frontmatter + Org body, input_line after frontmatter
    md_file = cwd / "plan.md"
    md_content = "---\ntitle: Plan\n---\n# Heading\nBody\n"
    p_md = prepare_staging_for_profile(
        target_file=md_file,
        cwd=cwd,
        draft_text=md_content,
        cache_dir=cache_dir,
    )
    assert p_md.profile == "artifact-md"
    assert p_md.open_file.parent == cache_dir / "agy" / "artifacts"
    assert stat.S_IMODE(p_md.open_file.stat().st_mode) == 0o600
    assert p_md.input_line == 4
    staged_md = p_md.open_file.read_text(encoding="utf-8")
    assert staged_md.startswith("---\ntitle: Plan\n---\n* Heading\n")
    assert "* Last Agent Message" not in staged_md
    assert not (cache_dir / "turns.sqlite3").exists()

    # 4. chat-turn: turns/<session-id>/*.org + turns.sqlite3
    txt_file = tmp_path / "prompt.txt"
    p_chat = prepare_staging_for_profile(
        target_file=txt_file,
        cwd=cwd,
        draft_text="Draft body",
        cache_dir=cache_dir,
    )
    assert p_chat.profile == "chat-turn"
    assert p_chat.open_file.parent == cache_dir / "agy" / "turns" / "standalone"
    assert stat.S_IMODE(p_chat.open_file.stat().st_mode) == 0o600
    assert p_chat.db_path == cache_dir / "turns.sqlite3"
    assert p_chat.db_path.is_file()
    assert p_chat.lineage is not None


def test_cli_commands_and_rebuild_index(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cache_dir = tmp_path / "cache"
    cwd = tmp_path / "proj"
    cwd.mkdir()

    # cache-hook + cache-statusline
    transcript = (
        tmp_path
        / "brain"
        / "sess-cli"
        / ".system_generated"
        / "logs"
        / "transcript_full.jsonl"
    )
    transcript.parent.mkdir(parents=True)
    transcript.write_text(
        json.dumps(
            {
                "step_index": 1,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "model": "gemini-test",
                "content": "## Reply\n\n- **Key**: Value",
            }
        )
        + "\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(
        sys,
        "stdin",
        io.StringIO(
            json.dumps(
                {
                    "conversationId": "sess-cli",
                    "transcriptPath": str(transcript),
                    "cwd": str(cwd),
                }
            )
        ),
    )
    assert main(["cache-hook", "--cache-dir", str(cache_dir)]) == 0
    assert capsys.readouterr().out.strip() == "{}"

    monkeypatch.setattr(
        sys,
        "stdin",
        io.StringIO(
            json.dumps(
                {
                    "conversation_id": "sess-cli",
                    "transcript_path": str(transcript),
                    "workspace": {"current_dir": str(cwd)},
                }
            )
        ),
    )
    assert main(["cache-statusline", "--cache-dir", str(cache_dir)]) == 0

    # prepare-staging --print-profile-meta
    prompt = tmp_path / "agy-input.txt"
    prompt.write_text("Hello world", encoding="utf-8")
    assert (
        main(
            [
                "prepare-staging",
                "--target",
                str(prompt),
                "--cwd",
                str(cwd),
                "--cache-dir",
                str(cache_dir),
                "--brain-dir",
                str(tmp_path / "empty"),
                "--max-table-width",
                "0",
                "--print-profile-meta",
            ]
        )
        == 0
    )
    prof, open_path_str, line_str = capsys.readouterr().out.strip().split("\t")
    assert prof == "chat-turn"
    assert Path(open_path_str).is_file()
    assert int(line_str) > 1

    # Delete SQLite DB and rebuild-index
    db_path = cache_dir / "turns.sqlite3"
    db_path.unlink()
    assert (
        main(["rebuild-index", "--cache-dir", str(cache_dir), "--harness", "agy"]) == 0
    )
    assert capsys.readouterr().out.strip() == "1"
    conn = open_turns_db(db_path)
    try:
        count = conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0]
        assert count == 1
    finally:
        conn.close()

    # convert-md
    monkeypatch.setattr(sys, "stdin", io.StringIO("# Title\n\nBody"))
    assert main(["convert-md", "--shift", "1", "--table-format", "org"]) == 0
    assert "** Title" in capsys.readouterr().out


def test_main_module_and_contract_resource(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    contract_text = (
        importlib.resources.files("agent_doc_transforms._agents")
        .joinpath("CONTRACT.org")
        .read_text(encoding="utf-8")
    )
    assert "#+TITLE: agent_doc_transforms Agent Contract" in contract_text
    assert "classify_document_profile" in contract_text

    monkeypatch.setattr(sys, "argv", ["agent-doc-transforms", "--help"])
    with pytest.raises(SystemExit) as exc_info:
        runpy.run_module("agent_doc_transforms", run_name="__main__")
    assert exc_info.value.code == 0
    assert "prepare-staging" in capsys.readouterr().out


def test_cli_cache_hook_avoids_importing_parsers(tmp_path: Path) -> None:
    cache_dir = str(tmp_path / "cache")
    code = (
        "import io, json, sys; "
        "from agent_doc_transforms.cli import main; "
        "sys.stdin = io.StringIO(json.dumps({'conversationId': 'c1', "
        f"'transcriptPath': {str(tmp_path / 't.jsonl')!r}, "
        f"'cwd': {str(tmp_path)!r}}})); "
        f"assert main(['cache-hook', '--cache-dir', {cache_dir!r}]) == 0; "
        "forbidden = [m for m in sys.modules if m.startswith(("
        "'agent_doc_transforms.pipelines', "
        "'agent_doc_transforms.harnesses', "
        "'agent_doc_transforms.formats.markdown', "
        "'agent_doc_transforms.formats.org'"
        "))]; "
        "assert not forbidden, forbidden"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
