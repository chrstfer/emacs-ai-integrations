;;; test_ai_integration_core.el --- ERT tests for ai-integration-core -*- lexical-binding: t; -*-

(require 'ert)
(require 'cl-lib)
(require 'org)
(require 'ob-tangle)
(require 'frame-param-handlers)
(require 'ai-integration-core)

(defvar kirigami-fold-list)

(defun test-ai-core--make-turn-org (target cwd body &optional extra-props)
  "Build a sample turn Org document for TARGET, CWD, BODY, and EXTRA-PROPS."
  (format (concat "#+TITLE: AI Turn\n"
                  "#+STARTUP: show2levels hidedrawers\n"
                  "#+AI_INTEGRATION_TARGET: %s\n"
                  "#+AI_INTEGRATION_CWD: %s\n\n"
                  "* Last Agent Message\n"
                  ":PROPERTIES:\n"
                  ":TURN_ID: 20261124-044500-ab12cd\n"
                  ":SESSION_ID: sess-42\n"
                  ":PARENT_TURN_ID: 20261124-044000-001122\n"
                  ":TURN_SEQ: 3\n"
                  ":MODEL: gemini-test\n"
                  "%s"
                  ":END:\n"
                  "Intro reply.\n\n"
                  "** Child Heading One\n"
                  "Hidden child body one.\n\n"
                  "** Child Heading Two\n"
                  "Hidden child body two.\n\n"
                  "#+begin_src org\n"
                  "* Input\n"
                  "Fake heading inside code block.\n"
                  "#+end_src\n\n"
                  "* Input\n%s")
          target cwd (or extra-props "") body))

(ert-deftest test-ai-core-turn-context-struct-and-cache-dir ()
  "Turn context struct exposes all required slots and cache dir respects defaults."
  (let ((ctx (make-ai-integration-core-turn-context
              :harness "agy"
              :turn-id "20261124-044500-ab12cd"
              :session-id "sess-42"
              :parent-turn-id "20261124-044000-001122"
              :turn-seq 3
              :target-file "/tmp/target.txt"
              :turn-file "/tmp/turn.org"
              :cwd "/tmp/my-proj"
              :project "my-proj"
              :save-fn #'ignore
              :extra '(:model "gemini"))))
    (should (ai-integration-core-turn-context-p ctx))
    (should (equal (ai-integration-core-turn-context-harness ctx) "agy"))
    (should (equal (ai-integration-core-turn-context-turn-id ctx)
                   "20261124-044500-ab12cd"))
    (should (equal (ai-integration-core-turn-context-session-id ctx) "sess-42"))
    (should (equal (ai-integration-core-turn-context-parent-turn-id ctx)
                   "20261124-044000-001122"))
    (should (= (ai-integration-core-turn-context-turn-seq ctx) 3))
    (should (equal (ai-integration-core-turn-context-target-file ctx)
                   "/tmp/target.txt"))
    (should (equal (ai-integration-core-turn-context-turn-file ctx)
                   "/tmp/turn.org"))
    (should (equal (ai-integration-core-turn-context-cwd ctx) "/tmp/my-proj"))
    (should (equal (ai-integration-core-turn-context-project ctx) "my-proj"))
    (should (eq (ai-integration-core-turn-context-save-fn ctx) #'ignore))
    (should (equal (ai-integration-core-turn-context-extra ctx)
                   '(:model "gemini"))))
  (should (stringp ai-integration-core-cache-dir))
  (should (= ai-integration-core-default-fill-column 120))
  (should (equal ai-integration-core-input-heading "Input"))
  (should (equal ai-integration-core-last-message-heading "Last Agent Message")))

(ert-deftest test-ai-core-read-keyword-property-and-level1-heading ()
  "Keyword, property, and level-1 heading readers skip source blocks safely."
  (with-temp-buffer
    (insert (test-ai-core--make-turn-org "/tmp/out.txt" "/tmp/demo" "Hello\n"))
    (org-mode)
    (should (equal (ai-integration-core-read-keyword "AI_INTEGRATION_TARGET")
                   "/tmp/out.txt"))
    (should (equal (ai-integration-core-read-keyword "ai_integration_cwd")
                   "/tmp/demo"))
    (should-not (ai-integration-core-read-keyword "NON_EXISTENT_KEYWORD"))
    (should (equal (ai-integration-core-read-property "TURN_ID")
                   "20261124-044500-ab12cd"))
    (should (equal (ai-integration-core-read-property "SESSION_ID") "sess-42"))
    (should (equal (ai-integration-core-read-property "MODEL") "gemini-test"))
    (should-not (ai-integration-core-read-property "MISSING_PROP"))
    ;; Must skip `* Input' inside #+begin_src org and land on real `* Input'
    (should (ai-integration-core-goto-level1-heading "Input"))
    (should (equal (org-get-heading t t t t) "Input"))
    (should-not (org-in-src-block-p))
    (should (save-excursion
              (forward-line 1)
              (looking-at-p "Hello")))
    (let ((saved-pt (point)))
      (should-not (ai-integration-core-goto-level1-heading "No Such Heading"))
      (should (= (point) saved-pt)))))

(ert-deftest test-ai-core-read-property-file-level-fallback ()
  "Property reader falls back to document-level `:PROPERTIES:' drawer."
  (with-temp-buffer
    (insert (concat ":PROPERTIES:\n"
                    ":TURN_ID: doc-turn-01\n"
                    ":END:\n"
                    "#+TITLE: Doc Drawer Test\n\n"
                    "* Input\n"
                    "Body.\n"))
    (org-mode)
    (should (equal (ai-integration-core-read-property "TURN_ID")
                   "doc-turn-01"))))

(ert-deftest test-ai-core-descriptive-buffer-name ()
  "Descriptive buffer name formats `*<harness>:<project>*' with fallbacks."
  (should (equal (ai-integration-core-descriptive-buffer-name
                  "agy" "/home/user/my-project")
                 "*agy:my-project*"))
  (should (equal (ai-integration-core-descriptive-buffer-name
                  "agy" "/home/user/my-project/")
                 "*agy:my-project*"))
  (should (equal (ai-integration-core-descriptive-buffer-name
                  'claude "/tmp/demo-app")
                 "*claude:demo-app*"))
  (should (equal (ai-integration-core-descriptive-buffer-name "agy" nil)
                 "*agy-turn*"))
  (should (equal (ai-integration-core-descriptive-buffer-name nil "/tmp/demo")
                 "*ai:demo*")))

(ert-deftest test-ai-core-dissociate-buffer-preserves-mode-and-org-src-save ()
  "Dissociated buffer preserves major mode and saves cleanly on `org-edit-src-save'."
  (let* ((tmp-dir (make-temp-file "ai-core-dissoc-" t))
         (turn-file (expand-file-name "turn-01.org" tmp-dir))
         (target (expand-file-name "target.txt" tmp-dir)))
    (unwind-protect
        (progn
          (write-region
           (test-ai-core--make-turn-org
            target tmp-dir
            "#+begin_src python\nx = 1\n#+end_src\n")
           nil turn-file nil 'silent)
          (let ((buf (find-file-noselect turn-file)))
            (unwind-protect
                (with-current-buffer buf
                  (org-mode)
                  (let ((save-count 0))
                    (ai-integration-core-dissociate-buffer
                     "*agy:dissoc-test*"
                     (lambda ()
                       (setq save-count (1+ save-count))
                       (save-restriction
                         (widen)
                         (write-region (point-min) (point-max)
                                       turn-file nil 'silent))
                       (set-buffer-modified-p nil)
                       t))
                    (should (eq major-mode 'org-mode))
                    (should-not buffer-file-name)
                    (should-not buffer-file-truename)
                    (should (string-prefix-p "*agy:dissoc-test*" (buffer-name)))
                    ;; C-c ' edit + save must invoke write-contents-functions
                    (goto-char (point-min))
                    (should (search-forward "x = 1" nil t))
                    (beginning-of-line)
                    (org-edit-special)
                    (let ((src-buf (current-buffer)))
                      (should (bound-and-true-p org-src-mode))
                      (erase-buffer)
                      (insert "x = 99\n")
                      (org-edit-src-save)
                      (org-edit-src-exit)
                      (should-not (buffer-live-p src-buf)))
                    (should (>= save-count 1))
                    (should (string-match-p
                             "x = 99"
                             (with-temp-buffer
                               (insert-file-contents turn-file)
                               (buffer-string))))))
              (when (buffer-live-p buf)
                (with-current-buffer buf (set-buffer-modified-p nil))
                (kill-buffer buf)))))
      (delete-directory tmp-dir t))))

(ert-deftest test-ai-core-setup-turn-buffer-isolates-cwd-folds-and-tracks-edits ()
  "Setup populates context, isolates cwd, folds message children, and tracks Input edits."
  (let* ((tmp-dir (make-temp-file "ai-core-setup-" t))
         (cwd (expand-file-name "project-alpha" tmp-dir))
         (target (expand-file-name "target.txt" tmp-dir))
         (turn-file (expand-file-name "turn-alpha.org" tmp-dir))
         (other-file (expand-file-name "other.org" tmp-dir))
         (saved-via-ctx nil))
    (unwind-protect
        (progn
          (make-directory cwd t)
          (write-region "" nil target nil 'silent)
          (write-region (test-ai-core--make-turn-org target cwd "Draft line\n")
                        nil turn-file nil 'silent)
          (write-region "* Regular Note\nBody.\n" nil other-file nil 'silent)
          (let ((buf (find-file-noselect turn-file))
                (other-buf (find-file-noselect other-file)))
            (unwind-protect
                (progn
                  (with-current-buffer buf
                    (org-mode)
                    (let* ((ctx (make-ai-integration-core-turn-context
                                 :harness "agy"
                                 :save-fn (lambda ()
                                            (setq saved-via-ctx t)
                                            (write-region (point-min) (point-max)
                                                          turn-file nil 'silent)
                                            (set-buffer-modified-p nil))))
                           (active (ai-integration-core-setup-turn-buffer ctx)))
                      (should (eq active (ai-integration-core-current-context)))
                      (should ai-integration-core--initialized)
                      (should-not buffer-file-name)
                      (should (string-prefix-p "*agy:project-alpha*" (buffer-name)))
                      (should (equal (ai-integration-core-turn-context-turn-file active)
                                     turn-file))
                      (should (equal (ai-integration-core-turn-context-target-file active)
                                     target))
                      (should (equal (ai-integration-core-turn-context-cwd active) cwd))
                      (should (equal (ai-integration-core-turn-context-project active)
                                     "project-alpha"))
                      (should (equal (ai-integration-core-turn-context-turn-id active)
                                     "20261124-044500-ab12cd"))
                      (should (equal (ai-integration-core-turn-context-session-id active)
                                     "sess-42"))
                      (should (equal (ai-integration-core-turn-context-parent-turn-id active)
                                     "20261124-044000-001122"))
                      (should (= (ai-integration-core-turn-context-turn-seq active) 3))
                      (should (equal default-directory (file-name-as-directory cwd)))
                      (should (= fill-column 120))
                      (should-not (buffer-modified-p))
                      (should-not (ai-integration-core-input-modified-p))
                      ;; Cursor sits at end of `* Input' draft line
                      (should (equal (buffer-substring-no-properties
                                      (line-beginning-position) (line-end-position))
                                     "Draft line"))
                      ;; Property drawer and message subheadings folded
                      (save-excursion
                        (goto-char (point-min))
                        (should (search-forward ":MODEL: gemini-test" nil t))
                        (should (org-fold-folded-p (point)))
                        (should (search-forward "Hidden child body one." nil t))
                        (should (org-fold-folded-p (point))))
                      ;; Editing `* Last Agent Message' does NOT flip input-modified
                      (save-excursion
                        (goto-char (point-min))
                        (should (search-forward "Intro reply." nil t))
                        (insert " (note)"))
                      (should-not (ai-integration-core-input-modified-p))
                      ;; Editing `* Input' flips input-modified to t
                      (insert " updated")
                      (should (ai-integration-core-input-modified-p))
                      ;; `save-buffer' routes through `save-fn' via `write-contents-functions'
                      (save-buffer)
                      (should saved-via-ctx)
                      (should-not (buffer-modified-p))))
                  ;; Sibling Org buffer keeps its own default-directory
                  (with-current-buffer other-buf
                    (should (equal default-directory
                                   (file-name-as-directory tmp-dir)))
                    (should-not (ai-integration-core-current-context))))
              (dolist (b (list buf other-buf))
                (when (buffer-live-p b)
                  (with-current-buffer b (set-buffer-modified-p nil))
                  (kill-buffer b))))))
      (delete-directory tmp-dir t))))

(ert-deftest test-ai-core-finish-turn-focus-safe-teardown ()
  "Finish-turn calls `server-buffer-done' with `server-raise-frame' bound to nil."
  (let ((buf (generate-new-buffer " *test-turn-finish*"))
        (done-called nil)
        (raise-flag :unset)
        (switch-called nil))
    (unwind-protect
        (progn
          (with-current-buffer buf
            (insert "unsaved text")
            (setq-local server-buffer-clients (list 'fake-client)))
          (cl-letf (((symbol-function 'server-buffer-done)
                     (lambda (b)
                       (setq done-called b)
                       (setq raise-flag server-raise-frame)
                       (list nil nil)))
                    ((symbol-function 'server-switch-buffer)
                     (lambda (&rest _)
                       (setq switch-called t))))
            (ai-integration-core-finish-turn buf))
          (should (eq done-called buf))
          (should (null raise-flag))
          (should-not switch-called)
          (should-not (buffer-live-p buf)))
      (when (buffer-live-p buf)
        (with-current-buffer buf (set-buffer-modified-p nil))
        (kill-buffer buf))))
  ;; Also handles non-server buffers cleanly
  (let ((plain (generate-new-buffer " *test-turn-plain*")))
    (ai-integration-core-finish-turn plain)
    (should-not (buffer-live-p plain))))

(ert-deftest test-ai-core-frame-handlers-and-fill-column ()
  "Frame parameter handler resolves fill-column and updates active turn buffers only."
  (let ((frame-param-handlers-alist nil)
        (frame (selected-frame)))
    (unwind-protect
        (progn
          (ai-integration-core-register-frame-handlers)
          (set-frame-parameter frame 'ai-integration-fill-column "96")
          (with-temp-buffer
            (org-mode)
            (insert "* Input\nText.\n")
            (ai-integration-core-setup-turn-buffer
             (make-ai-integration-core-turn-context :harness "agy"))
            (should (= fill-column 96))
            (set-frame-parameter frame 'ai-integration-fill-column 84)
            (let ((orig-buf (window-buffer (frame-selected-window frame))))
              (unwind-protect
                  (progn
                    (set-window-buffer (frame-selected-window frame)
                                       (current-buffer))
                    (frame-param-handlers-apply frame t)
                    (should (= fill-column 84)))
                (set-window-buffer (frame-selected-window frame) orig-buf))))
          (ai-integration-core-unregister-frame-handlers)
          (should-not (assoc "ai-integration-fill-column"
                             frame-param-handlers-alist)))
      (set-frame-parameter frame 'ai-integration-fill-column nil)
      (set-frame-parameter frame 'frame-param-handlers--applied nil))))

(ert-deftest test-ai-core-kirigami-registration ()
  "Kirigami registration inserts derived modes once without duplicates."
  (let ((kirigami-fold-list (list (list '(org-mode outline-mode) :open #'ignore))))
    (ai-integration-core-register-kirigami-mode 'test-ai-derived-org-mode)
    (ai-integration-core-register-kirigami-mode 'test-ai-derived-org-mode)
    (let ((modes (caar kirigami-fold-list)))
      (should (memq 'test-ai-derived-org-mode modes))
      (should (= (cl-count 'test-ai-derived-org-mode modes) 1)))))

(ert-deftest test-ai-core-detangle-roundtrip ()
  "Tangled `ai-integration-core.el' starts with lexical-binding and detangles cleanly."
  (let* ((tmp-dir (make-temp-file "ai-core-detangle-" t))
         (org-copy (expand-file-name "ai-integration.org" tmp-dir))
         (core-copy (expand-file-name
                     "dist/lisp/ai-integration/ai-integration-core.el"
                     tmp-dir)))
    (unwind-protect
        (progn
          (copy-file (expand-file-name "ai-integration.org" default-directory)
                     org-copy t)
          (let ((default-directory tmp-dir))
            (org-babel-tangle-file org-copy)
            (should (file-exists-p core-copy))
            (with-current-buffer (find-file-noselect core-copy)
              (unwind-protect
                  (progn
                    (goto-char (point-min))
                    (should (string-prefix-p
                             ";;; ai-integration-core.el ---"
                             (buffer-substring-no-properties
                              (line-beginning-position) (line-end-position))))
                    (should (string-match-p
                             "-\\*- lexical-binding: t; -\\*-"
                             (buffer-substring-no-properties
                              (line-beginning-position) (line-end-position))))
                    (should (search-forward
                             "(defcustom ai-integration-core-default-fill-column 120"
                             nil t))
                    (replace-match
                     "(defcustom ai-integration-core-default-fill-column 100"
                     t t)
                    (save-buffer)
                    (org-babel-detangle))
                (kill-buffer (current-buffer))))
            (let ((org-buf (get-file-buffer org-copy)))
              (when org-buf
                (with-current-buffer org-buf (save-buffer))
                (kill-buffer org-buf)))
            (with-temp-buffer
              (insert-file-contents org-copy)
              (should (search-forward
                       "(defcustom ai-integration-core-default-fill-column 100"
                       nil t)))))
      (delete-directory tmp-dir t))))

(ert-deftest test-ai-core-inactive-mark-seeded-on-open ()
  "Opening a turn buffer seeds an inactive mark without activating the region."
  (let ((transient-mark-mode t))
    (with-temp-buffer
      (org-mode)
      (insert "* Input\nHello\n")
      (set-mark nil)
      (deactivate-mark)
      (ai-integration-core-setup-turn-buffer
       (make-ai-integration-core-turn-context :harness "agy"))
      (should (mark t))
      (should-not (use-region-p))
      (let ((bounds (call-interactively
                     (lambda (beg end)
                       (interactive "r")
                       (cons beg end)))))
        (should (consp bounds))))))

(ert-deftest test-ai-core-deduplicate-open-turn-buffer-and-handoff ()
  "Reopening an active turn file reuses the existing buffer and hands off clients."
  (let* ((tmp-dir (make-temp-file "ai-core-dedup-" t))
         (turn-file (expand-file-name "turn.org" tmp-dir))
         (target-1 (expand-file-name "target-1.txt" tmp-dir))
         (target-2 (expand-file-name "target-2.txt" tmp-dir))
         (proc (make-pipe-process :name "mock-emacsclient" :noquery t))
         (buf1 nil)
         (buf2 nil))
    (unwind-protect
        (progn
          (write-region
           (format "#+AI_INTEGRATION_TARGET: %s\n* Input\nDraft\n" target-1)
           nil turn-file nil 'silent)
          (setq buf1 (find-file-noselect turn-file))
          (with-current-buffer buf1
            (org-mode)
            (ai-integration-core-setup-turn-buffer
             (make-ai-integration-core-turn-context
              :harness "agy"
              :turn-file turn-file
              :target-file target-1))
            (goto-char (point-max))
            (insert " unsaved-edit"))
          (should (eq (ai-integration-core-find-open-turn-buffer turn-file) buf1))
          (setq buf2 (generate-new-buffer " *dup-turn*"))
          (set-buffer buf2)
          (insert-file-contents turn-file)
          (org-mode)
          (process-put proc 'buffers (list buf2))
          (setq-local server-buffer-clients (list proc))
          (ai-integration-core-setup-turn-buffer
           (make-ai-integration-core-turn-context
            :harness "agy"
            :turn-file turn-file
            :target-file target-2))
          (should-not (buffer-live-p buf2))
          (should (buffer-live-p buf1))
          (should (eq (current-buffer) buf1))
          (with-current-buffer buf1
            (should (string-match-p "unsaved-edit" (buffer-string)))
            (should (equal (ai-integration-core-turn-context-target-file
                            ai-integration-core--context)
                           target-2))
            (should (memq proc server-buffer-clients))
            (should (memq buf1 (process-get proc 'buffers)))
            (should-not (memq buf2 (process-get proc 'buffers)))))
      (when (process-live-p proc)
        (delete-process proc))
      (dolist (b (list buf1 buf2))
        (when (buffer-live-p b)
          (with-current-buffer b (set-buffer-modified-p nil))
          (kill-buffer b)))
      (delete-directory tmp-dir t))))

(provide 'test_ai_integration_core)
;;; test_ai_integration_core.el ends here
