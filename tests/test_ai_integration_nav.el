;;; test_ai_integration_nav.el --- ERT tests for ai-integration-nav -*- lexical-binding: t; -*-

(require 'ert)
(require 'org)
(require 'ai-integration-core)
(require 'ai-integration-nav)

(defun test-ai-nav--make-turn-org (target cwd input-body)
  "Build a sample turn Org document targeting TARGET and CWD with INPUT-BODY."
  (format (concat "#+TITLE: AI Turn\n"
                  "#+AI_INTEGRATION_TARGET: %s\n"
                  "#+AI_INTEGRATION_CWD: %s\n\n"
                  "* Last Agent Message\n"
                  ":PROPERTIES:\n"
                  ":TURN_ID: 20261124-083000-112233\n"
                  ":MODEL: gemini-test\n"
                  ":END:\n"
                  "Intro reply.\n\n"
                  "** Child Heading One\n"
                  "Hidden child body one.\n\n"
                  "#+begin_src org\n"
                  "* Input\n"
                  "** Fake Src Heading\n"
                  "#+end_src\n\n"
                  "#+BEGIN_EXAMPLE\n"
                  "* Last Agent Message\n"
                  "** Fake Example Heading\n"
                  "#+END_EXAMPLE\n\n"
                  "#+begin_verbatim\n"
                  "* Input\n"
                  "** Fake Verbatim Heading\n"
                  "#+end_verbatim\n\n"
                  "** Child Heading Two\n"
                  "Hidden child body two.\n\n"
                  "*** Grandchild Heading\n"
                  "Deeply nested details.\n\n"
                  "* Input\n"
                  "%s\n"
                  "** Input Subheading\n"
                  "Should not be visited by message navigation.\n")
          target cwd input-body))

(ert-deftest test-ai-nav-section-bounds-and-in-section-p ()
  "Section bounds skip verbatim blocks and cleanly partition adjacent sections."
  (with-temp-buffer
    (insert (test-ai-nav--make-turn-org "/tmp/out.txt" "/tmp/proj" "Draft prompt."))
    (org-mode)
    (let ((msg-bounds (ai-integration-nav-section-bounds "Last Agent Message"))
          (input-bounds (ai-integration-nav-section-bounds "Input")))
      (should msg-bounds)
      (should input-bounds)
      (should (= (cdr msg-bounds) (car input-bounds)))
      (should (= (cdr input-bounds) (point-max)))
      (should-not (ai-integration-nav-section-bounds "Missing Heading"))
      (should-not (ai-integration-nav-section-bounds nil))
      (should-not (ai-integration-nav-section-bounds ""))
      ;; Real `* Input' starts at `(car input-bounds)', not inside #+begin_src
      (goto-char (car input-bounds))
      (should (looking-at-p "^\\* Input$"))
      (should (ai-integration-nav-in-section-p "Input"))
      (should-not (ai-integration-nav-in-section-p "Last Agent Message"))
      ;; Inside `* Last Agent Message'
      (goto-char (car msg-bounds))
      (should (ai-integration-nav-in-section-p "Last Agent Message"))
      (should-not (ai-integration-nav-in-section-p "Input"))
      ;; At `point-max' inside final section `* Input'
      (goto-char (point-max))
      (should (ai-integration-nav-in-section-p "Input")))))

(ert-deftest test-ai-nav-jump-and-toggle-preserve-positions ()
  "Jump and toggle commands save, restore, and reset per-section markers."
  (let* ((tmp-dir (make-temp-file "ai-nav-test-" t))
         (target (expand-file-name "target.txt" tmp-dir))
         (turn-file (expand-file-name "turn-nav.org" tmp-dir)))
    (unwind-protect
        (progn
          (write-region "" nil target nil 'silent)
          (write-region
           (test-ai-nav--make-turn-org target tmp-dir "Line one\nLine two")
           nil turn-file nil 'silent)
          (let ((buf (find-file-noselect turn-file)))
            (unwind-protect
                (with-current-buffer buf
                  (org-mode)
                  (ai-integration-core-setup-turn-buffer
                   (make-ai-integration-core-turn-context :harness "agy"))
                  (ai-integration-nav-mode 1)
                  ;; Starts inside `* Input'
                  (should (ai-integration-nav-in-section-p "Input"))
                  (goto-char (point-min))
                  (search-forward "Line one")
                  (let ((saved-input-pt (point)))
                    ;; Toggle jumps to `* Last Agent Message'
                    (ai-integration-nav-toggle-section)
                    (should (ai-integration-nav-in-section-p "Last Agent Message"))
                    (should (string= (org-get-heading t t t t)
                                     "Last Agent Message"))
                    ;; Move to a child heading inside `* Last Agent Message'
                    (should (ai-integration-nav-next-message-heading))
                    (should (string= (org-get-heading t t t t) "Child Heading One"))
                    (let ((saved-msg-pt (point)))
                      ;; Toggle back restores exact `* Input' position
                      (ai-integration-nav-toggle-section)
                      (should (= (point) saved-input-pt))
                      ;; Toggle again restores exact `* Last Agent Message' position
                      (ai-integration-nav-toggle-section)
                      (should (= (point) saved-msg-pt))
                      (should (string= (org-get-heading t t t t)
                                       "Child Heading One"))
                      ;; Reset clears saved markers and falls back to defaults
                      (ai-integration-nav-reset-positions)
                      (should-not ai-integration-nav--input-pos)
                      (should-not ai-integration-nav--last-message-pos)
                      (ai-integration-nav-jump-to-input)
                      (should (ai-integration-nav-in-section-p "Input"))
                      (should (save-excursion
                                (forward-line 0)
                                (looking-at-p "Should not be visited")))
                      ;; Reset again while in `* Input' so `jump-to-last-message' falls back to `(car bounds)'
                      (ai-integration-nav-reset-positions)
                      (ai-integration-nav-jump-to-last-message)
                      (should (string= (org-get-heading t t t t)
                                       "Last Agent Message")))
                    ;; Invalidated (killed) marker falls back cleanly
                    (setq-local ai-integration-nav--input-pos (make-marker))
                    (ai-integration-nav-jump-to-input)
                    (should (ai-integration-nav-in-section-p "Input"))))
              (when (buffer-live-p buf)
                (with-current-buffer buf (set-buffer-modified-p nil))
                (kill-buffer buf)))))
      (delete-directory tmp-dir t))))

(ert-deftest test-ai-nav-next-and-previous-message-heading-skip-verbatim ()
  "Next/previous message heading traversal skips src, example, and verbatim blocks."
  (with-temp-buffer
    (insert (test-ai-nav--make-turn-org "/tmp/out.txt" "/tmp/proj" "Prompt"))
    (org-mode)
    (ai-integration-core-apply-initial-folding)
    (ai-integration-core-goto-level1-heading "Last Agent Message")
    ;; Forward: Child Heading One -> Child Heading Two -> Grandchild Heading -> nil
    (should (ai-integration-nav-next-message-heading))
    (should (string= (org-get-heading t t t t) "Child Heading One"))
    (should (ai-integration-nav-next-message-heading))
    (should (string= (org-get-heading t t t t) "Child Heading Two"))
    (should-not (org-fold-folded-p (save-excursion
                                     (search-forward "Hidden child body two.")
                                     (point))))
    (should (ai-integration-nav-next-message-heading))
    (should (string= (org-get-heading t t t t) "Grandchild Heading"))
    (let ((at-last (point)))
      (should-not (ai-integration-nav-next-message-heading))
      (should (= (point) at-last)))
    ;; Backward: Grandchild -> Child Two -> Child One (skipping verbatim) -> nil
    (should (ai-integration-nav-previous-message-heading))
    (should (string= (org-get-heading t t t t) "Child Heading Two"))
    (should (ai-integration-nav-previous-message-heading))
    (should (string= (org-get-heading t t t t) "Child Heading One"))
    (let ((at-first (point)))
      (should-not (ai-integration-nav-previous-message-heading))
      (should (= (point) at-first)))
    ;; Calling previous-message-heading from `* Input' lands on last message subheading
    (ai-integration-nav-jump-to-input)
    (should (ai-integration-nav-previous-message-heading))
    (should (string= (org-get-heading t t t t) "Grandchild Heading"))))

(ert-deftest test-ai-nav-errors-on-missing-headings ()
  "Navigation commands signal `user-error' when required level-1 headings are missing."
  (with-temp-buffer
    (insert "* Other Heading\nBody.\n")
    (org-mode)
    (should-error (ai-integration-nav-jump-to-input) :type 'user-error)
    (should-error (ai-integration-nav-jump-to-last-message) :type 'user-error)
    (should-error (ai-integration-nav-next-message-heading) :type 'user-error)
    (should-error (ai-integration-nav-previous-message-heading) :type 'user-error))
  ;; In `* Input' with no `* Last Agent Message', toggle errors cleanly
  (with-temp-buffer
    (insert "* Input\nDraft.\n")
    (org-mode)
    (goto-char (point-max))
    (should-error (ai-integration-nav-toggle-section) :type 'user-error)))

(ert-deftest test-ai-nav-mode-keybindings-preserve-org-keys ()
  "`ai-integration-nav-mode' binds `C-c j i/o' and `C-c C-x j/n/N' while preserving Org keys."
  (with-temp-buffer
    (org-mode)
    (ai-integration-nav-mode 1)
    (should (eq (key-binding (kbd "C-c j i")) #'ai-integration-nav-jump-to-input))
    (should (eq (key-binding (kbd "C-c j o")) #'ai-integration-nav-jump-to-last-message))
    (should (eq (key-binding (kbd "C-c C-x j")) #'ai-integration-nav-toggle-section))
    (should (eq (key-binding (kbd "C-c C-x n")) #'ai-integration-nav-next-message-heading))
    (should (eq (key-binding (kbd "C-c C-x N")) #'ai-integration-nav-previous-message-heading))
    (should (eq (key-binding (kbd "C-c C-c")) #'org-ctrl-c-ctrl-c))
    (should (eq (key-binding (kbd "C-c '")) #'org-edit-special))
    (ai-integration-nav-mode -1)
    (should-not (eq (key-binding (kbd "C-c C-x j"))
                    #'ai-integration-nav-toggle-section))))

(provide 'test_ai_integration_nav)
;;; test_ai_integration_nav.el ends here
