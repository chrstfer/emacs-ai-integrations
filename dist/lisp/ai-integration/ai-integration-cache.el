;;; ai-integration-cache.el --- Cache management and turn search -*- lexical-binding: t; -*-

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-cache-topmatter][ai-integration-cache-topmatter]]
;; Author: chrstfer
;; Version: 0.3.0
;; Package-Requires: ((emacs "31.1"))
;; Keywords: tools, convenience, outlines, data

;;; Commentary:

;; Provides cache lifecycle management, SQLite metadata queries,
;; parent-turn lineage tree grouping, on-disk index rebuilding, opaque
;; full-text search across seam S3 (`dist/bin/ai-turn-search'), and
;; interactive browsing/search commands built on `ai-integration-ui'.

;;; Code:

(require 'cl-lib)
(require 'json)
(require 'seq)
(require 'subr-x)
(require 'ai-integration-core)
(require 'ai-integration-db)
(require 'ai-integration-ui)
;; ai-integration-cache-topmatter ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-cache-customizations][ai-integration-cache-customizations]]
(defun ai-integration-cache-locate-search-command (&optional start-dir)
  "Locate the `ai-turn-search' executable across seam S3.
Checks `../../bin/ai-turn-search' relative to START-DIR (or the directory
containing `ai-integration-cache.el'), then `locate-dominating-file' for
`dist/bin/ai-turn-search', and finally `executable-find'."
  (let* ((explicit-start (and start-dir (not (string-empty-p start-dir))))
         (lib-file (or load-file-name
                       byte-compile-current-file
                       (locate-library "ai-integration-cache")))
         (base-dir (cond
                    (explicit-start (file-name-as-directory
                                     (expand-file-name start-dir)))
                    (lib-file (file-name-directory (expand-file-name lib-file)))
                    (t default-directory)))
         (relative (and base-dir
                        (expand-file-name "../../bin/ai-turn-search" base-dir))))
    (cond
     ((and relative (file-executable-p relative))
      relative)
     ((when-let* ((root (and base-dir
                             (locate-dominating-file
                              base-dir "dist/bin/ai-turn-search"))))
        (let ((candidate (expand-file-name "dist/bin/ai-turn-search" root)))
          (when (file-executable-p candidate)
            candidate))))
     ((and (not explicit-start) default-directory)
      (when-let* ((root (locate-dominating-file
                         default-directory "dist/bin/ai-turn-search")))
        (let ((candidate (expand-file-name "dist/bin/ai-turn-search" root)))
          (when (file-executable-p candidate)
            candidate))))
     (t (executable-find "ai-turn-search")))))

(defcustom ai-integration-cache-search-command
  (ai-integration-cache-locate-search-command)
  "Executable invoked by `ai-integration-cache-search' across seam S3.
Defaults to auto-detected `dist/bin/ai-turn-search'.  May be bound to a
custom or fake executable path for testing."
  :type '(choice (const :tag "Auto-detect" nil) string file)
  :group 'ai-integration)

(defcustom ai-integration-cache-browse-buffer "*AI Integration Cache*"
  "Buffer name used by `ai-integration-cache-browse'."
  :type 'string
  :group 'ai-integration)

(defcustom ai-integration-cache-default-prune-age-days 30
  "Default maximum age in days used by `ai-integration-cache-prune'."
  :type 'natnum
  :group 'ai-integration)
;; ai-integration-cache-customizations ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-cache-public-api][ai-integration-cache-public-api]]
(cl-defun ai-integration-cache-search
    (query &key harness project session limit cache-dir)
  "Search turn Org files for QUERY via `ai-integration-cache-search-command'.
Optional HARNESS, PROJECT, SESSION, LIMIT, and CACHE-DIR are passed as
opaque CLI flags across seam S3 without exposing backend search details.
Returns a list of plists with `:turn-id', `:session-id', `:file-path',
`:line', and `:snippet'."
  (unless (and (stringp query) (not (string-empty-p query)))
    (user-error "Search query must be a non-empty string"))
  (let ((cmd (or ai-integration-cache-search-command
                 (ai-integration-cache-locate-search-command))))
    (unless (and (stringp cmd) (not (string-empty-p cmd)))
      (error "Cannot locate ai-turn-search command"))
    (let ((args (list "--query" query "--format" "json")))
      (when (and (stringp harness) (not (string-empty-p harness)))
        (setq args (append args (list "--harness" harness))))
      (when (and (stringp project) (not (string-empty-p project)))
        (setq args (append args (list "--project" project))))
      (when (and (stringp session) (not (string-empty-p session)))
        (setq args (append args (list "--session" session))))
      (when (and (integerp limit) (> limit 0))
        (setq args (append args (list "--limit" (number-to-string limit)))))
      (when (and (stringp cache-dir) (not (string-empty-p cache-dir)))
        (setq args (append args (list "--cache-dir"
                                      (expand-file-name cache-dir)))))
      (with-temp-buffer
        (let ((exit-code (apply #'call-process cmd nil t nil args)))
          (unless (eql exit-code 0)
            (error "Search command %s failed (exit %s): %s"
                   cmd exit-code (string-trim (buffer-string))))
          (goto-char (point-min))
          (skip-chars-forward " \t\n\r")
          (if (eobp)
              nil
            (let ((parsed (json-parse-buffer
                           :object-type 'plist
                           :array-type 'list
                           :null-object nil
                           :false-object nil)))
              (mapcar #'ai-integration-cache--normalize-search-match
                      parsed))))))))

(cl-defun ai-integration-cache-query-turns
    (&key harness project session-id status limit db-path)
  "Query cached turn plists from SQLite via `ai-integration-db-query-turns'.
Filters by optional HARNESS, PROJECT, SESSION-ID, STATUS, and LIMIT
against DB-PATH (defaulting to `ai-integration-db-default-path')."
  (let ((effective-db (or db-path (ai-integration-db-default-path))))
    (ai-integration-db-with-db (db effective-db)
      (ai-integration-db-query-turns
       db
       :harness harness
       :project project
       :session-id session-id
       :status status
       :limit limit))))

(defun ai-integration-cache-group-by-lineage (turns)
  "Group TURNS by `:session-id' and nest children by `:parent-turn-id'.
Returns an ordered list of session plists:
  `(:session-id ID :turns SESSION-TURNS :roots TREE-NODES)'
where each node in `:roots' is `(:turn TURN-PLIST :children CHILDREN)'
with children sorted by `:turn-seq' ascending."
  (let ((session-order nil)
        (by-session (make-hash-table :test 'equal)))
    (dolist (turn turns)
      (let ((sid (or (plist-get turn :session-id) "")))
        (unless (gethash sid by-session)
          (push sid session-order))
        (puthash sid (cons turn (gethash sid by-session)) by-session)))
    (mapcar
     (lambda (sid)
       (let* ((session-turns
               (sort (copy-sequence (gethash sid by-session))
                     #'ai-integration-cache--turn-seq-less-p))
              (nodes-by-id (make-hash-table :test 'equal))
              (children-by-parent (make-hash-table :test 'equal))
              (roots nil))
         (dolist (turn session-turns)
           (when-let* ((tid (plist-get turn :turn-id)))
             (puthash tid turn nodes-by-id)))
         (dolist (turn session-turns)
           (let ((tid (plist-get turn :turn-id))
                 (pid (plist-get turn :parent-turn-id)))
             (if (and pid
                      (not (equal pid tid))
                      (gethash pid nodes-by-id))
                 (puthash pid (cons turn (gethash pid children-by-parent))
                          children-by-parent)
               (push turn roots))))
         (setq roots (sort (nreverse roots)
                           #'ai-integration-cache--turn-seq-less-p))
         (list :session-id sid
               :turns session-turns
               :roots (mapcar (lambda (root-turn)
                                (ai-integration-cache--build-lineage-node
                                 root-turn children-by-parent))
                              roots))))
     (nreverse session-order))))

(cl-defun ai-integration-cache-prune
    (&key max-age-days statuses delete-files db-path)
  "Prune stale turns from SQLite via `ai-integration-db-prune-turns-older-than'.
When MAX-AGE-DAYS and STATUSES are both nil, defaults to pruning
`(\"aborted\")' turns older than `ai-integration-cache-default-prune-age-days'.
When MAX-AGE-DAYS is nil and STATUSES is non-nil, uses 0 days (up to now).
When DELETE-FILES is non-nil, also removes each pruned turn's on-disk file.
Returns the list of pruned turn plists."
  (let* ((eff-statuses (if (and (null max-age-days) (null statuses))
                           '("aborted")
                         statuses))
         (eff-days (cond
                    (max-age-days max-age-days)
                    (eff-statuses 0)
                    (t ai-integration-cache-default-prune-age-days))))
    (unless (and (numberp eff-days) (>= eff-days 0))
      (error "Expected non-negative number for max-age-days, got %S" eff-days))
    (let* ((cutoff-time (time-subtract (current-time)
                                       (seconds-to-time (* eff-days 86400))))
           (cutoff-iso (format-time-string "%Y-%m-%dT%H:%M:%SZ" cutoff-time t))
           (effective-db (or db-path (ai-integration-db-default-path)))
           (pruned (ai-integration-db-with-db (db effective-db)
                     (ai-integration-db-prune-turns-older-than
                      db cutoff-iso eff-statuses))))
      (when delete-files
        (dolist (turn pruned)
          (when-let* ((fp (plist-get turn :file-path)))
            (when (file-exists-p fp)
              (delete-file fp)))))
      pruned)))

(defun ai-integration-cache-rebuild-index (&optional cache-dir db-path)
  "Scan `<CACHE-DIR>/<harness>/turns/<session>/*.org' and upsert into SQLite.
CACHE-DIR defaults to `ai-integration-core-cache-dir'.  DB-PATH defaults
to `turns.sqlite3' inside CACHE-DIR when CACHE-DIR is provided, or
`ai-integration-db-default-path' otherwise.  Returns the count of indexed
turn files."
  (let* ((root (expand-file-name (or cache-dir ai-integration-core-cache-dir)))
         (effective-db (or db-path
                           (if cache-dir
                               (expand-file-name "turns.sqlite3" root)
                             (ai-integration-db-default-path))))
         (scanned (ai-integration-cache--scan-cache-root root))
         (known-ids (make-hash-table :test 'equal)))
    (dolist (item scanned)
      (puthash (plist-get item :turn-id) t known-ids))
    (setq scanned
          (sort scanned
                (lambda (a b)
                  (let ((sa (or (plist-get a :session-id) ""))
                        (sb (or (plist-get b :session-id) "")))
                    (if (not (string= sa sb))
                        (string< sa sb)
                      (ai-integration-cache--turn-seq-less-p a b))))))
    (ai-integration-db-with-db (db effective-db)
      (dolist (item scanned)
        (let* ((tid (plist-get item :turn-id))
               (raw-pid (plist-get item :parent-turn-id))
               (eff-pid (when (and raw-pid
                                   (not (equal raw-pid tid))
                                   (gethash raw-pid known-ids))
                          raw-pid)))
          (ai-integration-db-upsert-turn
           db
           :turn-id tid
           :session-id (plist-get item :session-id)
           :parent-turn-id eff-pid
           :turn-seq (plist-get item :turn-seq)
           :harness (plist-get item :harness)
           :project (plist-get item :project)
           :cwd (plist-get item :cwd)
           :status (plist-get item :status)
           :model (plist-get item :model)
           :step-index (plist-get item :step-index)
           :file-path (plist-get item :file-path)
           :input-modified 0
           :input-preview (plist-get item :input-preview)
           :transcript-path (plist-get item :transcript-path)
           :created-at (plist-get item :created-at)
           :updated-at (plist-get item :updated-at)
           :committed-at (plist-get item :committed-at)))))
    (length scanned)))

;;;###autoload
(defun ai-integration-cache-browse (&optional harness project status db-path)
  "Browse cached AI turns in an `ai-integration-ui' list buffer.
Optional HARNESS, PROJECT, STATUS, and DB-PATH filter the displayed turns."
  (interactive)
  (let* ((effective-db (or db-path (ai-integration-db-default-path)))
         (turns (ai-integration-cache-query-turns
                 :harness harness
                 :project project
                 :status status
                 :db-path effective-db))
         (columns [("Session" 16 t)
                   ("Seq" 5 t)
                   ("Status" 10 t)
                   ("Project" 16 t)
                   ("Preview" 40 t)]))
    (ai-integration-ui-show-list
     ai-integration-cache-browse-buffer
     columns
     turns
     (lambda (turn)
       (list (or (plist-get turn :turn-id)
                 (plist-get turn :file-path))
             (vector
              (ai-integration-cache--truncate
               (or (plist-get turn :session-id) "") 16)
              (format "%s" (or (plist-get turn :turn-seq) ""))
              (or (plist-get turn :status) "")
              (ai-integration-cache--truncate
               (or (plist-get turn :project) "") 16)
              (ai-integration-cache--truncate
               (or (plist-get turn :input-preview) "") 40))))
     :reorderable nil
     :meta-fn (lambda (turn)
                (list :push-index (or (plist-get turn :turn-seq) 0)
                      :preview (or (plist-get turn :input-preview) "")
                      :element-type (or (plist-get turn :status) "")))
     :on-select (lambda (turn)
                  (let ((fp (plist-get turn :file-path)))
                    (unless (and (stringp fp) (file-exists-p fp))
                      (user-error "Turn file not found: %s" fp))
                    (find-file fp)))
     :on-delete (lambda (turn)
                  (when-let* ((tid (plist-get turn :turn-id)))
                    (ai-integration-db-with-db (db effective-db)
                      (ai-integration-db-delete-turn db tid))))
     :on-refresh (lambda ()
                   (or (ai-integration-cache-query-turns
                        :harness harness
                        :project project
                        :status status
                        :db-path effective-db)
                       :empty)))))

;;;###autoload
(defun ai-integration-cache-search-interactive
    (query &optional harness project session cache-dir)
  "Interactively search cached turns for QUERY and open the selected match.
Optional HARNESS, PROJECT, SESSION, and CACHE-DIR filter the search."
  (interactive (list (read-string "Search AI turns: ")))
  (let ((matches (ai-integration-cache-search
                  query
                  :harness harness
                  :project project
                  :session session
                  :cache-dir cache-dir)))
    (if (null matches)
        (progn
          (message "No matches for %S" query)
          nil)
      (let* ((selected
              (ai-integration-ui-pick
               (format "Match (%d): " (length matches))
               matches
               :format-fn
               (lambda (m)
                 (format "%s:%s %s"
                         (or (plist-get m :session-id) "?")
                         (or (plist-get m :line) "?")
                         (or (plist-get m :snippet) "")))
               :annotate-fn
               (lambda (m)
                 (when-let* ((fp (plist-get m :file-path)))
                   (format "  %s" (file-name-nondirectory fp))))))
             (fp (plist-get selected :file-path))
             (line (plist-get selected :line)))
        (when (and (stringp fp) (file-exists-p fp))
          (find-file fp)
          (when (and (integerp line) (> line 0))
            (goto-char (point-min))
            (forward-line (1- line))))
        selected))))

;;;###autoload
(defun ai-integration-cache-status (&optional db-path)
  "Report summary statistics for cached turns in DB-PATH.
Returns a plist with `:total-turns', `:session-count', `:by-status',
and `:db-path'."
  (interactive)
  (let* ((effective-db (or db-path (ai-integration-db-default-path)))
         (turns (ai-integration-cache-query-turns :db-path effective-db))
         (groups (ai-integration-cache-group-by-lineage turns))
         (counts (make-hash-table :test 'equal)))
    (dolist (turn turns)
      (let ((st (or (plist-get turn :status) "unknown")))
        (puthash st (1+ (gethash st counts 0)) counts)))
    (let* ((by-status
            (cl-loop for st in ai-integration-db-valid-statuses
                     collect (cons st (gethash st counts 0))))
           (summary (list :total-turns (length turns)
                          :session-count (length groups)
                          :by-status by-status
                          :db-path effective-db)))
      (when (called-interactively-p 'any)
        (message "AI Cache: %d turns across %d sessions (%s)"
                 (length turns)
                 (length groups)
                 (mapconcat (lambda (cell)
                              (format "%s=%d" (car cell) (cdr cell)))
                            by-status ", ")))
      summary)))

(ai-integration-ui-register-menu-action
 "Cache & Search" "b" "Browse cached turns" #'ai-integration-cache-browse)
(ai-integration-ui-register-menu-action
 "Cache & Search" "S" "Search cached turns"
 #'ai-integration-cache-search-interactive)
(ai-integration-ui-register-menu-action
 "Cache & Search" "i" "Cache status summary" #'ai-integration-cache-status)
;; ai-integration-cache-public-api ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-cache-internal-helpers][ai-integration-cache-internal-helpers]]
(defun ai-integration-cache--normalize-search-match (raw)
  "Normalize raw JSON match plist RAW into canonical `:turn-id' plist."
  (list :turn-id (or (plist-get raw :turn-id) (plist-get raw :turn_id))
        :session-id (or (plist-get raw :session-id) (plist-get raw :session_id))
        :file-path (or (plist-get raw :file-path) (plist-get raw :file_path))
        :line (plist-get raw :line)
        :snippet (or (plist-get raw :snippet) "")))

(defun ai-integration-cache--turn-seq-less-p (a b)
  "Return non-nil if turn plist A sorts before turn plist B."
  (let ((sa (or (plist-get a :turn-seq) 0))
        (sb (or (plist-get b :turn-seq) 0)))
    (if (/= sa sb)
        (< sa sb)
      (let ((ca (or (plist-get a :created-at) ""))
            (cb (or (plist-get b :created-at) "")))
        (if (not (string= ca cb))
            (string< ca cb)
          (string< (or (plist-get a :turn-id) "")
                   (or (plist-get b :turn-id) "")))))))

(defun ai-integration-cache--build-lineage-node (turn children-by-parent)
  "Recursively build lineage node `(:turn TURN :children ...)'."
  (let* ((tid (plist-get turn :turn-id))
         (raw-children (and tid (gethash tid children-by-parent)))
         (sorted-children (sort (copy-sequence raw-children)
                                #'ai-integration-cache--turn-seq-less-p)))
    (list :turn turn
          :children (mapcar (lambda (child)
                              (ai-integration-cache--build-lineage-node
                               child children-by-parent))
                            sorted-children))))

(defun ai-integration-cache--truncate (str max-len)
  "Truncate STR to MAX-LEN characters with ellipsis if needed."
  (if (<= (length str) max-len)
      str
    (concat (substring str 0 (max 0 (- max-len 3))) "...")))

(defun ai-integration-cache--scan-cache-root (root)
  "Scan `<ROOT>/<harness>/turns/<session>/*.org' and return turn plists."
  (let ((collected nil))
    (when (file-directory-p root)
      (dolist (harness-dir (sort (directory-files root t "\\`[^.]") #'string<))
        (let ((turns-dir (expand-file-name "turns" harness-dir)))
          (when (and (file-directory-p harness-dir)
                     (file-directory-p turns-dir))
            (let ((harness (file-name-nondirectory
                            (directory-file-name harness-dir))))
              (dolist (session-dir
                       (sort (directory-files turns-dir t "\\`[^.]") #'string<))
                (when (file-directory-p session-dir)
                  (let ((fallback-seq 1)
                        (session-dir-name
                         (file-name-nondirectory
                          (directory-file-name session-dir))))
                    (dolist (org-file
                             (sort (directory-files session-dir t "\\.org\\'")
                                   #'string<))
                      (when (file-regular-p org-file)
                        (let* ((parsed (ai-integration-cache--parse-turn-file
                                        org-file harness session-dir-name
                                        fallback-seq))
                               (seq (plist-get parsed :turn-seq)))
                          (setq fallback-seq (max (1+ fallback-seq) (1+ seq)))
                          (push parsed collected))))))))))))
    (nreverse collected)))

(defun ai-integration-cache--parse-turn-file
    (org-file harness session-dir-name fallback-seq)
  "Parse metadata and `* Input' preview from ORG-FILE."
  (let* ((attrs (file-attributes org-file))
         (mtime (file-attribute-modification-time attrs))
         (mtime-iso (format-time-string "%Y-%m-%dT%H:%M:%SZ" mtime t))
         (keywords (make-hash-table :test 'equal))
         (props (make-hash-table :test 'equal))
         (in-props nil)
         (seen-props nil)
         (in-input nil)
         (input-lines nil))
    (with-temp-buffer
      (insert-file-contents org-file)
      (goto-char (point-min))
      (while (not (eobp))
        (let* ((line (buffer-substring-no-properties
                      (line-beginning-position) (line-end-position)))
               (trimmed (string-trim line)))
          (cond
           (in-input
            (if (string-match-p "\\`\\*[ \t]+" line)
                (setq in-input nil)
              (push line input-lines)))
           ((string-match "\\`#\\+\\([A-Za-z0-9_]+\\):[ \t]*\\(.*\\)\\'" line)
            (puthash (upcase (match-string 1 line))
                     (string-trim (match-string 2 line))
                     keywords))
           ((and (not seen-props) (string= trimmed ":PROPERTIES:"))
            (setq in-props t
                  seen-props t))
           (in-props
            (if (string= trimmed ":END:")
                (setq in-props nil)
              (when (string-match "\\`:\\([A-Za-z0-9_]+\\):[ \t]*\\(.*\\)\\'"
                                  trimmed)
                (puthash (upcase (match-string 1 trimmed))
                         (string-trim (match-string 2 trimmed))
                         props))))
           ((string-match "\\`\\*[ \t]+\\(.*\\)\\'" line)
            (when (string= (string-trim (match-string 1 line)) "Input")
              (setq in-input t)))))
        (forward-line 1)))
    (let* ((turn-id (or (ai-integration-cache--non-empty
                         (gethash "TURN_ID" props))
                        (ai-integration-cache--non-empty
                         (gethash "AI_INTEGRATION_TURN_ID" keywords))
                        (file-name-base org-file)))
           (session-id (or (ai-integration-cache--non-empty
                            (gethash "SESSION_ID" props))
                           (ai-integration-cache--non-empty
                            (gethash "AI_INTEGRATION_SESSION_ID" keywords))
                           session-dir-name))
           (parent-turn-id (ai-integration-cache--non-empty
                            (gethash "PARENT_TURN_ID" props)))
           (raw-seq (ai-integration-cache--parse-int
                     (gethash "TURN_SEQ" props)))
           (turn-seq (if (and raw-seq (>= raw-seq 1)) raw-seq fallback-seq))
           (cwd (or (ai-integration-cache--non-empty
                     (gethash "AI_INTEGRATION_CWD" keywords))
                    (file-name-directory (expand-file-name org-file))))
           (project-base (file-name-nondirectory (directory-file-name cwd)))
           (project (if (string-empty-p project-base) "workspace" project-base))
           (raw-status (ai-integration-cache--non-empty (gethash "STATUS" props)))
           (status (if (member raw-status ai-integration-db-valid-statuses)
                       raw-status
                     "open"))
           (model (ai-integration-cache--non-empty (gethash "MODEL" props)))
           (step-index (ai-integration-cache--parse-int
                        (gethash "STEP_INDEX" props)))
           (created-at (or (ai-integration-cache--non-empty
                            (gethash "CREATED_AT" props))
                           mtime-iso))
           (committed-at (when (string= status "committed") mtime-iso))
           (transcript-path (ai-integration-cache--non-empty
                             (gethash "TRANSCRIPT_PATH" props)))
           (raw-input (string-join (nreverse input-lines) " "))
           (collapsed (string-trim (replace-regexp-in-string "[ \t\n\r]+" " "
                                                             raw-input)))
           (input-preview (if (> (length collapsed) 160)
                              (substring collapsed 0 160)
                            collapsed)))
      (list :turn-id turn-id
            :session-id session-id
            :parent-turn-id parent-turn-id
            :turn-seq turn-seq
            :harness harness
            :project project
            :cwd cwd
            :status status
            :model model
            :step-index step-index
            :file-path (expand-file-name org-file)
            :input-preview input-preview
            :transcript-path transcript-path
            :created-at created-at
            :updated-at mtime-iso
            :committed-at committed-at))))

(defun ai-integration-cache--non-empty (str)
  "Return STR when it is a non-empty string, otherwise nil."
  (when (and (stringp str) (not (string-empty-p str)))
    str))

(defun ai-integration-cache--parse-int (str)
  "Parse STR as base-10 integer, or return nil."
  (when (and (stringp str)
             (string-match-p "\\`[+-]?[0-9]+\\'" (string-trim str)))
    (string-to-number (string-trim str))))
;; ai-integration-cache-internal-helpers ends here

;; [[file:~/devel/one-off-sessions/agy-editor-emacs-integration/ai-integration.org::ai-integration-cache-footmatter][ai-integration-cache-footmatter]]
(provide 'ai-integration-cache)
;;; ai-integration-cache.el ends here
;; ai-integration-cache-footmatter ends here
