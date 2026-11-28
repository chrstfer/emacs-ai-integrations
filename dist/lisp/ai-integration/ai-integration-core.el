;;; ai-integration-core.el --- Generic turn foundation for AI integrations -*- lexical-binding: t; -*-

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-core-topmatter][ai-integration-core-topmatter]]
;; Author: chrstfer
;; Version: 0.3.0
;; Package-Requires: ((emacs "29.1") (org "9.6"))
;; Keywords: tools, convenience, outlines

;;; Commentary:

;; Provides the generic, harness-agnostic turn foundation for `ai-integration':
;; shared customizations, the `ai-integration-core-turn-context' contract,
;; Org keyword and property readers, dissociated buffer setup, initial folding
;; and cursor placement, frame parameter handlers, `kirigami' mode registration,
;; and focus-safe Emacs server teardown.

;;; Code:

(require 'cl-lib)
(require 'org)
(require 'seq)
(require 'server)
(require 'subr-x)
(require 'frame-param-handlers)

(defvar kirigami-fold-list)
(defvar ai-integration-core--context)
(defvar ai-integration-core--initialized)
(defvar ai-integration-core--input-modified)
(declare-function ai-integration-artifact-mode "ai-integration-edit" (&optional arg))
;; ai-integration-core-topmatter ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-core-customizations][ai-integration-core-customizations]]
(defgroup ai-integration nil
  "Integrations between GNU Emacs and external AI tools."
  :group 'tools
  :prefix "ai-integration-")

(defcustom ai-integration-core-cache-dir
  (let ((env-dir (getenv "AI_INTEGRATION_CACHE_DIR")))
    (if (and env-dir (not (string-empty-p env-dir)))
        (expand-file-name env-dir)
      (let ((xdg-cache (getenv "XDG_CACHE_HOME")))
        (expand-file-name
         "emacs/ai-integrations"
         (if (and xdg-cache (not (string-empty-p xdg-cache)))
             xdg-cache
           "~/.cache")))))
  "Root directory for persistent `ai-integration' turn files and metadata.
Defaults to the `AI_INTEGRATION_CACHE_DIR' environment variable when set,
or `$XDG_CACHE_HOME/emacs/ai-integrations' (`~/.cache/emacs/ai-integrations')."
  :type 'directory
  :group 'ai-integration)

(defcustom ai-integration-core-default-fill-column 120
  "Default `fill-column' applied to `ai-integration' turn buffers.
Overridden by the `ai-integration-fill-column' frame parameter when present."
  :type 'natnum
  :group 'ai-integration)

(defcustom ai-integration-core-input-heading "Input"
  "Title of the level-1 Org heading holding the user prompt draft."
  :type 'string
  :group 'ai-integration)

(defcustom ai-integration-core-last-message-heading "Last Agent Message"
  "Title of the level-1 Org heading holding the previous assistant reply."
  :type 'string
  :group 'ai-integration)
;; ai-integration-core-customizations ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-core-public-api][ai-integration-core-public-api]]
(cl-defstruct ai-integration-core-turn-context
  "Metadata and lifecycle hooks describing an active AI turn buffer."
  harness
  (profile 'chat-turn)
  turn-id
  session-id
  parent-turn-id
  turn-seq
  target-file
  turn-file
  cwd
  project
  save-fn
  extra)

(defun ai-integration-core-current-context ()
  "Return the buffer-local `ai-integration-core-turn-context', or nil."
  ai-integration-core--context)

(defun ai-integration-core-input-modified-p ()
  "Return non-nil when `* Input' has been modified in the current turn."
  ai-integration-core--input-modified)

(defun ai-integration-core-set-input-modified (modified)
  "Set the buffer-local input-modified flag for this turn to MODIFIED."
  (setq-local ai-integration-core--input-modified (not (null modified))))

