;;; bot-context.el --- Export repository source trees for LLMs and humans -*- lexical-binding: t; -*-

;; Author: chrstfer
;; Version: 0.1.0
;; Package-Requires: ((emacs "28.1") (org "9.5"))
;; Keywords: convenience, org, tools

;; ;;TODO: URL: https://github.com/yourusername/bot-context

;;; Commentary:
;;
;; Provides tools for traversing software repositories and generating
;; LLM-ingestable output, for use as i.e. Gemini Notebook sources. The goal is
;; to make it easier to keep LLM tools without direct access to a repository
;; resource (such as source code, or documentation) up to date with the state of
;; the repository more easily and reproducibly.
;; 
;; Note that by default this assumes (and probably fully depends on) an existing
;; hierarchical RAG system that intelligently chunks the outputs. To mitigate
;; this, export chunk granularity can be controlled if RAG is not available, but
;; you'll be responsible for your own context management.

;;; Code:
(require 'org)
(require 'ox-md)
(require 'cl-lib)

(require 'project)


(defgroup bot-context nil
  "Settings for the bot-context package."
  :group 'convenience
  :prefix "bot-context--")

(defgroup bot-context-org nil
  "Org specific settings for bot-context utilities."
  :group 'bot-context
  :prefix "bot-context--org-")

(defcustom bot-context-default-excludes '(".git" "target" "node_modules")
  "List of directory names to exclude during traversal."
  :type '(repeat string)
  :group 'bot-context)

(defcustom bot-context-llm-tag "llm"
  "The org tag used to identify subtrees intended for LLM export."
  :type 'string
  :group 'bot-context)


;; chat library vars

(defcustom bot-context-chat-directory "~/org/bots/chats/"
  "Default directory where bot chat Org files should be saved.
Can be an absolute path or relative to `~/'."
  :type 'directory
  :group 'bot-context)

(defcustom bot-context-chatlog-filename-format "%Y%m%d_%H%M%S_%p.org"
  "Format string for the generated filename.
Passed to `format-time-string' with custom format specifiers:
  %p - Project name (or \"global\" if not in a project)."
  :type 'string
  :group 'bot-context)

(defcustom bot-context-project-file-name "bot-context-project.org"
  "Default name of the Org file that defines a `bot-context' project root."
  :type 'string
  :group 'bot-context)


;; (defcustom );; default chat directory

(defcustom bot-context-project-default-directory "docs/bots"
  "Dir relative to project root where package should store files when a project is specified."
  :type 'string
  :group 'bot-context)


;;; Minor Mode & Keymap

(defvar bot-context-mode-map
  (let ((map (make-sparse-keymap)))
    (define-key map (kbd "C-c b n") #'bot-context-new-buffer)
    ;; TODO (LATER): Bind additional commands (e.g. project summary / export)
    map)
  "Keymap for `bot-context-mode'.")

;;;###autoload
(define-minor-mode bot-context-mode
  "Minor mode for `bot-context' Org integration and utilities."
  :lighter " BotCtx"
  :keymap bot-context-mode-map
  :group 'bot-context
  (if bot-context-mode
      (message "bot-context-mode enabled (Project: %s)"
               (plist-get (bot-context--project-info) :name))
    ;; TODO (LATER): Add cleanup/teardown logic when disabling mode if needed
    nil))

;;; AGY/GEMINI GENERATIONS
(defvar bot-context-chat-library-entry-template
  "#+TITLE: %t
#+DATE: %d
#+PROJECT: %p
#+PROJECT_ROOT: %r

* Context
- Project: %p (%r)
* TODO %g
** Project Summary
%s

* Previous Conversation

"
  ;; TODO: Note that there is a new placeholder. I think we should start
  ;; making these a bit more clear, instead of just using old-style
  ;; format strings.
  "Template inserted into new `bot-context' Org chat buffers.
The following placeholders are supported:
  %t - Chat title
  %d - Current timestamp
  %p - Project name (or \"global\" if outside a project)
  %r - Project root directory (or \"none\")
  %s - Project summary (if available in project)
  %g - Goal for this chat, or general idea of goal followed by list.

To be used for reference, and to spark a related AI chat if needed.")

(defun bot-context--parse-project-file (file-path)
  "Parse configuration keywords and summary from project FILE-PATH.
Returns a plist: (:name STR :root STR :keywords ALIST :summary STR)."
  (when (and file-path (file-readable-p file-path))
    (with-temp-buffer
      (insert-file-contents file-path)
      (let ((org-inhibit-startup t))
        (org-mode)
        (let* ((ast (org-element-parse-buffer))
               ;; Extract #+KEY: VALUE keywords (e.g. #+TITLE:, #+EXCLUDES:)
               (keywords (org-element-map ast 'keyword
                           (lambda (kw)
                             (cons (upcase (org-element-property :key kw))
                                   (org-element-property :value kw)))))
               (root-dir (file-name-directory file-path))
               (title (or (cdr (assoc "TITLE" keywords))
                          (file-name-nondirectory
                           (directory-file-name root-dir))))
               ;; Locate '* Summary' headline if it exists
               (summary-node (org-element-map ast 'headline
                               (lambda (hl)
                                 (when (string-match-p
                                        "summary"
                                        (downcase (org-element-property :raw-value hl)))
                                   hl))
                               nil t))
               (summary (when summary-node
                          (buffer-substring-no-properties
                           (org-element-property :contents-begin summary-node)
                           (org-element-property :contents-end summary-node)))))
          (list :name title
                :root (abbreviate-file-name root-dir)
                :file file-path
                :keywords keywords
                :summary (and summary (string-trim summary))))))))

(defun bot-context--find-project-root (&optional dir)
  "Find project root containing `bot-context-project-file-name'.
Starts searching upward from DIR (or `default-directory')."
  (when-let* ((file (locate-dominating-file (or dir default-directory)
                                           bot-context-project-file-name)))
    (file-name-as-directory (expand-file-name file))))

(defun bot-context--project-info ()
  "Get project metadata.
Checks for `bot-context-project-file-name' first, falling back to
`project.el', then returning global defaults if outside any project."
  (let ((custom-root (bot-context--find-project-root)))
    (cond
     ;; 1. Root detected via bot-context-project.org
     (custom-root
      (let* ((proj-file (expand-file-name bot-context-project-file-name custom-root))
             (parsed (bot-context--parse-project-file proj-file)))
        (or parsed
            (list :name (file-name-nondirectory (directory-file-name custom-root))
                  :root (abbreviate-file-name custom-root)
                  :keywords nil
                  :summary nil))))
     ;; 2. Fallback to project.el
     ((when-let* ((proj (project-current nil)))
        (let ((root (if (fboundp 'project-root)
                        (project-root proj)
                      (with-no-warnings (car (project-roots proj))))))
          (list :name (if (fboundp 'project-name)
                          (project-name proj)
                        (file-name-nondirectory (directory-file-name root)))
                :root (abbreviate-file-name root)
                :keywords nil
                :summary nil))))
     ;; 3. Global default
     (t
      (list :name "global" :root "none" :keywords nil :summary nil)))))

(defun bot-context--expand-template (title proj-name proj-root &optional template)
  "Expand placeholders in TEMPLATE or default template."
  (let ((date (format-time-string "[%Y-%m-%d %a %H:%M]"))
        (res (or template bot-context-chat-library-entry-template)))
    (setq res (replace-regexp-in-string "%t" (or title "") res t t))
    (setq res (replace-regexp-in-string "%d" date res t t))
    (setq res (replace-regexp-in-string "%p" (or proj-name "global") res t t))
    (setq res (replace-regexp-in-string "%r" (or proj-root "none") res t t))
    (setq res (replace-regexp-in-string "%s" (or summary "") res t t))
    res))

(defun bot-context--resolve-chat-file (proj-name)
  "Determine target file path in `bot-context-chat-directory'."
  ;; TODO (LATER): Add logic to switch between `bot-context-chat-directory' (~/org/bots/chats/)
  ;; and project-local storage (`bot-context-project-default-directory`, e.g. <root>/docs/bots)
  ;; depending on user configuration.
  ;; TODO (LATER): Check project parsed :keywords for custom chat storage paths
  (let* ((dir (expand-file-name bot-context-chat-directory))
         (safe-proj (replace-regexp-in-string "[^a-zA-Z0-9_-]" "-" proj-name))
         (filename (format-time-string
                    (replace-regexp-in-string "%p" safe-proj bot-context-chatlog-filename-format))))
    (expand-file-name filename dir)))

;;;###autoload
(defun bot-context-new-buffer (&optional title)
  "Create a new Org buffer defaulting to save in `bot-context-chat-directory'.
Detects project context from `project.el' and applies `bot-context-template'."
  (interactive (list (when current-prefix-arg (read-string "Chat Title: "))))
  (let* ((proj-info (bot-context--project-info)) ;; missing declared vars
         (proj-name (plist-get proj-info :name))
         (proj-root (plist-get proj-info :root))
         (chat-title (or title (format "Chat - %s (%s)"
                                       proj-name
                                       (format-time-string "%Y-%m-%d %H:%M"))))
         (target-file (bot-context--resolve-chat-file proj-name))
         (dir (file-name-directory target-file))
         (content (bot-context--expand-template chat-title proj-name proj-root)) ;; missing args
         (buf (generate-new-buffer (format "*bot-chat:%s*" proj-name))))
    (unless (file-directory-p dir)
      (make-directory dir t))
    (with-current-buffer buf
      (org-mode)
      (set-visited-file-name target-file)
      (insert content)
      (goto-char (point-max))
      ;; TODO (LATER): Support `%?' cursor placement tag inside `bot-context-template'
      (set-buffer-modified-p t))
    (pop-to-buffer-same-window buf)
    buf))
;;; END AGY/GEMINI GENERATIONS



(defun bot-context--generate-file-path (proj-name)
  "Generate a unique target file path in `bot-context-chat-directory'.
PROJ-NAME is used to replace `%p' in `bot-context-filename-format'."
  (let* ((bot-chat-directory (expand-file-name bot-context-project-default-directory "~/devel/repos/relaylink-et-al/relaylink/"))
         (dir (expand-file-name bot-chat-directory)) ;; todo: local var based on globals, depends on if in project
         (safe-proj (replace-regexp-in-string "[^a-zA-Z0-9_-]" "-" proj-name))
         (filename (format-time-string
                    (replace-regexp-in-string "%p" safe-proj bot-context-chatlog-filename-format))))
    (expand-file-name filename dir)))


(defun bot-context--plist-nested-get (obj &rest path)
  "Safely traverse OBJ, a plist.
PATH can contain keywords (for plists) or integers (for vector indices).

Branching and Projection Directives:
  '(:items (0 2))   - Extract specific indices from a vector.
  '(:range (0 3))   - Extract indices from start to end from a vector.
  '(:key1 :key2)    - Project a plist, returning a new plist with only these keys.
                      Can include sub-paths for specific keys:
                      '(:key1 :key2 (:items (0 2)) :key3)

Returns nil if an expected key/index is missing or type constraints fail."
  (if (null path)
      obj
    (let ((key (car path))
          (rest (cdr path)))
      (cond
       ;; ;; non-list member :all situations ;;todo (LATER): switch this to something that can be extended and wont collide
       ;; ((and (equal :all key)
       ;;       (listp obj)) ;; get all properties of value at this key, and continue if children
       ;;  (dbg-to-block key "listp true: "))
       ;; ((and (equal :all key)
       ;;       (vectorp obj)) ;; get all items in vector and continue filtering with their children
       ;; (dbg-to-block key "vectorp true:"))

       ;; Case: Plist traversal (Single Keyword/Index)
       ((and (keywordp key) (listp obj))
        (apply #'bot-content--plist-nested-get (plist-get obj key) rest))
       ((and (integerp key) (vectorp obj))
        (if (and (>= key 0) (< key (length obj)))
            (apply #'bot-content--plist-nested-get (aref obj key) rest)
          nil))

       ;; case: project onto objects or range-select vector
       ;; should support :all after initial key ie '(:items :all) or (:keys :all)
       ((listp key)
        (let ((directive (car key))
              (args (cdr key)))
          (cond
           ((eq directive :all)
            (cond
             ((listp obj)
              ;; Map over all plist values, preserving the keys
              (let ((result nil)
                    (lst obj))
                (while lst
                  (let ((k (pop lst))
                        (v (pop lst)))
                    (push k result)
                    (push (apply #'bot-content--plist-nested-get v rest) result)))
                (nreverse result)))

             ((vectorp obj)
              ;; Map over all vector items
              (mapcar (lambda (val)
                        (apply #'bot-content--plist-nested-get val rest))
                      obj))
             (t nil)))

           ;; keys directive
           ((and (equal directive :keys)
                 (listp obj))
            ;; project every keyword after :keys onto obj, apply-recurse to children
            (let ((projection-list args)
                  (result nil))
              (while projection-list
                (let ((k (pop projection-list)))
                  (if (keywordp k)
                      (let ((sub-path nil))
                        ;; Greedily consume non-keywords as the specific sub-path for this key
                        (while (and projection-list
                                    (not (keywordp (car projection-list))))
                          (push (pop projection-list) sub-path))
                        (setq sub-path (nreverse sub-path))
                        
                        ;; Concatenate the specific sub-path with the global rest path
                        ;; This ensures trailing paths are broadcast across all projected values
                        (let* ((combined-path (append sub-path rest))
                               (val (apply #'bot-content--plist-nested-get (plist-get obj k) combined-path)))
                          (push k result)
                          (push val result)))
                    (error "Projection list elements must be keywords, found: %S" k))
                  ))
              (nreverse result)))

           ;; filter vector with :items, apply-recurse to children
           ((and (equal directive :items)
                 (vectorp obj))
            (mapcar (lambda (idx)
                      (if (and (integerp idx) (>= idx 0) (< idx (length obj)))
                          (apply #'bot-content--plist-nested-get (aref obj idx) rest)
                        nil))
                    args))            
            
           ;; slice vector with range, apply recurse to slice
           ((and (equal directive :range)
                 (vectorp obj))
            (let* ((start (max 0 (or (nth 0 args) 0)))
                   (end (min (length obj) (or (nth 1 args) 0))))
              (when (< start end)
                (mapcar (lambda (idx)
                          (apply #'bot-content--plist-nested-get (aref obj idx) rest))
                        (number-sequence start (1- end))))))
           ;; default
           (t nil))))
       
       ;; Case 4: General Type mismatch or invalid path element
       (t nil)))))

(defun bot-context--path-component-string< (path1 path2)
  "Lexicographically compare two paths PATH1 PATH2 component by component."
  (let ((parts1 (split-string path1 "/" t))
        (parts2 (split-string path2 "/" t)))
    (catch 'done
      (while (and parts1 parts2)
        (let ((p1 (car parts1))
              (p2 (car parts2)))
          (cond ((string< p1 p2) (throw 'done t))
                ((string< p2 p1) (throw 'done nil))
                (t (setq parts1 (cdr parts1)
                         parts2 (cdr parts2))))))
      ;; If all compared parts match, the shorter path is "less"
      (if parts2 t nil))))

(defun bot-context--git-tracked-files (root)
  "Return a list of files in ROOT tracked by git, or nil if not a git repo.
Includes untracked files that are not ignored by .gitignore."
  (let ((retfiles nil)
        (respect-gitignore t)
        (default-directory root))
    (setq retfiles (if (equal 0 (call-process "git" nil nil nil "rev-parse" "--is-inside-work-tree"))
                       (mapcar (lambda (file) (expand-file-name file root))
                               (split-string
                                (with-output-to-string
                                  (call-process "git" nil standard-output nil "ls-files" "--cached" "--others" "--exclude-standard" "--full-name"))
                                "\n" t))
                     nil))
    retfiles))

;; TODO:

;; - find a way to get all files, git tracked or not, that are not excluded by
;; git with gitignore or .git/info/exclude [debugging above], and a way to
;; propose a name to a repo and have it determine if it would be tracked or not.

;; - functions for rust projects:
;;   - rust-get-dependency-tree (cargo tree) (other languages probably have similar)
;;   - see: `cargo metadata|jq -r 'keys[]'`

(defun bot-context--rust-workspace-metadata (workspace-root)
  "Get info from cargo about WORKSPACE-ROOT."
  (let* ((root workspace-root)
         (default-directory workspace-root)
         (retfiles)
         (cargo-metadata))
    
    (if (equal 0 (call-process "cargo" nil nil nil "verify-project")) ;; check that we are in a cargo-dir
        (setq cargo-metadata
         (with-output-to-string
           (call-process "cargo" nil standard-output nil "metadata" "--no-deps" "--format-version=1")))
      nil)
    
    (json-parse-string cargo-metadata :false-object :false :null-object nil :object-type 'plist)))



(defun bot-context--rust-project-files (project-root ignore-gitignore-p)
  "Check if PROJECT-ROOT is rust project then get files from it.
IGNORE-GITIGNORE-P non-nil skips the git checks."
  ;; check dir for rust project (cargo locate-project, switch to directory if it is not root)
  ;; check for git repo root (set git-repo-dir and set remote-git-repo-p if not same as root)
  ;; check if dir is workspace/contains child crates
  (let* ((project-dir project-root)
         (default-directory project-root)
         (cargo-exit-code nil)
         (cargo-project-root-json (with-temp-buffer ;; do the parsing here, dont return the json
                               (setq cargo-exit-code (call-process "cargo" nil (current-buffer)  nil "locate-project"))
                               ;; (json-parse-buffer (current-buffer)))
                                  (buffer-string)))
         (cargo-workspace-list nil) ;; (workspace (props) ...PROJECT), where PROJECT is (project (props) FILES)
         (git-exit-code nil)
         (git-project-root (with-temp-buffer
                                  (setq git-exit-code (call-process "git" nil (current-buffer)  nil "rev-parse" "--show-toplevel"))
                                  (buffer-string)))
         (git-files-list nil)
         )
    (if (equal 0 cargo-exit-code)
        () ;; get rust files
      )
    (if (and (not ignore-gitignore-p) ;; swap the logic here to short-circuit if ignore otherwise do
             (equal 0 git-exit-code))
        () ;; get git files
      ;; check rust files against git files
      ;; - (git files should be sorted) remove all files from git list not in the rust-project-root-str
      ;; - check which is longer, if cargo list is longer then all from it that are not in gitignore, o.w. return rust list
      )
    
    (message "git root output (exit code: %s) : %s\n" git-exit-code git-project-root)
    (message "cargo root output (exit code: %s) : %s\n" cargo-exit-code cargo-project-root-json)))

(defun bot-context--get-fallback-files (root)
       "Fallback file discovery in ROOT."
       (let* ((all-files (mapcar (lambda (file)
                                   (if (file-directory-p file)
                                       (file-name-as-directory file)
                                     file))
                                 (directory-files-recursively root "" t))))
         all-files))

(defun bot-context--filter-file-list (files include-exts-rxs exclude-rxs)
  "Filter list of FILES based on regexes for extensions (INCLUDE-EXTS-RXS)
and excluding EXCLUDE-RXS."
  (let* ((filter-exts-rx (rx-to-string `(or (seq "/" eol) (seq (or ,@include-exts-rxs) eol))))
         (filter-exclude-rx (rx-to-string `(or ,@(mapcar (lambda (rx) `(regexp ,rx)) exclude-rxs)))))

    ;; (dbg-to-block filter-exts-rx)
    ;; (dbg-to-block filter-exclude-rx)

    (cl-remove-if-not
     (lambda (file)
       (and
        (string-match-p filter-exts-rx file)
        (not (string-match-p filter-exclude-rx file))))
     files)))

;;; Dynamic Blocks
;; tester: (org-dblock-write:src-tree '(:start-depth 3 :dir  "~/devel/repos/relaylink-et-al/relaylink/relaylink-rs/" :exclude-pattern ("/\\.git.*" "/target/")))
;;;###autoload
(defun org-dblock-write:src-tree (params)
  "Insert a directory tree :dir as Org headlines.

PARAMS include :start-depth :dir :exclude-patterns :exts.
 :start-depth is the header depth of top-level
- :dir is the directory tree to be searched
- :exts is list of regex str containing file extensions to include
- :exclude-patterns is list of patterns to exclude
Respects .gitignore if available."
  ;; (require 'find-lisp)
  (let* ((bot-context-default-excludes '(".git" "target/" "export/")) ;; todo: where to store these properly for per-project defaults?
         ;; need defaults
         (depth-param (or (plist-get params :start-depth) 1))
         (dir-param (plist-get params :dir))
         (exclude-rx-param (or (plist-get params :exclude-patterns) bot-context-default-excludes))
         ;; safe to leave empty
         (exts-param (plist-get params :exts))

         (root (file-name-as-directory
                (expand-file-name (if (symbolp dir-param) (car (eval dir-param)) dir-param))))
         (default-directory root)

         (in-git-root (if (string-empty-p (with-output-to-string
                                            (call-process "git" nil standard-output nil "rev-parse" "--show-prefix")))
                          t))

         ;; Delegate to Git; fallback to recursive search if nil
         (files-to-process (if in-git-root
                               (bot-context--git-tracked-files root)
                             (bot-context--get-fallback-files root)))

         (filtered-files (bot-context--filter-file-list files-to-process exts-param exclude-rx-param))

         (sorted-files (sort (copy-sequence filtered-files)
                             #'bot-context--path-component-string<)))
    (bot-context--insert-tree sorted-files root depth-param)))

;; inserters
(defun bot-context--insert-tree (files root depth)
  "Insert the Org tree structure for FILES relative to ROOT at DEPTH."
  (let ((last-parts nil)
        ;; (src-tree-depth (1+ depth))
        (root-stars (make-string (1+ depth) ?*))
        (root-name (file-name-nondirectory (directory-file-name root))))

    (insert (format "%s Begin src-tree\n" (make-string depth ?*)))
    (insert (format "%s Project Root: %s/\n" root-stars root-name))
    
    (dolist (file files)
      (let* ((rel-path (file-relative-name file root))
             (current-parts (split-string rel-path "/" t))
             (current-len (length current-parts))
             (shared-prefix-p t)
             (file-src-lang (assoc-default file auto-mode-alist 'string-match)))
        (dotimes (idx current-len)
          (let ((part (nth idx current-parts))
                (previous-part (nth idx last-parts)))

            (setq shared-prefix-p (and shared-prefix-p (equal part previous-part)))

            (unless shared-prefix-p
              (let* ((current-depth  (+ 2 depth idx))
                     (stars (make-string current-depth ?*))
                     (is-dir (or (< idx (1- current-len))
                                 (file-directory-p file)))
                     (file-prefix (if (and (not is-dir) file-src-lang (symbolp file-src-lang))
                                      (format "File (type: \%s):" file-src-lang)
                                    "File:"))
                     (prefix (if is-dir "Dir: " file-prefix)))
                (if is-dir (bot-context--insert-dir-heading rel-path current-depth)
                  (bot-context--insert-src-heading rel-path current-depth prefix)
                  (bot-context--insert-src-file file root (1+ current-depth) file-src-lang)) ;; "A source File." "This is just a test."
                ))))
        (setq last-parts current-parts)))
    (insert (format "%s End src-tree" (make-string depth ?*)))))


(defun bot-context--insert-dir-heading (rel-path depth &optional properties)
  (let* ((stars (make-string depth ?*)))
    (insert (format "%s %s\n" stars rel-path))))

(defun bot-context--insert-src-heading (rel-path depth &optional file-src-lang prefix properties)
  (let* ((stars (make-string depth ?*))
         (prefix-str (if (and (stringp prefix)
                              (not (string-blank-p prefix)))
                         (concat prefix " ")
                       "")))
    (insert (format "%s %s%s\n" stars prefix-str rel-path))))

(defun bot-context--insert-src-file (file root depth &optional file-src-lang summary-str notes-str)
  (let* ((rel-path (file-relative-name file))
         (stars (make-string depth ?*))
         (summary-section (if (and (stringp summary-str)
                                   (not (string-blank-p summary-str)))
                              (format "%s Summary:\n%s\n" stars summary-str)
                            ""))
         (notes-section (if (and (stringp notes-str)
                                 (not (string-blank-p notes-str)))
                            (format "%s Notes:\n%s\n" stars summary-str)
                          ""))
         (src-lines (bot-context--get-src-lines file))
         (formatted-src-str (bot-context--formatted-org-source-file src-lines file-src-lang)))

    ;;(insert (format "Summary Blank?: %s (%s)\n" (string-blank-p summary-section) summary-section))
    (if (string-blank-p summary-section) nil
      (insert (format "%s" summary-section)))
    
    (insert (format "%s" formatted-src-str))

    ;;(insert (format "Notes Blank?: %s (%s)\n" (string-blank-p notes-section) notes-section))
    (if (string-blank-p notes-section) nil
      (insert (format "%s" notes-section)))))

(defun bot-context--formatted-org-source-file (file-lines &optional file-src-lang)
  "FILE-LINES list of lines from a source file,
SRC-LANGUAGE is the language (mode)."
  (let* ((file-src-lang-p (if (and file-src-lang (symbolp file-src-lang))
                              t))
         (block-type (if (not file-src-lang-p)
                         "EXAMPLE"
                       "SRC"))
         (block-start (format "#+BEGIN_%s" block-type))
         (block-end (format "#+END_%s" block-type)))
    ;;(insert (format "src-language %s (%s)\n" src-language file-src-lang-p))
    (with-temp-buffer
      (insert (format "%s %s" block-start (if file-src-lang-p
                                              file-src-lang
                                            "")))
      (dolist (line file-lines)
        (insert (format "\n%s" line)))
      (insert (format "%s\n" block-end))
      (buffer-string))
    ))

(defun bot-context--get-src-lines (file)
  "Fetches lines from FILE."
  (unless (file-readable-p file)
    (error "bot-context: File not readable or does not exist: %s" file))

  (with-temp-buffer
    ;; Use standard insert-file-contents to respect file encoding (e.g., UTF-8)
    (insert-file-contents file)
    ;; Extract raw string, discarding irrelevant Emacs text properties
    (split-string (buffer-string) "\n")))

;;; AST


;; (project-workspace
;;   [(project1
;;     [...files-tree])
;;    (project2
;;     [...files-tree])
;;    <...N projects>
;; =>
;;
;; if tagged export-to-prompt-md then a reference to the file will be
;; made in summary.md which contains the readme and workspace/project
;; structure info, as well as the workspace-level notes/prompts.
;;
;; (headline (:title workspace: <dir>)
;;   (paragraph (...)) ;; optional
;;   (headline (:title README, ...] ...)
;;     (example-block (...) ...contents))
;;   [... (headline (:title projectN :tags [export-to-prompt-md, ...] ...)
;;     (paragraph (...)) ;;optional
;;     [...(headline (:title fileN ...)
;;       (paragraph (...)) ;;optional
;;       (src-block (...) ...contents))])]
;;   (headline (:title Conclusion ...) ;; optional
;;     (paragraph (:value "blahblah" ...))
;;     (headline prompts (...)) [...elements]) ;; list items/definition list items/blocks)
;; (defun bot-context--ast-project-layout )

(defun bot-context--ast-group-paths (paths)
  "Group a list of path component lists PATHS by their first element.
Returns an alist of the form: ((head . (tail1 tail2 ...)) ...)"
  (let (alist)
    (message "paths: %s\n" paths)
    (dolist (path paths)
      (when path
        (let* ((head (car path))
               (tail (cdr path))
               (entry (assoc head alist)))
          (if entry
              (push tail (cdr entry))
            (push (cons head (list tail)) alist)))))
    (message "alist: %s\n" alist)
    (mapcar (lambda (group) (cons (car group) (nreverse (cdr group))))
            (nreverse alist))))

(defun bot-context--build-ast-level (grouped-paths depth root-dir accum-path)
  "Recursively construct an AST of org-element headlines for GROUPED-PATHS."
  (mapcar
   (lambda (group)
     (let* ((node-name (car group))
            (tails (cdr group))
            (current-rel-path (if (string-empty-p accum-path)
                                  node-name
                                (concat accum-path "/" node-name)))
            ;; node is a file if it has exactly one empty tail
            (is-file (and (= (length tails) 1) (null (car tails)))))
       (if is-file
           ;; construct leaf node (file)
           ;; file node construction call here

           ;; (not file-p) == dir-p
           ;; dir node (headline etc) here (maybe link to README if exists?)
           )
       ))
   grouped-paths))


;; TODO: need some level management stuff for these
(defun bot-context--org-element-create-headline (title &optional level properties &rest contents)
  "Create a new headline LINE with PROPERTIES and CONTENTS.

CONTENTS is a list of org elements or strings to be inserted as child
elements.

PROPERTIES is a plist of element properties."
  (apply #'org-element-create
         'headline
         (append (list :title title :level level) properties)
         contents))

(defun bot-context--create-workspace-header (workspace-dir)
  )


;; TODO split this into "file reader" and "create-src-block" defuns
;; TODO reuse the major mode finder code from above, create function for that too
(defun bot-context--ast-create-src-block-from-file (file-path)
  "Read FILE-PATH and return an org-element src-block AST node.
Infers the language from the file extension."
  (unless (file-readable-p file-path)
    (error "Cannot read file: %s" file-path))
  (let* ((ext (file-name-extension file-path))
         ;; A basic mapping. Expand this or extract to a defcustom.
         (lang (or (cdr (assoc ext '(("rs"   . "rust")
                                     ("el"   . "emacs-lisp")
                                     ("toml" . "toml")
                                     ("md"   . "markdown")
                                     ("c"    . "c")
                                     ("cpp"  . "cpp")
                                     ("py"   . "python"))))
                   ext
                   "text"))
         (contents (with-temp-buffer
                     (insert-file-contents file-path)
                     (buffer-string))))
    ;; org-element src-blocks require a trailing newline in their :value
    ;; to format correctly upon export. Ensure it exists.
    (unless (string-suffix-p "\n" contents)
      (setq contents (concat contents "\n")))

    ;; this is really the insight here, not the rest of this defun
    `(src-block (:language ,lang :value ,contents))))


;; 159

;; Each Org syntax node can be represented as a string or list.
;;
;; The main node representation follows the pattern
;; (TYPE PROPERTIES CONTENTS), where
;;   TYPE is a symbol describing the node type.
;;   PROPERTIES is the property list attached to it.
;;   CONTENTS is a list of child syntax nodes contained within the
;;            current node, when applicable.
;;         
  
;; dir node constructor
;; (let* ((title (format "Dir: %s/" current-rel-path))
;;        (children (bot-context--build-ast-level
;;                   (bot-context--ast-group-paths (delq nil tails))
;;                   (1+ depth) root-dir current-rel-path)))
;;   (apply #'org-element-create 'headline `(:level ,depth :title ,title) children))

;; file node constructor
;; (let* ((file-path (expand-file-name current-rel-path root-dir))
;;        (file-src-lang (assoc-default file-path auto-mode-alist 'string-match))
;;        (lang-str (if (symbolp file-src-lang) (symbol-name file-src-lang) "text"))
;;        (title (format "File: %s" current-rel-path))
;;        (src-lines (bot-context--get-src-lines file-path))
;;        ;; AST src-block :value MUST end with a newline
;;        (src-val (concat (string-join src-lines "\n") "\n"))
;;        (src-block (org-element-create 'src-block
;;                                       `(:language ,lang-str :value ,src-val)))
;;        (section (org-element-create 'section nil src-block)))
;;   (org-element-create `headline `(:level ,depth :title ,title) section))

;; (defun bot-context--ast-inject-file-metadata (headline file-path)
;;   "Inject a property drawer into a file's HEADLINE node."
;;   (let ((size-bytes (file-attribute-size (file-attributes file-path)))
;;         (insert (format "Assume you have a function to grab the latest git commit hash: %s"
;;                         "(last-commit (bot-context--git-latest-commit file-path)))"))
;;     (org-element-put-property headline :PROPERTIES
;;                               `(("FILE_SIZE" . ,(number-to-string size-bytes))
;;                                 ("LAST_COMMIT" . ,last-commit))))
;;   headline))



;;; Custom Exporter
(defun bot-context--headline-translator (headline contents info)
  "Translate an org HEADLINE to LLM-optimized markdown if tagged.
Otherwise, fallback to the standard markdown headline translator.
CONTENTS holds the parsed child elements. INFO is a plist holding export options."
  (let ((tags (org-element-property :tags headline)))
    (if (member bot-context-llm-tag tags)
        ;; Custom translation logic for LLM ingestion
        (concat "<!-- LLM Context Block: " (org-element-property :raw-value headline) " -->\n"
                contents
                "<!-- End LLM Context Block -->\n")
      ;; Fallback to standard markdown translation
      (org-md-headline headline contents info))))

;; Define the new export backend derived from standard markdown.
;; We specifically override the `headline` element translator.
(org-export-define-derived-backend 'repo-context-md 'md
  :menu-entry
  '(?L "Export for LLM Context (Markdown)"
       ((?l "To temporary buffer"
            (lambda (a s v b) (bot-context-export-as-markdown a s v)))
        (?L "To file"
            (lambda (a s v b) (bot-context-export-to-markdown a s v)))))
  :translate-alist '((headline . bot-context--headline-translator)))


;;; Interactive Export Functions
;;;###autoload
(defun bot-context--export-as-markdown (&optional async subtreep visible-only)
  "Export current buffer to an LLM-optimized Markdown buffer.
If narrowing is active in the current buffer, only export its narrowed part.
If a region is active, export that region.
ASYNC, SUBTREEP, and VISIBLE-ONLY are standard org-export parameters."
  (interactive)
  (org-export-to-buffer 'repo-context-md "*Org LLM Repo Context Export*"
    async subtreep visible-only nil nil (lambda () (text-mode))))

;;;###autoload
(defun bot-context--export-to-markdown (&optional async subtreep visible-only)
  "Export current buffer to an LLM-optimized Markdown file.
ASYNC, SUBTREEP, and VISIBLE-ONLY are standard org-export parameters."
  (interactive)
  (let ((outfile (org-export-output-file-name ".llm.md" subtreep)))
    (org-export-to-file 'repo-context-md outfile
      async subtreep visible-only)))

(provide 'bot-context)
;;; bot-context.el ends here
;; Local Variables:
;; mode: elisp
;; End:
