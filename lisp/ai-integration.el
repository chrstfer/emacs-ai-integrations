;;; ai-integration.el --- Emacs Org-mode integrations for AI CLI tools -*- lexical-binding: t; -*-

;; [[file:../ai-integration.org::*Package Header and Dependencies][Package Header and Dependencies:2]]
;; Author: chrstfer
;; Version: 0.2.0
;; Package-Requires: ((emacs "29.1") (org "9.6"))
;; Keywords: tools, convenience, outlines

;;; Commentary:

;; Provides a dedicated Org-mode editing workflow for the Antigravity CLI
;; (`agy') Ctrl+g external editor invocation, with template management,
;; per-buffer working directory scoping, heading level normalization on
;; commit, and focus-safe TTY frame teardown.

;;; Code:

(require 'org)
(require 'server)
(require 'subr-x)
(require 'frame-param-handlers)
(require 'my-utilities)
;; Package Header and Dependencies:2 ends here

;; [[file:../ai-integration.org::*Customization Group and Session Variables][Customization Group and Session Variables:1]]
(defgroup ai-integration nil
  "Integrations between GNU Emacs and external AI tools."
  :group 'tools
  :prefix "ai-integration-")

(defcustom ai-integration-agy-input-heading "Input"
  "Title of the level-1 Org heading holding the user prompt draft."
  :type 'string
  :group 'ai-integration)

(defcustom ai-integration-agy-last-message-heading "Last Agent Message"
  "Title of the level-1 Org heading holding the previous assistant reply."
  :type 'string
  :group 'ai-integration)

(defcustom ai-integration-agy-header-line
  "agy prompt: C-c C-] / C-x # commit, C-c C-k abort, C-c C-x t template"
  "Header line displayed in `ai-integration-agy-edit-mode' buffers.
Set to nil to disable the header line."
  :type '(choice (const :tag "Disabled" nil) string)
  :group 'ai-integration)

(defcustom ai-integration-agy-default-fill-column 120
  "Default `fill-column' applied to `ai-integration-agy-org-mode' buffers.
Overridden by the `ai-integration-fill-column' frame parameter when present."
  :type 'natnum
  :group 'ai-integration)

(defcustom ai-integration-agy-reduce-input-headings t
  "When non-nil, reduce heading levels inside `* Input' by 1 on commit.
Because the top-level `* Input' heading is not returned to `agy', reducing
nested headings turns `** Section' into `* Section'."
  :type 'boolean
  :group 'ai-integration)

(defcustom ai-integration-agy-template-directory nil
  "Directory containing `.org' or `.txt' prompt templates for `* Input'.
Each file's base name (without extension) becomes a template name."
  :type '(choice (const :tag "None" nil) directory)
  :group 'ai-integration)

(defcustom ai-integration-agy-template-file nil
  "Path to a literate Org file defining prompt templates for `* Input'.
Each level-1 heading title becomes a template name, and its body (excluding
any `:PROPERTIES:' drawer) becomes the template text."
  :type '(choice (const :tag "None" nil) file)
  :group 'ai-integration)

(defcustom ai-integration-agy-default-template nil
  "Name of the default prompt template inserted when `* Input' starts empty.
Must match a template discovered in `ai-integration-agy-template-directory'
or `ai-integration-agy-template-file'.  Set to nil to start blank."
  :type '(choice (const :tag "None" nil) string)
  :group 'ai-integration)

(defvar-local ai-integration-agy--target-file nil
  "Absolute path to the temporary `.txt' file owned by `agy'.")

(defvar-local ai-integration-agy--cwd nil
  "Working directory of the invoking `agy' process for this staging buffer.")

(defvar-local ai-integration-agy--initialized nil
  "Non-nil after `ai-integration-agy--setup-buffer' completes in this buffer.")
;; Customization Group and Session Variables:1 ends here

;; [[file:../ai-integration.org::*Frame Parameter Handler Integration][Frame Parameter Handler Integration:1]]
(defun ai-integration-agy--handle-fill-column-param (frame value)
  "Apply frame parameter VALUE as the default `fill-column' on FRAME.
Stores the numeric width on FRAME's `ai-integration-fill-column' parameter
and updates the current buffer when it uses `ai-integration-agy-org-mode'."
  (let ((cols (cond
               ((integerp value) value)
               ((and (stringp value) (string-match-p "\\`[0-9]+\\'" value))
                (string-to-number value))
               (t nil))))
    (when (and cols (> cols 0))
      (set-frame-parameter frame 'ai-integration-fill-column cols)
      (with-current-buffer (window-buffer (frame-selected-window frame))
        (when (derived-mode-p 'ai-integration-agy-org-mode)
          (setq-local fill-column cols))))))

(defun ai-integration-agy--register-frame-handlers ()
  "Register `ai-integration' frame parameter handlers with `frame-param-handlers'."
  (frame-param-handlers-register
   "ai-integration-fill-column"
   #'ai-integration-agy--handle-fill-column-param))
;; Frame Parameter Handler Integration:1 ends here

;; [[file:../ai-integration.org::*Buffer-Scoped Metadata Readers][Buffer-Scoped Metadata Readers:1]]
(defun ai-integration-agy--read-buffer-keyword (keyword)
  "Read Org buffer KEYWORD from the first 2048 characters of the buffer."
  (save-excursion
    (save-restriction
      (widen)
      (goto-char (point-min))
      (let ((limit (min (point-max) 2048))
            (pattern (format "^#\\+%s:[ \t]*\\(.+\\)$" (regexp-quote keyword))))
        (when (re-search-forward pattern limit t)
          (string-trim (match-string-no-properties 1)))))))

(defun ai-integration-agy--resolve-fill-column ()
  "Return the initial `fill-column' for the current staging buffer."
  (let ((param (frame-parameter (selected-frame) 'ai-integration-fill-column)))
    (cond
     ((and (integerp param) (> param 0)) param)
     ((and (stringp param) (string-match-p "\\`[0-9]+\\'" param))
      (string-to-number param))
     (t ai-integration-agy-default-fill-column))))
;; Buffer-Scoped Metadata Readers:1 ends here

;; [[file:../ai-integration.org::*Heading Navigation, Folding, and Extraction][Heading Navigation, Folding, and Extraction:1]]
(defun ai-integration-agy--goto-level1-heading (title)
  "Move point to the first level-1 Org heading titled TITLE outside code blocks.
Returns non-nil if found, or nil otherwise."
  (let ((found nil))
    (goto-char (point-min))
    (while (and (not found)
                (re-search-forward "^\\* " nil t))
      (goto-char (line-beginning-position))
      (when (and (not (org-in-src-block-p))
                 (= (org-outline-level) 1)
                 (string= (org-get-heading t t t t) title))
        (setq found t))
      (unless found
        (forward-line 1)))
    found))

(defun ai-integration-agy--apply-initial-folding ()
  "Fold property drawers and message children while keeping `* Input' open."
  (save-excursion
    (save-restriction
      (widen)
      ;; Fold all property and generic drawers cleanly.
      (org-fold-hide-drawer-all)
      ;; Show `* Last Agent Message' body, but fold its child subheadings.
      (when (ai-integration-agy--goto-level1-heading
             ai-integration-agy-last-message-heading)
        (let ((end (save-excursion (org-end-of-subtree t t) (point))))
          (org-fold-show-entry)
          (org-fold-hide-drawer-all)
          (save-excursion
            (forward-line 1)
            (while (re-search-forward "^\\*\\* " end t)
              (goto-char (line-beginning-position))
              (unless (org-in-src-block-p)
                (org-fold-hide-subtree))
              (forward-line 1)))))
      ;; Ensure `* Input' starts completely unfolded.
      (when (ai-integration-agy--goto-level1-heading
             ai-integration-agy-input-heading)
        (org-fold-show-subtree)))))

(defun ai-integration-agy--position-cursor-in-input ()
  "Reveal the `* Input' subtree and move point to the end of its editable body."
  (when (ai-integration-agy--goto-level1-heading ai-integration-agy-input-heading)
    (org-fold-show-subtree)
    (let ((subtree-end (save-excursion (org-end-of-subtree t t) (point)))
          (body-start (save-excursion (forward-line 1) (point))))
      (goto-char body-start)
      (when (eobp)
        (insert "\n")
        (setq subtree-end (point)))
      (goto-char subtree-end)
      (skip-chars-backward "\n")
      (when (< (point) body-start)
        (goto-char body-start)))))

(defun ai-integration-agy--reduce-heading-levels (text)
  "Reduce every Org heading level in TEXT by 1 star outside verbatim blocks.
Lines starting with two or more asterisks followed by whitespace outside
`#+begin_src', `#+begin_example', and `#+begin_verbatim' blocks lose one
leading asterisk (for example `** Topic' becomes `* Topic')."
  (let ((lines (split-string text "\n"))
        (in-block nil)
        (result nil))
    (dolist (line lines)
      (cond
       ((and (not in-block)
             (string-match-p
              "\\`[ \t]*#\\+begin_\\(?:src\\|example\\|verbatim\\)\\b"
              (downcase line)))
        (setq in-block t)
        (push line result))
       ((and in-block
             (string-match-p
              "\\`[ \t]*#\\+end_\\(?:src\\|example\\|verbatim\\)\\b"
              (downcase line)))
        (setq in-block nil)
        (push line result))
       ((and (not in-block)
             (string-match "\\`\\*\\(\\*+[ \t]+.*\\)\\'" line))
        (push (match-string 1 line) result))
       (t
        (push line result))))
    (mapconcat #'identity (nreverse result) "\n")))

(defun ai-integration-agy-extract-input ()
  "Extract the body of the level-1 `* Input' subtree without its heading line.
When `ai-integration-agy-reduce-input-headings' is non-nil, reduce all
nested Org heading levels inside the extracted text by 1."
  (save-excursion
    (save-restriction
      (widen)
      (unless (ai-integration-agy--goto-level1-heading
               ai-integration-agy-input-heading)
        (user-error "Cannot find top-level heading `* %s'"
                    ai-integration-agy-input-heading))
      (let ((subtree-end (save-excursion (org-end-of-subtree t t) (point))))
        (forward-line 1)
        (let* ((body-start (point))
               (raw (if (< body-start subtree-end)
                        (buffer-substring-no-properties body-start subtree-end)
                      ""))
               (trimmed (string-trim-right raw "[\r\n]+"))
               (processed (if (and ai-integration-agy-reduce-input-headings
                                   (not (string-empty-p trimmed)))
                              (ai-integration-agy--reduce-heading-levels trimmed)
                            trimmed)))
          (if (string-empty-p processed)
              ""
            (concat processed "\n")))))))
;; Heading Navigation, Folding, and Extraction:1 ends here

;; [[file:../ai-integration.org::*Prompt Template Management][Prompt Template Management:1]]
(defun ai-integration-agy--read-templates-from-directory (dir)
  "Return an alist of (NAME . CONTENT) templates from files in DIR."
  (when (and dir (file-directory-p dir))
    (let ((files (directory-files dir t "\\.\\(?:org\\|txt\\)\\'"))
          (templates nil))
      (dolist (file files)
        (when (file-regular-p file)
          (let ((name (file-name-sans-extension (file-name-nondirectory file)))
                (content (with-temp-buffer
                           (insert-file-contents file)
                           (buffer-string))))
            (push (cons name content) templates))))
      (nreverse templates))))

(defun ai-integration-agy--strip-leading-drawer (text)
  "Remove a leading Org `:PROPERTIES: ... :END:' drawer from TEXT, if present."
  (if (string-match
       "\\`[ \t]*:PROPERTIES:[ \t]*\n\\(?:.*\n\\)*?[ \t]*:END:[ \t]*\n?"
       text)
      (substring text (match-end 0))
    text))

(defun ai-integration-agy--read-templates-from-org-file (file)
  "Return an alist of (NAME . CONTENT) templates from level-1 headings in FILE."
  (when (and file (file-readable-p file))
    (with-temp-buffer
      (insert-file-contents file)
      (delay-mode-hooks (org-mode))
      (let ((templates nil))
        (goto-char (point-min))
        (while (re-search-forward "^\\* " nil t)
          (goto-char (line-beginning-position))
          (when (and (not (org-in-src-block-p))
                     (= (org-outline-level) 1))
            (let* ((name (org-get-heading t t t t))
                   (end (save-excursion (org-end-of-subtree t t) (point)))
                   (start (save-excursion (forward-line 1) (point)))
                   (raw (if (< start end)
                            (buffer-substring-no-properties start end)
                          ""))
                   (body (string-trim-left
                          (ai-integration-agy--strip-leading-drawer raw)
                          "[\r\n]+")))
              (push (cons name body) templates)))
          (forward-line 1))
        (nreverse templates)))))

(defun ai-integration-agy-list-templates ()
  "Return an alist of all configured `(NAME . CONTENT)' prompt templates."
  (let ((from-dir (ai-integration-agy--read-templates-from-directory
                   ai-integration-agy-template-directory))
        (from-file (ai-integration-agy--read-templates-from-org-file
                    ai-integration-agy-template-file))
        (merged nil))
    (dolist (entry (append from-dir from-file))
      (setq merged (assoc-delete-all (car entry) merged))
      (push entry merged))
    (nreverse merged)))

(defun ai-integration-agy--prompt-template-name ()
  "Prompt interactively for a configured template name via `completing-read'."
  (let ((templates (ai-integration-agy-list-templates)))
    (unless templates
      (user-error "No templates configured; set `ai-integration-agy-template-directory' or `ai-integration-agy-template-file'"))
    (completing-read "AI prompt template: " (mapcar #'car templates) nil t)))

;;;###autoload
(defun ai-integration-agy-insert-template (name)
  "Insert prompt template NAME at point."
  (interactive (list (ai-integration-agy--prompt-template-name)))
  (let ((entry (assoc name (ai-integration-agy-list-templates))))
    (unless entry
      (user-error "Unknown AI prompt template: %s" name))
    (insert (cdr entry))))

;;;###autoload
(defun ai-integration-agy-replace-input-with-template (name)
  "Replace the `* Input' subtree body with prompt template NAME."
  (interactive (list (ai-integration-agy--prompt-template-name)))
  (let ((entry (assoc name (ai-integration-agy-list-templates))))
    (unless entry
      (user-error "Unknown AI prompt template: %s" name))
    (unless (ai-integration-agy--goto-level1-heading
             ai-integration-agy-input-heading)
      (user-error "Cannot find top-level heading `* %s'"
                  ai-integration-agy-input-heading))
    (org-fold-show-subtree)
    (let ((subtree-end (save-excursion (org-end-of-subtree t t) (point)))
          (body-start (save-excursion (forward-line 1) (point))))
      (delete-region body-start subtree-end)
      (goto-char body-start)
      (insert (cdr entry))
      (unless (bolp)
        (insert "\n")))))

;;;###autoload
(defun ai-integration-agy-insert-default-template ()
  "Insert `ai-integration-agy-default-template' at point."
  (interactive)
  (unless ai-integration-agy-default-template
    (user-error "No default template set (`ai-integration-agy-default-template' is nil)"))
  (ai-integration-agy-insert-template ai-integration-agy-default-template))

(defun ai-integration-agy--maybe-apply-default-template ()
  "Populate an empty `* Input' body with `ai-integration-agy-default-template'."
  (when (and ai-integration-agy-default-template
             (string-empty-p (string-trim (ai-integration-agy-extract-input))))
    (when-let* ((entry (assoc ai-integration-agy-default-template
                              (ai-integration-agy-list-templates))))
      (ai-integration-agy-replace-input-with-template (car entry)))))
;; Prompt Template Management:1 ends here

;; [[file:../ai-integration.org::*Focus-Safe Server Teardown, Commit, and Abort][Focus-Safe Server Teardown, Commit, and Abort:1]]
(defun ai-integration-agy--finish-session ()
  "Close the staging buffer and TTY client frame without raising other frames."
  (let ((buf (current-buffer))
        (server-raise-frame nil))
    (set-buffer-modified-p nil)
    (if (and (bound-and-true-p server-buffer-clients)
             (fboundp 'server-buffer-done))
        (progn
          (server-buffer-done buf)
          (when (buffer-live-p buf)
            (kill-buffer buf)))
      (kill-buffer buf))))

;;;###autoload
(defun ai-integration-agy-commit ()
  "Write the `* Input' subtree body to `agy''s temporary file and close the frame."
  (interactive)
  (let ((target (or ai-integration-agy--target-file
                    (ai-integration-agy--read-buffer-keyword "AI_INTEGRATION_TARGET"))))
    (unless target
      (user-error "No agy target file associated with this buffer"))
    (let ((input-text (ai-integration-agy-extract-input)))
      (write-region input-text nil target nil 'silent))
    (ai-integration-agy--finish-session)))

;;;###autoload
(defun ai-integration-agy-abort ()
  "Abort editing without modifying `agy''s temporary file and close the frame."
  (interactive)
  (ai-integration-agy--finish-session))
;; Focus-Safe Server Teardown, Commit, and Abort:1 ends here

;; [[file:../ai-integration.org::*Minor Mode, Derived Major Mode, and Zero-Global-Hook Activation][Minor Mode, Derived Major Mode, and Zero-Global-Hook Activation:1]]
(defvar-keymap ai-integration-agy-edit-mode-map
  :doc "Keymap active in `ai-integration-agy-edit-mode' buffers."
  "C-c C-]" #'ai-integration-agy-commit
  "<remap> <server-edit>" #'ai-integration-agy-commit
  "C-c C-k" #'ai-integration-agy-abort
  "C-c C-x t" #'ai-integration-agy-insert-template
  "C-c C-x T" #'ai-integration-agy-replace-input-with-template
  "C-c C-x d" #'ai-integration-agy-insert-default-template
  "C-c C-x w" #'my-utilities-set-fill-column-to-window-width)

;;;###autoload
(define-minor-mode ai-integration-agy-edit-mode
  "Minor mode providing commit, abort, and template commands for `agy' prompts."
  :lighter " AgyEdit"
  :keymap ai-integration-agy-edit-mode-map
  :group 'ai-integration
  (if ai-integration-agy-edit-mode
      (when ai-integration-agy-header-line
        (setq-local header-line-format ai-integration-agy-header-line))
    (kill-local-variable 'header-line-format)))

(defun ai-integration-agy--setup-buffer ()
  "Configure the current `ai-integration-agy-org-mode' staging buffer."
  (unless ai-integration-agy--initialized
    (let ((target (ai-integration-agy--read-buffer-keyword "AI_INTEGRATION_TARGET"))
          (cwd (ai-integration-agy--read-buffer-keyword "AI_INTEGRATION_CWD")))
      (setq-local ai-integration-agy--target-file target)
      (setq-local ai-integration-agy--cwd cwd)
      (setq-local ai-integration-agy--initialized t)
      (setq-local make-backup-files nil)
      (setq-local auto-save-default nil)
      (setq-local fill-column (ai-integration-agy--resolve-fill-column))
      (when (and cwd (file-directory-p cwd))
        (setq-local default-directory (file-name-as-directory cwd)))
      (ai-integration-agy-edit-mode 1)
      (ai-integration-agy--maybe-apply-default-template)
      (ai-integration-agy--apply-initial-folding)
      (ai-integration-agy--position-cursor-in-input)
      (set-buffer-modified-p nil))))

;;;###autoload
(define-derived-mode ai-integration-agy-org-mode org-mode "AgyOrg"
  "Major mode derived from `org-mode' for Antigravity CLI staging buffers.
Inherits `org-mode' and `org-mode-hook', then applies buffer-local `agy'
session setup, initial folding, optional default template insertion, and
`ai-integration-agy-edit-mode'."
  :group 'ai-integration
  (ai-integration-agy--setup-buffer))

;;;###autoload
(add-to-list 'auto-mode-alist
             '("/ai-integration-agy-[^/]+\\.org\\'" . ai-integration-agy-org-mode))

;;;###autoload
(defun ai-integration-agy-enable ()
  "Enable `ai-integration' staging mode mapping and frame parameter handlers."
  (interactive)
  (add-to-list 'auto-mode-alist
               '("/ai-integration-agy-[^/]+\\.org\\'" . ai-integration-agy-org-mode))
  (ai-integration-agy--register-frame-handlers)
  (frame-param-handlers-mode 1))

;;;###autoload
(defun ai-integration-agy-disable ()
  "Disable `ai-integration' staging mode mapping and frame parameter handlers."
  (interactive)
  (setq auto-mode-alist
        (assoc-delete-all "/ai-integration-agy-[^/]+\\.org\\'" auto-mode-alist))
  (frame-param-handlers-unregister "ai-integration-fill-column"))

(provide 'ai-integration)
;;; ai-integration.el ends here
;; Minor Mode, Derived Major Mode, and Zero-Global-Hook Activation:1 ends here
