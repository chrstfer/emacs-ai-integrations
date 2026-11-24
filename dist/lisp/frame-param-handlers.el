;;; frame-param-handlers.el --- Declarative frame parameter handler dispatch -*- lexical-binding: t; -*-

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::*Header][Header:2]]
;; Author: chrstfer
;; Version: 0.1.0
;; Package-Requires: ((emacs "29.1"))
;; Keywords: frames, tools, extensions

;;; Commentary:

;; Inspects newly created frames (including `emacsclient -c -nw -F ...' TTY
;; frames) and dispatches any frame parameters matching keys in
;; `frame-param-handlers-alist' to their registered handler functions.

;;; Code:

(require 'seq)
(require 'server)
;; Header:2 ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::*Registry and Dispatch Engine][Registry and Dispatch Engine:1]]
(defgroup frame-param-handlers nil
  "Dispatch custom frame parameters to registered handler functions."
  :group 'frames
  :prefix "frame-param-handlers-")

(defcustom frame-param-handlers-alist nil
  "Alist mapping frame parameter names to handler functions.
Each entry has the form (PARAM . HANDLER), where PARAM is a string or
symbol naming a frame parameter and HANDLER is a function called as
\(funcall HANDLER FRAME VALUE) inside `with-selected-frame'."
  :type '(alist :key-type (choice string symbol)
                :value-type function)
  :group 'frame-param-handlers)

(defun frame-param-handlers--normalize-key (param)
  "Convert frame parameter identifier PARAM (string or symbol) to a string."
  (cond
   ((stringp param) param)
   ((symbolp param) (symbol-name param))
   (t (error "Frame parameter key must be a string or symbol: %S" param))))

;;;###autoload
(defun frame-param-handlers-register (param handler)
  "Register HANDLER for frame parameter PARAM in `frame-param-handlers-alist'.
PARAM may be a string or symbol.  HANDLER is invoked with two arguments,
\(FRAME VALUE), whenever a frame carrying PARAM is dispatched.
Replaces any existing handler registered for PARAM."
  (let ((norm-key (frame-param-handlers--normalize-key param)))
    (setq frame-param-handlers-alist
          (seq-remove
           (lambda (entry)
             (string= (frame-param-handlers--normalize-key (car entry)) norm-key))
           frame-param-handlers-alist))
    (push (cons norm-key handler) frame-param-handlers-alist)))

;;;###autoload
(defun frame-param-handlers-unregister (param)
  "Remove any handler registered for frame parameter PARAM."
  (let ((norm-key (frame-param-handlers--normalize-key param)))
    (setq frame-param-handlers-alist
          (seq-remove
           (lambda (entry)
             (string= (frame-param-handlers--normalize-key (car entry)) norm-key))
           frame-param-handlers-alist))))

;;;###autoload
(defun frame-param-handlers-apply (&optional frame force)
  "Inspect FRAME parameters and invoke matching registered handlers.
Matches parameters against `frame-param-handlers-alist'.
FRAME defaults to `selected-frame'.  Unless FORCE is non-nil, each frame
is dispatched at most once (tracked via the `frame-param-handlers--applied'
frame parameter).  Returns the list of parameter names that ran handlers."
  (interactive)
  (let ((target-frame (or frame (selected-frame)))
        (dispatched nil))
    (when (and (frame-live-p target-frame)
               (or force
                   (not (frame-parameter target-frame 'frame-param-handlers--applied))))
      (set-frame-parameter target-frame 'frame-param-handlers--applied t)
      (let ((params (frame-parameters target-frame)))
        (with-selected-frame target-frame
          (dolist (entry frame-param-handlers-alist)
            (let* ((wanted-name (frame-param-handlers--normalize-key (car entry)))
                   (handler (cdr entry))
                   (match (seq-find
                           (lambda (cell)
                             (string= (frame-param-handlers--normalize-key (car cell))
                                      wanted-name))
                           params)))
              (when (and match (functionp handler))
                (funcall handler target-frame (cdr match))
                (push wanted-name dispatched)))))))
    (nreverse dispatched)))

(defun frame-param-handlers--on-server-frame ()
  "Run `frame-param-handlers-apply' from `server-after-make-frame-hook'."
  (frame-param-handlers-apply (selected-frame)))

;;;###autoload
(define-minor-mode frame-param-handlers-mode
  "Global minor mode that dispatches custom frame parameters on frame creation.
Attaches `frame-param-handlers-apply' to `after-make-frame-functions' and
`server-after-make-frame-hook' so GUI frames and `emacsclient' TTY frames
both trigger registered handlers."
  :global t
  :group 'frame-param-handlers
  (if frame-param-handlers-mode
      (progn
        (add-hook 'after-make-frame-functions #'frame-param-handlers-apply)
        (add-hook 'server-after-make-frame-hook #'frame-param-handlers--on-server-frame))
    (remove-hook 'after-make-frame-functions #'frame-param-handlers-apply)
    (remove-hook 'server-after-make-frame-hook #'frame-param-handlers--on-server-frame)))

(provide 'frame-param-handlers)
;;; frame-param-handlers.el ends here
;; Registry and Dispatch Engine:1 ends here
