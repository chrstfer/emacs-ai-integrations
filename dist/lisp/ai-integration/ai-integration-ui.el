;;; ai-integration-ui.el --- Shared UI toolkit for AI integrations -*- lexical-binding: t; -*-

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-ui-topmatter][ai-integration-ui-topmatter]]
;; Author: chrstfer
;; Version: 0.3.0
;; Package-Requires: ((emacs "31.1"))
;; Keywords: tools, convenience, outlines

;;; Commentary:

;; Provides the dependency-free, built-in Emacs 31 UI toolkit for
;; `ai-integration':
;; - `completing-read' candidate picker (`ai-integration-ui-pick')
;; - Pure 5-preset item sorter (`ai-integration-ui-sort-items')
;; - `tabulated-list-mode' view (`ai-integration-ui-list-mode' and
;;   `ai-integration-ui-show-list') with `M-up'/`M-down' and `K'/`J' item
;;   reordering, point preservation, selection, deletion, and refresh
;; - Built-in `transient' dispatch menu (`ai-integration-ui-menu') bound to
;;   `C-c C-x u' with dynamic suffix registration for sibling subpackages.

;;; Code:

(require 'cl-lib)
(require 'seq)
(require 'subr-x)
(require 'tabulated-list)
(require 'transient)
(require 'ai-integration-core)

(defvar ai-integration-ui--menu-actions)
(defvar ai-integration-ui--list-records)
(defvar ai-integration-ui--row-fn)
(defvar ai-integration-ui--reorderable)
(defvar ai-integration-ui--on-select)
(defvar ai-integration-ui--on-reorder)
(defvar ai-integration-ui--on-delete)
(defvar ai-integration-ui--on-refresh)
(defvar ai-integration-ui--meta-fn)
(defvar ai-integration-ui--next-id)
;; ai-integration-ui-topmatter ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-ui-customizations][ai-integration-ui-customizations]]
(defcustom ai-integration-ui-default-sort-preset 'push-order
  "Default ADR-0007 sort preset used by `ai-integration-ui-sort-items'."
  :type '(choice (const :tag "Push Order (oldest first)" push-order)
                 (const :tag "Reverse Order (newest first)" reverse)
                 (const :tag "Heading Level" heading-level)
                 (const :tag "Alphabetical Preview" alphabetical)
                 (const :tag "Element Type" element-type))
  :group 'ai-integration)

(defconst ai-integration-ui-sort-presets
  '((push-order . "Push Order (oldest first)")
    (reverse . "Reverse Order (newest first)")
    (heading-level . "Heading Level")
    (alphabetical . "Alphabetical Preview")
    (element-type . "Element Type"))
  "Alist mapping ADR-0007 sort preset symbols to human-readable labels.")
