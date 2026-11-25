;;; test_ai_integration_transforms.el --- ERT tests for ai-integration-transforms -*- lexical-binding: t; -*-

(require 'ert)
(require 'org)
(require 'ob-tangle)
(require 'ai-integration-transforms)

(ert-deftest test-ai-transforms-gfm-to-org-whole-buffer-in-place ()
  "Converting the whole buffer replaces text in place and switches to `org-mode'."
  (with-temp-buffer
    (text-mode)
    (insert "# Title\n\n- item one\n- **bold**\n")
    (let ((ai-integration-transforms-default-shift 0)
          (ai-integration-transforms-default-table-format "org"))
      (ai-integration-gfm-to-org))
    (should (derived-mode-p 'org-mode))
    (let ((text (buffer-string)))
      (should (string-match-p "^\\* Title$" text))
      (should (string-match-p "^- \\*bold\\*$" text)))))

(ert-deftest test-ai-transforms-gfm-to-org-active-region-in-place ()
  "Converting an active region replaces only the region and keeps major mode."
  (with-temp-buffer
    (text-mode)
    (insert "Before\n# Heading\nAfter\n")
    (let ((transient-mark-mode t)
          (ai-integration-transforms-default-shift 0))
      (goto-char (point-min))
      (forward-line 1)
      (set-mark (point))
      (forward-line 1)
      (activate-mark)
      (should (use-region-p))
      (ai-integration-gfm-to-org))
    (should (eq major-mode 'text-mode))
    (should (string-match-p "^Before\n\\* Heading\nAfter\n$" (buffer-string)))))

(ert-deftest test-ai-transforms-gfm-to-org-prefix-arg-output-buffer ()
  "With prefix arg, output goes to `*ai-integration-gfm-to-org*' in `org-mode'."
  (let ((out-name "*ai-integration-gfm-to-org*"))
    (when (get-buffer out-name)
      (kill-buffer out-name))
    (unwind-protect
        (with-temp-buffer
          (text-mode)
          (insert "# Section\n\nHello\n")
          (let ((orig (buffer-string))
                (ai-integration-transforms-default-shift 0))
            (cl-letf (((symbol-function 'display-buffer) #'ignore))
              (ai-integration-gfm-to-org '(4)))
            (should (string= (buffer-string) orig))
            (should (eq major-mode 'text-mode))
            (let ((out-buf (get-buffer out-name)))
              (should out-buf)
              (with-current-buffer out-buf
                (should (derived-mode-p 'org-mode))
                (should (string-match-p "^\\* Section$" (buffer-string)))))))
      (when (get-buffer out-name)
        (kill-buffer out-name)))))

(ert-deftest test-ai-transforms-gfm-to-org-table-format ()
  "Setting `ai-integration-transforms-default-table-format' selects table.el or org."
  (let ((md "| A | B |\n|---|---|\n| 1 | 2 |\n"))
    (with-temp-buffer
      (insert md)
      (let ((ai-integration-transforms-default-table-format "org"))
        (ai-integration-gfm-to-org))
      (should (string-match-p "^| A +| B +|$" (buffer-string))))
    (with-temp-buffer
      (insert md)
      (let ((ai-integration-transforms-default-table-format "table.el"))
        (ai-integration-gfm-to-org))
      (should (string-match-p "^\\+---" (buffer-string))))))

(ert-deftest test-ai-transforms-gfm-to-org-error-handling ()
  "Non-zero subprocess exit signals `user-error' containing stderr."
  (with-temp-buffer
    (insert "# Test\n")
    (let ((ai-integration-transforms-python-program
           (list (or (executable-find "python3") "python3")
                 "-c" "import sys; sys.stderr.write('boom stderr\\n'); sys.exit(2)")))
      ;; Override -m agent_doc_transforms by wrapping python3 -c that ignores trailing args
      (cl-letf (((symbol-function 'ai-integration-transforms--python-command)
                 (lambda ()
                   (cons (list (or (executable-find "python3") "python3")
                               "-c" "import sys; sys.stderr.write('boom stderr\\n'); sys.exit(2)")
                         nil))))
        (let ((err (should-error (ai-integration-gfm-to-org) :type 'user-error)))
          (should (string-match-p "boom stderr" (error-message-string err))))))))

(ert-deftest test-ai-transforms-minor-mode-and-keymap ()
  "Minor mode `ai-integration-doc-transforms-mode' toggles and binds `C-c C-t g'."
  (with-temp-buffer
    (should-not ai-integration-doc-transforms-mode)
    (ai-integration-doc-transforms-mode 1)
    (should ai-integration-doc-transforms-mode)
    (should (eq (keymap-lookup ai-integration-doc-transforms-mode-map "C-c C-t g")
                #'ai-integration-gfm-to-org))
    (ai-integration-doc-transforms-mode -1)
    (should-not ai-integration-doc-transforms-mode)))

(ert-deftest test-ai-transforms-detangle-roundtrip ()
  "Tangled `ai-integration-transforms.el' starts with lexical-binding and detangles cleanly."
  (let* ((tmp-dir (make-temp-file "ai-transforms-detangle-" t))
         (org-copy (expand-file-name "ai-integration.org" tmp-dir))
         (tx-copy (expand-file-name
                   "dist/lisp/ai-integration/ai-integration-transforms.el"
                   tmp-dir)))
    (unwind-protect
        (progn
          (copy-file (expand-file-name "ai-integration.org" default-directory)
                     org-copy t)
          (let ((default-directory tmp-dir))
            (org-babel-tangle-file org-copy)
            (should (file-exists-p tx-copy))
            (with-current-buffer (find-file-noselect tx-copy)
              (unwind-protect
                  (progn
                    (goto-char (point-min))
                    (should (string-prefix-p
                             ";;; ai-integration-transforms.el ---"
                             (buffer-substring-no-properties
                              (line-beginning-position) (line-end-position))))
                    (should (string-match-p
                             "-\\*- lexical-binding: t; -\\*-"
                             (buffer-substring-no-properties
                              (line-beginning-position) (line-end-position))))
                    (should (search-forward
                             "(defcustom ai-integration-transforms-default-shift 0"
                             nil t))
                    (replace-match
                     "(defcustom ai-integration-transforms-default-shift 1"
                     t t)
                    (save-buffer)
                    (org-babel-detangle))
                (kill-buffer (current-buffer))))
            (let ((org-buf (get-file-buffer org-copy)))
              (when org-buf
                (with-current-buffer org-buf (save-buffer))
                (kill-buffer org-buf)))
            (with-temp-buffer
              (insert-file-contents org-copy)
              (should (search-forward
                       "(defcustom ai-integration-transforms-default-shift 1"
                       nil t)))))
      (delete-directory tmp-dir t))))

(provide 'test_ai_integration_transforms)
;;; test_ai_integration_transforms.el ends here
