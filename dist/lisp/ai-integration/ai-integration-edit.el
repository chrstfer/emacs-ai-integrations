;;; ai-integration-edit.el --- Turn editing, commit, abort, and save bridge -*- lexical-binding: t; -*-

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-edit-topmatter][ai-integration-edit-topmatter]]
;; Author: chrstfer
;; Version: 0.3.0
;; Package-Requires: ((emacs "29.1") (org "9.6"))
;; Keywords: tools, convenience, outlines

;;; Commentary:

;; Provides turn editing lifecycle commands and minor mode for
;; `ai-integration': persistent turn-file saving (`C-x C-s'), the `C-c ''
;; (`org-edit-special' / `org-edit-src-save') parent-save bridge,
;; `* Input' extraction with heading-level reduction and trimming,
;; target commit (`C-c C-]' / `C-x #'), and abort (`C-c C-k') with
;; ADR-0005 unmodified-turn cleanup.

;;; Code:

(require 'cl-lib)
(require 'org)
(require 'subr-x)
(require 'ai-integration-core)
;; ai-integration-edit-topmatter ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-edit-customizations][ai-integration-edit-customizations]]
(defcustom ai-integration-edit-reduce-input-headings t
  "When non-nil, reduce heading levels inside `* Input' by 1 on commit.
Because the top-level `* Input' heading is not returned to the harness,
reducing nested headings turns `** Section' into `* Section'."
  :type 'boolean
  :group 'ai-integration)

(defcustom ai-integration-edit-delete-unmodified-on-abort t
  "When non-nil, delete the turn file on abort if `* Input' is unmodified.
Implements ADR-0005 cleanup so untouched aborted turns do not accumulate
on disk while modified turns are retained."
  :type 'boolean
  :group 'ai-integration)

(defcustom ai-integration-edit-header-line nil
  "Optional header line displayed in `ai-integration-edit-mode' buffers.
When non-nil, sets buffer-local `header-line-format' on activation.
Set to nil to leave `header-line-format' untouched for harness adapters."
  :type '(choice (const :tag "Disabled" nil) string)
  :group 'ai-integration)
;; ai-integration-edit-customizations ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-edit-public-api][ai-integration-edit-public-api]]
(defun ai-integration-edit-reduce-heading-levels (text)
  "Reduce every Org heading level in TEXT by 1 star outside verbatim blocks.
Lines starting with two or more asterisks followed by whitespace outside
`#+begin_src', `#+begin_example', and `#+begin_verbatim' blocks lose one
leading asterisk (for example `** Topic' becomes `* Topic')."
  (let ((lines (split-string text "\n"))
        (in-block nil)
        (result nil))
    (dolist (line lines)
      (let ((delim (ai-integration-edit--verbatim-delimiter-kind line)))
        (cond
         ((and (not in-block) (eq (car delim) 'begin))
          (setq in-block (cdr delim))
          (push line result))
         ((and in-block
               (eq (car delim) 'end)
               (string= (cdr delim) in-block))
          (setq in-block nil)
          (push line result))
         ((and (not in-block)
               (string-match "\\`\\*\\(\\*+[ \t]+.*\\)\\'" line))
          (push (match-string 1 line) result))
         (t
          (push line result)))))
    (mapconcat #'identity (nreverse result) "\n")))

(defun ai-integration-edit-extract-input ()
  "Extract the body of the level-1 `* Input' subtree without its heading line.
Strips leading and trailing whitespace before returning the transformed text.
When `ai-integration-edit-reduce-input-headings' is non-nil, reduce all
nested Org heading levels inside the extracted text by 1."
  (save-excursion
    (save-restriction
      (widen)
      (unless (ai-integration-core-goto-level1-heading
               ai-integration-core-input-heading)
        (user-error "Cannot find top-level heading `* %s'"
                    ai-integration-core-input-heading))
      (let ((subtree-end (save-excursion (org-end-of-subtree t t) (point))))
        (forward-line 1)
        (let* ((body-start (point))
               (raw (if (< body-start subtree-end)
                        (buffer-substring-no-properties body-start subtree-end)
                      ""))
               (trimmed (string-trim raw))
               (processed (if (and ai-integration-edit-reduce-input-headings
                                   (not (string-empty-p trimmed)))
                              (ai-integration-edit-reduce-heading-levels trimmed)
                            trimmed)))
          (string-trim processed))))))

(defun ai-integration-edit-write-contents ()
  "Persist a dissociated turn buffer during `save-buffer' or `org-edit-src-save'.
Installed buffer-locally on `write-contents-functions' when no custom
handler is already registered.  Invokes the active context's `save-fn' or
`ai-integration-edit-save-edit' when a turn file is configured and returns
t; returns nil when the current buffer is not an active turn buffer."
  (when-let* ((ctx (ai-integration-core-current-context)))
    (let ((save-fn (ai-integration-core-turn-context-save-fn ctx))
          (turn-file (or (ai-integration-core-turn-context-turn-file ctx)
                         buffer-file-name)))
      (cond
       (save-fn
        (funcall save-fn)
        t)
       ((and (stringp turn-file) (not (string-empty-p turn-file)))
        (ai-integration-edit-save-edit)
        t)
       (t nil)))))

;;; Interactive Commands

;;;###autoload
(defun ai-integration-edit-save-edit ()
  "Persist the current turn buffer (including edits and templates) to disk.
Writes the widened buffer to the active context's `turn-file' (falling
back to `buffer-file-name') and clears the buffer's modified flag."
  (interactive)
  (let* ((ctx (ai-integration-core-current-context))
         (turn-file (or (and ctx (ai-integration-core-turn-context-turn-file ctx))
                        buffer-file-name)))
    (unless (and (stringp turn-file) (not (string-empty-p turn-file)))
      (user-error "No persistent turn file associated with this buffer"))
    (make-directory (file-name-directory (expand-file-name turn-file)) t)
    (save-restriction
      (widen)
      (write-region (point-min) (point-max) turn-file nil 'silent))
    (set-buffer-modified-p nil)
    (when (called-interactively-p 'interactive)
      (message "Saved turn edit to %s" turn-file))
    turn-file))

;;;###autoload
(defun ai-integration-edit-commit ()
  "Save the turn file, write output to target, and finish the turn.
When the active context's `profile' is `artifact-org' or `artifact-md',
writes the full widened buffer verbatim without `* Input' extraction or
heading-level reduction.  Otherwise extracts `* Input'."
  (interactive)
  (when buffer-read-only
    (user-error "Turn buffer is read-only; commit and abort disabled"))
  (let* ((ctx (ai-integration-core-current-context))
         (profile (and ctx (ai-integration-core-turn-context-profile ctx)))
         (target (or (and ctx (ai-integration-core-turn-context-target-file ctx))
                     (ai-integration-core-read-keyword "AI_INTEGRATION_TARGET")))
         (turn-file (or (and ctx (ai-integration-core-turn-context-turn-file ctx))
                        buffer-file-name)))
    (unless (and (stringp target) (not (string-empty-p target)))
      (user-error "No target file associated with this turn buffer"))
    (when (and (stringp turn-file) (not (string-empty-p turn-file)))
      (ai-integration-edit-save-edit))
    (let ((output-text
           (if (memq profile '(artifact-org artifact-md))
               (save-restriction
                 (widen)
                 (buffer-substring-no-properties (point-min) (point-max)))
             (ai-integration-edit-extract-input))))
      (make-directory (file-name-directory (expand-file-name target)) t)
      (write-region output-text nil target nil 'silent))
    (ai-integration-core-finish-turn)))

;;;###autoload
(defun ai-integration-edit-abort ()
  "Abort editing without modifying the target file and finish the turn.
Deletes the persistent turn file when
`ai-integration-edit-delete-unmodified-on-abort' is non-nil and `* Input'
was never modified."
  (interactive)
  (when buffer-read-only
    (user-error "Turn buffer is read-only; commit and abort disabled"))
  (let* ((ctx (ai-integration-core-current-context))
         (turn-file (and ctx (ai-integration-core-turn-context-turn-file ctx))))
    (when (and ai-integration-edit-delete-unmodified-on-abort
               (stringp turn-file)
               (not (string-empty-p turn-file))
               (file-exists-p turn-file)
               (not (ai-integration-core-input-modified-p)))
      (delete-file turn-file))
    (ai-integration-core-finish-turn)))

(defvar-keymap ai-integration-edit-mode-map
  :doc "Keymap active in `ai-integration-edit-mode' buffers."
  "C-c C-]" #'ai-integration-edit-commit
  "<remap> <server-edit>" #'ai-integration-edit-commit
  "<remap> <save-buffer>" #'ai-integration-edit-save-edit
  "C-c C-k" #'ai-integration-edit-abort)

;;;###autoload
(define-minor-mode ai-integration-edit-mode
  "Minor mode for AI turn commit, abort, and persistent save commands."
  :lighter " AIEdit"
  :keymap ai-integration-edit-mode-map
  :group 'ai-integration
  (if ai-integration-edit-mode
      (progn
        (when ai-integration-edit-header-line
          (setq-local header-line-format ai-integration-edit-header-line))
        (unless write-contents-functions
          (add-hook 'write-contents-functions
                    #'ai-integration-edit-write-contents nil t)))
    (when (and ai-integration-edit-header-line
               (equal header-line-format ai-integration-edit-header-line))
      (kill-local-variable 'header-line-format))
    (remove-hook 'write-contents-functions
                 #'ai-integration-edit-write-contents t)))

(defcustom ai-integration-artifact-header-line
  "Artifact: C-c C-] / C-x # commit, C-x C-s save staged, C-c C-k abort"
  "Header line displayed in `ai-integration-artifact-mode' buffers.
Set to nil to disable the header line."
  :type '(choice (const :tag "Disabled" nil) string)
  :group 'ai-integration)

(declare-function ai-integration-agy-commit "ai-integration" ())
(declare-function ai-integration-agy-abort "ai-integration" ())
(declare-function ai-integration-agy-save-edit "ai-integration" ())

(defun ai-integration-artifact-commit ()
  "Commit the active artifact buffer verbatim."
  (interactive)
  (if (and (not (ai-integration-core-current-context))
           (fboundp 'ai-integration-agy-commit))
      (ai-integration-agy-commit)
    (ai-integration-edit-commit)))

(defun ai-integration-artifact-abort ()
  "Abort artifact editing without modifying the target file."
  (interactive)
  (if (and (not (ai-integration-core-current-context))
           (fboundp 'ai-integration-agy-abort))
      (ai-integration-agy-abort)
    (ai-integration-edit-abort)))

(defun ai-integration-artifact-save ()
  "Save the staged artifact copy."
  (interactive)
  (if (and (not (ai-integration-core-current-context))
           (fboundp 'ai-integration-agy-save-edit))
      (ai-integration-agy-save-edit)
    (ai-integration-edit-save-edit)))

(defvar-keymap ai-integration-artifact-mode-map
  :doc "Keymap active in `ai-integration-artifact-mode' buffers."
  "C-c C-]" #'ai-integration-artifact-commit
  "<remap> <server-edit>" #'ai-integration-artifact-commit
  "<remap> <save-buffer>" #'ai-integration-artifact-save
  "C-c C-k" #'ai-integration-artifact-abort)

;;;###autoload
(define-minor-mode ai-integration-artifact-mode
  "Minor mode for verbatim artifact editing, commit, abort, and save."
  :lighter " AIArtifact"
  :keymap ai-integration-artifact-mode-map
  :group 'ai-integration
  (if ai-integration-artifact-mode
      (progn
        (when ai-integration-artifact-header-line
          (setq-local header-line-format ai-integration-artifact-header-line))
        (unless write-contents-functions
          (add-hook 'write-contents-functions
                    #'ai-integration-edit-write-contents nil t)))
    (when (and ai-integration-artifact-header-line
               (equal header-line-format ai-integration-artifact-header-line))
      (kill-local-variable 'header-line-format))
    (remove-hook 'write-contents-functions
                 #'ai-integration-edit-write-contents t)))
;; ai-integration-edit-public-api ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-edit-internal-helpers][ai-integration-edit-internal-helpers]]
(defun ai-integration-edit--verbatim-delimiter-kind (line)
  "Return `(begin . TYPE)' or `(end . TYPE)' when LINE is a verbatim fence.
Recognizes `#+begin_src', `#+begin_example', `#+begin_verbatim' and their
corresponding `#+end_*' delimiters case-insensitively, or returns nil."
  (let ((case-fold-search t))
    (when (string-match
           "\\`[ \t]*#\\+\\(begin\\|end\\)_\\(src\\|example\\|verbatim\\)\\(?:\\b\\|\\'\\)"
           line)
      (cons (intern (downcase (match-string 1 line)))
            (downcase (match-string 2 line))))))
;; ai-integration-edit-internal-helpers ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-edit-footmatter][ai-integration-edit-footmatter]]
(provide 'ai-integration-edit)
;;; ai-integration-edit.el ends here
;; ai-integration-edit-footmatter ends here