(defun ai-integration-core-read-keyword (name)
  "Read Org buffer keyword NAME from the top of the current buffer.
Searches case-insensitively for `#+NAME: VALUE' within the first 4096
characters of the widened buffer and returns trimmed VALUE, or nil."
  (save-excursion
    (save-restriction
      (widen)
      (goto-char (point-min))
      (let ((case-fold-search t)
            (limit (min (point-max) 4096))
            (pattern (format "^[ \t]*#\\+%s:[ \t]*\\(.+\\)$"
                             (regexp-quote name))))
        (when (re-search-forward pattern limit t)
          (let ((value (string-trim (match-string-no-properties 1))))
            (unless (string-empty-p value)
              value)))))))

(defun ai-integration-core-read-property (name)
  "Read Org `:PROPERTIES:' drawer property NAME from the top-level heading.
Inspects the first level-1 heading outside source blocks and falls back to
a document-level `:PROPERTIES:' drawer at the top of the buffer when the
heading does not define NAME.  Returns trimmed string value, or nil."
  (save-excursion
    (save-restriction
      (widen)
      (let ((found nil))
        (goto-char (point-min))
        (while (and (not found)
                    (re-search-forward "^\\* " nil t))
          (goto-char (line-beginning-position))
          (when (and (not (ai-integration-core--in-verbatim-block-p))
                     (= (org-outline-level) 1))
            (setq found (point)))
          (unless found
            (forward-line 1)))
        (let ((val (or (and found (org-entry-get found name nil))
                       (org-entry-get (point-min) name nil))))
          (when val
            (let ((trimmed (string-trim val)))
              (unless (string-empty-p trimmed)
                trimmed))))))))

(defun ai-integration-core-goto-level1-heading (title)
  "Move point to the first level-1 Org heading titled TITLE.
Ignores lines inside Org source blocks.  Returns non-nil when found,
leaving point at the start of the heading line, or restores point and
returns nil otherwise."
  (let ((found nil)
        (origin (point)))
    (goto-char (point-min))
    (while (and (not found)
                (re-search-forward "^\\* " nil t))
      (goto-char (line-beginning-position))
      (when (and (not (ai-integration-core--in-verbatim-block-p))
                 (= (org-outline-level) 1)
                 (string= (org-get-heading t t t t) title))
        (setq found t))
      (unless found
        (forward-line 1)))
    (unless found
      (goto-char origin))
    found))

(defun ai-integration-core-descriptive-buffer-name (harness cwd)
  "Build a descriptive turn buffer name for HARNESS and directory CWD.
Returns `*HARNESS:PROJECT*' when a project directory name can be derived
from CWD, or `*HARNESS-turn*' otherwise."
  (let* ((harness-name (cond
                        ((and (stringp harness) (not (string-empty-p harness)))
                         harness)
                        ((and (symbolp harness) harness)
                         (symbol-name harness))
                        (t "ai")))
         (project (ai-integration-core--project-name-from-cwd cwd)))
    (if project
        (format "*%s:%s*" harness-name project)
      (format "*%s-turn*" harness-name))))

(defun ai-integration-core-dissociate-buffer (buffer-name &optional write-fn)
  "Dissociate the current buffer from its visited file and rename it.
Unlocks any active file lock, clears `buffer-file-name' and
`buffer-file-truename' without resetting the major mode, and renames the
buffer to a unique name derived from BUFFER-NAME.  When WRITE-FN is
non-nil, installs it buffer-locally on `write-contents-functions' so
callers such as `org-edit-src-save' persist the buffer cleanly."
  (when buffer-file-name
    (unlock-buffer))
  (setq buffer-file-name nil
        buffer-file-truename nil)
  (when (and (stringp buffer-name) (not (string-empty-p buffer-name)))
    (rename-buffer buffer-name t))
  (when write-fn
    (add-hook 'write-contents-functions write-fn nil t))
  (current-buffer))

(defun ai-integration-core-resolve-fill-column ()
  "Return the initial `fill-column' for the current turn buffer.
Uses the `ai-integration-fill-column' frame parameter on `selected-frame'
when it is a positive integer or numeric string; otherwise returns
`ai-integration-core-default-fill-column'."
  (or (ai-integration-core--parse-positive-integer
       (frame-parameter (selected-frame) 'ai-integration-fill-column))
      ai-integration-core-default-fill-column))

(defun ai-integration-core-apply-initial-folding ()
  "Fold drawers and message subheadings while keeping `* Input' open."
  (save-excursion
    (save-restriction
      (widen)
      (org-fold-hide-drawer-all)
      (when (ai-integration-core-goto-level1-heading
             ai-integration-core-last-message-heading)
        (let ((end (save-excursion (org-end-of-subtree t t) (point))))
          (org-fold-show-entry)
          (org-fold-hide-drawer-all)
          (save-excursion
            (forward-line 1)
            (while (re-search-forward "^\\*\\* " end t)
              (goto-char (line-beginning-position))
              (unless (ai-integration-core--in-verbatim-block-p)
                (org-fold-hide-subtree))
              (forward-line 1)))))
      (when (ai-integration-core-goto-level1-heading
             ai-integration-core-input-heading)
        (org-fold-show-subtree)))))

