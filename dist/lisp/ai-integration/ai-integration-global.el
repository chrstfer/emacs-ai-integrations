;;; ai-integration-global.el --- Global minor mode and active editor cycling -*- lexical-binding: t; -*-

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-global-topmatter][ai-integration-global-topmatter]]
;; Author: chrstfer
;; Version: 0.1.0
;; Package-Requires: ((emacs "29.1") (org "9.6"))
;; Keywords: tools, convenience, outlines

;;; Commentary:

;; Provides `ai-integration-global-mode', a global minor mode with a
;; customizable prefix keymap for cycling between active `agy' editor
;; buffers and invoking global document transform commands.

;;; Code:

(require 'subr-x)
(require 'ai-integration-core)

(declare-function ai-integration-gfm-to-org "ai-integration-transforms" (&optional arg))
(defvar ai-integration-artifact-mode)
;; ai-integration-global-topmatter ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-global-customizations][ai-integration-global-customizations]]
(defvar ai-integration-global--bound-prefix-key nil
  "Prefix key currently bound in `ai-integration-global-mode-map'.")

(defun ai-integration-global--apply-prefix-key (new-key)
  "Bind NEW-KEY in `ai-integration-global-mode-map' to the command map."
  (when (and (boundp 'ai-integration-global-mode-map)
             (boundp 'ai-integration-global-command-map))
    (when (and (stringp ai-integration-global--bound-prefix-key)
               (not (string-empty-p ai-integration-global--bound-prefix-key))
               (not (equal ai-integration-global--bound-prefix-key new-key)))
      (keymap-unset ai-integration-global-mode-map
                    ai-integration-global--bound-prefix-key t))
    (when (and (stringp new-key) (not (string-empty-p new-key)))
      (keymap-set ai-integration-global-mode-map
                  new-key ai-integration-global-command-map)
      (setq ai-integration-global--bound-prefix-key new-key))))

(defun ai-integration-global--set-prefix-key (symbol value)
  "Custom setter for `ai-integration-global-prefix-key'."
  (set-default symbol value)
  (ai-integration-global--apply-prefix-key value))

(defcustom ai-integration-global-prefix-key "C-c A"
  "Prefix key sequence for `ai-integration-global-mode' commands."
  :type 'string
  :set #'ai-integration-global--set-prefix-key
  :group 'ai-integration)
;; ai-integration-global-customizations ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-global-public-api][ai-integration-global-public-api]]
(defun ai-integration-global-active-editor-buffers ()
  "Return live, writable `agy' editor buffers sorted by buffer name.
Includes buffers whose major mode derives from `ai-integration-agy-org-mode'
or which have `ai-integration-artifact-mode' enabled."
  (let ((matched nil))
    (dolist (buf (buffer-list))
      (when (buffer-live-p buf)
        (with-current-buffer buf
          (when (and (not buffer-read-only)
                     (or (derived-mode-p 'ai-integration-agy-org-mode)
                         (bound-and-true-p ai-integration-artifact-mode)))
            (push buf matched)))))
    (sort matched (lambda (a b) (string< (buffer-name a) (buffer-name b))))))

;;;###autoload
(defun ai-integration-cycle-active-editors (&optional backward)
  "Cycle through active `agy' editor buffers in the selected window.
When BACKWARD is non-nil, cycle in reverse buffer-name order."
  (interactive "P")
  (let ((buffers (ai-integration-global-active-editor-buffers)))
    (cond
     ((null buffers)
      (message "No active agy editor buffers")
      nil)
     ((null (cdr buffers))
      (let ((only (car buffers)))
        (unless (eq (current-buffer) only)
          (switch-to-buffer only))
        (message "Only one active agy editor buffer: %s" (buffer-name only))
        only))
     (t
      (let* ((count (length buffers))
             (pos (let ((idx 0)
                        (found nil)
                        (cur (current-buffer)))
                    (while (and (not found) (< idx count))
                      (if (eq (nth idx buffers) cur)
                          (setq found idx)
                        (setq idx (1+ idx))))
                    found))
             (target (if pos
                         (nth (mod (if backward (1- pos) (1+ pos)) count)
                              buffers)
                       (if backward
                           (car (last buffers))
                         (car buffers)))))
        (switch-to-buffer target)
        target)))))

;;;###autoload
(defun ai-integration-cycle-active-editors-backward ()
  "Cycle backward through active `agy' editor buffers in the selected window."
  (interactive)
  (ai-integration-cycle-active-editors t))

;;;###autoload
(defun ai-integration-select-active-editor ()
  "Select and switch to an active `agy' editor buffer via `completing-read'."
  (interactive)
  (let ((buffers (ai-integration-global-active-editor-buffers)))
    (if (null buffers)
        (progn
          (message "No active agy editor buffers")
          nil)
      (let* ((names (mapcar #'buffer-name buffers))
             (choice (completing-read "Active agy editor: " names nil t)))
        (when-let* ((target (get-buffer choice)))
          (switch-to-buffer target)
          target)))))

(defvar-keymap ai-integration-global-command-map
  :doc "Command keymap for `ai-integration-global-mode'."
  "n" #'ai-integration-cycle-active-editors
  "p" #'ai-integration-cycle-active-editors-backward
  "l" #'ai-integration-select-active-editor
  "g" #'ai-integration-gfm-to-org)

(defvar-keymap ai-integration-global-mode-map
  :doc "Keymap for `ai-integration-global-mode'.")

(ai-integration-global--apply-prefix-key ai-integration-global-prefix-key)

;;;###autoload
(define-minor-mode ai-integration-global-mode
  "Global minor mode for `ai-integration' editor cycling and transforms."
  :global t
  :lighter " AIGlobal"
  :keymap ai-integration-global-mode-map
  :group 'ai-integration
  (when ai-integration-global-mode
    (ai-integration-global--apply-prefix-key ai-integration-global-prefix-key)))
;; ai-integration-global-public-api ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-global-footmatter][ai-integration-global-footmatter]]
(provide 'ai-integration-global)
;;; ai-integration-global.el ends here
;; ai-integration-global-footmatter ends here
