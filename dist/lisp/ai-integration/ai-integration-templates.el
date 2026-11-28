;;; ai-integration-templates.el --- Prompt template discovery and expansion -*- lexical-binding: t; -*-

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-templates-topmatter][ai-integration-templates-topmatter]]
;; Author: chrstfer
;; Version: 0.3.0
;; Package-Requires: ((emacs "29.1") (org "9.6"))
;; Keywords: tools, convenience, outlines

;;; Commentary:

;; Provides prompt template discovery (directory files and literate Org
;; headings), `{{token}}' session placeholder expansion, and interactive
;; insertion commands for `ai-integration'.

;;; Code:

(require 'cl-lib)
(require 'org)
(require 'subr-x)
(require 'ai-integration-core)
(require 'ai-integration-ui)
;; ai-integration-templates-topmatter ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-templates-customizations][ai-integration-templates-customizations]]
(defun ai-integration-templates--locate-default-org-file ()
  "Return the path to `dist/templates/default-templates.org' when found."
  (when-let* ((source (or load-file-name
                          buffer-file-name
                          (locate-library "ai-integration-templates")))
              (dir (file-name-directory source))
              (candidate (expand-file-name "../../templates/default-templates.org" dir)))
    (when (file-exists-p candidate)
      candidate)))

(defcustom ai-integration-templates-directory
  (expand-file-name "ai-integration/templates" user-emacs-directory)
  "Directory containing `.org' or `.txt' prompt template files."
  :type '(choice (const :tag "Disabled" nil) directory)
  :group 'ai-integration)

(defcustom ai-integration-templates-org-file
  (ai-integration-templates--locate-default-org-file)
  "Literate Org file whose level-1 headings define prompt templates."
  :type '(choice (const :tag "Disabled" nil) file)
  :group 'ai-integration)

(defcustom ai-integration-templates-default nil
  "Default template name used by `ai-integration-templates-insert-default'."
  :type '(choice (const :tag "None" nil) string)
  :group 'ai-integration)

(defconst ai-integration-templates-known-tokens
  '("project" "cwd" "date" "model" "conversation_id")
  "List of placeholder token names expanded by `ai-integration-templates-expand'.")
;; ai-integration-templates-customizations ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-templates-public-api][ai-integration-templates-public-api]]
(defun ai-integration-templates-context-alist ()
  "Return an alist of session metadata for template placeholder expansion.
Reads `AI_INTEGRATION_CWD', `:MODEL:', `:CONVERSATION_ID:', active
`ai-integration-core-current-context', `default-directory', and the
current ISO date."
  (let* ((ctx (ai-integration-core-current-context))
         (cwd-raw (or (ai-integration-core-read-keyword "AI_INTEGRATION_CWD")
                      (and ctx (ai-integration-core-turn-context-cwd ctx))
                      default-directory
                      ""))
         (cwd (if (string-empty-p cwd-raw)
                  ""
                (directory-file-name cwd-raw)))
         (project (or (ai-integration-core-read-keyword "AI_INTEGRATION_PROJECT")
                      (and ctx (ai-integration-core-turn-context-project ctx))
                      (unless (string-empty-p cwd)
                        (file-name-nondirectory cwd))
                      ""))
         (date (format-time-string "%Y-%m-%d"))
         (model (or (ai-integration-core-read-property "MODEL")
                    (ai-integration-core-read-keyword "AI_INTEGRATION_MODEL")
                    ""))
         (conversation-id
          (or (ai-integration-core-read-property "CONVERSATION_ID")
              (and ctx (ai-integration-core-turn-context-session-id ctx))
              (ai-integration-core-read-keyword "AI_INTEGRATION_CONVERSATION_ID")
              "")))
    `((project . ,project)
      (cwd . ,cwd)
      (date . ,date)
      (model . ,model)
      (conversation_id . ,conversation-id))))

(defun ai-integration-templates-expand (text &optional context-alist)
  "Expand known `{{token}}' placeholders in TEXT using CONTEXT-ALIST.
Substitutes `{{project}}', `{{cwd}}', `{{date}}', `{{model}}', and
`{{conversation_id}}'.  Unknown `{{...}}' tokens are left intact.
When CONTEXT-ALIST is nil, uses `ai-integration-templates-context-alist'."
  (let ((alist (or context-alist (ai-integration-templates-context-alist))))
    (replace-regexp-in-string
     "{{\\([a-zA-Z0-9_]+\\)}}"
     (lambda (match)
       (let ((token (match-string 1 match)))
         (if (member token ai-integration-templates-known-tokens)
             (let ((entry (or (assoc token alist)
                              (assq (intern token) alist))))
               (if (and entry (cdr entry))
                   (format "%s" (cdr entry))
                 match))
           match)))
     text t t)))

(defun ai-integration-templates-list ()
  "Return available prompt templates as `(NAME . PLIST)' entries.
Each PLIST includes `:body', `:source', and `:preview'.  Loads `.org'
and `.txt' files from `ai-integration-templates-directory' followed by
level-1 headings from `ai-integration-templates-org-file'."
  (let ((entries nil)
        (seen nil))
    (when (and ai-integration-templates-directory
               (file-directory-p ai-integration-templates-directory))
      (dolist (file (sort (directory-files ai-integration-templates-directory
                                           t "\\.\\(org\\|txt\\)\\'" t)
                          #'string<))
        (when (file-readable-p file)
          (let ((name (file-name-base file))
                (body (ai-integration-templates--read-file-body file)))
            (unless (member name seen)
              (push name seen)
              (push (cons name
                          (list :body body
                                :source file
                                :preview (ai-integration-templates--make-preview body)))
                    entries))))))
    (when (and ai-integration-templates-org-file
               (file-readable-p ai-integration-templates-org-file))
      (dolist (item (ai-integration-templates--read-org-file
                     ai-integration-templates-org-file))
        (let ((name (car item))
              (body (cdr item)))
          (unless (member name seen)
            (push name seen)
            (push (cons name
                        (list :body body
                              :source ai-integration-templates-org-file
                              :preview (ai-integration-templates--make-preview body)))
                  entries)))))
    (nreverse entries)))

(defun ai-integration-templates-maybe-apply-default ()
  "Insert `ai-integration-templates-default' into empty `* Input' if configured.
Returns non-nil when the default template was applied, or nil otherwise."
  (when (and (stringp ai-integration-templates-default)
             (not (string-empty-p ai-integration-templates-default)))
    (save-excursion
      (when (ai-integration-core-goto-level1-heading
             ai-integration-core-input-heading)
        (let* ((bounds (ai-integration-templates--input-body-bounds))
               (existing (string-trim
                          (buffer-substring-no-properties (car bounds)
                                                          (cdr bounds)))))
          (when (string-empty-p existing)
            (let* ((plist (ai-integration-templates--lookup
                           ai-integration-templates-default))
                   (expanded (ai-integration-templates-expand
                              (plist-get plist :body)
                              (ai-integration-templates-context-alist))))
              (goto-char (car bounds))
              (delete-region (car bounds) (cdr bounds))
              (insert expanded)
              (unless (string-suffix-p "\n" expanded)
                (insert "\n"))
              t)))))))

;;; Interactive Commands

;;;###autoload
(defun ai-integration-templates-insert (&optional name)
  "Insert an expanded prompt template at point.
When NAME is nil, prompts via `ai-integration-ui-pick' with previews."
  (interactive)
  (let* ((plist (if name
                    (ai-integration-templates--lookup name)
                  (ai-integration-templates--pick "Insert template: ")))
         (expanded (ai-integration-templates-expand
                    (plist-get plist :body)
                    (ai-integration-templates-context-alist))))
    (insert expanded)
    (when (ai-integration-core-current-context)
      (ai-integration-core-set-input-modified t))
    expanded))

;;;###autoload
(defun ai-integration-templates-replace-input (&optional name)
  "Replace the `* Input' section body with an expanded prompt template.
When NAME is nil, prompts via `ai-integration-ui-pick' with previews."
  (interactive)
  (unless (save-excursion
            (ai-integration-core-goto-level1-heading
             ai-integration-core-input-heading))
    (user-error "Cannot find top-level heading `* %s'"
                ai-integration-core-input-heading))
  (let* ((plist (if name
                    (ai-integration-templates--lookup name)
                  (ai-integration-templates--pick "Replace `* Input' with template: ")))
         (expanded (ai-integration-templates-expand
                    (plist-get plist :body)
                    (ai-integration-templates-context-alist))))
    (ai-integration-core-goto-level1-heading ai-integration-core-input-heading)
    (let ((bounds (ai-integration-templates--input-body-bounds)))
      (delete-region (car bounds) (cdr bounds))
      (goto-char (car bounds))
      (insert expanded)
      (unless (string-suffix-p "\n" expanded)
        (insert "\n")))
    (ai-integration-core-position-cursor-in-input)
    (ai-integration-core-set-input-modified t)
    expanded))

;;;###autoload
(defun ai-integration-templates-insert-default ()
  "Insert `ai-integration-templates-default' at point after expansion."
  (interactive)
  (unless (and (stringp ai-integration-templates-default)
               (not (string-empty-p ai-integration-templates-default)))
    (user-error "No default template configured in `ai-integration-templates-default'"))
  (ai-integration-templates-insert ai-integration-templates-default))
;; ai-integration-templates-public-api ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-templates-internal-functions][ai-integration-templates-internal-functions]]
(defun ai-integration-templates--pick (prompt)
  "Prompt for a template using `ai-integration-ui-pick' with PROMPT."
  (let ((templates (ai-integration-templates-list)))
    (unless templates
      (user-error "No prompt templates found"))
    (ai-integration-ui-pick
     prompt
     templates
     :annotate-fn (lambda (plist)
                    (let ((preview (plist-get plist :preview)))
                      (if (and preview (not (string-empty-p preview)))
                          (concat "  " preview)
                        ""))))))

(defun ai-integration-templates--lookup (name)
  "Return template PLIST for NAME, or signal `user-error' if missing."
  (let ((entry (assoc name (ai-integration-templates-list))))
    (unless entry
      (user-error "Unknown prompt template: %s" name))
    (cdr entry)))

(defun ai-integration-templates--read-file-body (file)
  "Read trimmed text content from template FILE."
  (with-temp-buffer
    (insert-file-contents file)
    (string-trim (buffer-string))))

(defun ai-integration-templates--strip-leading-properties (body)
  "Remove a leading `:PROPERTIES:' drawer from Org template BODY."
  (let ((trimmed (string-trim-left body "\n+")))
    (if (string-match
         "\\`[ \t]*:PROPERTIES:[ \t]*\n\\(?:.*\n\\)*?[ \t]*:END:[ \t]*\n?"
         trimmed)
        (string-trim (substring trimmed (match-end 0)))
      (string-trim body))))

(defun ai-integration-templates--in-verbatim-block-p (&optional pos)
  "Return non-nil when POS (default point) lies inside a verbatim Org block."
  (or (save-excursion
        (when pos (goto-char pos))
        (org-in-src-block-p))
      (save-excursion
        (save-restriction
          (widen)
          (let ((target (or pos (point)))
                (case-fold-search t)
                (in-block nil))
            (goto-char (point-min))
            (while (re-search-forward
                    "^[ \t]*#\\+\\(begin\\|end\\)_\\(?:src\\|example\\|verbatim\\)\\b"
                    target t)
              (setq in-block
                    (string= (downcase (match-string-no-properties 1))
                             "begin")))
            in-block)))))

(defun ai-integration-templates--read-org-file (file)
  "Parse level-1 headings from Org FILE into an alist of `(NAME . BODY)'."
  (with-temp-buffer
    (insert-file-contents file)
    (org-mode)
    (goto-char (point-min))
    (let ((results nil))
      (while (re-search-forward "^\\* \\(.+\\)$" nil t)
        (let ((heading-start (line-beginning-position)))
          (goto-char heading-start)
          (if (ai-integration-templates--in-verbatim-block-p)
              (forward-line 1)
            (let* ((name (string-trim (org-get-heading t t t t)))
                   (body-start (save-excursion (forward-line 1) (point)))
                   (body-end (save-excursion
                               (forward-line 1)
                               (let ((next-heading nil))
                                 (while (and (not next-heading)
                                             (re-search-forward "^\\* " nil t))
                                   (goto-char (line-beginning-position))
                                   (if (ai-integration-templates--in-verbatim-block-p)
                                       (forward-line 1)
                                     (setq next-heading (point))))
                                 (or next-heading (point-max)))))
                   (raw-body (buffer-substring-no-properties body-start body-end))
                   (body (ai-integration-templates--strip-leading-properties raw-body)))
              (unless (string-empty-p name)
                (push (cons name body) results))
              (goto-char body-end)))))
      (nreverse results))))

(defun ai-integration-templates--make-preview (body)
  "Return a concise single-line preview string for template BODY."
  (let* ((first-line
          (or (cl-find-if (lambda (line)
                            (not (string-empty-p (string-trim line))))
                          (split-string body "\n"))
              ""))
         (clean (string-trim (replace-regexp-in-string "[ \t]+" " " first-line))))
    (if (> (length clean) 60)
        (concat (substring clean 0 57) "...")
      clean)))

(defun ai-integration-templates--input-body-bounds ()
  "Return `(START . END)' bounds of the body under the current `* Input' heading."
  (let ((body-start (save-excursion (forward-line 1) (point)))
        (subtree-end (save-excursion (org-end-of-subtree t t) (point))))
    (cons (min body-start subtree-end) subtree-end)))
;; ai-integration-templates-internal-functions ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-templates-footmatter][ai-integration-templates-footmatter]]
(provide 'ai-integration-templates)
;;; ai-integration-templates.el ends here
;; ai-integration-templates-footmatter ends here
