;;; test_ai_integration_global.el --- ERT tests for ai-integration-global -*- lexical-binding: t; -*-

(require 'ert)
(require 'cl-lib)
(require 'org)
(require 'ai-integration-core)
(require 'ai-integration-edit)
(require 'ai-integration-global)

(unless (fboundp 'ai-integration-agy-org-mode)
  (define-derived-mode ai-integration-agy-org-mode org-mode "AgyOrg"
    "Test stub for `ai-integration-agy-org-mode'."))

(defun test-ai-global--make-agy-buffer (name &optional read-only)
  "Create a buffer NAME in `ai-integration-agy-org-mode', optionally READ-ONLY."
  (let ((buf (generate-new-buffer name)))
    (with-current-buffer buf
      (ai-integration-agy-org-mode)
      (when read-only
        (setq buffer-read-only t)))
    buf))

(defun test-ai-global--make-artifact-buffer (name &optional read-only)
  "Create a buffer NAME with `ai-integration-artifact-mode', optionally READ-ONLY."
  (let ((buf (generate-new-buffer name)))
    (with-current-buffer buf
      (text-mode)
      (ai-integration-artifact-mode 1)
      (when read-only
        (setq buffer-read-only t)))
    buf))

(ert-deftest test-ai-global-active-editor-buffers-filtering-and-sorting ()
  "Active editor list excludes read-only/unrelated buffers and sorts by name."
  (let* ((buf-c (test-ai-global--make-agy-buffer " *test-agy-c*"))
         (buf-a (test-ai-global--make-artifact-buffer " *test-agy-a*"))
         (buf-b (test-ai-global--make-agy-buffer " *test-agy-b*"))
         (buf-ro-agy (test-ai-global--make-agy-buffer " *test-agy-ro*" t))
         (buf-ro-art (test-ai-global--make-artifact-buffer " *test-art-ro*" t))
         (buf-other (generate-new-buffer " *test-other*")))
    (unwind-protect
        (cl-letf (((symbol-function 'buffer-list)
                   (lambda (&optional _frame)
                     (list buf-other buf-c buf-ro-agy buf-a buf-ro-art buf-b))))
          (should (equal (ai-integration-global-active-editor-buffers)
                         (list buf-a buf-b buf-c))))
      (dolist (b (list buf-c buf-a buf-b buf-ro-agy buf-ro-art buf-other))
        (when (buffer-live-p b)
          (kill-buffer b))))))

(ert-deftest test-ai-global-cycle-forward-backward-and-wrap ()
  "Cycling moves forward/backward in sorted order and wraps around cleanly."
  (let* ((buf-c (test-ai-global--make-agy-buffer " *test-cyc-c*"))
         (buf-a (test-ai-global--make-agy-buffer " *test-cyc-a*"))
         (buf-b (test-ai-global--make-artifact-buffer " *test-cyc-b*"))
         (buf-non (generate-new-buffer " *test-cyc-non*")))
    (unwind-protect
        (cl-letf (((symbol-function 'buffer-list)
                   (lambda (&optional _frame)
                     (list buf-c buf-a buf-b buf-non))))
          (save-window-excursion
            ;; Starting from a non-editor buffer: forward -> A, backward -> C
            (switch-to-buffer buf-non)
            (ai-integration-cycle-active-editors)
            (should (eq (current-buffer) buf-a))
            ;; Forward: A -> B -> C -> A (wrap)
            (ai-integration-cycle-active-editors)
            (should (eq (current-buffer) buf-b))
            (ai-integration-cycle-active-editors)
            (should (eq (current-buffer) buf-c))
            (ai-integration-cycle-active-editors)
            (should (eq (current-buffer) buf-a))
            ;; Backward: A -> C (wrap) -> B -> A
            (ai-integration-cycle-active-editors-backward)
            (should (eq (current-buffer) buf-c))
            (ai-integration-cycle-active-editors t)
            (should (eq (current-buffer) buf-b))
            (ai-integration-cycle-active-editors-backward)
            (should (eq (current-buffer) buf-a))
            ;; From non-editor buffer, backward goes to last (C)
            (switch-to-buffer buf-non)
            (ai-integration-cycle-active-editors-backward)
            (should (eq (current-buffer) buf-c))))
      (dolist (b (list buf-c buf-a buf-b buf-non))
        (when (buffer-live-p b)
          (kill-buffer b))))))

(ert-deftest test-ai-global-cycle-empty-and-single-buffer-messages ()
  "Cycling emits informative messages when 0 or 1 active editor buffer exists."
  (let ((buf-ro (test-ai-global--make-agy-buffer " *test-msg-ro*" t))
        (buf-only (test-ai-global--make-agy-buffer " *test-msg-only*"))
        (messages nil))
    (unwind-protect
        (cl-letf (((symbol-function 'message)
                   (lambda (fmt &rest args)
                     (push (apply #'format fmt args) messages))))
          ;; 0 active editor buffers (only read-only)
          (cl-letf (((symbol-function 'buffer-list)
                     (lambda (&optional _frame) (list buf-ro))))
            (should-not (ai-integration-cycle-active-editors))
            (should (string-match-p "No active agy editor buffers" (car messages)))
            (should-not (ai-integration-cycle-active-editors-backward))
            (should (string-match-p "No active agy editor buffers" (car messages))))
          ;; 1 active editor buffer
          (setq messages nil)
          (save-window-excursion
            (switch-to-buffer buf-only)
            (cl-letf (((symbol-function 'buffer-list)
                       (lambda (&optional _frame) (list buf-ro buf-only))))
              (should (eq (ai-integration-cycle-active-editors) buf-only))
              (should (string-match-p "Only one active agy editor buffer" (car messages)))
              (should (eq (ai-integration-cycle-active-editors-backward) buf-only))
              (should (string-match-p "Only one active agy editor buffer" (car messages))))))
      (dolist (b (list buf-ro buf-only))
        (when (buffer-live-p b)
          (kill-buffer b))))))

(ert-deftest test-ai-global-select-active-editor ()
  "Selecting an active editor via completing-read switches to it."
  (let* ((buf-a (test-ai-global--make-agy-buffer " *test-sel-a*"))
         (buf-b (test-ai-global--make-artifact-buffer " *test-sel-b*"))
         (buf-non (generate-new-buffer " *test-sel-non*")))
    (unwind-protect
        (save-window-excursion
          (switch-to-buffer buf-non)
          (cl-letf (((symbol-function 'buffer-list)
                     (lambda (&optional _frame) (list buf-a buf-b buf-non)))
                    ((symbol-function 'completing-read)
                     (lambda (_prompt collection &rest _args)
                       (should (equal collection (list (buffer-name buf-a)
                                                       (buffer-name buf-b))))
                       (buffer-name buf-b))))
            (should (eq (ai-integration-select-active-editor) buf-b))
            (should (eq (current-buffer) buf-b))))
      (dolist (b (list buf-a buf-b buf-non))
        (when (buffer-live-p b)
          (kill-buffer b))))))

(ert-deftest test-ai-global-mode-toggle-and-keybindings ()
  "Global minor mode toggles cleanly and binds expected prefix commands."
  (unwind-protect
      (progn
        (ai-integration-global-mode 1)
        (should ai-integration-global-mode)
        (should (eq (keymap-lookup ai-integration-global-mode-map "C-c A n")
                    #'ai-integration-cycle-active-editors))
        (should (eq (keymap-lookup ai-integration-global-mode-map "C-c A p")
                    #'ai-integration-cycle-active-editors-backward))
        (should (eq (keymap-lookup ai-integration-global-mode-map "C-c A l")
                    #'ai-integration-select-active-editor))
        (should (eq (keymap-lookup ai-integration-global-mode-map "C-c A g")
                    #'ai-integration-gfm-to-org))
        (ai-integration-global-mode -1)
        (should-not ai-integration-global-mode))
    (when ai-integration-global-mode
      (ai-integration-global-mode -1))))

(provide 'test_ai_integration_global)
;;; test_ai_integration_global.el ends here