;; ai-integration-ui-customizations ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-ui-public-api][ai-integration-ui-public-api]]
(cl-defun ai-integration-ui-pick
    (prompt candidates &key format-fn annotate-fn (require-match t)
            default initial-input history)
  "Select one item from CANDIDATES using `completing-read' with PROMPT.
CANDIDATES may be a list of strings, an alist of `(DISPLAY . VALUE)'
cons cells, or arbitrary objects formatted with FORMAT-FN.
When ANNOTATE-FN is non-nil, it is called with each candidate's value
via `:annotation-function' in `completion-extra-properties'.
REQUIRE-MATCH, DEFAULT, INITIAL-INPUT, and HISTORY match `completing-read'."
  (unless candidates
    (user-error "No candidates available for selection"))
  (let ((mapping nil)
        (seen-labels nil))
    (dolist (cand candidates)
      (let* ((pair
              (cond
               (format-fn
                (cons (format "%s" (funcall format-fn cand)) cand))
               ((and (consp cand) (stringp (car cand)))
                (cons (car cand) (cdr cand)))
               ((stringp cand)
                (cons cand cand))
               (t
                (cons (format "%s" cand) cand))))
             (base-label (car pair))
             (label base-label)
             (suffix 2))
        (while (member label seen-labels)
          (setq label (format "%s [%d]" base-label suffix))
          (setq suffix (1+ suffix)))
        (push label seen-labels)
        (push (cons label (cdr pair)) mapping)))
    (setq mapping (nreverse mapping))
    (let* ((display-strings (mapcar #'car mapping))
           (default-str
            (cond
             ((null default) nil)
             ((and (stringp default) (assoc default mapping)) default)
             ((cl-find default mapping :key #'cdr :test #'equal)
              (car (cl-find default mapping :key #'cdr :test #'equal)))
             ((stringp default) default)
             (t (format "%s" default))))
           (table
            (lambda (string pred action)
              (if (eq action 'metadata)
                  '(metadata (display-sort-function . identity)
                             (cycle-sort-function . identity))
                (complete-with-action action display-strings string pred))))
           (completion-extra-properties
            (if annotate-fn
                (append
                 (list :annotation-function
                       (lambda (cand-str)
                         (let ((val (if-let* ((entry (assoc cand-str mapping)))
                                        (cdr entry)
                                      cand-str)))
                           (funcall annotate-fn val))))
                 completion-extra-properties)
              completion-extra-properties))
           (selected (completing-read prompt table nil require-match
                                      initial-input history default-str)))
      (if-let* ((entry (assoc selected mapping)))
          (cdr entry)
        selected))))

(defun ai-integration-ui-sort-items (items preset &optional meta-fn)
  "Return a new copy of ITEMS sorted according to ADR-0007 PRESET.
PRESET must be one of `push-order', `reverse', `heading-level',
`alphabetical', or `element-type'.  Optional META-FN extracts metadata
from each item for sorting without coupling to caller structures."
  (let ((indexed (cl-loop for item in items
                          for idx from 0
                          collect (cons idx item))))
    (mapcar #'cdr
            (ai-integration-ui--sort-indexed-entries
             indexed preset meta-fn))))

(defun ai-integration-ui-current-item ()
  "Return the item at point in the current `ai-integration-ui-list-mode' buffer."
  (when-let* ((id (tabulated-list-get-id))
              (record (assoc id ai-integration-ui--list-records)))
    (cdr record)))

