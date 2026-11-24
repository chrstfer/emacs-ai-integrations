-- ============================================================================
-- Authoritative SQLite 3 Schema (v1) for AI Integration Turn Index
-- Location: ${AI_INTEGRATION_CACHE_DIR:-~/.cache/emacs/ai-integrations}/turns.sqlite3
-- Status:   ACCEPTED v1 (ADR-0007; Grilling Round 2 / 3)
--
-- Canonical Source of Truth:
--   On-disk Org turn files under <cache-root>/<harness>/turns/<session-id>/*.org
--   are canonical. This database is a fast, rebuildable metadata/path index
--   shared by Python (sqlite3) and GNU Emacs 31 (built-in sqlite).
--   Full-text body search runs through opaque search scripts (dist/bin/ai-turn-search)
--   so the underlying engine (initially rg + Unix tools) can pivot to FTS5 later.
-- ============================================================================

-- Connection Bootstrap Pragmas (executed on EVERY open by both Python and Emacs)
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA foreign_keys = ON;
PRAGMA busy_timeout = 3000;

-- Schema Version (checked on open before running forward-only migrations)
PRAGMA user_version = 1;

-- ----------------------------------------------------------------------------
-- 1. Sessions Table (conversation / harness session roots and branching links)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS sessions (
    session_id         TEXT PRIMARY KEY,
    harness            TEXT NOT NULL,
    project            TEXT NOT NULL,
    cwd                TEXT NOT NULL,
    parent_session_id  TEXT REFERENCES sessions(session_id) ON DELETE SET NULL,
    branch_turn_id     TEXT,
    transcript_path    TEXT,
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL
) STRICT;

CREATE INDEX IF NOT EXISTS idx_sessions_harness_project
    ON sessions (harness, project, updated_at DESC);

CREATE INDEX IF NOT EXISTS idx_sessions_parent
    ON sessions (parent_session_id)
    WHERE parent_session_id IS NOT NULL;

-- ----------------------------------------------------------------------------
-- 2. Turns Table (every external-editor turn file and its branching lineage)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS turns (
    turn_id            TEXT PRIMARY KEY,
    session_id         TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
    parent_turn_id     TEXT REFERENCES turns(turn_id) ON DELETE SET NULL,
    turn_seq           INTEGER NOT NULL CHECK (turn_seq >= 1),
    harness            TEXT NOT NULL,
    project            TEXT NOT NULL,
    cwd                TEXT NOT NULL,
    status             TEXT NOT NULL CHECK (status IN ('open', 'saved', 'committed', 'aborted')),
    model              TEXT,
    step_index         INTEGER,
    file_path          TEXT NOT NULL UNIQUE,
    input_modified     INTEGER NOT NULL DEFAULT 0 CHECK (input_modified IN (0, 1)),
    input_preview      TEXT NOT NULL DEFAULT '',
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL,
    committed_at       TEXT
) STRICT;

CREATE INDEX IF NOT EXISTS idx_turns_session_seq
    ON turns (session_id, turn_seq ASC);

CREATE INDEX IF NOT EXISTS idx_turns_parent
    ON turns (parent_turn_id)
    WHERE parent_turn_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_turns_harness_project_updated
    ON turns (harness, project, updated_at DESC);

CREATE INDEX IF NOT EXISTS idx_turns_status_updated
    ON turns (status, updated_at DESC);

-- Full-text body search is intentionally decoupled from turns.sqlite3 behind
-- opaque search scripts (dist/bin/ai-turn-search*) per ADR-0007. Future schema
-- versions (PRAGMA user_version >= 2) may add FTS5 transparently behind that seam.
