;;; test_ai_integration_edit.el --- ERT tests for ai-integration-edit -*- lexical-binding: t; -*-

(require 'ert)
(require 'cl-lib)
(require 'org)
(require 'ai-integration-core)
(require 'ai-integration-edit)

(defun test-ai-edit--make-turn-org (target cwd body)
  "Build a sample Org turn document for TARGET, CWD, and Input BODY."
  (format (concat "#+TITLE: AI Turn\n"
                  "#+STARTUP: show2levels hidedrawers\n"
                  "#+AI_INTEGRATION_TARGET: %s\n"
                  "#+AI_INTEGRATION_CWD: %s\n\n"
                  "* Last Agent Message\n"
                  ":PROPERTIES:\n"
                  ":TURN_ID: 20261124-083000-112233\n"
                  ":SESSION_ID: sess-edit-1\n"
                  ":END:\n"
                  "Assistant reply.\n\n"
                  "#+begin_src org\n"
                  "* Input\n"
                  "Fake heading inside code fence.\n"
                  "#+end_src\n\n"
                  "* Input\n%s")
          target cwd body))

(ert-deftest test-ai-edit-save-edit-persists-and-clears-modified ()
  "Save-edit writes dissociated buffer to `turn-file', clears modified, and errors if unassociated."
  (let* ((tmp-dir (make-temp-file "ai-edit-save-" t))
         (target (expand-file-name "target.txt" tmp-dir))
         (turn-file (expand-file-name "nested/turn-01.org" tmp-dir)))
    (unwind-protect
        (progn
          (make-directory (file-name-directory turn-file) t)
          (write-region "" nil target nil 'silent)
          (write-region (test-ai-edit--make-turn-org target tmp-dir "Draft\n")
                        nil turn-file nil 'silent)
          (let ((buf (find-file-noselect turn-file)))
            (unwind-protect
                (with-current-buffer buf
                  (org-mode)
                  (ai-integration-core-setup-turn-buffer
                   (make-ai-integration-core-turn-context
                    :harness "agy"
                    :turn-file turn-file
                    :target-file target))
                  (ai-integration-edit-mode 1)
                  (should-not buffer-file-name)
                  (insert " appended")
                  (should (buffer-modified-p))
                  (should (equal (ai-integration-edit-save-edit) turn-file))
                  (should-not (buffer-modified-p))
                  (should (string-match-p
                           "Draft appended"
                           (with-temp-buffer
                             (insert-file-contents turn-file)
                             (buffer-string)))))
              (when (buffer-live-p buf)
                (with-current-buffer buf (set-buffer-modified-p nil))
                (kill-buffer buf))))
          (with-temp-buffer
            (should-error (ai-integration-edit-save-edit) :type 'user-error)))
      (delete-directory tmp-dir t))))

(ert-deftest test-ai-edit-org-edit-special-save-bridge ()
  "`C-c '' edit and `org-edit-src-save' persist via both `:save-fn' and fallback bridge."
  (dolist (with-save-fn '(t nil))
    (let* ((tmp-dir (make-temp-file "ai-edit-src-" t))
           (target (expand-file-name "target.txt" tmp-dir))
           (turn-file (expand-file-name "turn-src.org" tmp-dir)))
      (unwind-protect
          (progn
            (write-region "" nil target nil 'silent)
            (write-region
             (test-ai-edit--make-turn-org
              target tmp-dir
              "#+begin_src python\nval = 1\n#+end_src\n")
             nil turn-file nil 'silent)
            (let ((buf (find-file-noselect turn-file)))
              (unwind-protect
                  (with-current-buffer buf
                    (org-mode)
                    (ai-integration-core-setup-turn-buffer
                     (make-ai-integration-core-turn-context
                      :harness "agy"
                      :turn-file turn-file
                      :target-file target
                      :save-fn (when with-save-fn
                                 #'ai-integration-edit-save-edit)))
                    (ai-integration-edit-mode 1)
                    (should-not buffer-file-name)
                    (goto-char (point-min))
                    (should (search-forward "val = 1" nil t))
                    (beginning-of-line)
                    (org-edit-special)
                    (let ((src-buf (current-buffer)))
                      (should (bound-and-true-p org-src-mode))
                      (erase-buffer)
                      (insert "val = 77\n")
                      (org-edit-src-save)
                      (org-edit-src-exit)
                      (should-not (buffer-live-p src-buf)))
                    (should-not (buffer-modified-p))
                    (should (string-match-p
                             "val = 77"
                             (with-temp-buffer
                               (insert-file-contents turn-file)
                               (buffer-string)))))
                (when (buffer-live-p buf)
                  (with-current-buffer buf (set-buffer-modified-p nil))
                  (kill-buffer buf)))))
        (delete-directory tmp-dir t))))
  ;; Outside turn context, write-contents returns nil
  (with-temp-buffer
    (should-not (ai-integration-edit-write-contents))))

(ert-deftest test-ai-edit-extract-input-trims-and-reduces-headings ()
  "Extract-input trims outer whitespace, reduces headings, and preserves verbatim blocks."
  (with-temp-buffer
    (org-mode)
    (insert (test-ai-edit--make-turn-org
             "/tmp/target.txt" "/tmp"
             (concat "\n  Lead paragraph.\n\n"
                     "** Level Two\n"
                     "Body.\n\n"
                     "*** Level Three\n"
                     "#+BEGIN_SRC org\n"
                     "** Keep in src\n"
                     "#+begin_example\n"
                     "*** Keep nested example\n"
                     "#+end_example\n"
                     "#+END_SRC\n\n"
                     "#+begin_example\n"
                     "** Keep in example\n"
                     "#+end_example\n\n"
                     "#+begin_verbatim\n"
                     "*** Keep in verbatim\n"
                     "#+end_verbatim\n\n"
                     "Tail line.  \n\n")))
    (should (string= (ai-integration-edit-extract-input)
                     (concat "Lead paragraph.\n\n"
                             "* Level Two\n"
                             "Body.\n\n"
                             "** Level Three\n"
                             "#+BEGIN_SRC org\n"
                             "** Keep in src\n"
                             "#+begin_example\n"
                             "*** Keep nested example\n"
                             "#+end_example\n"
                             "#+END_SRC\n\n"
                             "#+begin_example\n"
                             "** Keep in example\n"
                             "#+end_example\n\n"
                             "#+begin_verbatim\n"
                             "*** Keep in verbatim\n"
                             "#+end_verbatim\n\n"
                             "Tail line.")))
    (let ((ai-integration-edit-reduce-input-headings nil))
      (should (string-match-p "^\\*\\* Level Two$"
                              (ai-integration-edit-extract-input)))))
  (with-temp-buffer
    (org-mode)
    (insert "* Last Agent Message\nOnly reply.\n")
    (should-error (ai-integration-edit-extract-input) :type 'user-error)))

(ert-deftest test-ai-edit-commit-writes-target-saves-turn-and-finishes-focus-safe ()
  "Commit saves turn file, writes reduced `* Input' to target, and finishes focus-safely."
  (let* ((tmp-dir (make-temp-file "ai-edit-commit-" t))
         (target (expand-file-name "out/target.txt" tmp-dir))
         (turn-file (expand-file-name "turn-commit.org" tmp-dir))
         (done-called nil)
         (raise-flag :unset)
         (switch-called nil))
    (unwind-protect
        (progn
          (write-region (test-ai-edit--make-turn-org
                         target tmp-dir
                         "\n** Heading\nPrompt text.\n")
                        nil turn-file nil 'silent)
          (let ((buf (find-file-noselect turn-file)))
            (with-current-buffer buf
              (org-mode)
              ;; Leave `:target-file' nil to test AI_INTEGRATION_TARGET keyword fallback
              (ai-integration-core-setup-turn-buffer
               (make-ai-integration-core-turn-context
                :harness "agy"
                :turn-file turn-file))
              (ai-integration-edit-mode 1)
              (goto-char (point-max))
              (insert "\nFinal line  \n")
              (setq-local server-buffer-clients (list 'fake-client))
              (cl-letf (((symbol-function 'server-buffer-done)
                         (lambda (b)
                           (setq done-called b)
                           (setq raise-flag server-raise-frame)
                           (list nil nil)))
                        ((symbol-function 'server-switch-buffer)
                         (lambda (&rest _)
                           (setq switch-called t))))
                (ai-integration-edit-commit)))
            (should (eq done-called buf))
            (should (null raise-flag))
            (should-not switch-called)
            (should-not (buffer-live-p buf))
            (should (string-match-p
                     "Final line"
                     (with-temp-buffer
                       (insert-file-contents turn-file)
                       (buffer-string))))
            (should (string= (with-temp-buffer
                               (insert-file-contents target)
                               (buffer-string))
                             "* Heading\nPrompt text.\n\nFinal line")))
          ;; Missing target errors cleanly
          (with-temp-buffer
            (org-mode)
            (insert "* Input\nText.\n")
            (should-error (ai-integration-edit-commit) :type 'user-error)))
      (delete-directory tmp-dir t))))

(ert-deftest test-ai-edit-abort-deletes-unmodified-retains-modified ()
  "Abort deletes unmodified turn files per ADR-0005 and retains modified ones."
  (let* ((tmp-dir (make-temp-file "ai-edit-abort-" t))
         (target (expand-file-name "target.txt" tmp-dir))
         (unmod-file (expand-file-name "turn-unmod.org" tmp-dir))
         (mod-file (expand-file-name "turn-mod.org" tmp-dir))
         (kept-file (expand-file-name "turn-kept.org" tmp-dir)))
    (unwind-protect
        (progn
          (write-region "keep-target" nil target nil 'silent)
          (dolist (f (list unmod-file mod-file kept-file))
            (write-region (test-ai-edit--make-turn-org target tmp-dir "Initial\n")
                          nil f nil 'silent))
          ;; 1. Unmodified `* Input' (even after editing `* Last Agent Message') -> deleted
          (let ((buf (find-file-noselect unmod-file))
                (done-called nil)
                (raise-flag :unset))
            (with-current-buffer buf
              (org-mode)
              (ai-integration-core-setup-turn-buffer
               (make-ai-integration-core-turn-context
                :harness "agy"
                :turn-file unmod-file
                :target-file target))
              (ai-integration-edit-mode 1)
              (save-excursion
                (goto-char (point-min))
                (should (search-forward "Assistant reply." nil t))
                (insert " (annotated)"))
              (should-not (ai-integration-core-input-modified-p))
              (setq-local server-buffer-clients (list 'fake-client))
              (cl-letf (((symbol-function 'server-buffer-done)
                         (lambda (b)
                           (setq done-called b)
                           (setq raise-flag server-raise-frame)
                           (list nil nil))))
                (ai-integration-edit-abort)))
            (should (eq done-called buf))
            (should (null raise-flag))
            (should-not (buffer-live-p buf))
            (should-not (file-exists-p unmod-file)))
          ;; 2. Modified `* Input' -> retained
          (let ((buf (find-file-noselect mod-file)))
            (with-current-buffer buf
              (org-mode)
              (ai-integration-core-setup-turn-buffer
               (make-ai-integration-core-turn-context
                :harness "agy"
                :turn-file mod-file
                :target-file target))
              (ai-integration-edit-mode 1)
              (insert " user change")
              (should (ai-integration-core-input-modified-p))
              (ai-integration-edit-abort))
            (should-not (buffer-live-p buf))
            (should (file-exists-p mod-file)))
          ;; 3. Unmodified with `ai-integration-edit-delete-unmodified-on-abort' nil -> retained
          (let ((ai-integration-edit-delete-unmodified-on-abort nil)
                (buf (find-file-noselect kept-file)))
            (with-current-buffer buf
              (org-mode)
              (ai-integration-core-setup-turn-buffer
               (make-ai-integration-core-turn-context
                :harness "agy"
                :turn-file kept-file
                :target-file target))
              (ai-integration-edit-mode 1)
              (ai-integration-edit-abort))
            (should-not (buffer-live-p buf))
            (should (file-exists-p kept-file)))
          ;; Target file must remain untouched by aborts
          (should (string= (with-temp-buffer
                             (insert-file-contents target)
                             (buffer-string))
                           "keep-target")))
      (delete-directory tmp-dir t))))

(ert-deftest test-ai-edit-mode-keybindings-preserve-org-keys ()
  "Minor mode binds commit, save, abort, optional header line, and preserves Org keys."
  (with-temp-buffer
    (org-mode)
    (setq-local header-line-format "custom-adapter-header")
    (let ((ai-integration-edit-header-line nil))
      (ai-integration-edit-mode 1)
      (should (equal header-line-format "custom-adapter-header"))
      (should (eq (key-binding (kbd "C-c C-]")) #'ai-integration-edit-commit))
      (should (eq (key-binding (kbd "C-c C-k")) #'ai-integration-edit-abort))
      (should (eq (command-remapping #'server-edit) #'ai-integration-edit-commit))
      (should (eq (command-remapping #'save-buffer) #'ai-integration-edit-save-edit))
      (should (eq (key-binding (kbd "C-c C-c")) #'org-ctrl-c-ctrl-c))
      (should (eq (key-binding (kbd "C-c '")) #'org-edit-special))
      (ai-integration-edit-mode -1)
      (should (equal header-line-format "custom-adapter-header"))))
  (with-temp-buffer
    (org-mode)
    (let ((ai-integration-edit-header-line "Turn: C-c C-] commit"))
      (ai-integration-edit-mode 1)
      (should (equal header-line-format "Turn: C-c C-] commit"))
      (ai-integration-edit-mode -1)
      (should-not header-line-format))))

(ert-deftest test-ai-edit-artifact-md-and-org-commit-verbatim ()
  "Artifact profiles (`artifact-md' and `artifact-org') commit full buffer verbatim without heading reduction."
  (dolist (profile '(artifact-md artifact-org))
    (let* ((tmp-dir (make-temp-file "ai-edit-artifact-" t))
           (target (expand-file-name
                    (if (eq profile 'artifact-md) "plan.md" "plan.org")
                    tmp-dir))
           (staged (expand-file-name "staged.org" tmp-dir))
           (content (if (eq profile 'artifact-md)
                        (concat "---\ntitle: Plan\n---\n\n"
                                "* Heading One\n\n"
                                "** Subheading Two\n\n"
                                "Body text.\n")
                      (concat "#+TITLE: Org Plan\n\n"
                              "* Top Section\n\n"
                              "** Nested Section\n\n"
                              "Body text.\n"))))
      (unwind-protect
          (progn
            (write-region "original-target" nil target nil 'silent)
            (write-region content nil staged nil 'silent)
            (let ((buf (find-file-noselect staged))
                  (done-called nil)
                  (raise-flag 'unset))
              (with-current-buffer buf
                (org-mode)
                (ai-integration-core-dissociate-buffer
                 "*artifact-test*" #'ai-integration-edit-write-contents)
                (setq-local ai-integration-core--context
                            (make-ai-integration-core-turn-context
                             :harness "agy"
                             :profile profile
                             :target-file target
                             :turn-file staged))
                (ai-integration-artifact-mode 1)
                (should-not buffer-file-name)
                (should (eq (key-binding (kbd "C-c C-]")) #'ai-integration-artifact-commit))
                (should (eq (key-binding (kbd "C-c C-k")) #'ai-integration-artifact-abort))
                (should (eq (command-remapping #'server-edit) #'ai-integration-artifact-commit))
                (should (eq (command-remapping #'save-buffer) #'ai-integration-artifact-save))
                (setq-local server-buffer-clients (list 'fake-client))
                (cl-letf (((symbol-function 'server-buffer-done)
                           (lambda (b)
                             (setq done-called b)
                             (setq raise-flag server-raise-frame)
                             (list nil nil))))
                  (ai-integration-edit-commit)))
              (should (eq done-called buf))
              (should (null raise-flag))
              (should-not (buffer-live-p buf))
              (should (string= (with-temp-buffer
                                 (insert-file-contents target)
                                 (buffer-string))
                               content))))
        (delete-directory tmp-dir t)))))

(ert-deftest test-ai-edit-readonly-guards-commit-and-abort ()
  "Commit and abort raise `user-error' when the turn buffer is read-only."
  (let* ((tmp-dir (make-temp-file "ai-edit-ro-" t))
         (target (expand-file-name "target.txt" tmp-dir))
         (turn-file (expand-file-name "turn-ro.org" tmp-dir)))
    (unwind-protect
        (progn
          (write-region "untouched" nil target nil 'silent)
          (write-region (test-ai-edit--make-turn-org target tmp-dir "Archived\n")
                        nil turn-file nil 'silent)
          (let ((buf (find-file-noselect turn-file)))
            (unwind-protect
                (with-current-buffer buf
                  (org-mode)
                  (ai-integration-core-setup-turn-buffer
                   (make-ai-integration-core-turn-context
                    :harness "agy"
                    :turn-file turn-file
                    :target-file target))
                  (ai-integration-edit-mode 1)
                  (read-only-mode 1)
                  (should-error (ai-integration-edit-commit) :type 'user-error)
                  (should-error (ai-integration-edit-abort) :type 'user-error)
                  (should (string= (with-temp-buffer
                                     (insert-file-contents target)
                                     (buffer-string))
                                   "untouched")))
              (when (buffer-live-p buf)
                (with-current-buffer buf (set-buffer-modified-p nil))
                (kill-buffer buf)))))
      (delete-directory tmp-dir t))))

(provide 'test_ai_integration_edit)
;;; test_ai_integration_edit.el ends here
