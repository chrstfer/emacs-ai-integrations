;;; test_my_ai_integration.el --- ERT tests for my-ai-integration -*- lexical-binding: t; -*-

(require 'ert)
(require 'org)
(require 'ob-tangle)
(require 'my-ai-integration)

(defun test-my-ai--make-staging (target cwd body)
  "Create a staging Org string targeting TARGET in CWD with Input BODY."
  (format (concat "#+TITLE: Antigravity Input\n"
                  "#+MY_AI_INTEGRATION_TARGET: %s\n"
                  "#+MY_AI_INTEGRATION_CWD: %s\n\n"
                  "* Last Agent Message\n"
                  ":PROPERTIES:\n"
                  ":MODEL: gemini-test\n"
                  ":END:\n\n"
                  "** Input\n"
                  "Nested heading named Input inside agent message.\n\n"
                  "* Input\n%s")
          target cwd body))

(ert-deftest test-my-ai-setup-default-directory-and-cursor ()
  "Opening a staging buffer sets default-directory, minor mode, and cursor in Input."
  (let* ((tmp-dir (make-temp-file "my-ai-test-" t))
         (target (expand-file-name "agy.txt" tmp-dir))
         (staging (expand-file-name "staging.org" tmp-dir))
         (cwd (expand-file-name "work" tmp-dir)))
    (unwind-protect
        (progn
          (make-directory cwd t)
          (write-region "" nil target nil 'silent)
          (write-region (test-my-ai--make-staging target cwd "Existing draft\n")
                        nil staging nil 'silent)
          (my-ai-integration-agy-enable)
          (let ((buf (find-file-noselect staging)))
            (unwind-protect
                (with-current-buffer buf
                  (should my-ai-integration-agy-edit-mode)
                  (should (equal default-directory (file-name-as-directory cwd)))
                  (should (equal my-ai-integration-agy--target-file target))
                  (should-not make-backup-files)
                  (should-not auto-save-default)
                  (should (string= (buffer-substring-no-properties
                                    (line-beginning-position) (line-end-position))
                                   "Existing draft")))
              (when (buffer-live-p buf)
                (with-current-buffer buf (set-buffer-modified-p nil))
                (kill-buffer buf)))))
      (my-ai-integration-agy-disable)
      (delete-directory tmp-dir t))))

(ert-deftest test-my-ai-commit-extracts-input-subtree-and-suppresses-raise ()
  "Commit writes verbatim Input subtree including subheadings and never raises frames."
  (let* ((tmp-dir (make-temp-file "my-ai-commit-" t))
         (target (expand-file-name "agy.txt" tmp-dir))
         (staging (expand-file-name "staging.org" tmp-dir))
         (done-called nil)
         (raise-flag-seen :unset)
         (switch-called nil))
    (unwind-protect
        (progn
          (write-region "original" nil target nil 'silent)
          (write-region (test-my-ai--make-staging
                         target tmp-dir
                         "Prompt line 1\n\n** User Subheading\nDetails here.\n")
                        nil staging nil 'silent)
          (my-ai-integration-agy-enable)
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
                (my-ai-integration-agy-commit)))
            (should (eq done-called buf))
            (should (null raise-flag-seen))
            (should-not switch-called)
            (should-not (buffer-live-p buf))
            (should (string= (with-temp-buffer
                               (insert-file-contents target)
                               (buffer-string))
                             "Prompt line 1\n\n** User Subheading\nDetails here.\n"))))
      (my-ai-integration-agy-disable)
      (delete-directory tmp-dir t))))

(ert-deftest test-my-ai-abort-leaves-target-untouched ()
  "Abort closes the staging buffer without changing the agy temp file."
  (let* ((tmp-dir (make-temp-file "my-ai-abort-" t))
         (target (expand-file-name "agy.txt" tmp-dir))
         (staging (expand-file-name "staging.org" tmp-dir)))
    (unwind-protect
        (progn
          (write-region "keep me" nil target nil 'silent)
          (write-region (test-my-ai--make-staging target tmp-dir "discarded text\n")
                        nil staging nil 'silent)
          (my-ai-integration-agy-enable)
          (let ((buf (find-file-noselect staging)))
            (with-current-buffer buf
              (insert "more unsaved edits")
              (my-ai-integration-agy-abort))
            (should-not (buffer-live-p buf))
            (should (string= (with-temp-buffer
                               (insert-file-contents target)
                               (buffer-string))
                             "keep me"))))
      (my-ai-integration-agy-disable)
      (delete-directory tmp-dir t))))

(ert-deftest test-my-ai-keybindings-preserve-org-ctrl-c-ctrl-c ()
  "Minor mode binds commit/abort/server-edit remap without overriding C-c C-c."
  (with-temp-buffer
    (org-mode)
    (my-ai-integration-agy-edit-mode 1)
    (should (eq (key-binding (kbd "C-c C-]")) #'my-ai-integration-agy-commit))
    (should (eq (key-binding (kbd "C-c C-k")) #'my-ai-integration-agy-abort))
    (should (eq (command-remapping #'server-edit) #'my-ai-integration-agy-commit))
    (should (eq (key-binding (kbd "C-c C-c")) #'org-ctrl-c-ctrl-c))))

(ert-deftest test-my-ai-detangle-roundtrip ()
  "Edits made in tangled files propagate back into the Org source via org-babel-detangle."
  (let* ((tmp-dir (make-temp-file "my-ai-detangle-" t))
         (org-copy (expand-file-name "my-ai-integration.org" tmp-dir))
         (el-copy (expand-file-name "my-ai-integration.el" tmp-dir)))
    (unwind-protect
        (progn
          (copy-file (expand-file-name "my-ai-integration.org" default-directory)
                     org-copy t)
          (let ((default-directory tmp-dir))
            (org-babel-tangle-file org-copy)
            (should (file-exists-p el-copy))
            (with-current-buffer (find-file-noselect el-copy)
              (unwind-protect
                  (progn
                    (goto-char (point-min))
                    (should (search-forward "(defcustom my-ai-integration-agy-input-heading \"Input\"" nil t))
                    (replace-match "(defcustom my-ai-integration-agy-input-heading \"Prompt\"" t t)
                    (save-buffer)
                    (org-babel-detangle))
                (kill-buffer (current-buffer))))
            (let ((org-buf (get-file-buffer org-copy)))
              (when org-buf
                (with-current-buffer org-buf (save-buffer))
                (kill-buffer org-buf)))
            (with-temp-buffer
              (insert-file-contents org-copy)
              (should (search-forward "(defcustom my-ai-integration-agy-input-heading \"Prompt\"" nil t)))))
      (delete-directory tmp-dir t))))

(provide 'test_my_ai_integration)
;;; test_my_ai_integration.el ends here
