;;; test_ai_integration_ui.el --- ERT tests for ai-integration-ui -*- lexical-binding: t; -*-

(require 'ert)
(require 'cl-lib)
(require 'seq)
(require 'tabulated-list)
(require 'transient)
(require 'ai-integration-ui)

(ert-deftest test-ai-ui-pick-strings-alist-format-and-annotations ()
  "Picker supports strings, alists, format-fn, annotate-fn, default, and errors on nil."
  (should-error (ai-integration-ui-pick "Pick: " nil) :type 'user-error)
  ;; Plain string list
  (let ((seen-args nil))
    (cl-letf (((symbol-function 'completing-read)
               (lambda (prompt table pred require-match init hist def)
                 (setq seen-args (list prompt table pred require-match init hist def))
                 "beta")))
      (should (equal (ai-integration-ui-pick "Item: " '("alpha" "beta" "gamma")
                                             :default "alpha")
                     "beta"))
      (should (equal (nth 0 seen-args) "Item: "))
      (should (eq (nth 3 seen-args) t))
      (should (equal (nth 6 seen-args) "alpha"))))
  ;; Alist (DISPLAY . VALUE) with :default given as VALUE and :annotate-fn
  (let ((captured-ann nil)
        (captured-def nil))
    (cl-letf (((symbol-function 'completing-read)
               (lambda (_prompt _table _pred _req _init _hist def)
                 (setq captured-def def)
                 (setq captured-ann
                       (plist-get completion-extra-properties :annotation-function))
                 "Reverse Order")))
      (let ((res (ai-integration-ui-pick
                  "Sort: "
                  '(("Push Order" . push-order)
                    ("Reverse Order" . reverse))
                  :default 'reverse
                  :annotate-fn (lambda (val)
                                 (format " [%s]" (symbol-name val))))))
        (should (eq res 'reverse))
        (should (equal captured-def "Reverse Order"))
        (should (functionp captured-ann))
        (should (equal (funcall captured-ann "Push Order") " [push-order]"))
        (should (equal (funcall captured-ann "Reverse Order") " [reverse]")))))
  ;; Arbitrary objects with :format-fn and duplicate label disambiguation
  (let ((items '((:id 1 :name "dup") (:id 2 :name "dup")))
        (seen-candidates nil))
    (cl-letf (((symbol-function 'completing-read)
               (lambda (_prompt table &rest _)
                 (setq seen-candidates (all-completions "" table))
                 "dup [2]")))
      (should (equal (ai-integration-ui-pick
                      "Obj: " items
                      :format-fn (lambda (it) (plist-get it :name)))
                     '(:id 2 :name "dup")))
      (should (equal seen-candidates '("dup" "dup [2]")))))
  ;; Free-form entry with :require-match nil
  (cl-letf (((symbol-function 'completing-read)
             (lambda (&rest _) "custom-entry")))
    (should (equal (ai-integration-ui-pick "Free: " '("a" "b")
                                           :require-match nil)
                   "custom-entry"))))

(ert-deftest test-ai-ui-sort-all-five-presets ()
  "All 5 ADR-0007 presets sort non-destructively and reject invalid presets."
  (let* ((item-a '(:id "a" :push-index 3 :heading-level 2 :preview "Zebra" :element-type paragraph))
         (item-b '(:id "b" :push-index 1 :heading-level 1 :preview "apple" :element-type headline))
         (item-c '(:id "c" :push-index 2 :heading-level nil :preview "Mango" :element-type src-block))
         (item-d '(:id "d" :push-index 4 :heading-level 1 :preview "Banana" :element-type headline))
         (items (list item-a item-b item-c item-d))
         (ids (lambda (xs) (mapcar (lambda (x) (plist-get x :id)) xs))))
    ;; push-order: 1(b), 2(c), 3(a), 4(d)
    (should (equal (funcall ids (ai-integration-ui-sort-items items 'push-order))
                   '("b" "c" "a" "d")))
    ;; reverse: 4(d), 3(a), 2(c), 1(b)
    (should (equal (funcall ids (ai-integration-ui-sort-items items 'reverse))
                   '("d" "a" "c" "b")))
    ;; heading-level: 1(b, push 1), 1(d, push 4), 2(a, push 3), nil(c)
    (should (equal (funcall ids (ai-integration-ui-sort-items items 'heading-level))
                   '("b" "d" "a" "c")))
    ;; alphabetical (case-insensitive): apple(b), Banana(d), Mango(c), Zebra(a)
    (should (equal (funcall ids (ai-integration-ui-sort-items items 'alphabetical))
                   '("b" "d" "c" "a")))
    ;; element-type: headline(b, push 1), headline(d, push 4), paragraph(a), src-block(c)
    (should (equal (funcall ids (ai-integration-ui-sort-items items 'element-type))
                   '("b" "d" "a" "c")))
    ;; Original input list must remain unmodified
    (should (equal (funcall ids items) '("a" "b" "c" "d")))
    ;; Invalid preset raises user-error
    (should-error (ai-integration-ui-sort-items items 'not-a-preset) :type 'user-error))
  ;; 1-arg and 2-arg custom meta-fn support for opaque structs/objects
  (let ((opaque '("x" "y" "z"))
        (meta-1 (lambda (s)
                  (pcase s
                    ("x" '(:push-index 2 :preview "C"))
                    ("y" '(:push-index 1 :preview "A"))
                    ("z" '(:push-index 3 :preview "B")))))
        (meta-2 (lambda (s k)
                  (pcase (cons s k)
                    ('("x" . :push-index) 2)
                    ('("y" . :push-index) 1)
                    ('("z" . :push-index) 3)))))
    (should (equal (ai-integration-ui-sort-items opaque 'push-order meta-1)
                   '("y" "x" "z")))
    (should (equal (ai-integration-ui-sort-items opaque 'alphabetical meta-1)
                   '("y" "z" "x")))
    (should (equal (ai-integration-ui-sort-items opaque 'reverse meta-2)
                   '("z" "x" "y")))))

(ert-deftest test-ai-ui-list-mode-reordering-m-up-m-down-k-j ()
  "List mode supports M-up/M-down and K/J reordering with point preservation and callbacks."
  (let* ((items (list '(:id "i1" :label "First")
                      '(:id "i2" :label "Second")
                      '(:id "i3" :label "Third")))
         (reorder-log nil)
         (buf (ai-integration-ui-show-list
               "*test-ai-ui-reorder*"
               [("ID" 8 nil) ("Label" 20 nil)]
               items
               (lambda (it)
                 (vector (plist-get it :id) (plist-get it :label)))
               :on-reorder (lambda (updated)
                             (push (mapcar (lambda (x) (plist-get x :id)) updated)
                                   reorder-log))
               :display nil)))
    (unwind-protect
        (with-current-buffer buf
          (should (derived-mode-p 'ai-integration-ui-list-mode))
          ;; Verify keybindings
          (should (eq (key-binding (kbd "M-<up>")) #'ai-integration-ui-move-item-up))
          (should (eq (key-binding (kbd "M-<down>")) #'ai-integration-ui-move-item-down))
          (should (eq (key-binding (kbd "K")) #'ai-integration-ui-move-item-up))
          (should (eq (key-binding (kbd "J")) #'ai-integration-ui-move-item-down))
          (should (eq (key-binding (kbd "s")) #'ai-integration-ui-sort-by-preset))
          (should (eq (key-binding (kbd "g")) #'ai-integration-ui-refresh-list))
          (should (eq (key-binding (kbd "RET")) #'ai-integration-ui-select-item))
          (should (eq (key-binding (kbd "d")) #'ai-integration-ui-delete-item))
          (should (eq (key-binding (kbd "C-c C-x u")) #'ai-integration-ui-menu))
          (should (eq (key-binding (kbd "?")) #'ai-integration-ui-menu))
          ;; Start on row 1 ("i1")
          (goto-char (point-min))
          (should (equal (tabulated-list-get-id) "i1"))
          ;; Boundary move up at top is a safe no-op
          (call-interactively (key-binding (kbd "M-<up>")))
          (should (equal (tabulated-list-get-id) "i1"))
          (should (null reorder-log))
          ;; Move "i1" down twice using M-<down> then J
          (call-interactively (key-binding (kbd "M-<down>")))
          (should (equal (tabulated-list-get-id) "i1"))
          (should (equal (plist-get (ai-integration-ui-current-item) :id) "i1"))
          (should (equal (mapcar (lambda (x) (plist-get x :id))
                                 (ai-integration-ui-list-items))
                         '("i2" "i1" "i3")))
          (call-interactively (key-binding (kbd "J")))
          (should (equal (tabulated-list-get-id) "i1"))
          (should (equal (mapcar (lambda (x) (plist-get x :id))
                                 (ai-integration-ui-list-items))
                         '("i2" "i3" "i1")))
          ;; Boundary move down at bottom is a safe no-op
          (call-interactively (key-binding (kbd "J")))
          (should (equal (tabulated-list-get-id) "i1"))
          (should (= (length reorder-log) 2))
          ;; Move "i1" back up via K
          (call-interactively (key-binding (kbd "K")))
          (should (equal (tabulated-list-get-id) "i1"))
          (should (equal (mapcar (lambda (x) (plist-get x :id))
                                 (ai-integration-ui-list-items))
                         '("i2" "i1" "i3")))
          (should (equal (car reorder-log) '("i2" "i1" "i3"))))
      (when (buffer-live-p buf)
        (kill-buffer buf))))
  ;; Non-reorderable list rejects move commands
  (let ((buf (ai-integration-ui-show-list
              "*test-ai-ui-locked*"
              [("Item" 20 nil)]
              '("only-a" "only-b")
              (lambda (s) (vector s))
              :reorderable nil
              :display nil)))
    (unwind-protect
        (with-current-buffer buf
          (goto-char (point-min))
          (should-error (ai-integration-ui-move-item-down) :type 'user-error))
      (when (buffer-live-p buf)
        (kill-buffer buf)))))

(ert-deftest test-ai-ui-list-mode-sort-select-delete-refresh ()
  "Sort preset, select, delete, and refresh update entries and fire callbacks."
  (let* ((items (list '(:id "1" :push-index 1 :preview "Charlie")
                      '(:id "2" :push-index 2 :preview "Alpha")
                      '(:id "3" :push-index 3 :preview "Bravo")))
         (selected nil)
         (deleted nil)
         (reordered nil)
         (refreshed-count 0)
         (buf (ai-integration-ui-show-list
               "*test-ai-ui-ops*"
               [("ID" 4 nil) ("Preview" 20 nil)]
               items
               (lambda (it)
                 (vector (plist-get it :id) (plist-get it :preview)))
               :on-select (lambda (it) (setq selected (plist-get it :id)))
               :on-delete (lambda (it) (setq deleted (plist-get it :id)))
               :on-reorder (lambda (xs)
                             (setq reordered
                                   (mapcar (lambda (x) (plist-get x :id)) xs)))
               :on-refresh (lambda ()
                             (setq refreshed-count (1+ refreshed-count))
                             (list '(:id "2" :push-index 2 :preview "Alpha")
                                   '(:id "3" :push-index 3 :preview "Bravo-Updated")))
               :display nil)))
    (unwind-protect
        (with-current-buffer buf
          ;; Point starts on "1"; sort alphabetically -> 2(Alpha), 3(Bravo), 1(Charlie)
          (goto-char (point-min))
          (should (equal (tabulated-list-get-id) "1"))
          (ai-integration-ui-sort-by-preset 'alphabetical)
          (should (equal reordered '("2" "3" "1")))
          (should (equal (mapcar #'car tabulated-list-entries) '("2" "3" "1")))
          ;; Point stays on "1" after sort
          (should (equal (tabulated-list-get-id) "1"))
          ;; Select "1"
          (ai-integration-ui-select-item)
          (should (equal selected "1"))
          ;; Delete "1"
          (ai-integration-ui-delete-item)
          (should (equal deleted "1"))
          (should (equal reordered '("2" "3")))
          (should (equal (mapcar #'car tabulated-list-entries) '("2" "3")))
          ;; Refresh updates entries from callback and preserves point on "3"
          (goto-char (point-min))
          (forward-line 1)
          (should (equal (tabulated-list-get-id) "3"))
          (ai-integration-ui-refresh-list)
          (should (= refreshed-count 1))
          (should (equal (tabulated-list-get-id) "3"))
          (should (string-match-p "Bravo-Updated" (buffer-string))))
      (when (buffer-live-p buf)
        (kill-buffer buf)))))

(ert-deftest test-ai-ui-transient-menu-binding-and-dynamic-actions ()
  "Transient menu binds to C-c C-x u, has valid layout, and builds dynamic suffixes."
  (with-temp-buffer
    (ai-integration-ui-mode 1)
    (should (eq (key-binding (kbd "C-c C-x u")) #'ai-integration-ui-menu)))
  (let ((custom-map (make-sparse-keymap)))
    (ai-integration-ui-bind-keymap custom-map)
    (should (eq (lookup-key custom-map (kbd "C-c C-x u"))
                #'ai-integration-ui-menu)))
  (let ((layout (get 'ai-integration-ui-menu 'transient--layout)))
    (should (vectorp layout))
    (should (equal (aref layout 0) 2)))
  (let ((saved-actions (copy-sequence ai-integration-ui--menu-actions)))
    (unwind-protect
        (progn
          (setq ai-integration-ui--menu-actions nil)
          (ai-integration-ui-register-menu-action
           "Edit" "p" "Pop object" #'ignore (lambda () t))
          ;; Re-registering same group+key replaces rather than duplicates
          (ai-integration-ui-register-menu-action
           "Edit" "p" "Pop turn object" #'ignore (lambda () t))
          (ai-integration-ui-register-menu-action
           "Cache" "f" "Find turn" #'ignore)
          (let ((children (ai-integration-ui--build-menu-children nil)))
            (should (= (length children) 2))
            (should (cl-every (lambda (obj)
                                (and (consp obj)
                                     (eq (car obj) 'transient-suffix)))
                              children))
            (should (equal (plist-get (cdr (car children)) :key) "p"))
            (should (equal (plist-get (cdr (car children)) :description)
                           "[Edit] Pop turn object"))
            (should (eq (plist-get (cdr (car children)) :command) #'ignore))
            (should (functionp (plist-get (cdr (car children)) :if)))
            (should (equal (plist-get (cdr (cadr children)) :key) "f"))
            (should (equal (plist-get (cdr (cadr children)) :description)
                           "[Cache] Find turn")))
          (ai-integration-ui-unregister-menu-action "p" "Edit")
          (let ((children (ai-integration-ui--build-menu-children nil)))
            (should (= (length children) 1))
            (should (equal (plist-get (cdr (car children)) :key) "f"))))
      (setq ai-integration-ui--menu-actions saved-actions))))

(ert-deftest test-ai-ui-zero-core-internals-and-lexical-cookie ()
  "ui.el has lexical-binding on line 1, zero external requires, and zero core-- calls."
  (let* ((ui-path (expand-file-name
                   "dist/lisp/ai-integration/ai-integration-ui.el"
                   default-directory))
         (contents (with-temp-buffer
                     (insert-file-contents ui-path)
                     (buffer-string)))
         (first-line (car (split-string contents "\n"))))
    (should (string-prefix-p ";;; ai-integration-ui.el ---" first-line))
    (should (string-match-p "-\\*- lexical-binding: t; -\\*-" first-line))
    (should-not (string-match-p "ai-integration-core--" contents))
    (dolist (forbidden '("vertico" "corfu" "consult" "embark" "marginalia" "cape" "orderless"))
      (should-not (string-match-p (format "(require '%s)" forbidden) contents)))))

(provide 'test_ai_integration_ui)
;;; test_ai_integration_ui.el ends here
