;;; test_ai_integration_templates.el --- ERT tests for ai-integration-templates -*- lexical-binding: t; -*-

(require 'ert)
(require 'cl-lib)
(require 'org)
(require 'ai-integration-core)
(require 'ai-integration-ui)
(require 'ai-integration-templates)

(ert-deftest test-ai-templates-default-org-file-auto-located ()
  "Default Org template file is auto-located and exposes the 5 starter templates."
  (should (stringp ai-integration-templates-org-file))
  (should (file-exists-p ai-integration-templates-org-file))
  (let ((ai-integration-templates-directory nil))
    (let ((entries (ai-integration-templates-list)))
      (should (= (length entries) 5))
      (dolist (name '("Bug Diagnosis"
                      "Architecture Review"
                      "Refactor Slice"
                      "Grilling Response"
                      "Test Plan"))
        (let ((plist (cdr (assoc name entries))))
          (should plist)
          (should (stringp (plist-get plist :body)))
          (should (not (string-empty-p (plist-get plist :body))))
          (should (equal (plist-get plist :source)
                         ai-integration-templates-org-file))
          (should (stringp (plist-get plist :preview)))
          (dolist (token '("{{project}}" "{{cwd}}" "{{date}}"
                           "{{model}}" "{{conversation_id}}"))
            (should (string-match-p (regexp-quote token)
                                    (plist-get plist :body)))))))))

(ert-deftest test-ai-templates-expand-pure-and-preserves-unknown ()
  "Pure placeholder expansion substitutes known tokens and preserves unknown ones."
  (let* ((ctx '((project . "demo-proj")
                (cwd . "/tmp/demo\\$1")
                (date . "2026-11-28")
                (model . "gemini-3-pro")
                (conversation_id . "conv-42")))
         (input "Proj={{project}} Cwd={{cwd}} Date={{date}} Model={{model}} Conv={{conversation_id}} Keep={{unknown_token}}")
         (out (ai-integration-templates-expand input ctx)))
    (should (equal out
                   "Proj=demo-proj Cwd=/tmp/demo\\$1 Date=2026-11-28 Model=gemini-3-pro Conv=conv-42 Keep={{unknown_token}}")))
  ;; String-keyed alist also works.
  (should (equal (ai-integration-templates-expand
                  "Hello {{project}} {{missing}}"
                  '(("project" . "alpha")))
                 "Hello alpha {{missing}}")))

(ert-deftest test-ai-templates-context-alist-reads-buffer-and-context ()
  "Context alist reads buffer keywords, Org properties, and turn context."
  (with-temp-buffer
    (insert "#+TITLE: AI Turn\n"
            "#+AI_INTEGRATION_CWD: /home/user/my-repo/\n\n"
            "* Last Agent Message\n"
            ":PROPERTIES:\n"
            ":MODEL: claude-opus\n"
            ":CONVERSATION_ID: sess-999\n"
            ":END:\n"
            "Reply body.\n\n"
            "* Input\n")
    (org-mode)
    (let ((alist (ai-integration-templates-context-alist)))
      (should (equal (alist-get 'cwd alist) "/home/user/my-repo"))
      (should (equal (alist-get 'project alist) "my-repo"))
      (should (equal (alist-get 'model alist) "claude-opus"))
      (should (equal (alist-get 'conversation_id alist) "sess-999"))
      (should (string-match-p "\\`[0-9]\\{4\\}-[0-9]\\{2\\}-[0-9]\\{2\\}\\'"
                              (alist-get 'date alist))))))

(ert-deftest test-ai-templates-list-directory-org-and-strip-properties ()
  "Template list merges directory files and Org headings, stripping `:PROPERTIES:'."
  (let* ((tmp-dir (make-temp-file "ai-templates-test-" t))
         (org-file (make-temp-file "ai-templates-org-" nil ".org"))
         (dir-org (expand-file-name "Dir One.org" tmp-dir))
         (dir-txt (expand-file-name "Dir Two.txt" tmp-dir))
         (ignored (expand-file-name "Ignore.md" tmp-dir))
         (override (expand-file-name "Heading One.txt" tmp-dir)))
    (unwind-protect
        (progn
          (write-region "From dir org.\nLine 2." nil dir-org nil 'silent)
          (write-region "From dir txt." nil dir-txt nil 'silent)
          (write-region "Ignored markdown." nil ignored nil 'silent)
          (write-region "Directory override body." nil override nil 'silent)
          (write-region
           (concat "#+TITLE: Custom\n\n"
                   "* Heading One\n"
                   ":PROPERTIES:\n"
                   ":CATEGORY: custom\n"
                   ":END:\n\n"
                   "Org heading one body.\n\n"
                   "* Heading Two\n"
                   ":PROPERTIES:\n"
                   ":ID: h2\n"
                   ":END:\n"
                   "First line of two.\n"
                   "#+begin_src org\n"
                   "* Fake Inside Src\n"
                   "#+end_src\n")
           nil org-file nil 'silent)
          (let ((ai-integration-templates-directory tmp-dir)
                (ai-integration-templates-org-file org-file))
            (let ((entries (ai-integration-templates-list)))
              (should (assoc "Dir One" entries))
              (should (assoc "Dir Two" entries))
              (should-not (assoc "Ignore" entries))
              (should-not (assoc "Fake Inside Src" entries))
              ;; Directory entry overrides Org heading of same name.
              (should (equal (plist-get (cdr (assoc "Heading One" entries)) :body)
                             "Directory override body."))
              ;; Org heading strips leading :PROPERTIES: drawer.
              (let ((h2 (cdr (assoc "Heading Two" entries))))
                (should h2)
                (should-not (string-match-p ":PROPERTIES:" (plist-get h2 :body)))
                (should (string-prefix-p "First line of two." (plist-get h2 :body)))
                (should (equal (plist-get h2 :preview) "First line of two."))))))
      (delete-directory tmp-dir t)
      (when (file-exists-p org-file)
        (delete-file org-file)))))

(ert-deftest test-ai-templates-insert-and-picker-annotations ()
  "Interactive insert uses `ai-integration-ui-pick' with preview annotations."
  (let* ((tmp-dir (make-temp-file "ai-templates-pick-" t))
         (org-file (expand-file-name "templates.org" tmp-dir)))
    (unwind-protect
        (progn
          (write-region "* Quick Prompt\nInspect {{project}} on {{date}}.\n"
                        nil org-file nil 'silent)
          (let ((ai-integration-templates-directory nil)
                (ai-integration-templates-org-file org-file)
                (seen-annotation nil))
            (cl-letf (((symbol-function 'completing-read)
                       (lambda (_prompt table &rest _)
                         (let* ((annot-fn (plist-get completion-extra-properties
                                                     :annotation-function))
                                (cands (all-completions "" table)))
                           (setq seen-annotation (funcall annot-fn (car cands)))
                           (car cands)))))
              (with-temp-buffer
                (insert "#+AI_INTEGRATION_CWD: /tmp/proj-x\n* Input\n")
                (org-mode)
                (goto-char (point-max))
                (call-interactively #'ai-integration-templates-insert)
                (should (stringp seen-annotation))
                (should (string-match-p "Inspect {{project}}" seen-annotation))
                (should (string-match-p "Inspect proj-x on [0-9-]+\\."
                                        (buffer-string)))))))
      (delete-directory tmp-dir t)
      (when (file-exists-p org-file)
        (delete-file org-file)))))

(ert-deftest test-ai-templates-replace-input-and-default-commands ()
  "Replace-input, insert-default, and maybe-apply-default behave cleanly."
  (let* ((tmp-dir (make-temp-file "ai-templates-cmd-" t))
         (org-file (expand-file-name "templates.org" tmp-dir)))
    (unwind-protect
        (progn
          (write-region "* Starter\nWork in {{project}} ({{model}}).\n"
                        nil org-file nil 'silent)
          (let ((ai-integration-templates-directory nil)
                (ai-integration-templates-org-file org-file)
                (ai-integration-templates-default "Starter"))
            ;; `replace-input' replaces `* Input' and preserves `* Last Agent Message'.
            (with-temp-buffer
              (insert "* Last Agent Message\n:PROPERTIES:\n:MODEL: m1\n:END:\nKeep me.\n\n"
                      "* Input\nOld input text.\n")
              (org-mode)
              (ai-integration-templates-replace-input "Starter")
              (should (string-match-p "Keep me\\." (buffer-string)))
              (should-not (string-match-p "Old input text\\." (buffer-string)))
              (should (string-match-p "Work in .* (m1)\\." (buffer-string)))
              (should (ai-integration-core-input-modified-p)))
            ;; `replace-input' errors when `* Input' is missing.
            (with-temp-buffer
              (insert "* Other\nBody\n")
              (org-mode)
              (should-error (ai-integration-templates-replace-input "Starter")
                            :type 'user-error))
            ;; `insert-default' inserts at point.
            (with-temp-buffer
              (insert "#+AI_INTEGRATION_PROJECT: alpha\n")
              (org-mode)
              (goto-char (point-max))
              (ai-integration-templates-insert-default)
              (should (string-match-p "Work in alpha ()\\." (buffer-string))))
            ;; `maybe-apply-default' applies only when `* Input' is empty.
            (with-temp-buffer
              (insert "#+AI_INTEGRATION_PROJECT: beta\n* Input\n")
              (org-mode)
              (should (ai-integration-templates-maybe-apply-default))
              (should (string-match-p "Work in beta ()\\." (buffer-string)))
              ;; Second call is a no-op because `* Input' is now non-empty.
              (should-not (ai-integration-templates-maybe-apply-default)))
            ;; `insert-default' errors when no default is configured.
            (let ((ai-integration-templates-default nil))
              (should-error (ai-integration-templates-insert-default)
                            :type 'user-error))))
      (delete-directory tmp-dir t)
      (when (file-exists-p org-file)
        (delete-file org-file)))))

(provide 'test_ai_integration_templates)
;;; test_ai_integration_templates.el ends here
