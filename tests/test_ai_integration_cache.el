;;; test_ai_integration_cache.el --- ERT tests for ai-integration-cache -*- lexical-binding: t; -*-

(require 'ert)
(require 'cl-lib)
(require 'ai-integration-core)
(require 'ai-integration-db)
(require 'ai-integration-ui)
(require 'ai-integration-cache)

(defun test-ai-cache--make-temp-dir (prefix)
  "Create a unique temporary directory with PREFIX."
  (make-temp-file prefix t))

(defun test-ai-cache--write-file (path content)
  "Write CONTENT to PATH, creating parent directories."
  (make-directory (file-name-directory path) t)
  (with-temp-file path
    (insert content))
  path)

(ert-deftest test-ai-cache-search-seam-s3-injection-and-validation ()
  "Seam S3 search invokes `ai-integration-cache-search-command' with opaque flags."
  ;; Auto-located executable exists in repo
  (let ((located (ai-integration-cache-locate-search-command)))
    (should (stringp located))
    (should (string-suffix-p "dist/bin/ai-turn-search" located))
    (should (file-executable-p located)))

  ;; Empty query errors
  (should-error (ai-integration-cache-search "") :type 'user-error)

  ;; Fake S3 command injection
  (let* ((tmp-dir (test-ai-cache--make-temp-dir "ai-cache-s3-"))
         (args-log (expand-file-name "args.txt" tmp-dir))
         (fake-cmd (expand-file-name "fake-search.sh" tmp-dir))
         (failing-cmd (expand-file-name "fail-search.sh" tmp-dir)))
    (unwind-protect
        (progn
          (test-ai-cache--write-file
           fake-cmd
           (format "#!/usr/bin/env bash
printf '%%s\\n' \"$@\" > %S
cat <<'JSON'
[
  {
    \"turn_id\": \"turn-001\",
    \"session_id\": \"sess-alpha\",
    \"file_path\": \"/tmp/turn-001.org\",
    \"line\": 42,
    \"snippet\": \"hello seam s3\"
  }
]
JSON
" args-log))
          (set-file-modes fake-cmd #o755)
          (test-ai-cache--write-file
           failing-cmd
           "#!/usr/bin/env bash\necho 'boom' >&2\nexit 2\n")
          (set-file-modes failing-cmd #o755)

          (let ((ai-integration-cache-search-command fake-cmd))
            (let ((matches (ai-integration-cache-search
                            "hello seam"
                            :harness "agy"
                            :project "demo"
                            :session "sess-alpha"
                            :limit 5
                            :cache-dir tmp-dir)))
              (should (= (length matches) 1))
              (let ((m (car matches)))
                (should (equal (plist-get m :turn-id) "turn-001"))
                (should (equal (plist-get m :session-id) "sess-alpha"))
                (should (equal (plist-get m :file-path) "/tmp/turn-001.org"))
                (should (eql (plist-get m :line) 42))
                (should (equal (plist-get m :snippet) "hello seam s3")))
              (with-temp-buffer
                (insert-file-contents args-log)
                (let ((argv (split-string (buffer-string) "\n" t)))
                  (should (equal argv
                                 (list "--query" "hello seam"
                                       "--format" "json"
                                       "--harness" "agy"
                                       "--project" "demo"
                                       "--session" "sess-alpha"
                                       "--limit" "5"
                                       "--cache-dir"
                                       (expand-file-name tmp-dir))))))))

          (let ((ai-integration-cache-search-command failing-cmd))
            (should-error (ai-integration-cache-search "hello"))))
      (delete-directory tmp-dir t))))

(ert-deftest test-ai-cache-query-turns-metadata-filters ()
  "Metadata queries delegate to `ai-integration-db-query-turns' with filters."
  (skip-unless (and (fboundp 'sqlite-available-p) (sqlite-available-p)))
  (let* ((tmp-dir (test-ai-cache--make-temp-dir "ai-cache-query-"))
         (db-path (expand-file-name "turns.sqlite3" tmp-dir))
         (f1 (expand-file-name "t1.org" tmp-dir))
         (f2 (expand-file-name "t2.org" tmp-dir))
         (f3 (expand-file-name "t3.org" tmp-dir)))
    (unwind-protect
        (progn
          (ai-integration-db-with-db (db db-path)
            (ai-integration-db-upsert-turn
             db :turn-id "t1" :session-id "s1" :turn-seq 1
             :harness "agy" :project "alpha" :cwd tmp-dir
             :status "committed" :file-path f1
             :input-preview "first"
             :created-at "2026-11-20T10:00:00Z"
             :updated-at "2026-11-20T10:00:00Z")
            (ai-integration-db-upsert-turn
             db :turn-id "t2" :session-id "s1" :parent-turn-id "t1" :turn-seq 2
             :harness "agy" :project "alpha" :cwd tmp-dir
             :status "aborted" :file-path f2
             :input-preview "second"
             :created-at "2026-11-21T10:00:00Z"
             :updated-at "2026-11-21T10:00:00Z")
            (ai-integration-db-upsert-turn
             db :turn-id "t3" :session-id "s2" :turn-seq 1
             :harness "codex" :project "beta" :cwd tmp-dir
             :status "committed" :file-path f3
             :input-preview "third"
             :created-at "2026-11-22T10:00:00Z"
             :updated-at "2026-11-22T10:00:00Z"))

          (should (= (length (ai-integration-cache-query-turns :db-path db-path)) 3))
          (let ((agy-committed
                 (ai-integration-cache-query-turns
                  :harness "agy" :status "committed" :db-path db-path)))
            (should (= (length agy-committed) 1))
            (should (equal (plist-get (car agy-committed) :turn-id) "t1")))
          (let ((limited
                 (ai-integration-cache-query-turns :limit 2 :db-path db-path)))
            (should (= (length limited) 2))
            (should (equal (plist-get (car limited) :turn-id) "t3"))))
      (delete-directory tmp-dir t))))

(ert-deftest test-ai-cache-group-by-lineage-branching ()
  "Lineage grouping nests children by `:parent-turn-id' across branching sessions."
  (let* ((turns
          (list
           '(:turn-id "t1" :session-id "s1" :parent-turn-id nil :turn-seq 1)
           '(:turn-id "t2" :session-id "s1" :parent-turn-id "t1" :turn-seq 2)
           '(:turn-id "t3" :session-id "s1" :parent-turn-id "t1" :turn-seq 3)
           '(:turn-id "t4" :session-id "s1" :parent-turn-id "t3" :turn-seq 4)
           '(:turn-id "b1" :session-id "s2" :parent-turn-id "t2" :turn-seq 1)
           '(:turn-id "b2" :session-id "s2" :parent-turn-id "b1" :turn-seq 2)))
         (groups (ai-integration-cache-group-by-lineage turns)))
    (should (= (length groups) 2))
    ;; Session s1: root t1 -> children (t2, t3); t3 -> child (t4)
    (let* ((g1 (nth 0 groups))
           (roots1 (plist-get g1 :roots))
           (r1 (car roots1))
           (c1 (plist-get r1 :children)))
      (should (equal (plist-get g1 :session-id) "s1"))
      (should (= (length roots1) 1))
      (should (equal (plist-get (plist-get r1 :turn) :turn-id) "t1"))
      (should (= (length c1) 2))
      (should (equal (plist-get (plist-get (nth 0 c1) :turn) :turn-id) "t2"))
      (should (null (plist-get (nth 0 c1) :children)))
      (should (equal (plist-get (plist-get (nth 1 c1) :turn) :turn-id) "t3"))
      (let ((c3 (plist-get (nth 1 c1) :children)))
        (should (= (length c3) 1))
        (should (equal (plist-get (plist-get (car c3) :turn) :turn-id) "t4"))))
    ;; Session s2: b1 has parent t2 in s1, so b1 is root of s2 with child b2
    (let* ((g2 (nth 1 groups))
           (roots2 (plist-get g2 :roots))
           (r2 (car roots2))
           (c2 (plist-get r2 :children)))
      (should (equal (plist-get g2 :session-id) "s2"))
      (should (= (length roots2) 1))
      (should (equal (plist-get (plist-get r2 :turn) :turn-id) "b1"))
      (should (= (length c2) 1))
      (should (equal (plist-get (plist-get (car c2) :turn) :turn-id) "b2")))))

(ert-deftest test-ai-cache-prune-max-age-and-delete-files ()
  "Pruning removes stale turns by age/status and optionally deletes files."
  (skip-unless (and (fboundp 'sqlite-available-p) (sqlite-available-p)))
  (let* ((tmp-dir (test-ai-cache--make-temp-dir "ai-cache-prune-"))
         (db-path (expand-file-name "turns.sqlite3" tmp-dir))
         (old-abort (test-ai-cache--write-file
                     (expand-file-name "old-abort.org" tmp-dir) "* Input\nold\n"))
         (old-commit (test-ai-cache--write-file
                      (expand-file-name "old-commit.org" tmp-dir) "* Input\nkeep\n"))
         (fresh-abort (test-ai-cache--write-file
                       (expand-file-name "fresh-abort.org" tmp-dir) "* Input\nfresh\n"))
         (now-iso (format-time-string "%Y-%m-%dT%H:%M:%SZ" (current-time) t)))
    (unwind-protect
        (progn
          (ai-integration-db-with-db (db db-path)
            (ai-integration-db-upsert-turn
             db :turn-id "t-old-abort" :session-id "s1" :turn-seq 1
             :harness "agy" :project "demo" :cwd tmp-dir
             :status "aborted" :file-path old-abort
             :created-at "2020-01-01T00:00:00Z"
             :updated-at "2020-01-01T00:00:00Z")
            (ai-integration-db-upsert-turn
             db :turn-id "t-old-commit" :session-id "s1" :turn-seq 2
             :harness "agy" :project "demo" :cwd tmp-dir
             :status "committed" :file-path old-commit
             :created-at "2020-01-01T00:00:00Z"
             :updated-at "2020-01-01T00:00:00Z")
            (ai-integration-db-upsert-turn
             db :turn-id "t-fresh-abort" :session-id "s1" :turn-seq 3
             :harness "agy" :project "demo" :cwd tmp-dir
             :status "aborted" :file-path fresh-abort
             :created-at now-iso
             :updated-at now-iso))

          ;; Prune aborted turns older than 10 days with file deletion
          (let ((pruned (ai-integration-cache-prune
                         :max-age-days 10
                         :statuses '("aborted")
                         :delete-files t
                         :db-path db-path)))
            (should (= (length pruned) 1))
            (should (equal (plist-get (car pruned) :turn-id) "t-old-abort"))
            (should-not (file-exists-p old-abort))
            (should (file-exists-p old-commit))
            (should (file-exists-p fresh-abort)))

          ;; Remaining turns in DB: t-old-commit and t-fresh-abort
          (let ((remaining (ai-integration-cache-query-turns :db-path db-path)))
            (should (= (length remaining) 2))))
      (delete-directory tmp-dir t))))

(ert-deftest test-ai-cache-rebuild-index-from-disk ()
  "Rebuilding index scans `<cache-dir>/<harness>/turns/<session>/*.org'."
  (skip-unless (and (fboundp 'sqlite-available-p) (sqlite-available-p)))
  (let* ((tmp-dir (test-ai-cache--make-temp-dir "ai-cache-rebuild-"))
         (db-path (expand-file-name "turns.sqlite3" tmp-dir))
         (t1-file (expand-file-name "agy/turns/sess-r1/001.org" tmp-dir))
         (t2-file (expand-file-name "agy/turns/sess-r1/002.org" tmp-dir)))
    (unwind-protect
        (progn
          (test-ai-cache--write-file
           t1-file
           "#+AI_INTEGRATION_TURN_ID: turn-r1
#+AI_INTEGRATION_SESSION_ID: sess-r1
#+AI_INTEGRATION_CWD: /tmp/my-project
:PROPERTIES:
:TURN_ID: turn-r1
:SESSION_ID: sess-r1
:TURN_SEQ: 1
:STATUS: committed
:MODEL: gemini-2.5-pro
:STEP_INDEX: 3
:CREATED_AT: 2026-11-25T12:00:00Z
:END:

* Input
First   prompt   line
")
          (test-ai-cache--write-file
           t2-file
           "#+AI_INTEGRATION_TURN_ID: turn-r2
#+AI_INTEGRATION_SESSION_ID: sess-r1
#+AI_INTEGRATION_CWD: /tmp/my-project
:PROPERTIES:
:TURN_ID: turn-r2
:SESSION_ID: sess-r1
:PARENT_TURN_ID: turn-r1
:TURN_SEQ: 2
:STATUS: saved
:CREATED_AT: 2026-11-25T12:05:00Z
:END:

* Input
Follow-up question
")
          (let ((count (ai-integration-cache-rebuild-index tmp-dir db-path)))
            (should (= count 2)))
          (let ((turns (ai-integration-cache-query-turns
                        :session-id "sess-r1" :db-path db-path)))
            (should (= (length turns) 2))
            (let ((r2 (cl-find "turn-r2" turns
                               :key (lambda (x) (plist-get x :turn-id))
                               :test #'equal))
                  (r1 (cl-find "turn-r1" turns
                               :key (lambda (x) (plist-get x :turn-id))
                               :test #'equal)))
              (should r1)
              (should r2)
              (should (equal (plist-get r1 :project) "my-project"))
              (should (equal (plist-get r1 :status) "committed"))
              (should (equal (plist-get r1 :model) "gemini-2.5-pro"))
              (should (eql (plist-get r1 :step-index) 3))
              (should (equal (plist-get r1 :input-preview) "First prompt line"))
              (should (equal (plist-get r2 :parent-turn-id) "turn-r1"))
              (should (equal (plist-get r2 :status) "saved"))
              (should (equal (plist-get r2 :input-preview) "Follow-up question")))))
      (delete-directory tmp-dir t))))

(ert-deftest test-ai-cache-interactive-browse-search-and-status ()
  "Interactive browse, search, and status commands integrate with `ai-integration-ui'."
  (skip-unless (and (fboundp 'sqlite-available-p) (sqlite-available-p)))
  (let* ((tmp-dir (test-ai-cache--make-temp-dir "ai-cache-ui-"))
         (db-path (expand-file-name "turns.sqlite3" tmp-dir))
         (turn-file (test-ai-cache--write-file
                     (expand-file-name "turn-ui.org" tmp-dir)
                     "line 1\nline 2 target\nline 3\n"))
         (fake-cmd (expand-file-name "fake-search.sh" tmp-dir)))
    (unwind-protect
        (progn
          (ai-integration-db-with-db (db db-path)
            (ai-integration-db-upsert-turn
             db :turn-id "t-ui" :session-id "sess-ui" :turn-seq 1
             :harness "agy" :project "demo" :cwd tmp-dir
             :status "committed" :file-path turn-file
             :input-preview "UI test turn"))

          ;; Status summary
          (let ((status (ai-integration-cache-status db-path)))
            (should (= (plist-get status :total-turns) 1))
            (should (= (plist-get status :session-count) 1))
            (should (= (cdr (assoc "committed" (plist-get status :by-status))) 1)))

          ;; Browse + select item opens file
          (let ((buf (ai-integration-cache-browse nil nil nil db-path)))
            (unwind-protect
                (with-current-buffer buf
                  (should (derived-mode-p 'ai-integration-ui-list-mode))
                  (goto-char (point-min))
                  (let ((opened nil))
                    (cl-letf (((symbol-function 'find-file)
                               (lambda (fp) (setq opened fp))))
                      (ai-integration-ui-select-item)
                      (should (equal opened (file-truename turn-file))))))
              (when (buffer-live-p buf)
                (kill-buffer buf))))

          ;; Interactive search + pick opens file at matched line
          (test-ai-cache--write-file
           fake-cmd
           (format "#!/usr/bin/env bash
cat <<JSON
[{\"turn_id\":\"t-ui\",\"session_id\":\"sess-ui\",\"file_path\":%S,\"line\":2,\"snippet\":\"line 2 target\"}]
JSON
" turn-file))
          (set-file-modes fake-cmd #o755)
          (let ((ai-integration-cache-search-command fake-cmd)
                (opened-buf nil))
            (cl-letf (((symbol-function 'completing-read)
                       (lambda (_prompt table &rest _)
                         (car (all-completions "" table)))))
              (let ((selected (ai-integration-cache-search-interactive
                               "target" nil nil nil tmp-dir)))
                (should (equal (plist-get selected :turn-id) "t-ui"))
                (setq opened-buf (find-buffer-visiting turn-file))
                (should opened-buf)
                (with-current-buffer opened-buf
                  (should (= (line-number-at-pos) 2)))
                (when (buffer-live-p opened-buf)
                  (kill-buffer opened-buf))))))
      (delete-directory tmp-dir t))))

(provide 'test_ai_integration_cache)
;;; test_ai_integration_cache.el ends here
