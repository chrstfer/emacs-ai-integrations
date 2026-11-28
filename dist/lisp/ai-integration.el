;;; ai-integration.el --- Emacs Org-mode integrations for AI CLI tools -*- lexical-binding: t; -*-

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::*Package Header and Dependencies][Package Header and Dependencies:2]]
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
(require 'seq)
(require 'server)
(require 'subr-x)
(require 'frame-param-handlers)
(require 'my-utilities)
(require 'ai-integration-core nil t)
(require 'ai-integration-transforms nil t)
(require 'ai-integration-db nil t)

(defvar kirigami-fold-list)
(declare-function ai-integration-core-find-open-turn-buffer
                  "ai-integration-core" (turn-file &optional exclude-buffer))
(declare-function ai-integration-core-handoff-to-existing-buffer
                  "ai-integration-core" (existing-buf dup-buf &optional new-target))
;; Package Header and Dependencies:2 ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::*Customization Group and Session Variables][Customization Group and Session Variables:1]]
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
  "agy: C-c C-] / C-x # commit, C-x C-s save edit, C-c C-k abort, C-c C-x j toggle"
  "Header line displayed in `ai-integration-agy-edit-mode' buffers.
Set to nil to disable the header line."
  :type '(choice (const :tag "Disabled" nil) string)
  :group 'ai-integration)

(defcustom ai-integration-agy-archived-header-line
  "[ARCHIVED (read-only)] Historical turn — editing and commit disabled"
  "Header line displayed in archived `ai-integration-agy-org-mode' buffers.
Set to nil to disable the archived header line."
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

(defvar-local ai-integration-agy--edit-file nil
  "Absolute path to the persistent `.org' edit file under `edits/'.")

(defvar-local ai-integration-agy--cwd nil
  "Working directory of the invoking `agy' process for this staging buffer.")

(defvar-local ai-integration-agy--profile 'chat-turn
  "Active document profile for this buffer.")

(defvar-local ai-integration-agy--initialized nil
  "Non-nil after `ai-integration-agy--setup-buffer' completes in this buffer.")

(defvar-local ai-integration-agy--archived-p nil
  "Non-nil when the current staging buffer is an archived (read-only) turn.")

(defvar-local ai-integration-agy--last-message-pos nil
  "Marker recording the last reading position inside `* Last Agent Message'.")

(defvar-local ai-integration-agy--input-pos nil
  "Marker recording the user's last editing position inside `* Input'.")
;; Customization Group and Session Variables:1 ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::*Frame Parameter Handler Integration][Frame Parameter Handler Integration:1]]
(defun ai-integration-agy--parse-profile (value)
  "Parse frame or buffer profile VALUE into a canonical symbol.
Recognizes `artifact-org', `artifact-md', `passthrough', and `chat-turn'."
  (let ((sym (cond
              ((symbolp value) value)
              ((and (stringp value) (not (string-empty-p value)))
               (intern value))
              (t nil))))
    (when (memq sym '(artifact-org artifact-md passthrough chat-turn))
      sym)))

(defun ai-integration-agy--setup-artifact-buffer (profile &optional target)
  "Configure current buffer for artifact editing with PROFILE and TARGET.
Activates `org-mode', dissociates from the staged file while preserving
its path in `ai-integration-agy--edit-file', stores `profile' and
`target-file' buffer-locally, and enables `ai-integration-artifact-mode'.
Never injects chat headings or topmatter."
  (let ((resolved-target
         (or (and (stringp target) (not (string-empty-p target)) target)
             ai-integration-agy--target-file
             (ai-integration-agy--read-buffer-keyword "AI_INTEGRATION_TARGET")))
        (edit-file (or ai-integration-agy--edit-file buffer-file-name)))
    (unless (derived-mode-p 'org-mode)
      (org-mode))
    (setq-local ai-integration-agy--profile profile)
    (setq-local ai-integration-agy--target-file resolved-target)
    (setq-local ai-integration-agy--edit-file edit-file)
    (setq-local ai-integration-agy--initialized t)
    (setq-local make-backup-files nil)
    (setq-local auto-save-default nil)
    (setq-local fill-column (ai-integration-agy--resolve-fill-column))
    (when edit-file
      (when buffer-file-name
        (unlock-buffer))
      (setq buffer-file-name nil
            buffer-file-truename nil)
      (rename-buffer
       (format "*agy-artifact:%s*"
               (if (and resolved-target (not (string-empty-p resolved-target)))
                   (file-name-nondirectory resolved-target)
                 (symbol-name profile)))
       t)
      (add-hook 'write-contents-functions
                #'ai-integration-agy--write-contents nil t))
    (ai-integration-artifact-mode 1)
    (set-buffer-modified-p nil)))

(defun ai-integration-agy--handle-fill-column-param (frame value)
  "Apply frame parameter VALUE as the default `fill-column' on FRAME.
Stores the numeric width on FRAME's `ai-integration-fill-column' parameter
and updates the current buffer when it uses `ai-integration-agy-org-mode'
or `ai-integration-artifact-mode'."
  (let ((cols (cond
               ((integerp value) value)
               ((and (stringp value) (string-match-p "\\`[0-9]+\\'" value))
                (string-to-number value))
               (t nil))))
    (when (and cols (> cols 0))
      (set-frame-parameter frame 'ai-integration-fill-column cols)
      (with-current-buffer (window-buffer (frame-selected-window frame))
        (when (or (derived-mode-p 'ai-integration-agy-org-mode)
                  (bound-and-true-p ai-integration-artifact-mode))
          (setq-local fill-column cols))))))

(defun ai-integration-agy--handle-profile-param (frame value)
  "Apply frame parameter VALUE as `ai-integration-profile' on FRAME.
When VALUE is `artifact-org' or `artifact-md', activates `org-mode' and
`ai-integration-artifact-mode' in a dissociated buffer."
  (when-let* ((profile (ai-integration-agy--parse-profile value)))
    (set-frame-parameter frame 'ai-integration-profile profile)
    (when (and (frame-live-p frame)
               (memq profile '(artifact-org artifact-md)))
      (with-current-buffer (window-buffer (frame-selected-window frame))
        (ai-integration-agy--setup-artifact-buffer
         profile (frame-parameter frame 'ai-integration-target))))))

(defun ai-integration-agy--handle-target-param (frame value)
  "Apply frame parameter VALUE as `ai-integration-target' on FRAME.
Stores the target file path on FRAME and buffer-locally when active."
  (when (and (stringp value) (not (string-empty-p value)))
    (set-frame-parameter frame 'ai-integration-target value)
    (when (frame-live-p frame)
      (with-current-buffer (window-buffer (frame-selected-window frame))
        (when (or ai-integration-agy--initialized
                  (bound-and-true-p ai-integration-artifact-mode))
          (setq-local ai-integration-agy--target-file value))))))

(defun ai-integration-agy--register-frame-handlers ()
  "Register `ai-integration' frame parameter handlers with `frame-param-handlers'."
  (frame-param-handlers-register
   "ai-integration-fill-column"
   #'ai-integration-agy--handle-fill-column-param)
  (frame-param-handlers-register
   "ai-integration-profile"
   #'ai-integration-agy--handle-profile-param)
  (frame-param-handlers-register
   "ai-integration-target"
   #'ai-integration-agy--handle-target-param))
;; Frame Parameter Handler Integration:1 ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::*Buffer-Scoped Metadata Readers][Buffer-Scoped Metadata Readers:1]]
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

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::*Heading Navigation, Folding, and Extraction][Heading Navigation, Folding, and Extraction:1]]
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
        (goto-char body-start))
      (unless (mark t)
        (push-mark (point) t nil)))))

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
Strips leading and trailing whitespace before returning the transformed text.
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
               (trimmed (string-trim raw))
               (processed (if (and ai-integration-agy-reduce-input-headings
                                   (not (string-empty-p trimmed)))
                              (ai-integration-agy--reduce-heading-levels trimmed)
                            trimmed)))
          (string-trim processed))))))

(defun ai-integration-agy--section-bounds (title)
  "Return cons cell (START . END) of level-1 section TITLE, or nil."
  (save-excursion
    (save-restriction
      (widen)
      (when (ai-integration-agy--goto-level1-heading title)
        (cons (point) (save-excursion (org-end-of-subtree t t) (point)))))))

(defun ai-integration-agy--in-section-p (title)
  "Return non-nil when point currently lies inside level-1 section TITLE."
  (when-let* ((bounds (ai-integration-agy--section-bounds title)))
    (and (>= (point) (car bounds))
         (<= (point) (cdr bounds)))))

(defun ai-integration-agy--record-section-position ()
  "Save point into the buffer-local marker for the current section."
  (cond
   ((ai-integration-agy--in-section-p ai-integration-agy-input-heading)
    (setq-local ai-integration-agy--input-pos (copy-marker (point))))
   ((ai-integration-agy--in-section-p ai-integration-agy-last-message-heading)
    (setq-local ai-integration-agy--last-message-pos (copy-marker (point))))))

;;;###autoload
(defun ai-integration-agy-jump-to-input ()
  "Jump to the `* Input' section, restoring the last editing position if known."
  (interactive)
  (ai-integration-agy--record-section-position)
  (let ((bounds (ai-integration-agy--section-bounds ai-integration-agy-input-heading)))
    (unless bounds
      (user-error "Cannot find top-level heading `* %s'"
                  ai-integration-agy-input-heading))
    (if (and (markerp ai-integration-agy--input-pos)
             (eq (marker-buffer ai-integration-agy--input-pos) (current-buffer))
             (>= (marker-position ai-integration-agy--input-pos) (car bounds))
             (<= (marker-position ai-integration-agy--input-pos) (cdr bounds)))
        (progn
          (goto-char ai-integration-agy--input-pos)
          (org-fold-show-context 'canonical))
      (ai-integration-agy--position-cursor-in-input))))

;;;###autoload
(defun ai-integration-agy-jump-to-last-message ()
  "Jump to `* Last Agent Message', restoring the saved reading position."
  (interactive)
  (ai-integration-agy--record-section-position)
  (let ((bounds (ai-integration-agy--section-bounds
                 ai-integration-agy-last-message-heading)))
    (unless bounds
      (user-error "Cannot find top-level heading `* %s'"
                  ai-integration-agy-last-message-heading))
    (if (and (markerp ai-integration-agy--last-message-pos)
             (eq (marker-buffer ai-integration-agy--last-message-pos) (current-buffer))
             (>= (marker-position ai-integration-agy--last-message-pos) (car bounds))
             (<= (marker-position ai-integration-agy--last-message-pos) (cdr bounds)))
        (progn
          (goto-char ai-integration-agy--last-message-pos)
          (org-fold-show-context 'canonical))
      (goto-char (car bounds))
      (org-fold-show-entry)
      (org-fold-hide-drawer-all))))

;;;###autoload
(defun ai-integration-agy-toggle-section ()
  "Toggle point between `* Last Agent Message' and `* Input'."
  (interactive)
  (if (ai-integration-agy--in-section-p ai-integration-agy-input-heading)
      (ai-integration-agy-jump-to-last-message)
    (ai-integration-agy-jump-to-input)))

;;;###autoload
(defun ai-integration-agy-next-message-heading ()
  "Move to the next subheading inside `* Last Agent Message' and reveal it."
  (interactive)
  (let ((bounds (ai-integration-agy--section-bounds
                 ai-integration-agy-last-message-heading)))
    (unless bounds
      (user-error "Cannot find top-level heading `* %s'"
                  ai-integration-agy-last-message-heading))
    (let ((search-start (if (and (>= (point) (car bounds))
                                 (< (point) (cdr bounds)))
                            (line-end-position)
                          (car bounds)))
          (found nil))
      (save-excursion
        (goto-char search-start)
        (while (and (not found)
                    (re-search-forward "^\\*\\*+ " (cdr bounds) t))
          (goto-char (line-beginning-position))
          (unless (org-in-src-block-p)
            (setq found (point)))
          (unless found
            (forward-line 1))))
      (if found
          (progn
            (goto-char found)
            (org-fold-show-entry)
            (org-fold-show-children)
            (ai-integration-agy--record-section-position))
        (message "No further subheadings in `* %s'"
                 ai-integration-agy-last-message-heading)))))

;;;###autoload
(defun ai-integration-agy-previous-message-heading ()
  "Move to the previous subheading inside `* Last Agent Message' and reveal it."
  (interactive)
  (let ((bounds (ai-integration-agy--section-bounds
                 ai-integration-agy-last-message-heading)))
    (unless bounds
      (user-error "Cannot find top-level heading `* %s'"
                  ai-integration-agy-last-message-heading))
    (let ((search-start (if (and (> (point) (car bounds))
                                 (<= (point) (cdr bounds)))
                            (line-beginning-position)
                          (cdr bounds)))
          (found nil))
      (save-excursion
        (goto-char search-start)
        (while (and (not found)
                    (re-search-backward "^\\*\\*+ " (car bounds) t))
          (goto-char (line-beginning-position))
          (unless (org-in-src-block-p)
            (setq found (point)))))
      (if found
          (progn
            (goto-char found)
            (org-fold-show-entry)
            (org-fold-show-children)
            (ai-integration-agy--record-section-position))
        (message "No earlier subheadings in `* %s'"
                 ai-integration-agy-last-message-heading)))))
;; Heading Navigation, Folding, and Extraction:1 ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::*Prompt Template Management][Prompt Template Management:1]]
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

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::*Focus-Safe Server Teardown, Commit, and Abort][Focus-Safe Server Teardown, Commit, and Abort:1]]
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
(defun ai-integration-agy-save-edit ()
  "Persist the current staging buffer (including edits and templates) to disk.
Writes to `ai-integration-agy--edit-file' under the cache `edits/' directory
and clears the buffer's modified flag."
  (interactive)
  (let ((edit-file ai-integration-agy--edit-file))
    (unless edit-file
      (user-error "No persistent edit file associated with this buffer"))
    (make-directory (file-name-directory edit-file) t)
    (save-restriction
      (widen)
      (write-region (point-min) (point-max) edit-file nil 'silent))
    (set-buffer-modified-p nil)
    (when (called-interactively-p 'interactive)
      (message "Saved agy edit to %s" edit-file))
    edit-file))

(defun ai-integration-agy--write-contents ()
  "Persist dissociated staging buffer via `ai-integration-agy-save-edit'.
Installed buffer-locally on `write-contents-functions' so callers such as
`org-edit-src-save' save the parent buffer when `buffer-file-name' is nil."
  (when ai-integration-agy--edit-file
    (ai-integration-agy-save-edit)
    t))

(defcustom ai-integration-turns-schema-file
  (let* ((lib (or load-file-name (locate-library "ai-integration")))
         (base (and lib (file-name-directory lib))))
    (and base
         (expand-file-name "../../docs/schema/turns.sql" base)))
  "Path to the shared authoritative SQLite DDL (`docs/schema/turns.sql')."
  :type '(choice (const :tag "Unconfigured" nil) file)
  :group 'ai-integration)

(defun ai-integration-turns-load-ddl (&optional schema-file)
  "Read the shared `turns.sql' v1 DDL text from SCHEMA-FILE."
  (let ((path (or schema-file ai-integration-turns-schema-file)))
    (unless (and path (file-readable-p path))
      (error "Cannot read turns SQLite schema file: %s" path))
    (with-temp-buffer
      (insert-file-contents path)
      (buffer-string))))

(defun ai-integration-turns-db-open (db-path &optional schema-file)
  "Open SQLite DB at DB-PATH with WAL pragmas and idempotent `turns.sql' DDL.
Returns the opened native Emacs `sqlite' handle."
  (unless (and (fboundp 'sqlite-available-p) (sqlite-available-p))
    (error "Emacs built-in SQLite support is unavailable"))
  (make-directory (file-name-directory (expand-file-name db-path)) t)
  (let* ((db (sqlite-open (expand-file-name db-path)))
         (ddl (ai-integration-turns-load-ddl schema-file))
         (cleaned (replace-regexp-in-string "^--.*$" "" ddl)))
    (dolist (stmt (split-string cleaned ";" t "[ \t\n\r]+"))
      (sqlite-execute db stmt))
    (let ((ver (caar (sqlite-select db "PRAGMA user_version"))))
      (unless (and (integerp ver) (>= ver 1))
        (sqlite-close db)
        (error "Unexpected turns.sqlite3 user_version: %S" ver)))
    db))

(defun ai-integration-agy--record-turn-status (status &optional input-preview input-modified)
  "Record STATUS transition for the current turn in `turns.sqlite3'.
Optionally records INPUT-PREVIEW and INPUT-MODIFIED when non-nil."
  (when (and (fboundp 'ai-integration-db-default-path)
             (fboundp 'ai-integration-db-call-with-db)
             (fboundp 'ai-integration-db-update-turn-status))
    (let ((db-path (ai-integration-db-default-path))
          (edit-file ai-integration-agy--edit-file))
      (when (and (stringp db-path)
                 (not (equal db-path ":memory:"))
                 (file-exists-p db-path))
        (ignore-errors
          (ai-integration-db-call-with-db
           (lambda (db)
             (let* ((turn-id (or (ai-integration-agy--read-turn-id)
                                 (when (and (stringp edit-file)
                                            (not (string-empty-p edit-file))
                                            (fboundp 'ai-integration-db-get-turn-by-file))
                                   (plist-get
                                    (ai-integration-db-get-turn-by-file db edit-file)
                                    :turn-id)))))
               (when (and (stringp turn-id)
                          (not (string-empty-p turn-id)))
                 (apply #'ai-integration-db-update-turn-status
                        db turn-id status
                        (append
                         (when input-preview
                           (list :input-preview input-preview))
                         (when input-modified
                           (list :input-modified input-modified)))))))
           db-path))))))

;;;###autoload
(defun ai-integration-agy-commit ()
  "Save the edit file, write output to `agy''s temp file, and close frame.
When `ai-integration-agy--profile' is `artifact-org' or `artifact-md',
writes the full widened buffer verbatim without `* Input' extraction or
heading-level reduction."
  (interactive)
  (when ai-integration-agy--archived-p
    (user-error "Turn is archived (read-only); commit and abort disabled"))
  (let ((target (or ai-integration-agy--target-file
                    (ai-integration-agy--read-buffer-keyword "AI_INTEGRATION_TARGET"))))
    (unless target
      (user-error "No agy target file associated with this buffer"))
    (when ai-integration-agy--edit-file
      (ai-integration-agy-save-edit))
    (let ((output-text
           (if (memq ai-integration-agy--profile '(artifact-org artifact-md))
               (save-restriction
                 (widen)
                 (buffer-substring-no-properties (point-min) (point-max)))
             (ai-integration-agy-extract-input))))
      (write-region output-text nil target nil 'silent)
      (let* ((trimmed (string-trim output-text))
             (preview (if (> (length trimmed) 120)
                          (substring trimmed 0 120)
                        trimmed)))
        (ai-integration-agy--record-turn-status
         "committed"
         preview
         (not (string-empty-p trimmed)))))
    (ai-integration-agy--finish-session)))

;;;###autoload
(defun ai-integration-agy-abort ()
  "Abort editing without modifying `agy''s temporary file and close the frame."
  (interactive)
  (when ai-integration-agy--archived-p
    (user-error "Turn is archived (read-only); commit and abort disabled"))
  (ai-integration-agy--record-turn-status "aborted")
  (ai-integration-agy--finish-session))

(defun ai-integration-artifact-commit ()
  "Commit the active artifact buffer verbatim."
  (interactive)
  (if (and (bound-and-true-p ai-integration-core--context)
           (fboundp 'ai-integration-edit-commit))
      (ai-integration-edit-commit)
    (ai-integration-agy-commit)))

(defun ai-integration-artifact-abort ()
  "Abort artifact editing without modifying the target file."
  (interactive)
  (if (and (bound-and-true-p ai-integration-core--context)
           (fboundp 'ai-integration-edit-abort))
      (ai-integration-edit-abort)
    (ai-integration-agy-abort)))

(defun ai-integration-artifact-save ()
  "Save the staged artifact copy."
  (interactive)
  (if (and (bound-and-true-p ai-integration-core--context)
           (fboundp 'ai-integration-edit-save-edit))
      (ai-integration-edit-save-edit)
    (ai-integration-agy-save-edit)))

(defvar-keymap ai-integration-artifact-mode-map
  :doc "Keymap active in `ai-integration-artifact-mode' buffers."
  "C-c C-]" #'ai-integration-artifact-commit
  "<remap> <server-edit>" #'ai-integration-artifact-commit
  "<remap> <save-buffer>" #'ai-integration-artifact-save
  "C-c C-k" #'ai-integration-artifact-abort)

;;;###autoload
(define-minor-mode ai-integration-artifact-mode
  "Minor mode for verbatim artifact editing, commit, abort, and save in `agy'."
  :lighter " AgyArtifact"
  :keymap ai-integration-artifact-mode-map
  :group 'ai-integration
  (if ai-integration-artifact-mode
      (progn
        (setq-local header-line-format
                    "Artifact: C-c C-] / C-x # commit, C-x C-s save staged, C-c C-k abort")
        (visual-line-mode 1)
        (when (fboundp 'visual-wrap-prefix-mode)
          (visual-wrap-prefix-mode 1)))
    (kill-local-variable 'header-line-format)))
;; Focus-Safe Server Teardown, Commit, and Abort:1 ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::*Minor Mode, Derived Major Mode, and Zero-Global-Hook Activation][Minor Mode, Derived Major Mode, and Zero-Global-Hook Activation:1]]
(defvar-keymap ai-integration-agy-edit-mode-map
  :doc "Keymap active in `ai-integration-agy-edit-mode' buffers."
  "C-c C-]" #'ai-integration-agy-commit
  "<remap> <server-edit>" #'ai-integration-agy-commit
  "<remap> <save-buffer>" #'ai-integration-agy-save-edit
  "C-c C-k" #'ai-integration-agy-abort
  "C-c j i" #'ai-integration-agy-jump-to-input
  "C-c j o" #'ai-integration-agy-jump-to-last-message
  "C-c C-x j" #'ai-integration-agy-toggle-section
  "C-c C-x n" #'ai-integration-agy-next-message-heading
  "C-c C-x N" #'ai-integration-agy-previous-message-heading
  "C-c C-x t" #'ai-integration-agy-insert-template
  "C-c C-x T" #'ai-integration-agy-replace-input-with-template
  "C-c C-x k" #'ai-integration-agy-insert-default-template
  "C-c C-x w" #'my-utilities-set-fill-column-to-window-width)

;;;###autoload
(define-minor-mode ai-integration-agy-edit-mode
  "Minor mode for commit, save, navigation, and template commands in `agy'."
  :lighter " AgyEdit"
  :keymap ai-integration-agy-edit-mode-map
  :group 'ai-integration
  (if ai-integration-agy-edit-mode
      (progn
        (when ai-integration-agy-header-line
          (setq-local header-line-format ai-integration-agy-header-line))
        (visual-line-mode 1)
        (when (fboundp 'visual-wrap-prefix-mode)
          (visual-wrap-prefix-mode 1)))
    (kill-local-variable 'header-line-format)))

(defun ai-integration-agy--descriptive-buffer-name (cwd)
  "Construct a descriptive buffer name using the project directory in CWD."
  (let ((project (and cwd
                      (not (string-empty-p cwd))
                      (file-name-nondirectory (directory-file-name cwd)))))
    (if (and project (not (string-empty-p project)))
        (format "*agy:%s*" project)
      "*agy-prompt*")))

(defun ai-integration-agy--read-turn-id ()
  "Read the `:TURN_ID:' Org property from the first level-1 heading or top."
  (save-excursion
    (save-restriction
      (widen)
      (goto-char (point-min))
      (let ((found nil))
        (while (and (not found)
                    (re-search-forward "^\\* " nil t))
          (goto-char (line-beginning-position))
          (when (and (not (org-in-src-block-p))
                     (= (org-outline-level) 1))
            (setq found (point)))
          (unless found
            (forward-line 1)))
        (let ((val (or (and found (org-entry-get found "TURN_ID" nil))
                       (org-entry-get (point-min) "TURN_ID" nil))))
          (when (and val (not (string-empty-p (string-trim val))))
            (string-trim val)))))))

(defun ai-integration-agy--archived-turn-p (edit-file target)
  "Return non-nil when EDIT-FILE / TARGET represents an archived turn.
Checks SQLite `turns.sqlite3' status (`committed' or `aborted') via
`ai-integration-db' first, then falls back to checking whether EDIT-FILE
is non-nil and TARGET is missing with no active `server-buffer-clients'."
  (or
   (when (and (fboundp 'ai-integration-db-default-path)
              (fboundp 'ai-integration-db-call-with-db))
     (let ((db-path (ai-integration-db-default-path)))
       (when (and (stringp db-path)
                  (not (equal db-path ":memory:"))
                  (file-exists-p db-path))
         (ignore-errors
           (ai-integration-db-call-with-db
            (lambda (db)
              (let* ((turn-id (ai-integration-agy--read-turn-id))
                     (row (or (and turn-id
                                   (ai-integration-db-get-turn db turn-id))
                              (and (stringp edit-file)
                                   (not (string-empty-p edit-file))
                                   (ai-integration-db-get-turn-by-file
                                    db edit-file))))
                     (status (plist-get row :status)))
                (member status '("committed" "aborted"))))
            db-path)))))
   (and edit-file
        (or (null target)
            (string-empty-p target)
            (and (not (file-exists-p target))
                 (not (bound-and-true-p server-buffer-clients)))))))

(defun ai-integration-agy--setup-buffer ()
  "Configure the current `ai-integration-agy-org-mode' staging buffer."
  (unless ai-integration-agy--initialized
    (let* ((target (ai-integration-agy--read-buffer-keyword "AI_INTEGRATION_TARGET"))
           (cwd (ai-integration-agy--read-buffer-keyword "AI_INTEGRATION_CWD"))
           (edit-file buffer-file-name)
           (existing (and (fboundp 'ai-integration-core-find-open-turn-buffer)
                          (ai-integration-core-find-open-turn-buffer
                           edit-file (current-buffer)))))
      (if (and existing
               (fboundp 'ai-integration-core-handoff-to-existing-buffer))
          (ai-integration-core-handoff-to-existing-buffer
           existing (current-buffer) target)
        (let ((archived (ai-integration-agy--archived-turn-p edit-file target)))
          (setq-local ai-integration-agy--target-file target)
          (setq-local ai-integration-agy--edit-file edit-file)
          (setq-local ai-integration-agy--cwd cwd)
          (setq-local ai-integration-agy--archived-p (and archived t))
          (setq-local ai-integration-agy--initialized t)
          (setq-local make-backup-files nil)
          (setq-local auto-save-default nil)
          (setq-local fill-column (ai-integration-agy--resolve-fill-column))
          ;; Dissociate buffer from the persistent edits/ file (keeping it on disk)
          ;; without triggering `set-visited-file-name' mode resets, and give the
          ;; buffer a descriptive project-scoped name.
          (when edit-file
            (unlock-buffer)
            (setq buffer-file-name nil
                  buffer-file-truename nil)
            (rename-buffer (ai-integration-agy--descriptive-buffer-name cwd) t)
            (add-hook 'write-contents-functions
                      #'ai-integration-agy--write-contents nil t))
          (when (and cwd (file-directory-p cwd))
            (setq-local default-directory (file-name-as-directory cwd)))
          (ai-integration-agy-edit-mode 1)
          (unless archived
            (ai-integration-agy--maybe-apply-default-template))
          (ai-integration-agy--apply-initial-folding)
          (ai-integration-agy--position-cursor-in-input)
          (set-buffer-modified-p nil)
          (when archived
            (when ai-integration-agy-archived-header-line
              (setq-local header-line-format ai-integration-agy-archived-header-line))
            (read-only-mode 1)))))))

;;;###autoload
(defun ai-integration-agy-toggle-visual-wrap ()
  "Toggle `visual-line-mode' and `visual-wrap-prefix-mode' together."
  (interactive)
  (let* ((has-prefix (fboundp 'visual-wrap-prefix-mode))
         (both-on (and visual-line-mode
                       (or (not has-prefix)
                           (bound-and-true-p visual-wrap-prefix-mode))))
         (arg (if both-on -1 1)))
    (visual-line-mode arg)
    (when has-prefix
      (visual-wrap-prefix-mode arg))
    (message "Visual line and wrap prefix %s"
             (if (> arg 0) "enabled" "disabled"))))

;;;###autoload
(define-derived-mode ai-integration-agy-org-mode org-mode "AgyOrg"
  "Major mode derived from `org-mode' for Antigravity CLI staging buffers.
Inherits `org-mode' and `org-mode-hook', then applies buffer-local `agy'
session setup, initial folding, optional default template insertion, and
`ai-integration-agy-edit-mode'."
  :group 'ai-integration
  (ai-integration-agy--setup-buffer))

(keymap-set ai-integration-agy-org-mode-map
            "C-c C-x W" #'ai-integration-agy-toggle-visual-wrap)

;; Register `ai-integration-agy-org-mode' with `kirigami' when installed so
;; `kirigami-toggle-fold' uses the `org-mode' backend in derived buffers.
(with-eval-after-load 'kirigami
  (when (boundp 'kirigami-fold-list)
    (let ((org-entry (seq-find
                      (lambda (entry)
                        (and (listp (car entry))
                             (memq 'org-mode (car entry))))
                      kirigami-fold-list)))
      (when (and org-entry
                 (not (memq 'ai-integration-agy-org-mode (car org-entry))))
        (setcar org-entry
                (cons 'ai-integration-agy-org-mode (car org-entry)))))))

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
  (frame-param-handlers-unregister "ai-integration-fill-column")
  (frame-param-handlers-unregister "ai-integration-profile")
  (frame-param-handlers-unregister "ai-integration-target"))

(provide 'ai-integration)
;;; ai-integration.el ends here
;; Minor Mode, Derived Major Mode, and Zero-Global-Hook Activation:1 ends here
