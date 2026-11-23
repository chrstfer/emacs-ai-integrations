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
                  "** Child Heading\n"
                  "Hidden child body.\n\n\n"
                  "* Input\n%s")
          target cwd body))

(ert-deftest test-ai-derived-mode-isolates-cwd-and-folds-last-message ()
  "Opening an agy staging file activates derived mode without leaking cwd to other Org files."
  (let* ((tmp-dir (make-temp-file "ai-test-" t))
         (target (expand-file-name "agy.txt" tmp-dir))
         (staging (expand-file-name "ai-integration-agy-1234.org" tmp-dir))
         (other-org (expand-file-name "notes.org" tmp-dir))
         (cwd (expand-file-name "work" tmp-dir)))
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
                    (should (equal default-directory (file-name-as-directory cwd)))
                    (should (= fill-column 120))
                    (should-not make-backup-files)
                    (should-not auto-save-default)
                    (should (string= (buffer-substring-no-properties
                                      (line-beginning-position) (line-end-position))
                                     "Existing draft"))
                    ;; Verify property drawer and child heading body are folded
                    (save-excursion
                      (goto-char (point-min))
                      (should (search-forward ":MODEL: gemini-test" nil t))
                      (should (org-fold-folded-p (point)))
                      (should (search-forward "Hidden child body." nil t))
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

(ert-deftest test-ai-commit-reduces-heading-levels-and-suppresses-raise ()
  "Commit reduces heading levels under `* Input' by 1 (skipping src blocks) and never raises frames."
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
            (concat "Prompt line 1\n\n"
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
            (should (string= (with-temp-buffer
                               (insert-file-contents target)
                               (buffer-string))
                             (concat "Prompt line 1\n\n"
                                     "* Top Section\n"
                                     "Details here.\n\n"
                                     "** Nested Section\n"
                                     "#+begin_src org\n"
                                     "** Keep stars inside src block\n"
                                     "#+end_src\n")))))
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
                                     "Describe reproduction steps.\n")))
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

(ert-deftest test-ai-keybindings-preserve-org-ctrl-c-ctrl-c ()
  "Minor mode binds commit, abort, templates, and fill-column without overriding C-c C-c."
  (with-temp-buffer
    (org-mode)
    (ai-integration-agy-edit-mode 1)
    (should (eq (key-binding (kbd "C-c C-]")) #'ai-integration-agy-commit))
    (should (eq (key-binding (kbd "C-c C-k")) #'ai-integration-agy-abort))
    (should (eq (command-remapping #'server-edit) #'ai-integration-agy-commit))
    (should (eq (key-binding (kbd "C-c C-x t")) #'ai-integration-agy-insert-template))
    (should (eq (key-binding (kbd "C-c C-x w"))
                #'my-utilities-set-fill-column-to-window-width))
    (should (eq (key-binding (kbd "C-c C-c")) #'org-ctrl-c-ctrl-c))))

(ert-deftest test-ai-detangle-roundtrip ()
  "Edits made in tangled files propagate back into ai-integration.org via org-babel-detangle."
  (let* ((tmp-dir (make-temp-file "ai-detangle-" t))
         (org-copy (expand-file-name "ai-integration.org" tmp-dir))
         (el-copy (expand-file-name "lisp/ai-integration.el" tmp-dir)))
    (unwind-protect
        (progn
          (copy-file (expand-file-name "ai-integration.org" default-directory)
                     org-copy t)
          (let ((default-directory tmp-dir))
            (org-babel-tangle-file org-copy)
            (should (file-exists-p el-copy))
            (should (file-exists-p (expand-file-name "lisp/my-utilities.el" tmp-dir)))
            (should (file-exists-p (expand-file-name "lisp/frame-param-handlers.el" tmp-dir)))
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

(provide 'test_ai_integration)
;;; test_ai_integration.el ends here
