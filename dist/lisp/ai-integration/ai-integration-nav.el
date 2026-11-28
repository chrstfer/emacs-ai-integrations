;;; ai-integration-nav.el --- Section and heading navigation for AI turns -*- lexical-binding: t; -*-

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-nav-topmatter][ai-integration-nav-topmatter]]
;; Author: chrstfer
;; Version: 0.3.0
;; Package-Requires: ((emacs "29.1") (org "9.6"))
;; Keywords: tools, convenience, outlines

;;; Commentary:

;; Provides position-preserving navigation between `* Last Agent Message'
;; subheadings and `* Input' for `ai-integration' turn buffers.

;;; Code:

(require 'org)
(require 'subr-x)
(require 'ai-integration-core)

(defvar ai-integration-nav--last-message-pos)
(defvar ai-integration-nav--input-pos)
;; ai-integration-nav-topmatter ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-nav-public-api][ai-integration-nav-public-api]]
(defun ai-integration-nav-section-bounds (title)
  "Return cons cell (START . END) of level-1 section TITLE, or nil."
  (when (and (stringp title) (not (string-empty-p title)))
    (save-excursion
      (save-restriction
        (widen)
        (when (ai-integration-core-goto-level1-heading title)
          (let ((start (point))
                (end nil))
            (forward-line 1)
            (while (and (not end)
                        (re-search-forward "^\\* " nil t))
              (goto-char (line-beginning-position))
              (if (and (not (ai-integration-nav--in-verbatim-block-p))
                       (= (org-outline-level) 1))
                  (setq end (point))
                (forward-line 1)))
            (cons start (or end (point-max)))))))))

(defun ai-integration-nav-in-section-p (title)
  "Return non-nil when point currently lies inside level-1 section TITLE."
  (when-let* ((bounds (ai-integration-nav-section-bounds title)))
    (ai-integration-nav--pos-in-bounds-p (point) bounds)))

(defun ai-integration-nav-reset-positions ()
  "Clear saved section navigation markers in the current buffer."
  (when (markerp ai-integration-nav--last-message-pos)
    (set-marker ai-integration-nav--last-message-pos nil))
  (when (markerp ai-integration-nav--input-pos)
    (set-marker ai-integration-nav--input-pos nil))
  (setq-local ai-integration-nav--last-message-pos nil
              ai-integration-nav--input-pos nil))

;;; Interactive Commands

;;;###autoload
(defun ai-integration-nav-jump-to-input ()
  "Jump to the `* Input' section, restoring the last editing position if known."
  (interactive)
  (ai-integration-nav--record-section-position)
  (let ((bounds (ai-integration-nav-section-bounds
                 ai-integration-core-input-heading)))
    (unless bounds
      (user-error "Cannot find top-level heading `* %s'"
                  ai-integration-core-input-heading))
    (if (and (markerp ai-integration-nav--input-pos)
             (eq (marker-buffer ai-integration-nav--input-pos) (current-buffer))
             (ai-integration-nav--pos-in-bounds-p
              (marker-position ai-integration-nav--input-pos)
              bounds))
        (progn
          (goto-char ai-integration-nav--input-pos)
          (org-fold-show-context 'canonical))
      (ai-integration-core-position-cursor-in-input))))

;;;###autoload
(defun ai-integration-nav-jump-to-last-message ()
  "Jump to `* Last Agent Message', restoring the saved reading position."
  (interactive)
  (ai-integration-nav--record-section-position)
  (let ((bounds (ai-integration-nav-section-bounds
                 ai-integration-core-last-message-heading)))
    (unless bounds
      (user-error "Cannot find top-level heading `* %s'"
                  ai-integration-core-last-message-heading))
    (if (and (markerp ai-integration-nav--last-message-pos)
             (eq (marker-buffer ai-integration-nav--last-message-pos)
                 (current-buffer))
             (ai-integration-nav--pos-in-bounds-p
              (marker-position ai-integration-nav--last-message-pos)
              bounds))
        (progn
          (goto-char ai-integration-nav--last-message-pos)
          (org-fold-show-context 'canonical))
      (goto-char (car bounds))
      (org-fold-show-entry)
      (org-fold-hide-drawer-all))))

;;;###autoload
(defun ai-integration-nav-toggle-section ()
  "Toggle point between `* Last Agent Message' and `* Input'."
  (interactive)
  (if (ai-integration-nav-in-section-p ai-integration-core-input-heading)
      (ai-integration-nav-jump-to-last-message)
    (ai-integration-nav-jump-to-input)))

;;;###autoload
(defun ai-integration-nav-next-message-heading ()
  "Move to the next subheading inside `* Last Agent Message' and reveal it."
  (interactive)
  (let ((bounds (ai-integration-nav-section-bounds
                 ai-integration-core-last-message-heading)))
    (unless bounds
      (user-error "Cannot find top-level heading `* %s'"
                  ai-integration-core-last-message-heading))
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
          (unless (ai-integration-nav--in-verbatim-block-p)
            (setq found (point)))
          (unless found
            (forward-line 1))))
      (if found
          (progn
            (goto-char found)
            (org-fold-show-entry)
            (org-fold-show-children)
            (ai-integration-nav--record-section-position)
            found)
        (message "No further subheadings in `* %s'"
                 ai-integration-core-last-message-heading)
        nil))))

;;;###autoload
(defun ai-integration-nav-previous-message-heading ()
  "Move to the previous subheading inside `* Last Agent Message' and reveal it."
  (interactive)
  (let ((bounds (ai-integration-nav-section-bounds
                 ai-integration-core-last-message-heading)))
    (unless bounds
      (user-error "Cannot find top-level heading `* %s'"
                  ai-integration-core-last-message-heading))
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
          (unless (ai-integration-nav--in-verbatim-block-p)
            (setq found (point)))))
      (if found
          (progn
            (goto-char found)
            (org-fold-show-entry)
            (org-fold-show-children)
            (ai-integration-nav--record-section-position)
            found)
        (message "No earlier subheadings in `* %s'"
                 ai-integration-core-last-message-heading)
        nil))))

