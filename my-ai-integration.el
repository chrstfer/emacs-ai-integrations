;;; my-ai-integration.el --- Emacs integrations for AI CLI tools -*- lexical-binding: t; -*-

;; [[file:my-ai-integration.org::*Package Header and Dependencies][Package Header and Dependencies:2]]
;; Author: chrstfer
;; Version: 0.1.0
;; Package-Requires: ((emacs "29.1") (org "9.6"))
;; Keywords: tools, convenience, outlines

;;; Commentary:

;; Provides an Emacs Org-mode external editor workflow for the Antigravity
;; CLI (`agy`) Ctrl+g command and future AI tool integrations.

;;; Code:

(require 'org)
(require 'server)
(require 'subr-x)
;; Package Header and Dependencies:2 ends here

;; [[file:my-ai-integration.org::*Customization Group and Variables][Customization Group and Variables:1]]
(defgroup my-ai-integration nil
  "Integrations between GNU Emacs and external AI tools."
  :group 'tools
  :prefix "my-ai-integration-")

(defcustom my-ai-integration-agy-input-heading "Input"
  "Title of the level-1 Org heading holding the user prompt draft."
  :type 'string
  :group 'my-ai-integration)

(defcustom my-ai-integration-agy-header-line
  "agy prompt: C-c C-] / C-x # commit, C-c C-k abort"
  "Header line displayed in `my-ai-integration-agy-edit-mode' buffers.
Set to nil to disable the header line."
  :type '(choice (const :tag "Disabled" nil) string)
  :group 'my-ai-integration)

(defvar-local my-ai-integration-agy--target-file nil
  "Path to the temporary `.txt' file owned by `agy'.")

(defvar-local my-ai-integration-agy--cwd nil
  "Working directory of the invoking `agy' process.")

(defvar-local my-ai-integration-agy--initialized nil
  "Non-nil after staging buffer initialization completes.")
;; Customization Group and Variables:1 ends here

;; [[file:my-ai-integration.org::*Metadata Discovery Helpers][Metadata Discovery Helpers:1]]
(defun my-ai-integration-agy--read-keyword (keyword)
  "Read the value of Org buffer KEYWORD from the top of the current buffer."
  (save-excursion
    (save-restriction
      (widen)
      (goto-char (point-min))
      (let ((limit (min (point-max) 2048))
            (pattern (format "^#\\+%s:[ \t]*\\(.+\\)$" (regexp-quote keyword))))
        (when (re-search-forward pattern limit t)
          (string-trim (match-string-no-properties 1)))))))

(defun my-ai-integration-agy--frame-param (param)
  "Return string value of frame parameter PARAM on the selected frame, or nil."
  (let ((val (frame-parameter (selected-frame) param)))
    (when (and (stringp val) (not (string-empty-p val)))
      val)))

(defun my-ai-integration-agy--detect-target ()
  "Return the `agy' target `.txt' path for the current buffer, or nil."
  (or my-ai-integration-agy--target-file
      (my-ai-integration-agy--read-keyword "MY_AI_INTEGRATION_TARGET")
      (my-ai-integration-agy--frame-param 'my-ai-integration-agy-target)))

(defun my-ai-integration-agy--detect-cwd ()
  "Return the `agy' working directory for the current buffer, or nil."
  (or my-ai-integration-agy--cwd
      (my-ai-integration-agy--read-keyword "MY_AI_INTEGRATION_CWD")
      (my-ai-integration-agy--frame-param 'my-ai-integration-agy-cwd)))
;; Metadata Discovery Helpers:1 ends here

;; [[file:my-ai-integration.org::*Input Subtree Navigation and Extraction][Input Subtree Navigation and Extraction:1]]
(defun my-ai-integration-agy--goto-input-heading ()
  "Move point to the level-1 Input heading and return non-nil if found."
  (let ((target-title my-ai-integration-agy-input-heading)
        (found nil))
    (goto-char (point-min))
    (while (and (not found)
                (re-search-forward "^\\* " nil t))
      (goto-char (line-beginning-position))
      (when (and (not (org-in-src-block-p))
                 (= (org-outline-level) 1)
                 (string= (org-get-heading t t t t) target-title))
        (setq found t))
      (unless found
        (forward-line 1)))
    found))

(defun my-ai-integration-agy--position-cursor-in-input ()
  "Reveal the Input subtree and move point to the end of its editable body."
  (when (my-ai-integration-agy--goto-input-heading)
    (if (fboundp 'org-fold-show-subtree)
        (org-fold-show-subtree)
      (with-no-warnings (org-show-subtree)))
    (let ((subtree-end (save-excursion (org-end-of-subtree t t) (point))))
      (forward-line 1)
      (when (eobp)
        (insert "\n"))
      (goto-char subtree-end)
      (skip-chars-backward "\n")
      (when (< (point) (save-excursion
                         (my-ai-integration-agy--goto-input-heading)
                         (forward-line 1)
                         (point)))
        (my-ai-integration-agy--goto-input-heading)
        (forward-line 1)))))

(defun my-ai-integration-agy-extract-input ()
  "Return the verbatim body of the level-1 Input subtree without its heading."
  (save-excursion
    (save-restriction
      (widen)
      (unless (my-ai-integration-agy--goto-input-heading)
        (user-error "Cannot find top-level heading `* %s'"
                    my-ai-integration-agy-input-heading))
      (let ((subtree-end (save-excursion (org-end-of-subtree t t) (point))))
        (forward-line 1)
        (let* ((body-start (point))
               (raw (if (< body-start subtree-end)
                        (buffer-substring-no-properties body-start subtree-end)
                      ""))
               (trimmed (string-trim-right raw "[\r\n]+")))
          (if (string-empty-p trimmed)
              ""
            (concat trimmed "\n")))))))
;; Input Subtree Navigation and Extraction:1 ends here

;; [[file:my-ai-integration.org::*Focus-Safe Server Teardown, Commit, and Abort][Focus-Safe Server Teardown, Commit, and Abort:1]]
(defun my-ai-integration-agy--finish-session ()
  "Close the current staging buffer and client frame without raising other frames."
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

(defun my-ai-integration-agy-commit ()
  "Write the `* Input' subtree body to `agy''s temporary file and close the frame."
  (interactive)
  (let ((target (my-ai-integration-agy--detect-target)))
    (unless target
      (user-error "No agy target file associated with this buffer"))
    (let ((input-text (my-ai-integration-agy-extract-input)))
      (write-region input-text nil target nil 'silent))
    (my-ai-integration-agy--finish-session)))

(defun my-ai-integration-agy-abort ()
  "Abort editing without modifying `agy''s temporary file and close the frame."
  (interactive)
  (my-ai-integration-agy--finish-session))
;; Focus-Safe Server Teardown, Commit, and Abort:1 ends here

;; [[file:my-ai-integration.org::*Minor Mode and Automatic Activation][Minor Mode and Automatic Activation:1]]
(defvar-keymap my-ai-integration-agy-edit-mode-map
  :doc "Keymap active in `my-ai-integration-agy-edit-mode' buffers."
  "C-c C-]" #'my-ai-integration-agy-commit
  "<remap> <server-edit>" #'my-ai-integration-agy-commit
  "C-c C-k" #'my-ai-integration-agy-abort)

;;;###autoload
(define-minor-mode my-ai-integration-agy-edit-mode
  "Minor mode for editing Antigravity CLI (`agy') prompts in Org-mode."
  :lighter " AgyEdit"
  :keymap my-ai-integration-agy-edit-mode-map
  (if my-ai-integration-agy-edit-mode
      (when my-ai-integration-agy-header-line
        (setq-local header-line-format my-ai-integration-agy-header-line))
    (kill-local-variable 'header-line-format)))

(defun my-ai-integration-agy--setup-buffer ()
  "Configure the current Org buffer as an `agy' external editor session."
  (unless my-ai-integration-agy--initialized
    (let ((target (my-ai-integration-agy--detect-target))
          (cwd (my-ai-integration-agy--detect-cwd)))
      (when target
        (setq-local my-ai-integration-agy--target-file target)
        (setq-local my-ai-integration-agy--cwd cwd)
        (setq-local my-ai-integration-agy--initialized t)
        (setq-local make-backup-files nil)
        (setq-local auto-save-default nil)
        (when (and cwd (file-directory-p cwd))
          (setq-local default-directory (file-name-as-directory cwd)))
        (my-ai-integration-agy-edit-mode 1)
        (my-ai-integration-agy--position-cursor-in-input)
        (set-buffer-modified-p nil)))))

;;;###autoload
(defun my-ai-integration-agy-enable ()
  "Register hooks to auto-configure `agy' external editor staging buffers."
  (interactive)
  (add-hook 'org-mode-hook #'my-ai-integration-agy--setup-buffer)
  (add-hook 'server-visit-hook #'my-ai-integration-agy--setup-buffer))

;;;###autoload
(defun my-ai-integration-agy-disable ()
  "Unregister `agy' external editor hooks."
  (interactive)
  (remove-hook 'org-mode-hook #'my-ai-integration-agy--setup-buffer)
  (remove-hook 'server-visit-hook #'my-ai-integration-agy--setup-buffer))

(provide 'my-ai-integration)
;;; my-ai-integration.el ends here
;; Minor Mode and Automatic Activation:1 ends here
