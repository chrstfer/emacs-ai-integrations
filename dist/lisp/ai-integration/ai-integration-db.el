;;; ai-integration-db.el --- Native SQLite turn metadata index -*- lexical-binding: t; -*-

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-db-topmatter][ai-integration-db-topmatter]]
;; Author: chrstfer
;; Version: 0.3.0
;; Package-Requires: ((emacs "31.1"))
;; Keywords: tools, convenience, outlines, data

;;; Commentary:

;; Provides the native GNU Emacs 31 `sqlite' metadata and lineage index
;; for `ai-integration' turn files, sharing the authoritative v1 DDL in
;; `docs/schema/turns.sql' with the Python `agent_doc_transforms' package.
;; Both runtimes open `<cache-root>/turns.sqlite3' in WAL mode with
;; `foreign_keys = ON', `busy_timeout = 3000', and explicit `BEGIN IMMEDIATE'
;; write transactions with transient lock retries.

;;; Code:

(require 'cl-lib)
(require 'seq)
(require 'sqlite)
(require 'subr-x)
(require 'ai-integration-core)
;; ai-integration-db-topmatter ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-db-customizations][ai-integration-db-customizations]]
(defconst ai-integration-db-schema-version 1
  "Minimum `PRAGMA user_version' required for `turns.sqlite3'.")

(defconst ai-integration-db-valid-statuses
  '("open" "saved" "committed" "aborted")
  "Valid `turns.status' values enforced by `docs/schema/turns.sql'.")

(defconst ai-integration-db--turn-columns
  '("turn_id" "session_id" "parent_turn_id" "turn_seq" "harness"
    "project" "cwd" "status" "model" "step_index" "file_path"
    "input_modified" "input_preview" "created_at" "updated_at"
    "committed_at")
  "Ordered column list selected from the `turns' table.")

(defconst ai-integration-db--session-columns
  '("session_id" "harness" "project" "cwd" "parent_session_id"
    "branch_turn_id" "transcript_path" "created_at" "updated_at")
  "Ordered column list selected from the `sessions' table.")

(defconst ai-integration-db--column-keywords
  '(("turn_id" . :turn-id)
    ("session_id" . :session-id)
    ("parent_turn_id" . :parent-turn-id)
    ("turn_seq" . :turn-seq)
    ("harness" . :harness)
    ("project" . :project)
    ("cwd" . :cwd)
    ("status" . :status)
    ("model" . :model)
    ("step_index" . :step-index)
    ("file_path" . :file-path)
    ("input_modified" . :input-modified)
    ("input_preview" . :input-preview)
    ("created_at" . :created-at)
    ("updated_at" . :updated-at)
    ("committed_at" . :committed-at)
    ("parent_session_id" . :parent-session-id)
    ("branch_turn_id" . :branch-turn-id)
    ("transcript_path" . :transcript-path))
  "Mapping from SQLite column names to plist keywords.")

(defun ai-integration-db-locate-schema (&optional start-dir)
  "Locate the shared `docs/schema/turns.sql' schema file.
Checks `../../../docs/schema/turns.sql' relative to START-DIR (or the
directory containing `ai-integration-db.el'), then falls back to
`locate-dominating-file' from that directory and `default-directory'
when START-DIR is nil.  Returns an expanded readable path or nil."
  (let* ((explicit-start (and start-dir (not (string-empty-p start-dir))))
         (lib-file (or load-file-name
                       byte-compile-current-file
                       (locate-library "ai-integration-db")))
         (base-dir (cond
                    (explicit-start (file-name-as-directory
                                     (expand-file-name start-dir)))
                    (lib-file (file-name-directory (expand-file-name lib-file)))
                    (t default-directory)))
         (relative (and base-dir
                        (expand-file-name "../../../docs/schema/turns.sql"
                                          base-dir))))
    (cond
     ((and relative (file-readable-p relative))
      relative)
     ((when-let* ((root (and base-dir
                             (locate-dominating-file
                              base-dir "docs/schema/turns.sql"))))
        (let ((candidate (expand-file-name "docs/schema/turns.sql" root)))
          (when (file-readable-p candidate)
            candidate))))
     ((and (not explicit-start)
           default-directory)
      (when-let* ((root (locate-dominating-file
                         default-directory "docs/schema/turns.sql")))
        (let ((candidate (expand-file-name "docs/schema/turns.sql" root)))
          (when (file-readable-p candidate)
            candidate)))))))

