;;; test_ai_integration_db.el --- ERT tests for ai-integration-db -*- lexical-binding: t; -*-

(require 'ert)
(require 'cl-lib)
(require 'sqlite)
(require 'ai-integration-core)
(require 'ai-integration-db)

(defun test-ai-db--repo-root ()
  "Return the repository root directory containing `docs/schema/turns.sql'."
  (or (locate-dominating-file
       (or load-file-name default-directory)
       "docs/schema/turns.sql")
      default-directory))

(ert-deftest test-ai-db-schema-resolution-relative-and-dominating-fallback ()
  "Schema locator resolves `../../../docs/schema/turns.sql' and `locate-dominating-file'."
  (let* ((root (test-ai-db--repo-root))
         (expected (file-truename (expand-file-name "docs/schema/turns.sql" root)))
         (subpkg-dir (expand-file-name "dist/lisp/ai-integration/" root))
         (nested-dir (expand-file-name "dist/src/agent_doc_transforms/" root))
         (outside-dir (make-temp-file "ai-db-outside-" t)))
    (unwind-protect
        (progn
          (should (file-readable-p expected))
          (should (equal (file-truename (ai-integration-db-locate-schema))
                         expected))
          (should (equal (file-truename (ai-integration-db-locate-schema subpkg-dir))
                         expected))
          ;; Deeper path without `../../../docs/schema/turns.sql' uses `locate-dominating-file'
          (should (equal (file-truename (ai-integration-db-locate-schema nested-dir))
                         expected))
          ;; Unrelated directory outside repo returns nil
          (should-not (ai-integration-db-locate-schema outside-dir))
          (let ((ddl (ai-integration-db-load-ddl)))
            (should (string-match-p "PRAGMA journal_mode = WAL;" ddl))
            (should (string-match-p "CREATE TABLE IF NOT EXISTS sessions" ddl))
            (should (string-match-p "CREATE TABLE IF NOT EXISTS turns" ddl)))
          (should-error
           (ai-integration-db-load-ddl
            (expand-file-name "missing-turns.sql" outside-dir))))
      (delete-directory outside-dir t))))

(ert-deftest test-ai-db-open-pragmas-strict-and-memory ()
  "Database open configures pragmas, supports `:memory:'/`nil', and enforces STRICT/FK."
  (skip-unless (and (fboundp 'sqlite-available-p) (sqlite-available-p)))
  ;; In-memory open with nil and ":memory:" skips make-directory
  (let ((mkdir-called nil))
    (cl-letf (((symbol-function 'make-directory)
               (lambda (&rest _) (setq mkdir-called t))))
      (dolist (mem-arg (list nil ":memory:"))
        (ai-integration-db-with-db (db mem-arg)
          (should-not mkdir-called)
          (should (= (caar (sqlite-select db "PRAGMA synchronous")) 1))
          (should (= (caar (sqlite-select db "PRAGMA foreign_keys")) 1))
          (should (= (caar (sqlite-select db "PRAGMA busy_timeout")) 3000))
          (should (= (caar (sqlite-select db "PRAGMA user_version")) 1))))))

  ;; File-backed open enables WAL, creates missing dirs, and enforces STRICT/CHECK/FK
  (let* ((tmp-dir (make-temp-file "ai-db-open-" t))
         (db-path (expand-file-name "nested/cache/turns.sqlite3" tmp-dir))
         (bad-schema (expand-file-name "bad.sql" tmp-dir)))
    (unwind-protect
        (progn
          (ai-integration-db-with-db (db db-path)
            (should (file-exists-p db-path))
            (should (equal (downcase (caar (sqlite-select db "PRAGMA journal_mode")))
                           "wal"))
            (should (= (caar (sqlite-select db "PRAGMA synchronous")) 1))
            (should (= (caar (sqlite-select db "PRAGMA foreign_keys")) 1))
            (should (= (caar (sqlite-select db "PRAGMA busy_timeout")) 3000))
            (should (= (caar (sqlite-select db "PRAGMA user_version")) 1))

            ;; FK violation: turn without existing session fails
            (should-error
             (sqlite-execute
              db
              "INSERT INTO turns (turn_id, session_id, turn_seq, harness, project, cwd, status, file_path, created_at, updated_at)
               VALUES ('t-nofk', 'missing-sess', 1, 'agy', 'demo', '/tmp/demo', 'open', '/tmp/nofk.org', '2026-11-24T00:00:00Z', '2026-11-24T00:00:00Z')"))

            ;; Insert valid session, then verify CHECK and STRICT violations
            (ai-integration-db-upsert-session
             db :session-id "sess-strict" :harness "agy"
             :project "demo" :cwd tmp-dir)
            (should-error
             (sqlite-execute
              db
              "INSERT INTO turns (turn_id, session_id, turn_seq, harness, project, cwd, status, file_path, created_at, updated_at)
               VALUES ('t-bad-status', 'sess-strict', 1, 'agy', 'demo', '/tmp/demo', 'bogus', '/tmp/b1.org', '2026-11-24T00:00:00Z', '2026-11-24T00:00:00Z')"))
            (should-error
             (sqlite-execute
              db
              "INSERT INTO turns (turn_id, session_id, turn_seq, harness, project, cwd, status, file_path, created_at, updated_at)
               VALUES ('t-bad-seq', 'sess-strict', 0, 'agy', 'demo', '/tmp/demo', 'open', '/tmp/b2.org', '2026-11-24T00:00:00Z', '2026-11-24T00:00:00Z')"))
            (should-error
             (sqlite-execute
              db
              "INSERT INTO turns (turn_id, session_id, turn_seq, harness, project, cwd, status, file_path, input_modified, created_at, updated_at)
               VALUES ('t-bad-mod', 'sess-strict', 1, 'agy', 'demo', '/tmp/demo', 'open', '/tmp/b3.org', 'yes', '2026-11-24T00:00:00Z', '2026-11-24T00:00:00Z')")))

          ;; user_version < 1 must fail and close DB handle cleanly
          (write-region "PRAGMA user_version = 0;\n" nil bad-schema nil 'silent)
          (should-error
           (ai-integration-db-open (expand-file-name "bad.sqlite3" tmp-dir)
                                   bad-schema)))
      (delete-directory tmp-dir t))))

(ert-deftest test-ai-db-upsert-session-turn-lineage-and-status-transitions ()
  "Upsert, lineage queries, status transitions, stale path cleanup, and pruning work."
  (skip-unless (and (fboundp 'sqlite-available-p) (sqlite-available-p)))
  (let* ((tmp-dir (make-temp-file "ai-db-crud-" t))
         (db-path (expand-file-name "turns.sqlite3" tmp-dir))
         (cwd-dir (expand-file-name "proj-alpha" tmp-dir))
         (f1 (expand-file-name "turn-1.org" tmp-dir))
         (f2 (expand-file-name "turn-2.org" tmp-dir))
         (f3 (expand-file-name "turn-3.org" tmp-dir)))
    (make-directory cwd-dir t)
    (unwind-protect
        (ai-integration-db-with-db (db db-path)
          ;; Empty session defaults
          (should (= (ai-integration-db-next-turn-seq db "sess-1") 1))
          (should-not (ai-integration-db-latest-committed-turn db "sess-1"))

          ;; Upsert turn 1 (auto-upserts parent session first)
          (let ((t1 (ai-integration-db-upsert-turn
                     db
                     :turn-id "20261124-080000-000001"
                     :session-id "sess-1"
                     :turn-seq (ai-integration-db-next-turn-seq db "sess-1")
                     :harness "agy"
                     :project "proj-alpha"
                     :cwd (concat cwd-dir "/.")
                     :status "open"
                     :model "gemini-pro"
                     :step-index 1
                     :file-path (expand-file-name "./turn-1.org" tmp-dir)
                     :input-modified nil
                     :input-preview "Initial draft"
                     :transcript-path (expand-file-name "t.jsonl" tmp-dir)
                     :created-at "2026-11-24T08:00:00Z"
                     :updated-at "2026-11-24T08:00:00Z")))
            (should (equal (plist-get t1 :turn-id) "20261124-080000-000001"))
            (should (equal (plist-get t1 :cwd) (file-truename cwd-dir)))
            (should (equal (plist-get t1 :file-path) (file-truename f1)))
            (should (= (plist-get t1 :input-modified) 0))
            (should-not (plist-get t1 :committed-at)))

          ;; Session row created and transcript_path preserved on nil update
          (ai-integration-db-upsert-session
           db :session-id "sess-1" :harness "agy" :project "proj-alpha"
           :cwd cwd-dir :updated-at "2026-11-24T08:00:30Z")
          (let ((s1 (ai-integration-db-get-session db "sess-1")))
            (should (equal (plist-get s1 :transcript-path)
                           (file-truename (expand-file-name "t.jsonl" tmp-dir)))))

          ;; Still no committed turns
          (should-not (ai-integration-db-latest-committed-turn db "sess-1"))
          (should (= (ai-integration-db-next-turn-seq db "sess-1") 2))

          ;; Transition turn 1: open -> saved (input_modified = 1) -> committed
          (should (= (ai-integration-db-update-turn-status
                      db "20261124-080000-000001" "saved"
                      :input-modified t
                      :input-preview "Edited prompt"
                      :updated-at "2026-11-24T08:01:00Z")
                     1))
          (let ((saved (ai-integration-db-get-turn-by-file db f1)))
            (should (equal (plist-get saved :status) "saved"))
            (should (= (plist-get saved :input-modified) 1))
            (should (equal (plist-get saved :input-preview) "Edited prompt"))
            (should-not (plist-get saved :committed-at)))

          (should (= (ai-integration-db-update-turn-status
                      db "20261124-080000-000001" "committed"
                      :updated-at "2026-11-24T08:02:00Z")
                     1))
          (let ((committed (ai-integration-db-latest-committed-turn db "sess-1")))
            (should committed)
            (should (equal (plist-get committed :turn-id)
                           "20261124-080000-000001"))
            (should (stringp (plist-get committed :committed-at)))
            (should (= (plist-get committed :input-modified) 1)))

          ;; Child turns 2 (committed) and 3 (aborted) branching from turn 1
          (ai-integration-db-upsert-turn
           db
           :turn-id "20261124-080300-000002"
           :session-id "sess-1"
           :parent-turn-id "20261124-080000-000001"
           :turn-seq 2
           :harness "agy"
           :project "proj-alpha"
           :cwd cwd-dir
           :status "committed"
           :file-path f2
           :input-modified t
           :created-at "2026-11-24T08:03:00Z"
           :updated-at "2026-11-24T08:03:00Z"
           :committed-at "2026-11-24T08:03:30Z")
          (ai-integration-db-upsert-turn
           db
           :turn-id "20261124-080400-000003"
           :session-id "sess-1"
           :parent-turn-id "20261124-080000-000001"
           :turn-seq 3
           :harness "agy"
           :project "proj-alpha"
           :cwd cwd-dir
           :status "aborted"
           :file-path f3
           :created-at "2026-11-24T08:04:00Z"
           :updated-at "2026-11-24T08:04:00Z")

          ;; Lineage & query checks
          (should (= (ai-integration-db-next-turn-seq db "sess-1") 4))
          (should (equal (plist-get (ai-integration-db-latest-committed-turn db "sess-1")
                                    :turn-id)
                         "20261124-080300-000002"))
          (let ((children (ai-integration-db-turn-children db "20261124-080000-000001")))
            (should (= (length children) 2))
            (should (equal (mapcar (lambda (x) (plist-get x :turn-id)) children)
                           '("20261124-080300-000002" "20261124-080400-000003"))))
          (should (= (length (ai-integration-db-session-turns db "sess-1")) 3))
          (should (= (length (ai-integration-db-query-turns
                              db :harness "agy" :status "committed"))
                     2))
          (let ((paged (ai-integration-db-query-turns
                        db :session-id "sess-1" :limit 1 :offset 1)))
            (should (= (length paged) 1))
            (should (equal (plist-get (car paged) :turn-id)
                           "20261124-080300-000002")))
          (should (= (length (ai-integration-db-list-sessions db :harness "agy")) 1))

          ;; Stale file_path cleanup when a new turn reuses f3
          (ai-integration-db-upsert-turn
           db
           :turn-id "20261124-080500-000004"
           :session-id "sess-1"
           :turn-seq 4
           :harness "agy"
           :project "proj-alpha"
           :cwd cwd-dir
           :status "open"
           :file-path f3
           :created-at "2026-11-24T08:05:00Z"
           :updated-at "2026-11-24T08:05:00Z")
          (should-not (ai-integration-db-get-turn db "20261124-080400-000003"))
          (should (equal (plist-get (ai-integration-db-get-turn-by-file db f3) :turn-id)
                         "20261124-080500-000004"))

          ;; Prune turns older than 08:04:00Z restricted to committed (removes turn 1 and 2)
          (let ((pruned (ai-integration-db-prune-turns-older-than
                         db "2026-11-24T08:04:00Z" '("committed"))))
            (should (= (length pruned) 2))
            (should-not (ai-integration-db-get-turn db "20261124-080000-000001"))
            (should-not (ai-integration-db-get-turn db "20261124-080300-000002"))
            (should (ai-integration-db-get-turn db "20261124-080500-000004")))

          ;; Delete remaining turn by file
          (should (= (ai-integration-db-delete-turn-by-file db f3) 1))
          (should (= (ai-integration-db-delete-turn db "20261124-080500-000004") 0))
          (should-not (ai-integration-db-session-turns db "sess-1")))
      (delete-directory tmp-dir t))))

(ert-deftest test-ai-db-begin-immediate-rollback-and-retry ()
  "Explicit `BEGIN IMMEDIATE' rolls back on error and retries transient lock errors."
  (skip-unless (and (fboundp 'sqlite-available-p) (sqlite-available-p)))
  (let* ((tmp-dir (make-temp-file "ai-db-tx-" t))
         (db-path (expand-file-name "tx.sqlite3" tmp-dir)))
    (unwind-protect
        (ai-integration-db-with-db (db db-path)
          ;; Error inside transaction triggers ROLLBACK
          (should-error
           (ai-integration-db-with-transaction db
             (sqlite-execute
              db
              "INSERT INTO sessions (session_id, harness, project, cwd, created_at, updated_at)
               VALUES ('s-rb', 'agy', 'p', '/tmp/p', '2026-11-24T08:00:00Z', '2026-11-24T08:00:00Z')")
             (error "Simulated abort")))
          (should-not (ai-integration-db-get-session db "s-rb"))

          ;; Transient locked errors retry and succeed on attempt 3
          (let ((orig-exec (symbol-function 'sqlite-execute))
                (begin-calls 0))
            (cl-letf (((symbol-function 'sqlite-execute)
                       (lambda (handle sql &optional params)
                         (if (string= sql "BEGIN IMMEDIATE")
                             (progn
                               (setq begin-calls (1+ begin-calls))
                               (if (< begin-calls 3)
                                   (signal 'sqlite-locked-error
                                           '("database is locked"))
                                 (funcall orig-exec handle sql params)))
                           (funcall orig-exec handle sql params)))))
              (ai-integration-db-call-in-transaction
               db
               (lambda ()
                 (sqlite-execute
                  db
                  "INSERT INTO sessions (session_id, harness, project, cwd, created_at, updated_at)
                   VALUES ('s-retry', 'agy', 'p', '/tmp/p', '2026-11-24T08:00:00Z', '2026-11-24T08:00:00Z')"))
               3 0.001))
            (should (= begin-calls 3))
            (should (ai-integration-db-get-session db "s-retry")))

          ;; Real lock contention with second SQLite connection fails when retries=0,
          ;; then succeeds after first connection rolls back
          (let ((db2 (ai-integration-db-open db-path)))
            (unwind-protect
                (progn
                  (sqlite-execute db "PRAGMA busy_timeout = 10")
                  (sqlite-execute db2 "PRAGMA busy_timeout = 10")
                  (sqlite-execute db "BEGIN IMMEDIATE")
                  (should-error
                   (ai-integration-db-call-in-transaction
                    db2 (lambda () nil) 0 0.001))
                  (sqlite-execute db "ROLLBACK")
                  (should (equal (ai-integration-db-call-in-transaction
                                  db2 (lambda () 'ok) 0 0.001)
                                 'ok)))
              (ai-integration-db-close db2))))
      (delete-directory tmp-dir t))))

(ert-deftest test-ai-db-python-dual-writer-parity ()
  "Python `staging.py' and Emacs `ai-integration-db.el' interoperate over WAL."
  (skip-unless (and (fboundp 'sqlite-available-p) (sqlite-available-p)))
  (let* ((root (test-ai-db--repo-root))
         (runner (cond
                  ((executable-find "uv") '("uv" "run" "--no-sync" "python"))
                  ((executable-find "python3") '("python3"))
                  (t nil))))
    (skip-unless runner)
    (let* ((tmp-dir (make-temp-file "ai-db-dual-" t))
           (cache-dir (expand-file-name "cache" tmp-dir))
           (cwd (expand-file-name "demo-proj" tmp-dir))
           (target (expand-file-name "agy-target.txt" tmp-dir))
           (script (expand-file-name "dual_check.py" tmp-dir))
           (db-path (expand-file-name "turns.sqlite3" cache-dir))
           (process-environment
            (cons (format "PYTHONPATH=%s" (expand-file-name "dist/src" root))
                  process-environment))
           (default-directory root))
      (make-directory cwd t)
      (write-region "" nil target nil 'silent)
      (unwind-protect
          (progn
            ;; Step 1: Python creates turn 1 via staging.prepare_turn
            (write-region
             (concat
              "import json, sys\n"
              "from pathlib import Path\n"
              "from agent_doc_transforms.pipelines import prepare_staging_for_profile\n"
              "p = prepare_staging_for_profile(\n"
              "    target_file=Path(sys.argv[1]),\n"
              "    cwd=Path(sys.argv[2]),\n"
              "    draft_text='hello from python',\n"
              "    message=None,\n"
              "    conversation_id='dual-sess-1',\n"
              "    cache_dir=Path(sys.argv[3]),\n"
              "    explicit_profile='chat-turn',\n"
              ")\n"
              "print(json.dumps({'turn_id': p.lineage.turn_id, 'file_path': str(p.open_file)}))\n")
             nil script nil 'silent)
            (let* ((out (with-temp-buffer
                          (let ((rc (apply #'call-process
                                           (car runner) nil t nil
                                           (append (cdr runner)
                                                   (list script target cwd cache-dir)))))
                            (should (= rc 0))
                            (buffer-string))))
                   (info (json-parse-string out :object-type 'plist))
                   (py-turn-id (plist-get info :turn_id))
                   (py-file-path (plist-get info :file_path)))
              (should (stringp py-turn-id))
              (should (file-exists-p db-path))

              ;; Step 2: Emacs reads Python's turn, commits it, and upserts turn 2
              (ai-integration-db-with-db (db db-path)
                (let ((fetched (ai-integration-db-get-turn db py-turn-id))
                      (by-file (ai-integration-db-get-turn-by-file db py-file-path)))
                  (should fetched)
                  (should (equal (plist-get fetched :status) "open"))
                  (should (= (plist-get fetched :input-modified) 0))
                  (should (equal (plist-get by-file :turn-id) py-turn-id)))
                (should (= (ai-integration-db-update-turn-status
                            db py-turn-id "committed"
                            :input-modified t
                            :input-preview "edited in emacs")
                           1))
                (let ((parent (ai-integration-db-latest-committed-turn db "dual-sess-1"))
                      (next-seq (ai-integration-db-next-turn-seq db "dual-sess-1")))
                  (should (equal (plist-get parent :turn-id) py-turn-id))
                  (should (= next-seq 2))
                  (ai-integration-db-upsert-turn
                   db
                   :turn-id "20261124-090000-abcdef"
                   :session-id "dual-sess-1"
                   :parent-turn-id (plist-get parent :turn-id)
                   :turn-seq next-seq
                   :harness "agy"
                   :project "demo-proj"
                   :cwd cwd
                   :status "open"
                   :file-path (expand-file-name "emacs-turn-2.org" tmp-dir)
                   :input-modified nil)))

              ;; Step 3: Python reads Emacs commit & next_turn_lineage
              (write-region
               (concat
                "import json, sys\n"
                "from pathlib import Path\n"
                "from agent_doc_transforms.storage.db import next_turn_lineage, open_turns_db\n"
                "conn = open_turns_db(Path(sys.argv[1]))\n"
                "try:\n"
                "    row = conn.execute('SELECT status, input_modified, committed_at FROM turns WHERE turn_id = ?', (sys.argv[2],)).fetchone()\n"
                "    lin = next_turn_lineage(Path(sys.argv[1]), 'dual-sess-1')\n"
                "    print(json.dumps({'status': row['status'], 'input_modified': row['input_modified'], 'committed_at': row['committed_at'], 'parent_turn_id': lin.parent_turn_id, 'next_seq': lin.turn_seq}))\n"
                "finally:\n"
                "    conn.close()\n")
               nil script nil 'silent)
              (let* ((verify-out (with-temp-buffer
                                 (let ((rc (apply #'call-process
                                                  (car runner) nil t nil
                                                  (append (cdr runner)
                                                          (list script db-path py-turn-id)))))
                                   (should (= rc 0))
                                   (buffer-string))))
                     (res (json-parse-string verify-out :object-type 'plist)))
                (should (equal (plist-get res :status) "committed"))
                (should (= (plist-get res :input_modified) 1))
                (should (stringp (plist-get res :committed_at)))
                (should (equal (plist-get res :parent_turn_id) py-turn-id))
                (should (= (plist-get res :next_seq) 3)))))
        (delete-directory tmp-dir t)))))

(ert-deftest test-ai-db-zero-core-internals-and-lexical-binding ()
  "`ai-integration-db.el' enables lexical-binding and avoids `ai-integration-core--*'."
  (let* ((root (test-ai-db--repo-root))
         (db-file (expand-file-name "dist/lisp/ai-integration/ai-integration-db.el" root)))
    (should (file-readable-p db-file))
    (with-temp-buffer
      (insert-file-contents db-file)
      (goto-char (point-min))
      (let ((line1 (buffer-substring-no-properties
                    (line-beginning-position) (line-end-position))))
        (should (string-prefix-p ";;; ai-integration-db.el ---" line1))
        (should (string-match-p "-\\*- lexical-binding: t; -\\*-" line1)))
      (should-not (re-search-forward "ai-integration-core--" nil t))
      (goto-char (point-min))
      (let ((reqs nil))
        (while (re-search-forward "^(require '\\([^)]+\\))" nil t)
          (push (match-string-no-properties 1) reqs))
        (should (cl-subsetp reqs
                            '("cl-lib" "seq" "sqlite" "subr-x" "ai-integration-core")
                            :test #'string=))))))

(provide 'test_ai_integration_db)
;;; test_ai_integration_db.el ends here
