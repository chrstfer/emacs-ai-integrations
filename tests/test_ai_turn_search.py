"""End-to-end CLI tests for dist/bin/ai-turn-search (agy-external-editor#14)."""

import json
import os
import stat
import subprocess
from pathlib import Path
from typing import Any

import pytest
from agent_doc_transforms.pipelines import prepare_staging_for_profile

_REPO_ROOT = Path(__file__).resolve().parent.parent
_SCRIPT = _REPO_ROOT / "dist" / "bin" / "ai-turn-search"


def _run_search(
    args: list[str],
    *,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    merged_env = os.environ.copy()
    if env is not None:
        merged_env.update(env)
    return subprocess.run(
        [str(_SCRIPT), *args],
        capture_output=True,
        text=True,
        check=False,
        env=merged_env,
    )


def _seed_turn(
    *,
    cache_dir: Path,
    workspace_root: Path,
    project_name: str,
    session_id: str,
    harness: str,
    draft_text: str,
) -> tuple[str, str, Path]:
    cwd = workspace_root / project_name
    cwd.mkdir(parents=True, exist_ok=True)
    target = workspace_root / f"{project_name}-{session_id}.txt"
    prepared = prepare_staging_for_profile(
        target_file=target,
        cwd=cwd,
        draft_text=draft_text,
        message=None,
        conversation_id=session_id,
        cache_dir=cache_dir,
        harness=harness,
        explicit_profile="chat-turn",
    )
    assert prepared.lineage is not None
    return prepared.lineage.turn_id, prepared.lineage.session_id, prepared.open_file


def test_script_exists_and_is_executable() -> None:
    assert _SCRIPT.is_file()
    mode = _SCRIPT.stat().st_mode
    assert mode & stat.S_IXUSR
    assert os.access(_SCRIPT, os.X_OK)


def test_missing_turns_dir_returns_zero_and_empty_json_or_tsv(
    tmp_path: Path,
) -> None:
    absent_cache = tmp_path / "does-not-exist"
    res_json = _run_search(["--query", "needle", "--cache-dir", str(absent_cache)])
    assert res_json.returncode == 0, res_json.stderr
    assert json.loads(res_json.stdout) == []

    res_tsv = _run_search(
        ["--query", "needle", "--format", "tsv", "--cache-dir", str(absent_cache)]
    )
    assert res_tsv.returncode == 0, res_tsv.stderr
    assert res_tsv.stdout == ""

    empty_cache = tmp_path / "empty-cache"
    empty_cache.mkdir()
    res_harness = _run_search(
        [
            "--query",
            "needle",
            "--harness",
            "agy",
            "--session",
            "missing-sess",
            "--cache-dir",
            str(empty_cache),
        ]
    )
    assert res_harness.returncode == 0, res_harness.stderr
    assert json.loads(res_harness.stdout) == []


def test_zero_matches_returns_zero_and_empty_output(tmp_path: Path) -> None:
    cache_dir = tmp_path / "cache"
    ws = tmp_path / "ws"
    _seed_turn(
        cache_dir=cache_dir,
        workspace_root=ws,
        project_name="alpha",
        session_id="sess-zero",
        harness="agy",
        draft_text="Ordinary prompt body without target token.",
    )

    res_json = _run_search(
        ["--query", "nonexistent-xyz-999", "--cache-dir", str(cache_dir)]
    )
    assert res_json.returncode == 0, res_json.stderr
    assert json.loads(res_json.stdout) == []

    res_tsv = _run_search(
        [
            "--query",
            "nonexistent-xyz-999",
            "--format",
            "tsv",
            "--cache-dir",
            str(cache_dir),
        ]
    )
    assert res_tsv.returncode == 0, res_tsv.stderr
    assert res_tsv.stdout == ""


def test_json_and_tsv_output_schemas_and_tab_sanitization(tmp_path: Path) -> None:
    cache_dir = tmp_path / "cache"
    ws = tmp_path / "ws"
    turn_id, session_id, file_path = _seed_turn(
        cache_dir=cache_dir,
        workspace_root=ws,
        project_name="schema-proj",
        session_id="sess-schema",
        harness="agy",
        draft_text="Line one\nMATCH_TOKEN\tcol2\\path\tcol3\nLine three",
    )

    res_json = _run_search(["--query", "MATCH_TOKEN", "--cache-dir", str(cache_dir)])
    assert res_json.returncode == 0, res_json.stderr
    payload: Any = json.loads(res_json.stdout)
    assert isinstance(payload, list)
    assert len(payload) == 1
    row = payload[0]
    assert set(row.keys()) == {
        "turn_id",
        "session_id",
        "file_path",
        "line",
        "snippet",
    }
    assert row["turn_id"] == turn_id
    assert row["session_id"] == session_id
    assert row["file_path"] == str(file_path)
    assert isinstance(row["line"], int)
    assert row["line"] >= 1
    file_lines = file_path.read_text(encoding="utf-8").splitlines()
    assert file_lines[row["line"] - 1] == row["snippet"]
    assert "\t" in row["snippet"]

    res_tsv = _run_search(
        ["--query", "MATCH_TOKEN", "--format", "tsv", "--cache-dir", str(cache_dir)]
    )
    assert res_tsv.returncode == 0, res_tsv.stderr
    tsv_lines = res_tsv.stdout.splitlines()
    assert len(tsv_lines) == 1
    cols = tsv_lines[0].split("\t")
    assert len(cols) == 5
    assert cols[0] == turn_id
    assert cols[1] == session_id
    assert cols[2] == str(file_path)
    assert cols[3] == str(row["line"])
    assert "MATCH_TOKEN" in cols[4]
    assert "col2\\path" in cols[4]
    assert "\t" not in cols[4]


def test_filters_harness_session_project_limit_and_env_defaults(
    tmp_path: Path,
) -> None:
    cache_dir = tmp_path / "cache"
    ws = tmp_path / "ws"
    t1, _, _ = _seed_turn(
        cache_dir=cache_dir,
        workspace_root=ws,
        project_name="proj-alpha",
        session_id="sess-1",
        harness="agy",
        draft_text="SHARED_TOKEN alpha one\nSHARED_TOKEN alpha two",
    )
    t2, _, _ = _seed_turn(
        cache_dir=cache_dir,
        workspace_root=ws,
        project_name="proj-beta",
        session_id="sess-2",
        harness="agy",
        draft_text="SHARED_TOKEN beta one",
    )
    t3, _, _ = _seed_turn(
        cache_dir=cache_dir,
        workspace_root=ws,
        project_name="proj-alpha",
        session_id="sess-3",
        harness="claude",
        draft_text="SHARED_TOKEN claude alpha",
    )

    # Filter by --harness
    res_claude = _run_search(
        [
            "--query",
            "SHARED_TOKEN",
            "--harness",
            "claude",
            "--cache-dir",
            str(cache_dir),
        ]
    )
    assert res_claude.returncode == 0, res_claude.stderr
    claude_items = json.loads(res_claude.stdout)
    assert [item["turn_id"] for item in claude_items] == [t3]

    # Filter by --project across harnesses
    res_alpha = _run_search(
        [
            "--query",
            "SHARED_TOKEN",
            "--project",
            "proj-alpha",
            "--cache-dir",
            str(cache_dir),
        ]
    )
    assert res_alpha.returncode == 0, res_alpha.stderr
    alpha_items = json.loads(res_alpha.stdout)
    assert len(alpha_items) == 3
    assert {item["turn_id"] for item in alpha_items} == {t1, t3}

    # Filter by --session
    res_sess2 = _run_search(
        [
            "--query",
            "SHARED_TOKEN",
            "--session",
            "sess-2",
            "--cache-dir",
            str(cache_dir),
        ]
    )
    assert res_sess2.returncode == 0, res_sess2.stderr
    sess2_items = json.loads(res_sess2.stdout)
    assert [item["turn_id"] for item in sess2_items] == [t2]

    # Cap with --limit
    res_limit = _run_search(
        ["--query", "SHARED_TOKEN", "--limit", "2", "--cache-dir", str(cache_dir)]
    )
    assert res_limit.returncode == 0, res_limit.stderr
    assert len(json.loads(res_limit.stdout)) == 2

    # Env var AI_INTEGRATION_CACHE_DIR without --cache-dir
    res_env = _run_search(
        ["--query", "SHARED_TOKEN", "--harness", "agy", "--project", "proj-beta"],
        env={"AI_INTEGRATION_CACHE_DIR": str(cache_dir)},
    )
    assert res_env.returncode == 0, res_env.stderr
    assert [item["turn_id"] for item in json.loads(res_env.stdout)] == [t2]

    # Env var XDG_CACHE_HOME fallback when AI_INTEGRATION_CACHE_DIR is unset
    xdg_home = tmp_path / "xdg-cache"
    xdg_cache_dir = xdg_home / "emacs" / "ai-integrations"
    t_xdg, _, _ = _seed_turn(
        cache_dir=xdg_cache_dir,
        workspace_root=ws,
        project_name="xdg-proj",
        session_id="sess-xdg",
        harness="agy",
        draft_text="XDG_NEEDLE",
    )
    res_xdg = _run_search(
        ["--query", "XDG_NEEDLE"],
        env={
            "AI_INTEGRATION_CACHE_DIR": "",
            "XDG_CACHE_HOME": str(xdg_home),
        },
    )
    assert res_xdg.returncode == 0, res_xdg.stderr
    assert [item["turn_id"] for item in json.loads(res_xdg.stdout)] == [t_xdg]


@pytest.mark.parametrize(
    "query",
    [
        "foo[bar](baz).*+$?",
        "[fn:tbl-1]",
        "--not-a-flag",
        "-n",
    ],
)
def test_special_regex_characters_and_leading_dash_query(
    tmp_path: Path, query: str
) -> None:
    cache_dir = tmp_path / "cache"
    ws = tmp_path / "ws"
    turn_id, _, _ = _seed_turn(
        cache_dir=cache_dir,
        workspace_root=ws,
        project_name="regex-proj",
        session_id="sess-regex",
        harness="agy",
        draft_text=f"Before {query} after",
    )

    res_space = _run_search(["--query", query, "--cache-dir", str(cache_dir)])
    assert res_space.returncode == 0, res_space.stderr
    items = json.loads(res_space.stdout)
    assert len(items) == 1
    assert items[0]["turn_id"] == turn_id
    assert query in items[0]["snippet"]

    res_eq = _run_search([f"--query={query}", "--cache-dir", str(cache_dir)])
    assert res_eq.returncode == 0, res_eq.stderr
    assert len(json.loads(res_eq.stdout)) == 1


def test_fallback_metadata_without_headers_and_flat_files(tmp_path: Path) -> None:
    cache_dir = tmp_path / "cache"
    nested_dir = cache_dir / "agy" / "turns" / "sess-raw"
    nested_dir.mkdir(parents=True)
    nested_file = nested_dir / "ai-integration-agy-demo-app-20261124-010203-abcdef.org"
    nested_file.write_text("* Input\nRAW_FALLBACK_HIT\n", encoding="utf-8")

    flat_dir = cache_dir / "claude" / "turns"
    flat_dir.mkdir(parents=True)
    flat_file = flat_dir / "flat-turn.org"
    flat_file.write_text(
        ":PROPERTIES:\n"
        ":TURN_ID: 20261124-020304-123456\n"
        ":SESSION_ID: flat-sess\n"
        ":PROJECT: flat-proj\n"
        ":END:\n"
        "* Input\nFLAT_HIT\n",
        encoding="utf-8",
    )

    res_raw = _run_search(
        [
            "--query",
            "RAW_FALLBACK_HIT",
            "--project",
            "demo-app",
            "--cache-dir",
            str(cache_dir),
        ]
    )
    assert res_raw.returncode == 0, res_raw.stderr
    raw_items = json.loads(res_raw.stdout)
    assert len(raw_items) == 1
    assert raw_items[0]["turn_id"] == "20261124-010203-abcdef"
    assert raw_items[0]["session_id"] == "sess-raw"

    res_flat = _run_search(
        [
            "--query",
            "FLAT_HIT",
            "--session",
            "flat-sess",
            "--project",
            "flat-proj",
            "--cache-dir",
            str(cache_dir),
        ]
    )
    assert res_flat.returncode == 0, res_flat.stderr
    flat_items = json.loads(res_flat.stdout)
    assert len(flat_items) == 1
    assert flat_items[0]["turn_id"] == "20261124-020304-123456"
    assert flat_items[0]["session_id"] == "flat-sess"


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["--query"],
        ["--query", ""],
        ["--query="],
        ["--query", "ok", "--format", "xml"],
        ["--query", "ok", "--limit", "0"],
        ["--query", "ok", "--limit", "-3"],
        ["--query", "ok", "--limit", "abc"],
        ["--query", "ok", "--harness", "../bad"],
        ["--query", "ok", "--session", "a/b"],
        ["--query", "ok", "--harness", ""],
        ["--query", "ok", "--session", ""],
        ["--query", "ok", "--bogus-flag"],
        ["--query", "ok", "unexpected-positional"],
    ],
)
def test_invalid_cli_arguments_exit_2(args: list[str]) -> None:
    res = _run_search(args)
    assert res.returncode == 2
    assert res.stdout == ""
    assert res.stderr.strip() != ""


@pytest.mark.parametrize("flag", ["-h", "--help"])
def test_help_exits_zero_and_leaks_no_rg_flags(flag: str) -> None:
    res = _run_search([flag])
    assert res.returncode == 0, res.stderr
    for required in (
        "--query",
        "--harness",
        "--project",
        "--session",
        "--limit",
        "--format",
        "--cache-dir",
    ):
        assert required in res.stdout
    lowered = res.stdout.lower()
    assert "--rg" not in lowered
    assert "ripgrep" not in lowered