(defcustom ai-integration-db-schema-file
  (ai-integration-db-locate-schema)
  "Path to the shared authoritative SQLite DDL (`docs/schema/turns.sql')."
  :type '(choice (const :tag "Auto-detect" nil) file)
  :group 'ai-integration)

(defcustom ai-integration-db-file nil
  "Optional explicit path to the SQLite turns metadata database.
When nil, `ai-integration-db-default-path' uses `turns.sqlite3' inside
`ai-integration-core-cache-dir'."
  :type '(choice (const :tag "Default in ai-integration-core-cache-dir" nil)
                 file)
  :group 'ai-integration)
;; ai-integration-db-customizations ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-db-public-api][ai-integration-db-public-api]]
(defun ai-integration-db-default-path ()
  "Return the default path to `turns.sqlite3'."
  (cond
   ((equal ai-integration-db-file ":memory:") ":memory:")
   (ai-integration-db-file (expand-file-name ai-integration-db-file))
   (t (expand-file-name "turns.sqlite3" ai-integration-core-cache-dir))))

(defun ai-integration-db-load-ddl (&optional schema-file)
  "Read the shared `turns.sql' v1 DDL text from SCHEMA-FILE.
Falls back to `ai-integration-db-schema-file' and
`ai-integration-db-locate-schema'."
  (let ((path (or schema-file
                  ai-integration-db-schema-file
                  (ai-integration-db-locate-schema))))
    (unless (and path (file-readable-p path))
      (error "Cannot read turns SQLite schema file: %s" path))
    (with-temp-buffer
      (insert-file-contents path)
      (buffer-string))))

(defun ai-integration-db-open (&optional db-path schema-file)
  "Open SQLite database DB-PATH with WAL pragmas and `turns.sql' v1 DDL.
When DB-PATH is nil or `\":memory:\"', opens an in-memory SQLite database
via `(sqlite-open nil)' without creating parent directories.  Executes
all statements from SCHEMA-FILE (or `ai-integration-db-load-ddl') and
verifies `PRAGMA user_version' is at least
`ai-integration-db-schema-version'.  Returns the native `sqlite' handle."
  (unless (and (fboundp 'sqlite-available-p) (sqlite-available-p))
    (error "Emacs built-in SQLite support is unavailable"))
  (let* ((memory-p (or (null db-path) (equal db-path ":memory:")))
         (resolved-path (unless memory-p (expand-file-name db-path)))
         (ddl (ai-integration-db-load-ddl schema-file))
         (db nil))
    (when resolved-path
      (make-directory (file-name-directory resolved-path) t))
    (setq db (sqlite-open resolved-path))
    (condition-case err
        (progn
          (let ((cleaned (replace-regexp-in-string "^[ \t]*--.*$" "" ddl)))
            (dolist (stmt (split-string cleaned ";" t "[ \t\n\r]+"))
              (sqlite-execute db stmt)))
          (let ((ver (caar (sqlite-select db "PRAGMA user_version"))))
            (unless (and (integerp ver)
                         (>= ver ai-integration-db-schema-version))
              (error "Unexpected turns.sqlite3 user_version: %S" ver)))
          db)
      (error
       (when db
         (ignore-errors (sqlite-close db)))
       (signal (car err) (cdr err))))))

(defun ai-integration-db-close (db)
  "Safely close SQLite handle DB when non-nil."
  (when (and db (sqlitep db))
    (sqlite-close db)))

(defun ai-integration-db-call-with-db (fn &optional db-path schema-file)
  "Open DB-PATH with SCHEMA-FILE, invoke FN with the handle, and close it."
  (let ((db (ai-integration-db-open db-path schema-file)))
    (unwind-protect
        (funcall fn db)
      (ai-integration-db-close db))))

(defmacro ai-integration-db-with-db (spec &rest body)
  "Open a SQLite handle per SPEC `(VAR &optional DB-PATH SCHEMA-FILE)' for BODY.
Guarantees the handle is closed when BODY exits."
  (declare (indent 1) (debug ((symbolp &optional form form) body)))
  (let ((var (car spec))
        (db-path (cadr spec))
        (schema-file (caddr spec)))
    `(ai-integration-db-call-with-db
      (lambda (,var) ,@body)
      ,db-path
      ,schema-file)))

(defun ai-integration-db-call-in-transaction (db fn &optional retries retry-delay-s)
  "Run FN inside an explicit `BEGIN IMMEDIATE' transaction on DB.
Retries transient busy or locked errors when acquiring the write lock up
to RETRIES times (default 3) with linear backoff based on RETRY-DELAY-S
\(default 0.05s).  Issues `COMMIT' on normal return and `ROLLBACK' on
non-local exit."
  (let ((max-retries (or retries 3))
        (delay (or retry-delay-s 0.05))
        (attempt 0)
        (acquired nil))
    (while (not acquired)
      (condition-case err
          (progn
            (sqlite-execute db "BEGIN IMMEDIATE")
            (setq acquired t))
        (error
         (if (and (< attempt max-retries)
                  (ai-integration-db--transient-lock-error-p err))
             (progn
               (setq attempt (1+ attempt))
               (sleep-for (* delay attempt)))
           (signal (car err) (cdr err))))))
    (let ((committed nil))
      (unwind-protect
          (prog1 (funcall fn)
            (sqlite-execute db "COMMIT")
            (setq committed t))
        (unless committed
          (ignore-errors (sqlite-execute db "ROLLBACK")))))))

(defmacro ai-integration-db-with-transaction (db &rest body)
  "Execute BODY inside an explicit `BEGIN IMMEDIATE' transaction on DB."
  (declare (indent 1) (debug (form body)))
  `(ai-integration-db-call-in-transaction
    ,db
    (lambda () ,@body)))

(cl-defun ai-integration-db-upsert-session
    (db &key session-id harness project cwd
        parent-session-id branch-turn-id transcript-path
        created-at updated-at)
  "Upsert a session row in DB inside `BEGIN IMMEDIATE'.
Requires SESSION-ID, HARNESS, PROJECT, and CWD.  Preserves existing
`transcript_path', `parent_session_id', and `branch_turn_id' when the
corresponding incoming values are nil.  Returns the session plist."
  (ai-integration-db--require-non-empty session-id "session-id")
  (ai-integration-db--require-non-empty harness "harness")
  (ai-integration-db--require-non-empty project "project")
  (ai-integration-db--require-non-empty cwd "cwd")
  (let* ((norm-cwd (ai-integration-db--normalize-path cwd))
         (norm-transcript (when transcript-path
                            (ai-integration-db--normalize-path transcript-path)))
         (now (ai-integration-db--utc-iso))
         (eff-updated (or updated-at created-at now))
         (eff-created (or created-at eff-updated)))
    (ai-integration-db-with-transaction db
      (ai-integration-db--upsert-session-stmt
       db
       session-id harness project norm-cwd
       parent-session-id branch-turn-id norm-transcript
       eff-created eff-updated))
    (ai-integration-db-get-session db session-id)))

(cl-defun ai-integration-db-upsert-turn
    (db &key turn-id session-id parent-turn-id turn-seq
        harness project cwd (status "open") model step-index
        file-path input-modified (input-preview "")
        created-at updated-at committed-at
        parent-session-id branch-turn-id transcript-path)
  "Upsert session and turn metadata in DB inside `BEGIN IMMEDIATE'.
Upserts the parent `sessions' row before `turns' to satisfy foreign-key
constraints, deletes any stale `turns' row owning FILE-PATH with a
different TURN-ID, normalizes CWD and FILE-PATH, and coerces
INPUT-MODIFIED to 0 or 1 for `STRICT' compliance.  Returns the turn plist."
  (ai-integration-db--require-non-empty turn-id "turn-id")
  (ai-integration-db--require-non-empty session-id "session-id")
  (ai-integration-db--require-non-empty harness "harness")
  (ai-integration-db--require-non-empty project "project")
  (ai-integration-db--require-non-empty cwd "cwd")
  (ai-integration-db--require-non-empty file-path "file-path")
  (unless (and (integerp turn-seq) (>= turn-seq 1))
    (error "Expected integer turn-seq >= 1, got %S" turn-seq))
  (ai-integration-db--validate-status status)
  (let* ((norm-cwd (ai-integration-db--normalize-path cwd))
         (norm-file (ai-integration-db--normalize-path file-path))
         (norm-transcript (when transcript-path
                            (ai-integration-db--normalize-path transcript-path)))
         (mod-int (ai-integration-db--bool-to-int input-modified))
         (preview (or input-preview ""))
         (now (ai-integration-db--utc-iso))
         (eff-updated (or updated-at created-at now))
         (eff-created (or created-at eff-updated))
         (eff-committed (or committed-at
                            (when (string= status "committed") eff-updated))))
    (ai-integration-db-with-transaction db
      (ai-integration-db--upsert-session-stmt
       db
       session-id harness project norm-cwd
       parent-session-id branch-turn-id norm-transcript
       eff-created eff-updated)
      (sqlite-execute
       db
       "DELETE FROM turns WHERE file_path = ? AND turn_id != ?"
       (list norm-file turn-id))
      (sqlite-execute
       db
       "INSERT INTO turns (
            turn_id, session_id, parent_turn_id, turn_seq, harness,
            project, cwd, status, model, step_index, file_path,
            input_modified, input_preview, created_at, updated_at,
            committed_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(turn_id) DO UPDATE SET
            session_id = excluded.session_id,
            parent_turn_id = excluded.parent_turn_id,
            turn_seq = excluded.turn_seq,
            harness = excluded.harness,
            project = excluded.project,
            cwd = excluded.cwd,
            status = excluded.status,
            model = excluded.model,
            step_index = excluded.step_index,
            file_path = excluded.file_path,
            input_modified = excluded.input_modified,
            input_preview = excluded.input_preview,
            updated_at = excluded.updated_at,
            committed_at = COALESCE(excluded.committed_at, turns.committed_at)"
       (list turn-id session-id parent-turn-id turn-seq harness
             project norm-cwd status model step-index norm-file
             mod-int preview eff-created eff-updated eff-committed)))
    (ai-integration-db-get-turn db turn-id)))

(cl-defun ai-integration-db-update-turn-status
    (db turn-id status &key (input-modified nil input-modified-supplied)
        (input-preview nil input-preview-supplied)
        committed-at updated-at)
  "Update STATUS and optional fields for TURN-ID in DB inside `BEGIN IMMEDIATE'.
When STATUS is `\"committed\"' and COMMITTED-AT is nil, auto-populates
`committed_at' with the UTC timestamp if not already set.  Returns the
affected row count."
  (ai-integration-db--require-non-empty turn-id "turn-id")
  (ai-integration-db--validate-status status)
  (let* ((eff-updated (or updated-at (ai-integration-db--utc-iso)))
         (sets (list "status = ?" "updated_at = ?"))
         (params (list status eff-updated)))
    (when input-modified-supplied
      (push "input_modified = ?" sets)
      (push (ai-integration-db--bool-to-int input-modified) params))
    (when input-preview-supplied
      (push "input_preview = ?" sets)
      (push (or input-preview "") params))
    (cond
     (committed-at
      (push "committed_at = ?" sets)
      (push committed-at params))
     ((string= status "committed")
      (push "committed_at = COALESCE(committed_at, ?)" sets)
      (push eff-updated params)))
    (let ((sql (format "UPDATE turns SET %s WHERE turn_id = ?"
                       (string-join (nreverse sets) ", ")))
          (full-params (append (nreverse params) (list turn-id))))
      (ai-integration-db-with-transaction db
        (sqlite-execute db sql full-params)))))

(defun ai-integration-db-delete-turn (db turn-id)
  "Delete turn TURN-ID from DB inside `BEGIN IMMEDIATE'.
Returns the affected row count."
  (ai-integration-db--require-non-empty turn-id "turn-id")
  (ai-integration-db-with-transaction db
    (sqlite-execute db "DELETE FROM turns WHERE turn_id = ?" (list turn-id))))

(defun ai-integration-db-delete-turn-by-file (db file-path)
  "Delete the turn matching normalized FILE-PATH inside `BEGIN IMMEDIATE'.
Returns the affected row count."
  (ai-integration-db--require-non-empty file-path "file-path")
  (let ((norm-file (ai-integration-db--normalize-path file-path)))
    (ai-integration-db-with-transaction db
      (sqlite-execute db
                      "DELETE FROM turns WHERE file_path = ?"
                      (list norm-file)))))

(defun ai-integration-db-prune-turns-older-than (db cutoff-iso &optional statuses)
  "Delete turns in DB with `updated_at < CUTOFF-ISO' inside `BEGIN IMMEDIATE'.
When STATUSES is non-nil, restricts pruning to turns whose status is in
STATUSES.  Returns a list of deleted turn plists."
  (ai-integration-db--require-non-empty cutoff-iso "cutoff-iso")
  (dolist (st statuses)
    (ai-integration-db--validate-status st))
  (let* ((status-filter
          (when statuses
            (format " AND status IN (%s)"
                    (mapconcat (lambda (_) "?") statuses ", "))))
         (where-clause (concat "WHERE updated_at < ?" (or status-filter "")))
         (params (cons cutoff-iso statuses))
         (select-sql (format "SELECT %s FROM turns %s ORDER BY updated_at ASC, turn_seq ASC"
                             (string-join ai-integration-db--turn-columns ", ")
                             where-clause))
         (delete-sql (format "DELETE FROM turns %s" where-clause)))
    (ai-integration-db-with-transaction db
      (let ((doomed (ai-integration-db--select-plists db select-sql params)))
        (when doomed
          (sqlite-execute db delete-sql params))
        doomed))))

(defun ai-integration-db-get-session (db session-id)
  "Return the session plist for SESSION-ID in DB, or nil."
  (ai-integration-db--require-non-empty session-id "session-id")
  (car (ai-integration-db--select-plists
        db
        (format "SELECT %s FROM sessions WHERE session_id = ? LIMIT 1"
                (string-join ai-integration-db--session-columns ", "))
        (list session-id))))

(defun ai-integration-db-get-turn (db turn-id)
  "Return the turn plist for TURN-ID in DB, or nil."
  (ai-integration-db--require-non-empty turn-id "turn-id")
  (car (ai-integration-db--select-plists
        db
        (format "SELECT %s FROM turns WHERE turn_id = ? LIMIT 1"
                (string-join ai-integration-db--turn-columns ", "))
        (list turn-id))))

(defun ai-integration-db-get-turn-by-file (db file-path)
  "Return the turn plist matching normalized FILE-PATH in DB, or nil."
  (ai-integration-db--require-non-empty file-path "file-path")
  (let ((norm-file (ai-integration-db--normalize-path file-path)))
    (car (ai-integration-db--select-plists
          db
          (format "SELECT %s FROM turns WHERE file_path = ? LIMIT 1"
                  (string-join ai-integration-db--turn-columns ", "))
          (list norm-file)))))

(defun ai-integration-db-session-turns (db session-id)
  "Return all turn plists for SESSION-ID in DB ordered by `turn_seq ASC'."
  (ai-integration-db--require-non-empty session-id "session-id")
  (ai-integration-db--select-plists
   db
   (format "SELECT %s FROM turns WHERE session_id = ? ORDER BY turn_seq ASC"
           (string-join ai-integration-db--turn-columns ", "))
   (list session-id)))

(cl-defun ai-integration-db-query-turns
    (db &key harness project session-id status parent-turn-id limit offset)
  "Query turn plists from DB filtered by optional keyword criteria.
Orders results by `updated_at DESC, turn_seq DESC' and applies optional
LIMIT and OFFSET."
  (when status
    (ai-integration-db--validate-status status))
  (let ((clauses nil)
        (params nil))
    (when harness
      (push "harness = ?" clauses)
      (push harness params))
    (when project
      (push "project = ?" clauses)
      (push project params))
    (when session-id
      (push "session_id = ?" clauses)
      (push session-id params))
    (when status
      (push "status = ?" clauses)
      (push status params))
    (when parent-turn-id
      (push "parent_turn_id = ?" clauses)
      (push parent-turn-id params))
    (let* ((where-sql (if clauses
                          (concat " WHERE "
                                  (string-join (nreverse clauses) " AND "))
                        ""))
           (limit-sql (cond
                       ((and limit offset) " LIMIT ? OFFSET ?")
                       (limit " LIMIT ?")
                       (offset " LIMIT -1 OFFSET ?")
                       (t "")))
           (tail-params (cond
                         ((and limit offset) (list limit offset))
                         (limit (list limit))
                         (offset (list offset))
                         (t nil)))
           (sql (format "SELECT %s FROM turns%s ORDER BY updated_at DESC, turn_seq DESC%s"
                        (string-join ai-integration-db--turn-columns ", ")
                        where-sql
                        limit-sql)))
      (ai-integration-db--select-plists
       db sql (append (nreverse params) tail-params)))))

(cl-defun ai-integration-db-list-sessions
    (db &key harness project parent-session-id limit)
  "List session plists from DB ordered by `updated_at DESC'.
Supports optional HARNESS, PROJECT, PARENT-SESSION-ID, and LIMIT filters."
  (let ((clauses nil)
        (params nil))
    (when harness
      (push "harness = ?" clauses)
      (push harness params))
    (when project
      (push "project = ?" clauses)
      (push project params))
    (when parent-session-id
      (push "parent_session_id = ?" clauses)
      (push parent-session-id params))
    (let* ((where-sql (if clauses
                          (concat " WHERE "
                                  (string-join (nreverse clauses) " AND "))
                        ""))
           (limit-sql (if limit " LIMIT ?" ""))
           (tail-params (when limit (list limit)))
           (sql (format "SELECT %s FROM sessions%s ORDER BY updated_at DESC%s"
                        (string-join ai-integration-db--session-columns ", ")
                        where-sql
                        limit-sql)))
      (ai-integration-db--select-plists
       db sql (append (nreverse params) tail-params)))))

(defun ai-integration-db-latest-committed-turn (db session-id)
  "Return the latest committed turn plist for SESSION-ID in DB, or nil.
Matches `agent_doc_transforms.storage.db.next_turn_lineage' ordering."
  (ai-integration-db--require-non-empty session-id "session-id")
  (car (ai-integration-db--select-plists
        db
        (format "SELECT %s FROM turns
                 WHERE session_id = ? AND status = 'committed'
                 ORDER BY COALESCE(committed_at, updated_at) DESC,
                          turn_seq DESC,
                          turn_id DESC
                 LIMIT 1"
                (string-join ai-integration-db--turn-columns ", "))
        (list session-id))))

(defun ai-integration-db-next-turn-seq (db session-id)
  "Return the next integer `turn_seq' for SESSION-ID in DB (`>= 1')."
  (ai-integration-db--require-non-empty session-id "session-id")
  (let ((row (car (sqlite-select
                   db
                   "SELECT COALESCE(MAX(turn_seq), 0) + 1 FROM turns WHERE session_id = ?"
                   (list session-id)))))
    (or (car row) 1)))

(defun ai-integration-db-turn-children (db parent-turn-id)
  "Return turn plists whose `parent_turn_id' equals PARENT-TURN-ID.
Ordered by `turn_seq ASC'."
  (ai-integration-db--require-non-empty parent-turn-id "parent-turn-id")
  (ai-integration-db--select-plists
   db
   (format "SELECT %s FROM turns WHERE parent_turn_id = ? ORDER BY turn_seq ASC"
           (string-join ai-integration-db--turn-columns ", "))
   (list parent-turn-id)))
;; ai-integration-db-public-api ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-db-internal-helpers][ai-integration-db-internal-helpers]]
(defun ai-integration-db--require-non-empty (value label)
  "Signal an error unless VALUE is a non-empty string for LABEL."
  (unless (and (stringp value) (not (string-empty-p value)))
    (error "Expected non-empty string for %s, got %S" label value)))

(defun ai-integration-db--validate-status (status)
  "Signal an error unless STATUS is in `ai-integration-db-valid-statuses'."
  (unless (member status ai-integration-db-valid-statuses)
    (error "Invalid turn status %S (expected one of %S)"
           status ai-integration-db-valid-statuses)))

(defun ai-integration-db--bool-to-int (value)
  "Convert Lisp boolean or integer VALUE into SQLite STRICT 0 or 1."
  (if (or (null value) (eql value 0)) 0 1))

(defun ai-integration-db--normalize-path (path)
  "Return canonical expanded PATH with symlinks resolved."
  (file-truename (expand-file-name path)))

(defun ai-integration-db--utc-iso (&optional time)
  "Format TIME (default now) as UTC ISO-8601 `%Y-%m-%dT%H:%M:%SZ'."
  (format-time-string "%Y-%m-%dT%H:%M:%SZ" time t))

(defun ai-integration-db--transient-lock-error-p (err)
  "Return non-nil if ERR represents a transient SQLite busy/locked condition."
  (or (eq (car err) 'sqlite-locked-error)
      (let ((msg (downcase (error-message-string err))))
        (or (string-match-p "locked" msg)
            (string-match-p "busy" msg)))))

(defun ai-integration-db--upsert-session-stmt
    (db session-id harness project norm-cwd
        parent-session-id branch-turn-id norm-transcript
        created-at updated-at)
  "Execute the `sessions' UPSERT statement on DB within an active transaction."
  (sqlite-execute
   db
   "INSERT INTO sessions (
        session_id, harness, project, cwd,
        parent_session_id, branch_turn_id, transcript_path,
        created_at, updated_at
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    ON CONFLICT(session_id) DO UPDATE SET
        harness = excluded.harness,
        project = excluded.project,
        cwd = excluded.cwd,
        parent_session_id = COALESCE(excluded.parent_session_id, sessions.parent_session_id),
        branch_turn_id = COALESCE(excluded.branch_turn_id, sessions.branch_turn_id),
        transcript_path = COALESCE(excluded.transcript_path, sessions.transcript_path),
        updated_at = excluded.updated_at"
   (list session-id harness project norm-cwd
         parent-session-id branch-turn-id norm-transcript
         created-at updated-at)))

(defun ai-integration-db--select-plists (db query &optional params)
  "Execute QUERY with PARAMS on DB and return rows as keyword plists."
  (let* ((res (sqlite-select db query params 'full))
         (cols (car res))
         (rows (cdr res))
         (keys (mapcar (lambda (col)
                         (or (cdr (assoc col ai-integration-db--column-keywords))
                             (intern (concat ":" (replace-regexp-in-string
                                                  "_" "-" col)))))
                       cols)))
    (mapcar (lambda (row)
              (cl-loop for key in keys
                       for val in row
                       nconc (list key val)))
            rows)))
;; ai-integration-db-internal-helpers ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-db-footmatter][ai-integration-db-footmatter]]
(provide 'ai-integration-db)
;;; ai-integration-db.el ends here
;; ai-integration-db-footmatter ends here
