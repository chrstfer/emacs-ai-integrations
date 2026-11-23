"""Unit tests for staging Org rendering and CLI subcommands."""

import io
import json
import sys
from typing import TYPE_CHECKING

from agent_org_documents.cli import main
from agent_org_documents.staging import find_input_body_line, render_staging_org
from agent_org_documents.transcript import AssistantMessage

if TYPE_CHECKING:
    from pathlib import Path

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
