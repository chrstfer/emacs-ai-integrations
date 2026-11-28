;;; ai-integration-transforms.el --- Interactive document transforms -*- lexical-binding: t; -*-

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-transforms-topmatter][ai-integration-transforms-topmatter]]
;; Author: chrstfer
;; Version: 0.1.0
;; Package-Requires: ((emacs "29.1") (org "9.6"))
;; Keywords: tools, convenience, outlines

;;; Commentary:

;; Provides interactive document transform commands usable from any Emacs
;; buffer, starting with `ai-integration-gfm-to-org', and defines the
;; `ai-integration-doc-transforms-mode' minor mode stub for future
;; middleware pipeline toggles, profile selection, and AST inspection.

;;; Code:

(require 'org)
(require 'subr-x)
;; ai-integration-transforms-topmatter ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-transforms-customizations][ai-integration-transforms-customizations]]
(defgroup ai-integration-transforms nil
  "Interactive document transforms backed by `agent_doc_transforms'."
  :group 'ai-integration
  :prefix "ai-integration-transforms-")

(defcustom ai-integration-transforms-python-program nil
  "Python command used to invoke `agent_doc_transforms'.
When nil, auto-detects the repository `.venv/bin/python', `uv run',
or `python3' with `PYTHONPATH' pointing at `dist/src'.
When a string, names the Python executable to invoke with `-m'.
When a list of strings, specifies the command prefix before `-m'."
  :type '(choice (const :tag "Auto-detect" nil)
                 (file :tag "Python executable")
                 (repeat :tag "Command and arguments" string))
  :group 'ai-integration-transforms)

(defcustom ai-integration-transforms-default-table-format "org"
  "Default Org table rendering format passed to `convert-md'."
  :type '(choice (const :tag "Org native tables" "org")
                 (const :tag "table.el grid tables" "table.el"))
  :group 'ai-integration-transforms)