(defun ai-integration-ui-list-items ()
  "Return a shallow copy of the ordered items in the current list buffer."
  (mapcar #'cdr ai-integration-ui--list-records))

(cl-defun ai-integration-ui-show-list
    (buffer-name columns items row-fn
                 &key (reorderable t) on-select on-reorder on-delete
                 on-refresh meta-fn sort-preset (display t))
  "Display ITEMS in a `tabulated-list-mode' buffer named BUFFER-NAME.
COLUMNS defines `tabulated-list-format' as a vector or list of column
specs.  ROW-FN maps each item to a column vector or `(ID VECTOR)'.
When REORDERABLE is non-nil, `M-up'/`M-down' and `K'/`J' reorder items.
Callbacks ON-SELECT, ON-REORDER, ON-DELETE, and ON-REFRESH receive list
events.  META-FN extracts fields for sorting.  When SORT-PRESET is
non-nil, ITEMS are sorted via `ai-integration-ui-sort-items' first.
When DISPLAY is non-nil, shows the buffer with `pop-to-buffer'.
Returns the populated buffer."
  (let* ((buf (get-buffer-create buffer-name))
         (col-vec (if (vectorp columns) columns (vconcat columns)))
         (ordered-items (if sort-preset
                            (ai-integration-ui-sort-items
                             items sort-preset meta-fn)
                          (copy-sequence items))))
    (with-current-buffer buf
      (ai-integration-ui-list-mode)
      (setq tabulated-list-format col-vec
            tabulated-list-sort-key nil)
      (tabulated-list-init-header)
      (setq-local ai-integration-ui--row-fn row-fn)
      (setq-local ai-integration-ui--reorderable (not (null reorderable)))
      (setq-local ai-integration-ui--on-select on-select)
      (setq-local ai-integration-ui--on-reorder on-reorder)
      (setq-local ai-integration-ui--on-delete on-delete)
      (setq-local ai-integration-ui--on-refresh on-refresh)
      (setq-local ai-integration-ui--meta-fn meta-fn)
      (setq-local ai-integration-ui--next-id 0)
      (setq-local ai-integration-ui--list-records
                  (ai-integration-ui--build-records ordered-items))
      (ai-integration-ui--render-list))
    (when display
      (pop-to-buffer buf))
    buf))

(defun ai-integration-ui-register-menu-action
    (group key description command &optional predicate)
  "Register a dynamic action in `ai-integration-ui-menu'.
GROUP is a display label, KEY is the transient key string, DESCRIPTION
is the suffix label, COMMAND is the command symbol, and optional
PREDICATE is an `:if' visibility predicate."
  (let ((entry (list :group group
                     :key key
                     :description description
                     :command command
                     :predicate predicate)))
    (setq ai-integration-ui--menu-actions
          (cl-remove-if
           (lambda (existing)
             (and (equal (plist-get existing :group) group)
                  (equal (plist-get existing :key) key)))
           ai-integration-ui--menu-actions))
    (setq ai-integration-ui--menu-actions
          (append ai-integration-ui--menu-actions (list entry)))
    entry))

(defun ai-integration-ui-unregister-menu-action (key &optional group)
  "Unregister dynamic actions matching KEY (and optional GROUP)."
  (setq ai-integration-ui--menu-actions
        (cl-remove-if
         (lambda (existing)
           (and (equal (plist-get existing :key) key)
                (or (null group)
                    (equal (plist-get existing :group) group))))
         ai-integration-ui--menu-actions)))

(defun ai-integration-ui-bind-keymap (keymap)
  "Bind `ai-integration-ui-menu' to `C-c C-x u' in KEYMAP."
  (define-key keymap (kbd "C-c C-x u") #'ai-integration-ui-menu)
  keymap)

;;; Interactive Commands

(defvar-keymap ai-integration-ui-list-mode-map
  :doc "Keymap for `ai-integration-ui-list-mode'."
  :parent tabulated-list-mode-map
  "M-<up>"    #'ai-integration-ui-move-item-up
  "M-<down>"  #'ai-integration-ui-move-item-down
  "K"         #'ai-integration-ui-move-item-up
  "J"         #'ai-integration-ui-move-item-down
  "s"         #'ai-integration-ui-sort-by-preset
  "g"         #'ai-integration-ui-refresh-list
  "RET"       #'ai-integration-ui-select-item
  "d"         #'ai-integration-ui-delete-item
  "C-c C-x u" #'ai-integration-ui-menu
  "?"         #'ai-integration-ui-menu)

(define-derived-mode ai-integration-ui-list-mode tabulated-list-mode "AI-List"
  "Major mode for inspecting and reordering `ai-integration' lists."
  :group 'ai-integration
  (setq-local tabulated-list-padding 2))

(defvar-keymap ai-integration-ui-mode-map
  :doc "Keymap for `ai-integration-ui-mode'."
  "C-c C-x u" #'ai-integration-ui-menu)

;;;###autoload
(define-minor-mode ai-integration-ui-mode
  "Minor mode exposing the `ai-integration-ui-menu' transient dispatch."
  :lighter nil
  :keymap ai-integration-ui-mode-map
  :group 'ai-integration)

(defun ai-integration-ui-move-item-up ()
  "Move the item at point up one position, preserving point on that item."
  (interactive)
  (ai-integration-ui--move-item -1))

(defun ai-integration-ui-move-item-down ()
  "Move the item at point down one position, preserving point on that item."
  (interactive)
  (ai-integration-ui--move-item 1))

(defun ai-integration-ui-sort-by-preset (&optional preset)
  "Sort items in the current list buffer by ADR-0007 PRESET.
When called interactively, prompts for PRESET using
`ai-integration-ui-pick'."
  (interactive
   (list (ai-integration-ui-pick
          "Sort preset: "
          (mapcar (lambda (cell) (cons (cdr cell) (car cell)))
                  ai-integration-ui-sort-presets)
          :default ai-integration-ui-default-sort-preset)))
  (unless (derived-mode-p 'ai-integration-ui-list-mode)
    (user-error "Not in an `ai-integration-ui-list-mode' buffer"))
  (let* ((chosen (or preset ai-integration-ui-default-sort-preset))
         (cur-id (tabulated-list-get-id))
         (meta-fn ai-integration-ui--meta-fn)
         (indexed (cl-loop for rec in ai-integration-ui--list-records
                           for idx from 0
                           collect (cons idx rec)))
         (sorted
          (ai-integration-ui--sort-indexed-entries
           indexed chosen
           (lambda (rec key)
             (ai-integration-ui--item-field (cdr rec) key meta-fn)))))
    (setq ai-integration-ui--list-records (mapcar #'cdr sorted)
          tabulated-list-sort-key nil)
    (ai-integration-ui--render-list cur-id)
    (let ((updated (ai-integration-ui-list-items)))
      (when ai-integration-ui--on-reorder
        (funcall ai-integration-ui--on-reorder updated))
      updated)))

(defun ai-integration-ui-refresh-list ()
  "Refresh the current `ai-integration-ui-list-mode' buffer."
  (interactive)
  (unless (derived-mode-p 'ai-integration-ui-list-mode)
    (user-error "Not in an `ai-integration-ui-list-mode' buffer"))
  (let ((cur-id (tabulated-list-get-id)))
    (when ai-integration-ui--on-refresh
      (let* ((arity (func-arity ai-integration-ui--on-refresh))
             (min-args (car arity))
             (res (if (and (integerp min-args) (>= min-args 1))
                      (funcall ai-integration-ui--on-refresh
                               (ai-integration-ui-list-items))
                    (funcall ai-integration-ui--on-refresh))))
        (cond
         ((eq res :empty)
          (setq ai-integration-ui--list-records nil))
         ((and res (listp res))
          (setq ai-integration-ui--list-records
                (ai-integration-ui--build-records res))))))
    (ai-integration-ui--render-list cur-id)
    (ai-integration-ui-list-items)))

(defun ai-integration-ui-select-item ()
  "Select the item at point and invoke the list's `:on-select' callback."
  (interactive)
  (unless (derived-mode-p 'ai-integration-ui-list-mode)
    (user-error "Not in an `ai-integration-ui-list-mode' buffer"))
  (let ((item (ai-integration-ui-current-item)))
    (unless item
      (user-error "No item at point"))
    (when ai-integration-ui--on-select
      (funcall ai-integration-ui--on-select item))
    item))

(defun ai-integration-ui-delete-item ()
  "Delete the item at point and invoke `:on-delete' and `:on-reorder'."
  (interactive)
  (unless (derived-mode-p 'ai-integration-ui-list-mode)
    (user-error "Not in an `ai-integration-ui-list-mode' buffer"))
  (let ((id (tabulated-list-get-id))
        (item (ai-integration-ui-current-item)))
    (unless (and id item)
      (user-error "No item at point"))
    (let* ((idx (cl-position id ai-integration-ui--list-records
                             :key #'car :test #'equal))
           (remaining (cl-remove id ai-integration-ui--list-records
                                 :key #'car :test #'equal))
           (next-target
            (when remaining
              (car (nth (min idx (1- (length remaining))) remaining)))))
      (setq ai-integration-ui--list-records remaining)
      (ai-integration-ui--render-list next-target)
      (when ai-integration-ui--on-delete
        (funcall ai-integration-ui--on-delete item))
      (when ai-integration-ui--on-reorder
        (funcall ai-integration-ui--on-reorder (ai-integration-ui-list-items)))
      item)))

;;;###autoload
(transient-define-prefix ai-integration-ui-menu ()
  "Main dispatch menu for `ai-integration' UI actions."
  ["List & Stack Controls"
   :if (lambda () (derived-mode-p 'ai-integration-ui-list-mode))
   ("K" "Move item up" ai-integration-ui-move-item-up)
   ("J" "Move item down" ai-integration-ui-move-item-down)
   ("s" "Sort by preset" ai-integration-ui-sort-by-preset)
   ("g" "Refresh list" ai-integration-ui-refresh-list)
   ("d" "Delete item" ai-integration-ui-delete-item)
   ("RET" "Select item" ai-integration-ui-select-item)]
  ["Registered Actions"
   :class transient-column
   :setup-children ai-integration-ui--build-menu-children])
;; ai-integration-ui-public-api ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-ui-internal-variables][ai-integration-ui-internal-variables]]
(defvar ai-integration-ui--menu-actions nil
  "Registered dynamic actions for `ai-integration-ui-menu'.
Each entry is a plist with `:group', `:key', `:description', `:command',
and optional `:predicate'.")

(defvar-local ai-integration-ui--list-records nil
  "Ordered list of `(ID . ITEM)' cons cells displayed in the list buffer.")

(defvar-local ai-integration-ui--row-fn nil
  "Function mapping each item to column vector or `(ID VECTOR)'.")

(defvar-local ai-integration-ui--reorderable t
  "Non-nil when manual item reordering is enabled in the list buffer.")

(defvar-local ai-integration-ui--on-select nil
  "Callback invoked with selected item when `RET' is pressed.")

(defvar-local ai-integration-ui--on-reorder nil
  "Callback invoked with updated item list after reordering or sorting.")

(defvar-local ai-integration-ui--on-delete nil
  "Callback invoked with deleted item after deletion.")

(defvar-local ai-integration-ui--on-refresh nil
  "Callback invoked when the user refreshes the list buffer.")

(defvar-local ai-integration-ui--meta-fn nil
  "Optional metadata extractor function for list sorting and ID lookup.")

(defvar-local ai-integration-ui--next-id 0
  "Monotonic buffer-local counter for generating unique row IDs.")
;; ai-integration-ui-internal-variables ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-ui-internal-functions][ai-integration-ui-internal-functions]]
(defun ai-integration-ui--alist-lookup (alist key)
  "Look up KEY in ALIST, matching keyword or stripped symbol keys."
  (let ((alt-key (if (keywordp key)
                     (intern (substring (symbol-name key) 1))
                   key)))
    (or (assoc key alist #'equal)
        (and (not (eq alt-key key))
             (assoc alt-key alist #'equal)))))

(defun ai-integration-ui--raw-field (container key)
  "Extract KEY from CONTAINER (plist or alist), returning nil if absent."
  (cond
   ((null container) nil)
   ((not (and (listp container) (listp (cdr container)))) nil)
   ((keywordp (car container))
    (plist-get container key))
   ((consp (car container))
    (cdr (ai-integration-ui--alist-lookup container key)))
   (t nil)))

(defun ai-integration-ui--item-field (item key &optional meta-fn)
  "Extract metadata KEY from ITEM using optional META-FN, plist, or alist."
  (let ((from-meta
         (when meta-fn
           (let* ((arity (func-arity meta-fn))
                  (min-args (car arity)))
             (if (and (integerp min-args) (>= min-args 2))
                 (funcall meta-fn item key)
               (ai-integration-ui--raw-field (funcall meta-fn item) key))))))
    (if (not (null from-meta))
        from-meta
      (ai-integration-ui--raw-field item key))))

(defun ai-integration-ui--first-field (item keys &optional meta-fn)
  "Return the first non-nil field among KEYS from ITEM via META-FN."
  (let ((result nil))
    (while (and keys (null result))
      (setq result (ai-integration-ui--item-field item (car keys) meta-fn))
      (setq keys (cdr keys)))
    result))

(defun ai-integration-ui--numeric-value (value fallback)
  "Convert VALUE to a number when possible, otherwise return FALLBACK."
  (cond
   ((numberp value) value)
   ((and (stringp value)
         (string-match-p "\\`-?[0-9]+\\(\\.[0-9]+\\)?\\'" value))
    (string-to-number value))
   (t fallback)))

(defun ai-integration-ui--string-value (value &optional fallback)
  "Convert VALUE to a string, or return FALLBACK (default empty string)."
  (cond
   ((stringp value) value)
   ((symbolp value) (if value (symbol-name value) (or fallback "")))
   ((numberp value) (number-to-string value))
   (t (or fallback ""))))

(defun ai-integration-ui--push-index (item default-idx &optional meta-fn)
  "Return numeric push index for ITEM, falling back to DEFAULT-IDX."
  (let ((raw (ai-integration-ui--first-field
              item '(:push-index :seq :order :index) meta-fn)))
    (ai-integration-ui--numeric-value raw default-idx)))

(defun ai-integration-ui--heading-level (item &optional meta-fn)
  "Return numeric heading level for ITEM, or `most-positive-fixnum'."
  (let ((raw (ai-integration-ui--first-field
              item '(:heading-level :level) meta-fn)))
    (ai-integration-ui--numeric-value raw most-positive-fixnum)))

(defun ai-integration-ui--preview-key (item &optional meta-fn)
  "Return lowercased preview string for alphabetical sorting of ITEM."
  (let ((raw (or (ai-integration-ui--first-field
                  item '(:preview :label :title :name :text) meta-fn)
                 (when (stringp item) item))))
    (downcase (ai-integration-ui--string-value raw ""))))

(defun ai-integration-ui--element-type-key (item &optional meta-fn)
  "Return lowercased element type string for sorting ITEM."
  (let ((raw (ai-integration-ui--first-field
              item '(:element-type :type) meta-fn)))
    (downcase (ai-integration-ui--string-value raw ""))))

(defun ai-integration-ui--sort-indexed-entries (entries preset &optional meta-fn)
  "Sort ENTRIES (list of `(ORIG-IDX . ITEM)') by PRESET without mutating."
  (unless (assq preset ai-integration-ui-sort-presets)
    (user-error "Unknown sort preset: %S" preset))
  (let ((copy (copy-sequence entries)))
    (seq-sort
     (pcase preset
       ('push-order
        (lambda (a b)
          (let ((pa (ai-integration-ui--push-index (cdr a) (car a) meta-fn))
                (pb (ai-integration-ui--push-index (cdr b) (car b) meta-fn)))
            (if (= pa pb) (< (car a) (car b)) (< pa pb)))))
       ('reverse
        (lambda (a b)
          (let ((pa (ai-integration-ui--push-index (cdr a) (car a) meta-fn))
                (pb (ai-integration-ui--push-index (cdr b) (car b) meta-fn)))
            (if (= pa pb) (> (car a) (car b)) (> pa pb)))))
       ('heading-level
        (lambda (a b)
          (let ((la (ai-integration-ui--heading-level (cdr a) meta-fn))
                (lb (ai-integration-ui--heading-level (cdr b) meta-fn)))
            (if (= la lb)
                (let ((pa (ai-integration-ui--push-index
                           (cdr a) (car a) meta-fn))
                      (pb (ai-integration-ui--push-index
                           (cdr b) (car b) meta-fn)))
                  (if (= pa pb) (< (car a) (car b)) (< pa pb)))
              (< la lb)))))
       ('alphabetical
        (lambda (a b)
          (let ((sa (ai-integration-ui--preview-key (cdr a) meta-fn))
                (sb (ai-integration-ui--preview-key (cdr b) meta-fn)))
            (if (string= sa sb)
                (let ((pa (ai-integration-ui--push-index
                           (cdr a) (car a) meta-fn))
                      (pb (ai-integration-ui--push-index
                           (cdr b) (car b) meta-fn)))
                  (if (= pa pb) (< (car a) (car b)) (< pa pb)))
              (string-lessp sa sb)))))
       ('element-type
        (lambda (a b)
          (let ((ta (ai-integration-ui--element-type-key (cdr a) meta-fn))
                (tb (ai-integration-ui--element-type-key (cdr b) meta-fn)))
            (if (string= ta tb)
                (let ((pa (ai-integration-ui--push-index
                           (cdr a) (car a) meta-fn))
                      (pb (ai-integration-ui--push-index
                           (cdr b) (car b) meta-fn)))
                  (if (= pa pb) (< (car a) (car b)) (< pa pb)))
              (string-lessp ta tb))))))
     copy)))

(defun ai-integration-ui--allocate-id (preferred used-ids)
  "Return a unique row ID, preferring PREFERRED when not in USED-IDS."
  (if (and preferred (not (member preferred used-ids)))
      preferred
    (setq ai-integration-ui--next-id (1+ ai-integration-ui--next-id))
    (let ((candidate (list 'ai-ui-row ai-integration-ui--next-id)))
      (while (member candidate used-ids)
        (setq ai-integration-ui--next-id (1+ ai-integration-ui--next-id))
        (setq candidate (list 'ai-ui-row ai-integration-ui--next-id)))
      candidate)))

(defun ai-integration-ui--build-records (items)
  "Build `(ID . ITEM)' records for ITEMS in the current list buffer."
  (let ((used-ids nil)
        (records nil))
    (dolist (item items)
      (let* ((rendered (and ai-integration-ui--row-fn
                            (funcall ai-integration-ui--row-fn item)))
             (preferred
              (cond
               ((and (consp rendered)
                     (or (vectorp (cdr rendered))
                         (and (consp (cdr rendered))
                              (vectorp (cadr rendered)))))
                (car rendered))
               (t (ai-integration-ui--first-field
                   item '(:id :turn-id :session-id)
                   ai-integration-ui--meta-fn))))
             (id (ai-integration-ui--allocate-id preferred used-ids)))
        (push id used-ids)
        (push (cons id item) records)))
    (nreverse records)))

(defun ai-integration-ui--entry-vector (item)
  "Compute the `tabulated-list-entries' vector for ITEM."
  (let ((rendered (funcall ai-integration-ui--row-fn item)))
    (cond
     ((vectorp rendered) rendered)
     ((and (consp rendered) (vectorp (cdr rendered))) (cdr rendered))
     ((and (consp rendered) (consp (cdr rendered)) (vectorp (cadr rendered)))
      (cadr rendered))
     (t (error "Row function must return a vector or (ID VECTOR): %S"
               rendered)))))

(defun ai-integration-ui--goto-item-id (target-id)
  "Move point to the tabulated-list row whose ID matches TARGET-ID."
  (when target-id
    (let ((found nil))
      (goto-char (point-min))
      (while (and (not found) (not (eobp)))
        (if (equal (tabulated-list-get-id) target-id)
            (setq found t)
          (forward-line 1)))
      (unless found
        (goto-char (point-min)))
      found)))

(defun ai-integration-ui--render-list (&optional target-id)
  "Re-populate `tabulated-list-entries' and render the list buffer.
When TARGET-ID is non-nil, move point onto that row after rendering."
  (setq tabulated-list-entries
        (mapcar (lambda (record)
                  (list (car record)
                        (ai-integration-ui--entry-vector (cdr record))))
                ai-integration-ui--list-records))
  (tabulated-list-print nil)
  (cond
   ((null ai-integration-ui--list-records)
    (goto-char (point-min)))
   ((and target-id (ai-integration-ui--goto-item-id target-id))
    nil)
   (t
    (goto-char (point-min)))))

(defun ai-integration-ui--swap-records (idx-a idx-b)
  "Swap elements at IDX-A and IDX-B in `ai-integration-ui--list-records'."
  (let* ((vec (vconcat ai-integration-ui--list-records))
         (tmp (aref vec idx-a)))
    (aset vec idx-a (aref vec idx-b))
    (aset vec idx-b tmp)
    (setq ai-integration-ui--list-records (append vec nil))))

(defun ai-integration-ui--move-item (delta)
  "Move the item at point by DELTA (-1 for up, +1 for down)."
  (unless (derived-mode-p 'ai-integration-ui-list-mode)
    (user-error "Not in an `ai-integration-ui-list-mode' buffer"))
  (unless ai-integration-ui--reorderable
    (user-error "This list cannot be reordered"))
  (let ((id (tabulated-list-get-id)))
    (unless id
      (user-error "No item at point"))
    (let* ((idx (cl-position id ai-integration-ui--list-records
                             :key #'car :test #'equal))
           (len (length ai-integration-ui--list-records))
           (target-idx (and idx (+ idx delta))))
      (unless idx
        (user-error "No item at point"))
      (cond
       ((< target-idx 0)
        (message "Already at top of list")
        (ai-integration-ui-list-items))
       ((>= target-idx len)
        (message "Already at bottom of list")
        (ai-integration-ui-list-items))
       (t
        (ai-integration-ui--swap-records idx target-idx)
        (setq tabulated-list-sort-key nil)
        (ai-integration-ui--render-list id)
        (let ((updated (ai-integration-ui-list-items)))
          (when ai-integration-ui--on-reorder
            (funcall ai-integration-ui--on-reorder updated))
          updated))))))

(defun ai-integration-ui--build-menu-children (_children)
  "Build parsed `transient' suffix objects from registered UI actions."
  (when ai-integration-ui--menu-actions
    (let ((specs
           (mapcar
            (lambda (entry)
              (let* ((group (plist-get entry :group))
                     (key (plist-get entry :key))
                     (desc (plist-get entry :description))
                     (cmd (plist-get entry :command))
                     (pred (plist-get entry :predicate))
                     (label (if (and (stringp group)
                                     (not (string-empty-p group)))
                                (format "[%s] %s" group desc)
                              desc)))
                (if pred
                    (list key label cmd :if pred)
                  (list key label cmd))))
            ai-integration-ui--menu-actions)))
      (transient-parse-suffixes 'ai-integration-ui-menu specs))))
;; ai-integration-ui-internal-functions ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-ui-footmatter][ai-integration-ui-footmatter]]
(provide 'ai-integration-ui)
;;; ai-integration-ui.el ends here
;; ai-integration-ui-footmatter ends here
