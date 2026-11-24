# Goal

I want to figure out the best way to write a nice integration between
antigravity CLI's external editor invocation and emacs, as the first
feature of an emacs package providing integrations with agy and other AI
tools.

We'll be working in elisp mostly to write the emacs package, with shell
script wrapper between antigravity's editor call and the
emacs/emacsclient invocation.

The core artifact you emit here should be a literate org-mode file (or
library of them if more modularization is needed) that tangle to the
package .el file and script. You will write documentation into the core
.org file and do development in the files that org tangles to, relying
on `org-babel-detangle`.

We will call the new emacs package `my-ai-integrations`.

## Goal

The Ctrl+g command should open a new emacs terminal frame, replacing the
agy cli frame while editing.

The opened buffer should have org-mode and a mode defined in
my-ai-integrations enabled (along with any default or hooked modes
associated with them of course).

The opened buffer should contain the last message from the agent in one
org subheading, and a sibling subheading "Input" with the cursor
positioned there.

`my-ai-interactions` should provide a command to write the input
subheading to the temporary file and close the frame (like C-c C-c in
magit when used as the git editor does, but C-c C-c already has a lot of
uses in org-mode we dont want to interfere with).

## Background

Right now I am using `emacsclient -c -nw` to open a new emacs frame
(replacing agy in the terminal during editing) in my existing emacs
server.

### emacsclient help

Relevant flags and parameters for emacsclient

    Usage: emacsclient [OPTIONS] FILE...
    Every FILE can be either just a FILENAME or [+LINE[:COLUMN]] FILENAME.

    -nw, -t, --tty, --no-window-system
                Open a new Emacs frame on the current terminal
    -c, --create-frame      Create a new frame instead of trying to
                use the current Emacs frame
    -F ALIST, --frame-parameters=ALIST
                Set the parameters of a new frame
    -e, --eval          Evaluate the FILE arguments as Elisp expressions

See
<https://www.gnu.org/software/emacs/manual/html_node/elisp/Frame-Parameters.html>
for frame parameters, which im sure could be useful.

### agy cli behavior notes

The antigravity CLI calls a configured editor command or
\$VISUAL/\$EDITOR, with arguments, on a temporary .txt file.

Currently the agy cli includes only the current input text in the
temporary file.

We'll need to grab the latest assistant message from the session
transcript and prepends it to the temporary file before launching
emacsclient.

You know better than I how the transcript works, and I suppose the
wrapper script could use jq or python to grab that last message.

Also, we should consider integrating with custom agy hooks and/or the
statusLine script (which receives transcript<sub>path</sub> in its JSON
payload) to cache the last message.