(defcustom ai-integration-transforms-default-shift 0
  "Default heading level shift passed to `convert-md'."
  :type 'integer
  :group 'ai-integration-transforms)
;; ai-integration-transforms-customizations ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-transforms-public-api][ai-integration-transforms-public-api]]
(defvar-keymap ai-integration-doc-transforms-mode-map
  :doc "Keymap for `ai-integration-doc-transforms-mode'.
Reserves the `C-c C-t' prefix for future middleware, profile, and AST commands."
  "C-c C-t g" #'ai-integration-gfm-to-org)

;;;###autoload
(define-minor-mode ai-integration-doc-transforms-mode
  "Minor mode for interactive document transforms in any buffer.

Currently binds `C-c C-t g' to `ai-integration-gfm-to-org' and reserves
the `C-c C-t' prefix for planned middleware pipeline toggles, transform
profile selection, and document AST inspection commands."
  :init-value nil
  :lighter " DocTx"
  :keymap ai-integration-doc-transforms-mode-map
  :group 'ai-integration-transforms)
;; ai-integration-transforms-public-api ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-transforms-interactive-commands][ai-integration-transforms-interactive-commands]]
;;;###autoload
(defun ai-integration-gfm-to-org (&optional arg)
  "Convert GitHub-Flavored Markdown to Org-mode using `agent_doc_transforms'.

Operates on the active region when `use-region-p' is non-nil, otherwise
on the entire buffer.  Passes `--shift' from
`ai-integration-transforms-default-shift' and `--table-format' from
`ai-integration-transforms-default-table-format'.

By default, replaces the region or buffer in place, switching the
current buffer to `org-mode' when converting the whole buffer unless it
already derives from `org-mode'.  With prefix argument ARG (e.g. `C-u'),
writes the converted Org output into `*ai-integration-gfm-to-org*' in
`org-mode' and displays it without modifying the source buffer."
  (interactive "P")
  (let* ((region-p (use-region-p))
         (beg (if region-p (region-beginning) (point-min)))
         (end (if region-p (region-end) (point-max)))
         (converted (ai-integration-transforms--convert-region beg end)))
    (if arg
        (let ((out-buf (get-buffer-create "*ai-integration-gfm-to-org*")))
          (with-current-buffer out-buf
            (let ((inhibit-read-only t))
              (erase-buffer)
              (insert converted)
              (unless (derived-mode-p 'org-mode)
                (org-mode))
              (goto-char (point-min))))
          (display-buffer out-buf))
      (save-excursion
        (goto-char beg)
        (delete-region beg end)
        (insert converted))
      (unless (or region-p (derived-mode-p 'org-mode))
        (org-mode)))))
;; ai-integration-transforms-interactive-commands ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-transforms-helpers][ai-integration-transforms-helpers]]
(defun ai-integration-transforms--repo-root ()
  "Return the repository root containing `dist/src' or `pyproject.toml', or nil."
  (or (locate-dominating-file default-directory "pyproject.toml")
      (let* ((lib (or (locate-library "ai-integration-transforms")
                      load-file-name
                      buffer-file-name)))
        (when lib
          (let* ((lisp-sub (file-name-directory (expand-file-name lib)))
                 (lisp-dir (file-name-directory (directory-file-name lisp-sub)))
                 (dist-dir (file-name-directory (directory-file-name lisp-dir)))
                 (root (file-name-directory (directory-file-name dist-dir))))
            (when (and root (file-directory-p (expand-file-name "dist/src" root)))
              root))))))

(defun ai-integration-transforms--python-command ()
  "Return a cons cell (COMMAND-LIST . EXTRA-ENV) for `agent_doc_transforms'."
  (let ((repo-root (ai-integration-transforms--repo-root)))
    (cond
     ((stringp ai-integration-transforms-python-program)
      (cons (list ai-integration-transforms-python-program "-m" "agent_doc_transforms")
            nil))
     ((and (listp ai-integration-transforms-python-program)
           ai-integration-transforms-python-program)
      (cons (append ai-integration-transforms-python-program
                    '("-m" "agent_doc_transforms"))
            nil))
     ((and repo-root
           (file-executable-p (expand-file-name ".venv/bin/python" repo-root)))
      (cons (list (expand-file-name ".venv/bin/python" repo-root)
                  "-m" "agent_doc_transforms")
            nil))
     ((and repo-root
           (file-exists-p (expand-file-name "pyproject.toml" repo-root))
           (executable-find "uv"))
      (cons (list "uv" "run" "--project" repo-root
                  "python" "-m" "agent_doc_transforms")
            nil))
     (t
      (let ((py (or (executable-find "python3") "python3"))
            (env (when repo-root
                   (let* ((src-dir (expand-file-name "dist/src" repo-root))
                          (cur (getenv "PYTHONPATH")))
                     (list (concat "PYTHONPATH="
                                   (if (and cur (not (string-empty-p cur)))
                                       (concat src-dir path-separator cur)
                                     src-dir)))))))
        (cons (list py "-m" "agent_doc_transforms") env))))))

(defun ai-integration-transforms--convert-region (beg end)
  "Convert Markdown text between BEG and END to Org via `convert-md'.
Returns the converted string or signals a `user-error' on failure."
  (let* ((cmd-spec (ai-integration-transforms--python-command))
         (cmd (car cmd-spec))
         (extra-env (cdr cmd-spec))
         (program (car cmd))
         (args (append (cdr cmd)
                       (list "convert-md"
                             "--shift" (number-to-string
                                        ai-integration-transforms-default-shift)
                             "--table-format"
                             ai-integration-transforms-default-table-format)))
         (stderr-file (make-temp-file "ai-gfm-to-org-stderr-"))
         (source-buf (current-buffer)))
    (unwind-protect
        (with-temp-buffer
          (let ((out-buf (current-buffer))
                (coding-system-for-read 'utf-8)
                (coding-system-for-write 'utf-8)
                (process-environment (append extra-env process-environment)))
            (with-current-buffer source-buf
              (let ((status (apply #'call-process-region
                                   beg end program nil
                                   (list out-buf stderr-file)
                                   nil args)))
                (unless (eql status 0)
                  (let ((err (string-trim
                              (with-temp-buffer
                                (insert-file-contents stderr-file)
                                (buffer-string)))))
                    (user-error "ai-integration-gfm-to-org failed (exit %s): %s"
                                status
                                (if (string-empty-p err) "unknown error" err)))))))
          (buffer-string))
      (when (file-exists-p stderr-file)
        (delete-file stderr-file)))))
;; ai-integration-transforms-helpers ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-transforms-footmatter][ai-integration-transforms-footmatter]]
(provide 'ai-integration-transforms)
;;; ai-integration-transforms.el ends here
;; ai-integration-transforms-footmatter ends here