(defvar-keymap ai-integration-nav-mode-map
  :doc "Keymap active in `ai-integration-nav-mode' buffers."
  "C-c j i" #'ai-integration-nav-jump-to-input
  "C-c j o" #'ai-integration-nav-jump-to-last-message
  "C-c C-x j" #'ai-integration-nav-toggle-section
  "C-c C-x n" #'ai-integration-nav-next-message-heading
  "C-c C-x N" #'ai-integration-nav-previous-message-heading)

;;;###autoload
(define-minor-mode ai-integration-nav-mode
  "Minor mode for section and subheading navigation in AI turn buffers."
  :lighter " AINav"
  :keymap ai-integration-nav-mode-map
  :group 'ai-integration)
;; ai-integration-nav-public-api ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-nav-internal-variables][ai-integration-nav-internal-variables]]
(defvar-local ai-integration-nav--last-message-pos nil
  "Marker recording the last reading position inside `* Last Agent Message'.")

(defvar-local ai-integration-nav--input-pos nil
  "Marker recording the user's last editing position inside `* Input'.")
;; ai-integration-nav-internal-variables ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-nav-internal-functions][ai-integration-nav-internal-functions]]
(defun ai-integration-nav--pos-in-bounds-p (pos bounds)
  "Return non-nil when buffer position POS falls within section BOUNDS."
  (and (>= pos (car bounds))
       (if (= (cdr bounds) (save-restriction (widen) (point-max)))
           (<= pos (cdr bounds))
         (< pos (cdr bounds)))))

(defun ai-integration-nav--in-verbatim-block-p (&optional pos)
  "Return non-nil when POS (default point) lies inside a verbatim Org block.
Tracks `#+begin_src', `#+begin_example', and `#+begin_verbatim' delimiters
explicitly so unescaped leading asterisks inside code fences are skipped."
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

(defun ai-integration-nav--record-section-position ()
  "Save point into the buffer-local marker for the current section."
  (cond
   ((ai-integration-nav-in-section-p ai-integration-core-input-heading)
    (when (markerp ai-integration-nav--input-pos)
      (set-marker ai-integration-nav--input-pos nil))
    (setq-local ai-integration-nav--input-pos (copy-marker (point))))
   ((ai-integration-nav-in-section-p ai-integration-core-last-message-heading)
    (when (markerp ai-integration-nav--last-message-pos)
      (set-marker ai-integration-nav--last-message-pos nil))
    (setq-local ai-integration-nav--last-message-pos (copy-marker (point))))))
;; ai-integration-nav-internal-functions ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-nav-footmatter][ai-integration-nav-footmatter]]
(provide 'ai-integration-nav)
  ;;; ai-integration-nav.el ends here
;; ai-integration-nav-footmatter ends here
