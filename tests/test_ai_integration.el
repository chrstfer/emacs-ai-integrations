;;; test_ai_integration.el --- ERT tests for ai-integration packages -*- lexical-binding: t; -*-

(require 'ert)
(require 'cl-lib)
(require 'org)
(require 'ob-tangle)
(require 'my-utilities)
(require 'frame-param-handlers)
(require 'ai-integration)

(defun test-ai--make-staging (target cwd body)
  "Create a staging Org string targeting TARGET in CWD with Input BODY."
  (format (concat "#+TITLE: Antigravity Input\n"
                  "#+STARTUP: show2levels hidedrawers\n"
                  "#+AI_INTEGRATION_TARGET: %s\n"
                  "#+AI_INTEGRATION_CWD: %s\n\n"
                  "* Last Agent Message\n"
                  ":PROPERTIES:\n"
                  ":MODEL: gemini-test\n"
                  ":END:\n"
                  "** Child Heading One\n"
                  "Hidden child body one.\n\n"
                  "** Child Heading Two\n"
                  "Hidden child body two.\n\n\n"
                  "* Input\n%s")
          target cwd body))

(ert-deftest test-ai-derived-mode-isolates-cwd-dissociates-and-wraps ()
  "Staging buffer dissociates, renames with project, enables visual wrapping, and isolates cwd."
  (let* ((tmp-dir (make-temp-file "ai-test-" t))
         (target (expand-file-name "agy.txt" tmp-dir))
         (staging (expand-file-name "ai-integration-agy-work-20261123.org" tmp-dir))
         (other-org (expand-file-name "notes.org" tmp-dir))
         (cwd (expand-file-name "my-cool-project" tmp-dir)))
    (unwind-protect
        (progn
          (make-directory cwd t)
          (write-region "" nil target nil 'silent)
          (write-region (test-ai--make-staging target cwd "Existing draft\n")
                        nil staging nil 'silent)
          (write-region "* Regular Org Note\nBody.\n" nil other-org nil 'silent)
          (ai-integration-agy-enable)
          (let ((buf (find-file-noselect staging))
                (other-buf (find-file-noselect other-org)))
            (unwind-protect
                (progn
                  (with-current-buffer buf
                    (should (eq major-mode 'ai-integration-agy-org-mode))
                    (should ai-integration-agy-edit-mode)
                    (should visual-line-mode)
                    (when (fboundp 'visual-wrap-prefix-mode)
                      (should visual-wrap-prefix-mode))
                    (should (null buffer-file-name))
                    (should (equal ai-integration-agy--edit-file staging))
                    (should (string-prefix-p "*agy:my-cool-project*" (buffer-name)))
                    (should (equal default-directory (file-name-as-directory cwd)))
                    (should (= fill-column 120))
                    (should (file-exists-p staging))
                    (should (string= (buffer-substring-no-properties
                                      (line-beginning-position) (line-end-position))
                                     "Existing draft"))
                    ;; Save mid-edit persists edits back to staging file in edits/
                    (insert " + saved mid-edit")
                    (ai-integration-agy-save-edit)
                    (should-not (buffer-modified-p))
                    (should (string-match-p "saved mid-edit"
                                            (with-temp-buffer
                                              (insert-file-contents staging)
                                              (buffer-string))))
                    ;; Verify property drawer and child heading body are folded
                    (save-excursion
                      (goto-char (point-min))
                      (should (search-forward ":MODEL: gemini-test" nil t))
                      (should (org-fold-folded-p (point)))
                      (should (search-forward "Hidden child body one." nil t))
                      (should (org-fold-folded-p (point)))))
                  ;; Regular Org file must NOT inherit agy mode or agy cwd
                  (with-current-buffer other-buf
                    (should (eq major-mode 'org-mode))
                    (should-not ai-integration-agy-edit-mode)
                    (should (equal default-directory (file-name-as-directory tmp-dir)))))
              (dolist (b (list buf other-buf))
                (when (buffer-live-p b)
                  (with-current-buffer b (set-buffer-modified-p nil))
                  (kill-buffer b))))))
      (delete-directory tmp-dir t))))

(ert-deftest test-ai-commit-trims-whitespace-reduces-headings-and-saves-edit ()
  "Commit saves edit snapshot, trims whitespace, reduces headings by 1, and never raises frames."
  (let* ((tmp-dir (make-temp-file "ai-commit-" t))
         (target (expand-file-name "agy.txt" tmp-dir))
         (staging (expand-file-name "ai-integration-agy-commit.org" tmp-dir))
         (done-called nil)
         (raise-flag-seen :unset)
         (switch-called nil))
    (unwind-protect
        (progn
          (write-region "original" nil target nil 'silent)
          (write-region
           (test-ai--make-staging
            target tmp-dir
            (concat "\n   Prompt line 1\n\n"
                    "** Top Section\n"
                    "Details here.\n\n"
                    "*** Nested Section\n"
                    "#+begin_src org\n"
                    "** Keep stars inside src block\n"
                    "#+end_src\n"))
           nil staging nil 'silent)
          (ai-integration-agy-enable)
          (let ((buf (find-file-noselect staging)))
            (with-current-buffer buf
              (goto-char (point-max))
              (insert "\nFinal line   \n\n")
              (setq-local server-buffer-clients (list 'fake-client))
              (cl-letf (((symbol-function 'server-buffer-done)
                         (lambda (b)
                           (setq done-called b)
                           (setq raise-flag-seen server-raise-frame)
                           (list nil nil)))
                        ((symbol-function 'server-switch-buffer)
                         (lambda (&rest _)
                           (setq switch-called t))))
                (ai-integration-agy-commit)))
            (should (eq done-called buf))
            (should (null raise-flag-seen))
            (should-not switch-called)
            (should-not (buffer-live-p buf))
            ;; Persistent edit file updated on commit
            (should (string-match-p "Final line"
                                    (with-temp-buffer
                                      (insert-file-contents staging)
                                      (buffer-string))))
            ;; Target .txt has leading/trailing whitespace stripped and headings reduced
            (should (string= (with-temp-buffer
                               (insert-file-contents target)
                               (buffer-string))
                             (concat "Prompt line 1\n\n"
                                     "* Top Section\n"
                                     "Details here.\n\n"
                                     "** Nested Section\n"
                                     "#+begin_src org\n"
                                     "** Keep stars inside src block\n"
                                     "#+end_src\n\n"
                                     "Final line")))))
      (delete-directory tmp-dir t))))

(ert-deftest test-ai-navigation-between-message-and-input ()
  "Navigation commands jump between Last Agent Message subheadings and Input preserving position."
  (let* ((tmp-dir (make-temp-file "ai-nav-" t))
         (target (expand-file-name "agy.txt" tmp-dir))
         (staging (expand-file-name "ai-integration-agy-nav.org" tmp-dir)))
    (unwind-protect
        (progn
          (write-region "" nil target nil 'silent)
          (write-region (test-ai--make-staging target tmp-dir "My draft line\n")
                        nil staging nil 'silent)
          (ai-integration-agy-enable)
          (let ((buf (find-file-noselect staging)))
            (unwind-protect
                (with-current-buffer buf
                  ;; Starts in Input
                  (should (ai-integration-agy--in-section-p "Input"))
                  (let ((orig-input-pt (point)))
                    ;; Toggle jumps to Last Agent Message
                    (ai-integration-agy-toggle-section)
                    (should (ai-integration-agy--in-section-p "Last Agent Message"))
                    ;; Step through child headings
                    (ai-integration-agy-next-message-heading)
                    (should (string= (org-get-heading t t t t) "Child Heading One"))
                    (ai-integration-agy-next-message-heading)
                    (should (string= (org-get-heading t t t t) "Child Heading Two"))
                    (ai-integration-agy-previous-message-heading)
                    (should (string= (org-get-heading t t t t) "Child Heading One"))
                    ;; Toggle back restores Input point
                    (ai-integration-agy-toggle-section)
                    (should (= (point) orig-input-pt))
                    ;; Toggle again restores Child Heading One reading spot
                    (ai-integration-agy-toggle-section)
                    (should (string= (org-get-heading t t t t) "Child Heading One"))))
              (when (buffer-live-p buf)
                (with-current-buffer buf (set-buffer-modified-p nil))
                (kill-buffer buf)))))
      (delete-directory tmp-dir t))))

(ert-deftest test-ai-templates-directory-org-file-and-default ()
  "Templates load from directory and literate Org file, and default populates empty Input."
  (let* ((tmp-dir (make-temp-file "ai-tpl-" t))
         (tpl-dir (expand-file-name "tpls" tmp-dir))
         (tpl-file (expand-file-name "templates.org" tmp-dir))
         (target (expand-file-name "agy.txt" tmp-dir))
         (staging (expand-file-name "ai-integration-agy-tpl.org" tmp-dir)))
    (unwind-protect
        (progn
          (make-directory tpl-dir t)
          (write-region "From dir template\n" nil
                        (expand-file-name "dir-only.org" tpl-dir) nil 'silent)
          (write-region (concat "* review\n"
                                ":PROPERTIES:\n"
                                ":ID: tpl-review\n"
                                ":END:\n"
                                "** Review Checklist\n"
                                "- Check invariants.\n\n"
                                "* bugfix\n"
                                "Describe reproduction steps.\n")
                        nil tpl-file nil 'silent)
          (write-region "" nil target nil 'silent)
          (write-region (test-ai--make-staging target tmp-dir "")
                        nil staging nil 'silent)
          (let ((ai-integration-agy-template-directory tpl-dir)
                (ai-integration-agy-template-file tpl-file)
                (ai-integration-agy-default-template "review"))
            (should (equal (mapcar #'car (ai-integration-agy-list-templates))
                           '("dir-only" "review" "bugfix")))
            (ai-integration-agy-enable)
            (let ((buf (find-file-noselect staging)))
              (unwind-protect
                  (with-current-buffer buf
                    (should (string-match-p "Review Checklist"
                                            (ai-integration-agy-extract-input)))
                    (ai-integration-agy-replace-input-with-template "bugfix")
                    (should (string= (ai-integration-agy-extract-input)
                                     "Describe reproduction steps.")))
                (when (buffer-live-p buf)
                  (with-current-buffer buf (set-buffer-modified-p nil))
                  (kill-buffer buf))))))
      (delete-directory tmp-dir t))))

(ert-deftest test-ai-frame-param-handlers-and-utilities ()
  "frame-param-handlers dispatches string/symbol keys and my-utilities sizes fill-column."
  (let ((frame-param-handlers-alist nil)
        (seen nil)
        (frame (selected-frame)))
    (unwind-protect
        (progn
          (frame-param-handlers-register
           "custom-test-param"
           (lambda (f v) (setq seen (list f v))))
          (set-frame-parameter frame 'custom-test-param 42)
          (let ((dispatched (frame-param-handlers-apply frame t)))
            (should (member "custom-test-param" dispatched))
            (should (equal seen (list frame 42)))))
      (set-frame-parameter frame 'custom-test-param nil)
      (set-frame-parameter frame 'frame-param-handlers--applied nil)))
  (with-temp-buffer
    (let ((expected (max my-utilities-fill-column-minimum
                         (- (window-body-width) 4))))
      (should (= (my-utilities-set-fill-column-to-window-width) expected))
      (should (= fill-column expected)))))

(ert-deftest test-ai-keybindings-preserve-org-ctrl-c-ctrl-c-and-remap-save ()
  "Minor and derived modes bind commit, save, wrap toggle, and preserve C-c C-c."
  (with-temp-buffer
    (ai-integration-agy-org-mode)
    (should (eq (key-binding (kbd "C-c C-]")) #'ai-integration-agy-commit))
    (should (eq (key-binding (kbd "C-c C-k")) #'ai-integration-agy-abort))
    (should (eq (command-remapping #'server-edit) #'ai-integration-agy-commit))
    (should (eq (command-remapping #'save-buffer) #'ai-integration-agy-save-edit))
    (should (eq (key-binding (kbd "C-c C-x j")) #'ai-integration-agy-toggle-section))
    (should (eq (key-binding (kbd "C-c C-x W")) #'ai-integration-agy-toggle-visual-wrap))
    (should visual-line-mode)
    (when (fboundp 'visual-wrap-prefix-mode)
      (should (bound-and-true-p visual-wrap-prefix-mode)))
    (ai-integration-agy-toggle-visual-wrap)
    (should-not visual-line-mode)
    (when (fboundp 'visual-wrap-prefix-mode)
      (should-not (bound-and-true-p visual-wrap-prefix-mode)))
    (ai-integration-agy-toggle-visual-wrap)
    (should visual-line-mode)
    (when (fboundp 'visual-wrap-prefix-mode)
      (should (bound-and-true-p visual-wrap-prefix-mode)))
    (should (eq (key-binding (kbd "C-c j i")) #'ai-integration-agy-jump-to-input))
    (should (eq (key-binding (kbd "C-c j o")) #'ai-integration-agy-jump-to-last-message))
    (should (eq (key-binding (kbd "C-c C-x n")) #'ai-integration-agy-next-message-heading))
    (should (eq (key-binding (kbd "C-c C-x N")) #'ai-integration-agy-previous-message-heading))
    (should (eq (key-binding (kbd "C-c C-x t")) #'ai-integration-agy-insert-template))
    (should (eq (key-binding (kbd "C-c C-x k")) #'ai-integration-agy-insert-default-template))
    (should (eq (key-binding (kbd "C-c C-x w"))
                #'my-utilities-set-fill-column-to-window-width))
    (should (eq (key-binding (kbd "C-c C-c")) #'org-ctrl-c-ctrl-c))))

(ert-deftest test-ai-org-edit-special-save-updates-edit-file ()
  "`C-c '' edit followed by `org-edit-src-save' persists to the edit file cleanly."
  (let* ((tmp-dir (make-temp-file "ai-src-save-" t))
         (target (expand-file-name "agy.txt" tmp-dir))
         (edit-file (expand-file-name "ai-integration-agy-src.org" tmp-dir)))
    (unwind-protect
        (progn
          (write-region "" nil target nil 'silent)
          (write-region
           (test-ai--make-staging
            target tmp-dir
            "#+begin_src python\nx = 1\n#+end_src")
           nil edit-file nil 'silent)
          (ai-integration-agy-enable)
          (let ((buf (find-file-noselect edit-file)))
            (unwind-protect
                (with-current-buffer buf
                  (should-not buffer-file-name)
                  (goto-char (point-min))
                  (search-forward "x = 1")
                  (beginning-of-line)
                  (org-edit-special)
                  (let ((src-buf (current-buffer)))
                    (should (bound-and-true-p org-src-mode))
                    (erase-buffer)
                    (insert "x = 42\n")
                    (org-edit-src-save)
                    (org-edit-src-exit)
                    (should-not (buffer-live-p src-buf)))
                  (let ((saved (with-temp-buffer
                                 (insert-file-contents edit-file)
                                 (buffer-string))))
                    (should (string-match-p "x = 42" saved))))
              (when (buffer-live-p buf)
                (with-current-buffer buf (set-buffer-modified-p nil))
                (kill-buffer buf)))))
      (delete-directory tmp-dir t))))

(ert-deftest test-ai-sqlite-turns-ddl-opens-wal-and-checks-strict ()
  "`ai-integration-turns-db-open' loads shared turns.sql v1 with WAL and STRICT."
  (skip-unless (and (fboundp 'sqlite-available-p) (sqlite-available-p)))
  (let* ((tmp-dir (make-temp-file "ai-sqlite-" t))
         (db-path (expand-file-name "turns.sqlite3" tmp-dir))
         (db (ai-integration-turns-db-open db-path)))
    (unwind-protect
        (progn
          (should (equal (downcase (caar (sqlite-select db "PRAGMA journal_mode")))
                         "wal"))
          (should (= (caar (sqlite-select db "PRAGMA user_version")) 1))
          (should (= (caar (sqlite-select db "PRAGMA foreign_keys")) 1))
          (sqlite-execute db "BEGIN IMMEDIATE")
          (sqlite-execute
           db
           "INSERT INTO sessions (session_id, harness, project, cwd, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)"
           '("s1" "agy" "demo" "/tmp/demo" "2026-11-23T22:00:00Z" "2026-11-23T22:00:00Z"))
          (sqlite-execute
           db
           "INSERT INTO turns (turn_id, session_id, turn_seq, harness, project, cwd, status, file_path, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
           '("20261123-220000-abcdef" "s1" 1 "agy" "demo" "/tmp/demo" "open" "/tmp/t1.org" "2026-11-23T22:00:00Z" "2026-11-23T22:00:00Z"))
          (sqlite-execute db "COMMIT")
          (should (equal (caar (sqlite-select db "SELECT status FROM turns WHERE turn_id = ?"
                                              '("20261123-220000-abcdef")))
                         "open")))
      (sqlite-close db)
      (delete-directory tmp-dir t))))

(ert-deftest test-ai-detangle-roundtrip ()
  "Edits made in tangled files propagate back into ai-integration.org via org-babel-detangle."
  (let* ((tmp-dir (make-temp-file "ai-detangle-" t))
         (org-copy (expand-file-name "ai-integration.org" tmp-dir))
         (el-copy (expand-file-name "dist/lisp/ai-integration.el" tmp-dir)))
    (unwind-protect
        (progn
          (copy-file (expand-file-name "ai-integration.org" default-directory)
                     org-copy t)
          (let ((default-directory tmp-dir))
            (org-babel-tangle-file org-copy)
            (should (file-exists-p el-copy))
            (should (file-exists-p (expand-file-name "dist/lisp/my-utilities.el" tmp-dir)))
            (should (file-exists-p (expand-file-name "dist/lisp/frame-param-handlers.el" tmp-dir)))
            (with-current-buffer (find-file-noselect el-copy)
              (unwind-protect
                  (progn
                    (goto-char (point-min))
                    (should (search-forward "(defcustom ai-integration-agy-input-heading \"Input\"" nil t))
                    (replace-match "(defcustom ai-integration-agy-input-heading \"Prompt\"" t t)
                    (save-buffer)
                    (org-babel-detangle))
                (kill-buffer (current-buffer))))
            (let ((org-buf (get-file-buffer org-copy)))
              (when org-buf
                (with-current-buffer org-buf (save-buffer))
                (kill-buffer org-buf)))
            (with-temp-buffer
              (insert-file-contents org-copy)
              (should (search-forward "(defcustom ai-integration-agy-input-heading \"Prompt\"" nil t)))))
      (delete-directory tmp-dir t))))

(ert-deftest test-ai-agy-artifact-profiles-commit-verbatim-and-frame-handlers ()
  "Artifact profiles (`artifact-md' and `artifact-org') set up dissociated Org buffers via frame handlers and commit verbatim."
  (dolist (profile-str '("artifact-md" "artifact-org"))
    (let* ((tmp-dir (make-temp-file "ai-agy-artifact-" t))
           (target (expand-file-name
                    (if (string= profile-str "artifact-md") "doc.md" "doc.org")
                    tmp-dir))
           (staged (expand-file-name "staged.org" tmp-dir))
           (content (if (string= profile-str "artifact-md")
                        "---\nname: Artifact\n---\n\n* Section\n\n** Sub\n"
                      "#+TITLE: Artifact\n\n* Section\n\n** Sub\n")))
      (unwind-protect
          (progn
            (write-region "untouched" nil target nil 'silent)
            (write-region content nil staged nil 'silent)
            (ai-integration-agy--register-frame-handlers)
            (let ((buf (find-file-noselect staged))
                  (fake-frame (selected-frame)))
              (cl-letf (((symbol-function 'frame-selected-window)
                         (lambda (_f) (selected-window)))
                        ((symbol-function 'window-buffer)
                         (lambda (_w) buf)))
                (set-frame-parameter fake-frame 'ai-integration-target target)
                (ai-integration-agy--handle-profile-param fake-frame profile-str))
              (with-current-buffer buf
                (should (eq major-mode 'org-mode))
                (should (bound-and-true-p ai-integration-artifact-mode))
                (should (eq ai-integration-agy--profile (intern profile-str)))
                (should (equal ai-integration-agy--target-file target))
                (should-not buffer-file-name)
                (should-not (string-match-p "\\* Last Agent Message" (buffer-string)))
                (should-not (string-match-p "\\* Input" (buffer-string)))
                (let ((server-raise-frame t))
                  (cl-letf (((symbol-function 'server-buffer-done)
                             (lambda (_b) (list nil nil))))
                    (ai-integration-agy-commit))))
              (should-not (buffer-live-p buf))
              (should (string= (with-temp-buffer
                                 (insert-file-contents target)
                                 (buffer-string))
                               content))))
        (ai-integration-agy-disable)
        (delete-directory tmp-dir t)))))

(ert-deftest test-ai-archived-turn-sqlite-readonly-and-guards ()
  "Opening a committed or aborted turn in SQLite enables read-only mode and blocks commit/abort."
  (dolist (status '("committed" "aborted"))
    (let* ((tmp-dir (make-temp-file "ai-arch-db-" t))
           (db-path (expand-file-name "turns.sqlite3" tmp-dir))
           (target (expand-file-name "agy.txt" tmp-dir))
           (staging (expand-file-name "ai-integration-agy-arch.org" tmp-dir))
           (ai-integration-db-file db-path))
      (unwind-protect
          (progn
            (write-region "existing" nil target nil 'silent)
            (write-region
             (format (concat "#+TITLE: Antigravity Input\n"
                             "#+AI_INTEGRATION_TARGET: %s\n"
                             "#+AI_INTEGRATION_CWD: %s\n\n"
                             "* Last Agent Message\n"
                             ":PROPERTIES:\n"
                             ":TURN_ID: turn-arch-%s\n"
                             ":END:\n"
                             "Reply.\n\n"
                             "* Input\nDraft\n")
                     target tmp-dir status)
             nil staging nil 'silent)
            (ai-integration-db-call-with-db
             (lambda (db)
               (ai-integration-db-upsert-turn
                db
                :turn-id (format "turn-arch-%s" status)
                :session-id "sess-arch-1"
                :harness "agy"
                :project "proj"
                :cwd tmp-dir
                :file-path staging
                :turn-seq 1
                :status status))
             db-path)
            (ai-integration-agy-enable)
            (let ((buf (find-file-noselect staging)))
              (unwind-protect
                  (with-current-buffer buf
                    (should ai-integration-agy--archived-p)
                    (should buffer-read-only)
                    (should (stringp header-line-format))
                    (should (string-match-p "\\[ARCHIVED" header-line-format))
                    (should-error (ai-integration-agy-commit) :type 'user-error)
                    (should-error (ai-integration-agy-abort) :type 'user-error))
                (when (buffer-live-p buf)
                  (with-current-buffer buf (set-buffer-modified-p nil))
                  (kill-buffer buf)))))
        (ai-integration-agy-disable)
        (delete-directory tmp-dir t)))))

(ert-deftest test-ai-archived-turn-missing-target-readonly-and-guards ()
  "Opening a turn with missing target and no server clients enables read-only mode and blocks commit/abort."
  (let* ((tmp-dir (make-temp-file "ai-arch-missing-" t))
         (db-path (expand-file-name "nonexistent.sqlite3" tmp-dir))
         (target (expand-file-name "missing-agy.txt" tmp-dir))
         (staging (expand-file-name "ai-integration-agy-missing.org" tmp-dir))
         (ai-integration-db-file db-path))
    (unwind-protect
        (progn
          (write-region (test-ai--make-staging target tmp-dir "Old prompt\n")
                        nil staging nil 'silent)
          (ai-integration-agy-enable)
          (let ((buf (find-file-noselect staging)))
            (unwind-protect
                (with-current-buffer buf
                  (should ai-integration-agy--archived-p)
                  (should buffer-read-only)
                  (should (stringp header-line-format))
                  (should (string-match-p "\\[ARCHIVED" header-line-format))
                  (should-error (ai-integration-agy-commit) :type 'user-error)
                  (should-error (ai-integration-agy-abort) :type 'user-error))
              (when (buffer-live-p buf)
                (with-current-buffer buf (set-buffer-modified-p nil))
                (kill-buffer buf)))))
      (ai-integration-agy-disable)
      (delete-directory tmp-dir t))))

(ert-deftest test-ai-agy-inactive-mark-seeded-and-dedup-on-reopen ()
  "Opening an agy turn buffer seeds an inactive mark and deduplicates on reopen."
  (let* ((transient-mark-mode t)
         (tmp-dir (make-temp-file "ai-agy-dedup-" t))
         (target (expand-file-name "agy.txt" tmp-dir))
         (staging (expand-file-name "ai-integration-agy-dedup.org" tmp-dir))
         (buf1 nil)
         (buf2 nil))
    (unwind-protect
        (progn
          (write-region "placeholder" nil target nil 'silent)
          (write-region (test-ai--make-staging target tmp-dir "Initial draft\n")
                        nil staging nil 'silent)
          (ai-integration-agy-enable)
          (setq buf1 (find-file-noselect staging))
          (with-current-buffer buf1
            (should (mark t))
            (should-not (use-region-p))
            (should (consp (call-interactively
                            (lambda (beg end)
                              (interactive "r")
                              (cons beg end)))))
            (goto-char (point-max))
            (insert "unsaved-agy-edit"))
          (setq buf2 (find-file-noselect staging))
          (should (eq buf1 buf2))
          (with-current-buffer buf1
            (should (string-match-p "unsaved-agy-edit" (buffer-string)))))
      (when (buffer-live-p buf1)
        (with-current-buffer buf1 (set-buffer-modified-p nil))
        (kill-buffer buf1))
      (ai-integration-agy-disable)
      (delete-directory tmp-dir t))))

(ert-deftest test-ai-agy-commit-and-abort-record-sqlite-status ()
  "Commit and abort record status transitions in `turns.sqlite3' and trigger read-only on reopen."
  (dolist (action '(commit abort))
    (let* ((tmp-dir (make-temp-file "ai-status-db-" t))
           (db-path (expand-file-name "turns.sqlite3" tmp-dir))
           (target (expand-file-name "agy.txt" tmp-dir))
           (staging (expand-file-name "ai-integration-agy-status.org" tmp-dir))
           (turn-id (format "turn-status-%s" action))
           (long-input (make-string 140 ?x))
           (ai-integration-db-file db-path))
      (unwind-protect
          (progn
            (write-region "existing" nil target nil 'silent)
            (write-region
             (format (concat "#+TITLE: Antigravity Input\n"
                             "#+AI_INTEGRATION_TARGET: %s\n"
                             "#+AI_INTEGRATION_CWD: %s\n\n"
                             "* Last Agent Message\n"
                             ":PROPERTIES:\n"
                             ":TURN_ID: %s\n"
                             ":END:\n"
                             "Reply.\n\n"
                             "* Input\n%s\n")
                     target tmp-dir turn-id long-input)
             nil staging nil 'silent)
            (ai-integration-db-call-with-db
             (lambda (db)
               (ai-integration-db-upsert-turn
                db
                :turn-id turn-id
                :session-id "sess-status-1"
                :harness "agy"
                :project "proj"
                :cwd tmp-dir
                :file-path staging
                :turn-seq 1
                :status "open"))
             db-path)
            (ai-integration-agy-enable)
            (let ((buf (find-file-noselect staging)))
              (unwind-protect
                  (with-current-buffer buf
                    (should-not ai-integration-agy--archived-p)
                    (should-not buffer-read-only)
                    (cl-letf (((symbol-function 'server-buffer-done)
                               (lambda (_b) (list nil nil))))
                      (if (eq action 'commit)
                          (ai-integration-agy-commit)
                        (ai-integration-agy-abort))))
                (when (buffer-live-p buf)
                  (with-current-buffer buf (set-buffer-modified-p nil))
                  (kill-buffer buf))))
            (let ((row (ai-integration-db-call-with-db
                        (lambda (db)
                          (ai-integration-db-get-turn db turn-id))
                        db-path)))
              (if (eq action 'commit)
                  (progn
                    (should (equal (plist-get row :status) "committed"))
                    (should (equal (plist-get row :input-preview)
                                   (substring long-input 0 120)))
                    (should (= (plist-get row :input-modified) 1))
                    (should (plist-get row :committed-at)))
                (should (equal (plist-get row :status) "aborted"))))
            (let ((reopened (find-file-noselect staging)))
              (unwind-protect
                  (with-current-buffer reopened
                    (should ai-integration-agy--archived-p)
                    (should buffer-read-only))
                (when (buffer-live-p reopened)
                  (with-current-buffer reopened (set-buffer-modified-p nil))
                  (kill-buffer reopened)))))
        (ai-integration-agy-disable)
        (delete-directory tmp-dir t)))))

(provide 'test_ai_integration)
;;; test_ai_integration.el ends here
