"""Unit tests for staging Org rendering and CLI subcommands."""

import io
import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from agent_org_documents.cli import main
from agent_org_documents.staging import (
    create_edit_file_path,
    find_input_body_line,
    increase_org_heading_levels,
    is_org_formatted,
    render_staging_org,
)
from agent_org_documents.transcript import AssistantMessage

if TYPE_CHECKING:
    import pytest


def test_render_staging_org_with_metadata_and_draft(tmp_path: Path) -> None:
    target = tmp_path / "agy-prompt.txt"
    cwd = tmp_path / "project"
    transcript = (
        tmp_path
        / "brain"
        / "conv-123"
        / ".system_generated"
        / "logs"
        / "transcript_full.jsonl"
    )

    msg = AssistantMessage(
        content="### Summary\n\n- **Status**: Ready with `code`.",
        transcript_path=transcript,
        conversation_id="conv-123",
        step_index=42,
        model="gemini-4-neon-high",
        created_at="2026-11-23T06:00:00Z",
        status="DONE",
        input_tokens=120,
        cache_read_tokens=500,
        output_tokens=64,
    )

    rendered = render_staging_org(
        target_file=target,
        cwd=cwd,
        draft_text="Draft prompt line 1\nDraft line 2",
        message=msg,
    )

    assert rendered.startswith("# -*- coding: utf-8; -*-\n")
    assert "#+STARTUP: show2levels hidedrawers" in rendered
    assert f"#+AI_INTEGRATION_TARGET: {target}" in rendered
    assert f"#+AI_INTEGRATION_CWD: {cwd}" in rendered
    assert "* Last Agent Message\n:PROPERTIES:" in rendered
    assert ":CONVERSATION_ID: conv-123" in rendered
    assert ":STEP_INDEX: 42" in rendered
    assert ":MODEL: gemini-4-neon-high" in rendered
    assert ":OUTPUT_TOKENS: 64" in rendered
    assert ":END:\n** Summary\n- Status :: Ready with =code=." in rendered
    assert "\n\n\n* Input\nDraft prompt line 1\nDraft line 2\n" in rendered

    input_line = find_input_body_line(rendered)
    assert rendered.splitlines()[input_line - 1] == "Draft prompt line 1"


def test_org_draft_increases_heading_levels_outside_src_blocks(tmp_path: Path) -> None:
    draft = (
        "* Existing Top\n"
        "Body text.\n\n"
        "** Existing Child\n"
        "#+begin_src org\n"
        "* Keep literal star in code block\n"
        "#+end_src"
    )
    assert is_org_formatted(draft)
    shifted = increase_org_heading_levels(draft, delta=1)
    assert shifted == (
        "** Existing Top\n"
        "Body text.\n\n"
        "*** Existing Child\n"
        "#+begin_src org\n"
        "* Keep literal star in code block\n"
        "#+end_src"
    )

    rendered = render_staging_org(
        target_file=tmp_path / "agy.txt",
        cwd=tmp_path / "demo-project",
        draft_text=draft,
        message=None,
    )
    assert "* Input\n** Existing Top\nBody text." in rendered
    assert "*** Existing Child\n#+begin_src org\n* Keep literal star" in rendered


def test_create_edit_file_path_and_cli_print_edit_meta(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cache_dir = tmp_path / "cache"
    cwd = tmp_path / "cool-project"
    cwd.mkdir()
    target = tmp_path / "agy.txt"
    target.write_text("* Heading\nDraft", encoding="utf-8")

    preview = create_edit_file_path(
        cwd, conversation_id="abcdef123456", cache_dir=cache_dir
    )
    assert preview.parent == cache_dir / "edits"
    assert preview.name.startswith("ai-integration-agy-cool-project-")
    assert "abcdef12" in preview.name

    rc = main(
        [
            "prepare-staging",
            "--target",
            str(target),
            "--cwd",
            str(cwd),
            "--cache-dir",
            str(cache_dir),
            "--brain-dir",
            str(tmp_path / "empty"),
            "--print-edit-meta",
        ]
    )
    assert rc == 0
    edit_path_str, line_str = capsys.readouterr().out.strip().split("\t")
    edit_path = Path(edit_path_str)
    assert edit_path.is_file()
    assert edit_path.parent == cache_dir / "edits"
    lines = edit_path.read_text(encoding="utf-8").splitlines()
    assert lines[int(line_str) - 1] == "** Heading"


def test_cli_prepare_staging_and_cache_hook(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cache_dir = tmp_path / "cache"
    cwd = tmp_path / "myproj"
    cwd.mkdir()
    transcript = (
        tmp_path
        / "brain"
        / "uuid-999"
        / ".system_generated"
        / "logs"
        / "transcript_full.jsonl"
    )
    transcript.parent.mkdir(parents=True)
    transcript.write_text(
        json.dumps(
            {
                "step_index": 7,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "model": "gemini-test",
                "content": "### Hello\n\n1. **First**: Test `cli`.",
            }
        )
        + "\n",
        encoding="utf-8",
    )

    hook_payload = json.dumps(
        {
            "conversationId": "uuid-999",
            "transcriptPath": str(transcript),
            "cwd": str(cwd),
        }
    )
    monkeypatch.setattr(sys, "stdin", io.StringIO(hook_payload))
    rc = main(["cache-hook", "--cache-dir", str(cache_dir)])
    assert rc == 0
    assert capsys.readouterr().out.strip() == "{}"

    target = tmp_path / "agy-input.txt"
    target.write_text("existing draft", encoding="utf-8")
    output = tmp_path / "staging.org"

    rc2 = main(
        [
            "prepare-staging",
            "--target",
            str(target),
            "--output",
            str(output),
            "--cwd",
            str(cwd),
            "--cache-dir",
            str(cache_dir),
            "--brain-dir",
            str(tmp_path / "empty"),
            "--print-input-line",
        ]
    )
    assert rc2 == 0
    printed_line = int(capsys.readouterr().out.strip())
    text = output.read_text(encoding="utf-8")
    assert text.splitlines()[printed_line - 1] == "existing draft"
    assert ":CONVERSATION_ID: uuid-999" in text
    assert "** Hello\n1. First :: Test =cli=." in text
    assert "* Input\nexisting draft\n" in text
