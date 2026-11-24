;;; my-utilities.el --- Personal Emacs editing utilities -*- lexical-binding: t; -*-

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::*Header][Header:2]]
;; Author: chrstfer
;; Version: 0.1.0
;; Package-Requires: ((emacs "29.1"))
;; Keywords: convenience, tools

;;; Commentary:

;; Reusable buffer and window editing helpers tangled from ai-integration.org.

;;; Code:
;; Header:2 ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::*Window-Relative Fill Column][Window-Relative Fill Column:1]]
(defgroup my-utilities nil
  "Personal Emacs editing and window utilities."
  :group 'convenience
  :prefix "my-utilities-")

(defcustom my-utilities-fill-column-margin 4
  "Number of columns subtracted from the window width when sizing `fill-column'."
  :type 'natnum
  :group 'my-utilities)

(defcustom my-utilities-fill-column-minimum 20
  "Lower bound applied by `my-utilities-set-fill-column-to-window-width'."
  :type 'natnum
  :group 'my-utilities)

;;;###autoload
(defun my-utilities-set-fill-column-to-window-width (&optional margin)
  "Set buffer-local `fill-column' to the current window width minus MARGIN.
MARGIN defaults to `my-utilities-fill-column-margin' (4 columns).
When called interactively with a numeric prefix argument, use that
prefix value as MARGIN.  Enforces `my-utilities-fill-column-minimum'
as a floor and returns the new `fill-column' value."
  (interactive "P")
  (let* ((effective-margin (if margin
                               (prefix-numeric-value margin)
                             my-utilities-fill-column-margin))
         (target-width (max my-utilities-fill-column-minimum
                            (- (window-body-width) effective-margin))))
    (setq-local fill-column target-width)
    (when (called-interactively-p 'interactive)
      (message "Set buffer fill-column to %d" target-width))
    target-width))

(provide 'my-utilities)
;;; my-utilities.el ends here
;; Window-Relative Fill Column:1 ends here