(defun ai-integration-core-position-cursor-in-input ()
  "Reveal `* Input' and move point to the end of its editable body.
Returns the resulting point when found, or nil if `* Input' is absent."
  (when (ai-integration-core-goto-level1-heading
         ai-integration-core-input-heading)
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
        (push-mark (point) t nil))
      (point))))

(defun ai-integration-core-finish-turn (&optional buffer)
  "Close turn BUFFER and its TTY client frame without raising other frames.
BUFFER defaults to the current buffer.  Invokes `server-buffer-done' with
`server-raise-frame' bound to nil so GUI Emacs frames are never raised
above the calling terminal, then kills BUFFER if still live."
  (let ((buf (or buffer (current-buffer)))
        (server-raise-frame nil))
    (when (buffer-live-p buf)
      (with-current-buffer buf
        (set-buffer-modified-p nil)
        (if (and (bound-and-true-p server-buffer-clients)
                 (fboundp 'server-buffer-done))
            (progn
              (server-buffer-done buf)
              (when (buffer-live-p buf)
                (kill-buffer buf)))
          (kill-buffer buf))))))

;;;###autoload
(defun ai-integration-core-register-frame-handlers ()
  "Register `ai-integration' handlers with `frame-param-handlers'."
  (frame-param-handlers-register
   "ai-integration-fill-column"
   #'ai-integration-core--handle-fill-column-param)
  (frame-param-handlers-register
   "ai-integration-profile"
   #'ai-integration-core--handle-profile-param)
  (frame-param-handlers-register
   "ai-integration-target"
   #'ai-integration-core--handle-target-param))

;;;###autoload
(defun ai-integration-core-unregister-frame-handlers ()
  "Unregister `ai-integration' handlers from `frame-param-handlers'."
  (frame-param-handlers-unregister "ai-integration-fill-column")
  (frame-param-handlers-unregister "ai-integration-profile")
  (frame-param-handlers-unregister "ai-integration-target"))

;;;###autoload
(defun ai-integration-core-register-kirigami-mode (mode-symbol)
  "Register Org-derived MODE-SYMBOL with `kirigami-fold-list'.
Applies immediately when `kirigami-fold-list' is already bound and defers
via `with-eval-after-load' for lazy `kirigami' loading."
  (when (boundp 'kirigami-fold-list)
    (ai-integration-core--add-mode-to-kirigami mode-symbol))
  (with-eval-after-load 'kirigami
    (ai-integration-core--add-mode-to-kirigami mode-symbol)))

(defun ai-integration-core-find-open-turn-buffer (turn-file &optional exclude-buffer)
  "Return an existing live turn buffer matching TURN-FILE, or nil.
Canonicalizes TURN-FILE with `file-truename' and `expand-file-name',
comparing against each live buffer's `ai-integration-core--context'
`turn-file' slot or `ai-integration-agy--edit-file'.  Skips EXCLUDE-BUFFER
when non-nil."
  (when (and (stringp turn-file) (not (string-empty-p turn-file)))
    (let ((canonical (file-truename (expand-file-name turn-file))))
      (cl-loop for buf in (buffer-list)
               when (and (buffer-live-p buf)
                         (not (eq buf exclude-buffer))
                         (with-current-buffer buf
                           (let ((buf-file
                                  (or (and (bound-and-true-p ai-integration-core--context)
                                           (ai-integration-core-turn-context-p
                                            ai-integration-core--context)
                                           (ai-integration-core-turn-context-turn-file
                                            ai-integration-core--context))
                                      (bound-and-true-p ai-integration-agy--edit-file))))
                             (and (stringp buf-file)
                                  (not (string-empty-p buf-file))
                                  (equal (file-truename (expand-file-name buf-file))
                                         canonical)))))
               return buf))))

(defun ai-integration-core-handoff-to-existing-buffer (existing-buf dup-buf &optional new-target)
  "Hand off clients and target from DUP-BUF to EXISTING-BUF, then kill DUP-BUF.
Transfers any `server-buffer-clients' on DUP-BUF to EXISTING-BUF (updating
both buffer-local `server-buffer-clients' and each client's `buffers'
process property when `server' is loaded), updates NEW-TARGET on
EXISTING-BUF without overwriting unsaved edits, replaces DUP-BUF in all
windows displaying it, switches to EXISTING-BUF, and kills DUP-BUF.
Returns EXISTING-BUF."
  (when (and (buffer-live-p existing-buf)
             (buffer-live-p dup-buf)
             (not (eq existing-buf dup-buf)))
    (let ((clients (with-current-buffer dup-buf
                     (bound-and-true-p server-buffer-clients))))
      (when clients
        (with-current-buffer existing-buf
          (dolist (client clients)
            (unless (memq client (bound-and-true-p server-buffer-clients))
              (push client server-buffer-clients))
            (when (processp client)
              (let ((bufs (delq dup-buf
                                (copy-sequence (process-get client 'buffers)))))
                (unless (memq existing-buf bufs)
                  (push existing-buf bufs))
                (process-put client 'buffers bufs)))))
        (with-current-buffer dup-buf
          (setq-local server-buffer-clients nil))))
    (when (and (stringp new-target) (not (string-empty-p new-target)))
      (with-current-buffer existing-buf
        (when (and (bound-and-true-p ai-integration-core--context)
                   (ai-integration-core-turn-context-p ai-integration-core--context))
          (setf (ai-integration-core-turn-context-target-file
                 ai-integration-core--context)
                new-target))
        (when (boundp 'ai-integration-agy--target-file)
          (set (make-local-variable 'ai-integration-agy--target-file)
               new-target))))
    (dolist (win (get-buffer-window-list dup-buf nil t))
      (set-window-buffer win existing-buf))
    (when (eq (current-buffer) dup-buf)
      (switch-to-buffer existing-buf))
    (when (buffer-live-p dup-buf)
      (with-current-buffer dup-buf
        (set-buffer-modified-p nil))
      (kill-buffer dup-buf)))
  existing-buf)

(defun ai-integration-core-setup-turn-buffer (context &optional write-fn)
  "Configure the current buffer for an active turn described by CONTEXT.
CONTEXT must be an `ai-integration-core-turn-context' struct.  Missing
metadata slots are populated from buffer keywords and top-level Org
properties.  When visiting a file or when CONTEXT defines `turn-file',
dissociates the buffer, renames it descriptively, and installs WRITE-FN
(or a wrapper around CONTEXT's `save-fn') on `write-contents-functions'.
Isolates `default-directory' to CONTEXT's `cwd', applies initial folding,
positions point inside `* Input', and enables input modification tracking.
Returns the active `ai-integration-core-turn-context'."
  (unless (ai-integration-core-turn-context-p context)
    (error "Expected `ai-integration-core-turn-context': %S" context))
  (unless ai-integration-core--initialized
    (let* ((turn-file (or (ai-integration-core-turn-context-turn-file context)
                          buffer-file-name))
           (target (or (ai-integration-core-turn-context-target-file context)
                       (ai-integration-core-read-keyword
                        "AI_INTEGRATION_TARGET")))
           (existing (ai-integration-core-find-open-turn-buffer
                      turn-file (current-buffer))))
      (if existing
          (ai-integration-core-handoff-to-existing-buffer
           existing (current-buffer) target)
        (let* ((cwd (or (ai-integration-core-turn-context-cwd context)
                        (ai-integration-core-read-keyword "AI_INTEGRATION_CWD")))
               (turn-id (or (ai-integration-core-turn-context-turn-id context)
                            (ai-integration-core-read-property "TURN_ID")
                            (ai-integration-core-read-keyword
                             "AI_INTEGRATION_TURN_ID")))
               (session-id (or (ai-integration-core-turn-context-session-id context)
                               (ai-integration-core-read-property "SESSION_ID")
                               (ai-integration-core-read-keyword
                                "AI_INTEGRATION_SESSION_ID")))
               (parent-turn-id
                (or (ai-integration-core-turn-context-parent-turn-id context)
                    (ai-integration-core-read-property "PARENT_TURN_ID")))
               (turn-seq (or (ai-integration-core-turn-context-turn-seq context)
                             (ai-integration-core--parse-positive-integer
                              (ai-integration-core-read-property "TURN_SEQ"))))
               (project (or (ai-integration-core-turn-context-project context)
                            (ai-integration-core--project-name-from-cwd cwd)))
               (effective-write-fn
                (or write-fn
                    (when (ai-integration-core-turn-context-save-fn context)
                      #'ai-integration-core--write-contents))))
          (setf (ai-integration-core-turn-context-turn-file context) turn-file
                (ai-integration-core-turn-context-target-file context) target
                (ai-integration-core-turn-context-cwd context) cwd
                (ai-integration-core-turn-context-turn-id context) turn-id
                (ai-integration-core-turn-context-session-id context) session-id
                (ai-integration-core-turn-context-parent-turn-id context)
                parent-turn-id
                (ai-integration-core-turn-context-turn-seq context) turn-seq
                (ai-integration-core-turn-context-project context) project)
          (setq-local ai-integration-core--context context)
          (setq-local ai-integration-core--initialized t)
          (setq-local ai-integration-core--input-modified nil)
          (setq-local make-backup-files nil)
          (setq-local auto-save-default nil)
          (setq-local fill-column (ai-integration-core-resolve-fill-column))
          (let ((buf-name (ai-integration-core-descriptive-buffer-name
                           (ai-integration-core-turn-context-harness context)
                           (or cwd project))))
            (cond
             ((or buffer-file-name turn-file)
              (ai-integration-core-dissociate-buffer buf-name effective-write-fn))
             (effective-write-fn
              (add-hook 'write-contents-functions effective-write-fn nil t))))
          (when (and cwd (file-directory-p cwd))
            (setq-local default-directory (file-name-as-directory cwd)))
          (ai-integration-core-apply-initial-folding)
          (ai-integration-core-position-cursor-in-input)
          (setq-local ai-integration-core--input-modified nil)
          (add-hook 'after-change-functions
                    #'ai-integration-core--track-input-change nil t)
          (set-buffer-modified-p nil)))))
  ai-integration-core--context)
;; ai-integration-core-public-api ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-core-internal-variables][ai-integration-core-internal-variables]]
(defvar-local ai-integration-core--context nil
  "Buffer-local `ai-integration-core-turn-context' for the active turn.")

(defvar-local ai-integration-core--initialized nil
  "Non-nil after `ai-integration-core-setup-turn-buffer' completes.")

(defvar-local ai-integration-core--input-modified nil
  "Non-nil once the user modifies the editable `* Input' section.")
;; ai-integration-core-internal-variables ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-core-internal-functions][ai-integration-core-internal-functions]]
(defun ai-integration-core--in-verbatim-block-p (&optional pos)
  "Return non-nil when POS (default point) lies inside a verbatim Org block.
Tracks `#+begin_src', `#+begin_example', and `#+begin_verbatim' delimiters
explicitly so unescaped leading asterisks inside code fences are skipped."
  (or (org-in-src-block-p)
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

(defun ai-integration-core--parse-positive-integer (value)
  "Parse VALUE as a positive integer, returning nil when invalid."
  (let ((num (cond
              ((integerp value) value)
              ((and (stringp value) (string-match-p "\\`[0-9]+\\'" value))
               (string-to-number value))
              (t nil))))
    (when (and num (> num 0))
      num)))

(defun ai-integration-core--project-name-from-cwd (cwd)
  "Return the base directory name for CWD, or nil when unavailable."
  (when (and (stringp cwd) (not (string-empty-p cwd)))
    (let ((name (file-name-nondirectory (directory-file-name cwd))))
      (unless (string-empty-p name)
        name))))

(defun ai-integration-core--input-body-bounds ()
  "Return cons cell (START . END) for the `* Input' body, or nil."
  (save-excursion
    (save-restriction
      (widen)
      (when (ai-integration-core-goto-level1-heading
             ai-integration-core-input-heading)
        (let ((end (save-excursion (org-end-of-subtree t t) (point))))
          (forward-line 1)
          (cons (point) end))))))

(defun ai-integration-core--track-input-change (beg end _len)
  "Mark `ai-integration-core--input-modified' when BEG..END hits `* Input'."
  (unless ai-integration-core--input-modified
    (when-let* ((bounds (ai-integration-core--input-body-bounds)))
      (when (and (>= end (car bounds))
                 (<= beg (cdr bounds)))
        (setq-local ai-integration-core--input-modified t)))))

(defun ai-integration-core--write-contents ()
  "Persist dissociated turn buffer via the active context's `save-fn'.
Installed buffer-locally on `write-contents-functions' so callers such as
`org-edit-src-save' save the parent buffer when `buffer-file-name' is nil."
  (when-let* ((ctx ai-integration-core--context)
              (save-fn (ai-integration-core-turn-context-save-fn ctx)))
    (funcall save-fn)
    t))

(defun ai-integration-core--parse-profile (value)
  "Parse frame or buffer profile VALUE into a canonical symbol.
Recognizes `artifact-org', `artifact-md', `passthrough', and `chat-turn'."
  (let ((sym (cond
              ((symbolp value) value)
              ((and (stringp value) (not (string-empty-p value)))
               (intern value))
              (t nil))))
    (when (memq sym '(artifact-org artifact-md passthrough chat-turn))
      sym)))

(defun ai-integration-core--setup-artifact-buffer (profile &optional target)
  "Configure the current buffer for artifact editing with PROFILE and TARGET.
Activates `org-mode', dissociates the buffer from its staged file while
preserving its path as `turn-file' on `ai-integration-core--context',
sets `fill-column', and enables `ai-integration-artifact-mode'.
Never injects chat headings or topmatter."
  (let* ((resolved-target
          (or (and (stringp target) (not (string-empty-p target)) target)
              (and ai-integration-core--context
                   (ai-integration-core-turn-context-target-file
                    ai-integration-core--context))
              (ai-integration-core-read-keyword "AI_INTEGRATION_TARGET")))
         (turn-file
          (or (and ai-integration-core--context
                   (ai-integration-core-turn-context-turn-file
                    ai-integration-core--context))
              buffer-file-name))
         (ctx (or ai-integration-core--context
                  (make-ai-integration-core-turn-context
                   :harness "agy"
                   :profile profile
                   :target-file resolved-target
                   :turn-file turn-file))))
    (setf (ai-integration-core-turn-context-profile ctx) profile
          (ai-integration-core-turn-context-target-file ctx) resolved-target
          (ai-integration-core-turn-context-turn-file ctx) turn-file)
    (unless (derived-mode-p 'org-mode)
      (org-mode))
    (setq-local ai-integration-core--context ctx)
    (setq-local ai-integration-core--initialized t)
    (setq-local make-backup-files nil)
    (setq-local auto-save-default nil)
    (setq-local fill-column (ai-integration-core-resolve-fill-column))
    (when (or buffer-file-name turn-file)
      (ai-integration-core-dissociate-buffer
       (format "*artifact:%s*"
               (if (and resolved-target (not (string-empty-p resolved-target)))
                   (file-name-nondirectory resolved-target)
                 (symbol-name profile)))))
    (require 'ai-integration-edit nil t)
    (when (fboundp 'ai-integration-artifact-mode)
      (ai-integration-artifact-mode 1))
    (set-buffer-modified-p nil)
    ctx))

(defun ai-integration-core--handle-fill-column-param (frame value)
  "Apply frame parameter VALUE as the `fill-column' default on FRAME.
Stores the parsed width on FRAME's `ai-integration-fill-column' parameter
and updates the selected buffer when it is an active turn buffer."
  (when-let* ((cols (ai-integration-core--parse-positive-integer value)))
    (set-frame-parameter frame 'ai-integration-fill-column cols)
    (when (frame-live-p frame)
      (with-current-buffer (window-buffer (frame-selected-window frame))
        (when (or ai-integration-core--context
                  ai-integration-core--initialized)
          (setq-local fill-column cols))))))

(defun ai-integration-core--handle-profile-param (frame value)
  "Apply frame parameter VALUE as `ai-integration-profile' on FRAME.
When VALUE is `artifact-org' or `artifact-md', activates `org-mode' and
`ai-integration-artifact-mode' in a dissociated buffer."
  (when-let* ((profile (ai-integration-core--parse-profile value)))
    (set-frame-parameter frame 'ai-integration-profile profile)
    (when (and (frame-live-p frame)
               (memq profile '(artifact-org artifact-md)))
      (with-current-buffer (window-buffer (frame-selected-window frame))
        (ai-integration-core--setup-artifact-buffer
         profile (frame-parameter frame 'ai-integration-target))))))

(defun ai-integration-core--handle-target-param (frame value)
  "Apply frame parameter VALUE as `ai-integration-target' on FRAME.
Updates the selected buffer's context `target-file' when present."
  (when (and (stringp value) (not (string-empty-p value)))
    (set-frame-parameter frame 'ai-integration-target value)
    (when (frame-live-p frame)
      (with-current-buffer (window-buffer (frame-selected-window frame))
        (when ai-integration-core--context
          (setf (ai-integration-core-turn-context-target-file
                 ai-integration-core--context)
                value))))))

(defun ai-integration-core--add-mode-to-kirigami (mode-symbol)
  "Add MODE-SYMBOL to the `org-mode' entry in `kirigami-fold-list'."
  (when (boundp 'kirigami-fold-list)
    (let ((org-entry (seq-find
                      (lambda (entry)
                        (and (listp (car entry))
                             (memq 'org-mode (car entry))))
                      kirigami-fold-list)))
      (when (and org-entry
                 (not (memq mode-symbol (car org-entry))))
        (setcar org-entry
                (cons mode-symbol (car org-entry)))))))
;; ai-integration-core-internal-functions ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-core-footmatter][ai-integration-core-footmatter]]
(provide 'ai-integration-core)
;;; ai-integration-core.el ends here
;; ai-integration-core-footmatter ends here
