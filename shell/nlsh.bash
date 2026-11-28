# nlsh - natural language as a layer of the shell, level 1 (bash integration)
# Sourced from ~/.bashrc:
#   package (.deb):     . /usr/share/nlsh/shell/nlsh.bash        (added by nlsh setup)
#   per-user install:   . ~/.local/share/nlsh/shell/nlsh.bash    (added by install.sh)
#
# How it works (user-facing text comes from the helper's message catalogue, through
# `nlsh shell-env`, in the user's UI language):
#  * command_not_found_handle (runs in a forked child) sends multi-word input to
#    the helper, which writes the suggested command into a per-shell pending file.
#  * A PROMPT_COMMAND hook in the parent shell finds that file and puts the command
#    into the real readline buffer of the next prompt (no TIOCSTI):
#      - it checks that the terminal answers a Device Status Report query
#        (ESC[5n -> ESC[0n; `read -s` keeps the answer off the screen),
#      - it prefixes PS1 with an invisible ESC[5n for this one prompt; readline
#        prints it after it has put the terminal in raw mode, the terminal's
#        ESC[0n answer arrives as input, and a bind -x on that sequence sets
#        READLINE_LINE. Enter then runs it as an ordinary command line ($?,
#        completion, history, local/declare all behave as typed).
#    Terminals that do not answer (or NLSH_PREFILL=read) get the old offer:
#    `read -e -i` behind the user's own prompt, then history -s + eval.
#  * A bind -x hotkey (default Alt+Enter) rewrites the current readline line in
#    place; it works for lines bash cannot parse (apostrophes in Turkish).
#  * Suggested commands get their stderr tee'd to a file so a failure can be
#    explained (on the readline path a one-shot DEBUG trap arms the tee when the
#    line starts); `why` (alias `neden`) explains the last command that returned a
#    non-zero exit status.
#  * `nlsh <request>` / `ai <request>` (explicit calls) first ask the desktop action
#    selector (auto_action); a bare sentence and the hotkey only ever suggest a command.
# shellcheck shell=bash

[[ $- == *i* ]] || return 0
[[ -n ${BASH_VERSION-} ]] || return 0

# --- locations ----------------------------------------------------------------
__nlsh_src=${BASH_SOURCE[0]}
[[ $__nlsh_src == */* ]] || __nlsh_src=./$__nlsh_src
__nlsh_src=${__nlsh_src%/*}
[[ $__nlsh_src == /* ]] || __nlsh_src=$PWD/$__nlsh_src
__nlsh_helper=${NLSH_HELPER:-$__nlsh_src/../bin/nlsh}
unset __nlsh_src

# --- settings and messages (config files / NLSH_* env, via `nlsh shell-env`) ------
__nlsh_cfg_hotkey='\e\C-m'
__nlsh_cfg_auto_explain=1
__nlsh_cfg_failure_hint=1
__nlsh_cfg_prefill=auto           # prefill = auto | read; NLSH_PREFILL overrides it at use time
if ! __nlsh_env=$("$__nlsh_helper" shell-env 2>/dev/null) || [[ $__nlsh_env != *__nlsh_m_hint=* ]]; then
    # Without the helper nothing would work; this one line cannot come from its catalogue.
    case ${LC_ALL:-${LC_MESSAGES:-${LANG-}}} in
        tr*) printf 'nlsh: yardımcı program çalışmadı (%s); kabuk entegrasyonu yüklenmedi.\n' "$__nlsh_helper" >&2 ;;
        *) printf 'nlsh: the helper did not run (%s); shell integration not loaded.\n' "$__nlsh_helper" >&2 ;;
    esac
    unset __nlsh_env
    return 0
fi
eval "$__nlsh_env"
unset __nlsh_env

# One message line: __nlsh_say FORMAT [ARG...] (dim on a terminal).
__nlsh_say() {
    local __nlsh_fmt=$1 __nlsh_msg
    shift
    # shellcheck disable=SC2059
    printf -v __nlsh_msg -- "$__nlsh_fmt" "$@"
    if [[ -t 2 && -z ${NO_COLOR-} ]]; then
        printf '\e[2mnlsh: %s\e[0m\n' "$__nlsh_msg" >&2
    else
        printf 'nlsh: %s\n' "$__nlsh_msg" >&2
    fi
}

if (( BASH_VERSINFO[0] < 4 || (BASH_VERSINFO[0] == 4 && BASH_VERSINFO[1] < 4) )); then
    __nlsh_say "$__nlsh_m_bash_old" "$BASH_VERSION"
    return 0
fi

if [[ -n ${XDG_RUNTIME_DIR-} && -d $XDG_RUNTIME_DIR && -w $XDG_RUNTIME_DIR ]]; then
    __nlsh_rundir=${XDG_RUNTIME_DIR%/}/nlsh
else
    __nlsh_rundir=${TMPDIR:-/tmp}/nlsh-$UID
fi
[[ -d $__nlsh_rundir ]] || command mkdir -p -m 700 -- "$__nlsh_rundir" 2>/dev/null
if [[ ! -d $__nlsh_rundir || -L $__nlsh_rundir || ! -O $__nlsh_rundir ]]; then
    __nlsh_say "$__nlsh_m_rundir" "$__nlsh_rundir"
    return 0
fi
__nlsh_pending=$__nlsh_rundir/pending.$$
__nlsh_errfile=$__nlsh_rundir/stderr.$$
__nlsh_failfile=$__nlsh_rundir/failed.$$
__nlsh_trapfile=$__nlsh_rundir/trap.$$
command rm -f -- "$__nlsh_pending" "$__nlsh_failfile" 2>/dev/null
# (re-sourced from a suggested command whose stderr is being tee'd: keep that file)
[[ -n ${__nlsh_cap_saved-} ]] || command rm -f -- "$__nlsh_errfile" 2>/dev/null

# --- state ----------------------------------------------------------------------
# Values that may be live while this file is re-sourced (e.g. by a suggested
# `source ~/.bashrc`) are kept, not reset.
__nlsh_seq=${__nlsh_seq:-0}       # incremented by PS0 each time a typed command starts
__nlsh_seen=${__nlsh_seen:-0}
__nlsh_status=0
__nlsh_fail_cmd= __nlsh_fail_status= __nlsh_fail_errfile=
[[ ${__nlsh_tee_fds@a} == *a* ]] || __nlsh_tee_fds=()
[[ ${__nlsh_tee_pids@a} == *a* ]] || __nlsh_tee_pids=()
NLSH_STATUS=${NLSH_STATUS:-0}     # exit status of the last command run via nlsh
__nlsh_dsr_ok=-1                  # terminal answers ESC[5n: -1 not known yet, 1 yes, 0 no
__nlsh_dsr_timeout=${__nlsh_dsr_timeout:-0.5}
__nlsh_inject=${__nlsh_inject-}   # suggestion waiting for the terminal's answer
__nlsh_inject_tries=${__nlsh_inject_tries:-0}
__nlsh_ps1_orig=${__nlsh_ps1_orig-} __nlsh_ps1_armed=${__nlsh_ps1_armed-} __nlsh_ps1_lost=${__nlsh_ps1_lost:-0}
__nlsh_cap_state=${__nlsh_cap_state-}   # '' | armed | ran | missed (see __nlsh_cap_arm)
__nlsh_cap_seq=${__nlsh_cap_seq:-0} __nlsh_cap_line=${__nlsh_cap_line-}
__nlsh_cap_saved=${__nlsh_cap_saved-}   # fd holding the real stderr while it is tee'd
__nlsh_cap_fd=${__nlsh_cap_fd-} __nlsh_cap_pid=${__nlsh_cap_pid-}   # tee waiting for the line
__nlsh_dbg_saved=${__nlsh_dbg_saved-}   # the user's own DEBUG trap (trap -p form)

# A pipe opened read-write never delivers data or EOF: `read -t` on it is a fork-free sleep.
if [[ -z ${__nlsh_sleep_fd-} ]]; then
    exec {__nlsh_sleep_fd}<> <(:)
fi

__nlsh_sleep() { local __nlsh_d; read -r -t "$1" -u "$__nlsh_sleep_fd" __nlsh_d 2>/dev/null; return 0; }


# --- keep Ubuntu's own handler ------------------------------------------------
if declare -F command_not_found_handle >/dev/null; then
    __nlsh_def=$(declare -f command_not_found_handle)
    if [[ $__nlsh_def != *__nlsh_* ]]; then
        eval "__nlsh_orig_cnf${__nlsh_def#command_not_found_handle}"
    fi
    unset __nlsh_def
fi

__nlsh_fallback_cnf() {
    if declare -F __nlsh_orig_cnf >/dev/null; then
        __nlsh_orig_cnf "$@"
        return $?
    fi
    # shellcheck disable=SC2059
    printf "bash: $__nlsh_m_not_found\\n" "$1" >&2
    return 127
}

# Sets `text` (caller's local) to the line as typed, before expansion (keeps *, ?,
# ~ and $), if the current line is in history and is a plain sentence whose first
# word is $1. HISTCMD equals the value saved at the previous prompt exactly when
# the current line was added to history (not with ignorespace/ignoredups/+o history).
__nlsh_raw_line() {
    local h first
    (( HISTCMD > 0 && HISTCMD == ${__nlsh_histcmd:--1} )) || return 1
    h=$(HISTTIMEFORMAT= history 1 2>/dev/null)
    [[ $h =~ ^[[:space:]]*[0-9]+\*?[[:space:]]+(.*)$ ]] || return 1
    h=${BASH_REMATCH[1]}
    [[ $h == *[\|\;\&\<\>\(\)\`]* ]] && return 1   # pipelines, lists, redirections
    first=${h%%[[:space:]]*}
    if [[ -n ${1-} && $first != "$1" && $first != *[\*\?\[~\$\\\"\']* ]]; then
        return 1
    fi
    text=$h
}

# Runs in a forked child of the interactive shell: it can only talk to the parent
# through the pending file.
command_not_found_handle() {
    # Single words (typos such as `sl`), `cmd -x ...`, calls from functions/scripts
    # and NLSH_DISABLE go to the original handler.
    if [[ -n ${NLSH_DISABLE-} ]] || (( $# < 2 )) || [[ $2 == -* ]] || (( ${#FUNCNAME[@]} > 1 )); then
        __nlsh_fallback_cnf "$@"
        return $?
    fi
    local text
    __nlsh_raw_line "$1" || text=$*
    "$__nlsh_helper" suggest --pending "$__nlsh_pending" -- "$text"
    case $? in
        0) return 0 ;;
        130) return 130 ;;
        *) return 127 ;;
    esac
}

# --- prompt hooks -------------------------------------------------------------
# First PROMPT_COMMAND entry: runs right after the command line, before any user hook.
__nlsh_status_save() {
    __nlsh_status=$?
    [[ -n $__nlsh_cap_saved$__nlsh_cap_fd ]] && __nlsh_cap_end
    __nlsh_ps1_restore
    return "$__nlsh_status"
}

__nlsh_cleanup_tee() {
    local fd
    for fd in "${__nlsh_tee_fds[@]}"; do
        exec {fd}>&-
    done
    __nlsh_tee_fds=()
    __nlsh_wait_gone "${__nlsh_tee_pids[@]}"
    __nlsh_tee_pids=()
}

# Wait (at most ~1 s each) for tee to flush; a command that left a daemon holding
# stderr must not hang the shell.
__nlsh_wait_gone() {
    local pid i
    for pid; do
        for (( i = 0; i < 40; i++ )); do
            kill -0 "$pid" 2>/dev/null || break
            __nlsh_sleep 0.025
        done
    done
}

# Commands that are interactive or leave background processes keep a real
# terminal on stderr (no tee).
__nlsh_should_tee() {
    local line=$1 w
    [[ $line =~ (^|[^&>|])\&([^&>]|$) ]] && return 1
    w=${line#"${line%%[![:space:]]*}"}
    w=${w%%[[:space:]]*}
    if [[ $w == sudo || $w == doas ]]; then
        w=${line#*"$w"}
        w=${w#"${w%%[![:space:]]*}"}
        w=${w%%[[:space:]]*}
    fi
    case ${w##*/} in
        vi|vim|nvim|nano|emacs|micro|less|more|most|man|top|htop|btop|atop|watch|ssh|mosh|\
        tmux|screen|su|sudoedit|mc|nnn|ranger|fzf|python|python3|ipython|bash|sh|zsh|fish|\
        node|irb|psql|mysql|sqlite3|gdb|ftp|sftp|telnet|nc|journalctl|git|exec)
            return 1 ;;
    esac
    return 0
}

__nlsh_run() {
    __nlsh_last_cmd=$1
    local __nlsh_rc __nlsh_fd
    : >| "$__nlsh_errfile" 2>/dev/null
    if __nlsh_should_tee "$1"; then
        exec {__nlsh_fd}> >(exec tee -i -- "$__nlsh_errfile" >&2)
        __nlsh_tee_fds+=("$__nlsh_fd")
        __nlsh_tee_pids+=("$!")
        eval -- "$1" 2>&"$__nlsh_fd"
        __nlsh_rc=$?
        __nlsh_cleanup_tee
    else
        eval -- "$1"
        __nlsh_rc=$?
    fi
    __nlsh_finish "$1" "$__nlsh_rc"
}

# After a suggested command ran (either path): $NLSH_STATUS, auto-explain or hint.
__nlsh_finish() {
    local cmd=$1 rc=$2
    NLSH_STATUS=$rc
    case $rc in
        0|130|141|148) return 0 ;;
    esac
    __nlsh_fail_cmd=$cmd
    __nlsh_fail_status=$rc
    __nlsh_fail_errfile=
    if [[ -s $__nlsh_errfile ]]; then
        command mv -f -- "$__nlsh_errfile" "$__nlsh_failfile" 2>/dev/null && __nlsh_fail_errfile=$__nlsh_failfile
    fi
    if [[ -n $__nlsh_fail_errfile ]] && (( __nlsh_cfg_auto_explain )); then
        "$__nlsh_helper" explain --cmd "$cmd" --status "$rc" --stderr-file "$__nlsh_fail_errfile"
    elif (( __nlsh_cfg_failure_hint )); then
        __nlsh_say "$__nlsh_m_hint" "$rc" "$__nlsh_why_cmd"
    fi
    return 0
}

# Fallback offer (terminal does not answer ESC[5n, or NLSH_PREFILL=read).
__nlsh_offer() {
    local __nlsh_line= __nlsh_prompt __nlsh_rs
    __nlsh_prompt=${PS1@P}
    IFS= read -r -e -i "$1" -p "$__nlsh_prompt" __nlsh_line
    __nlsh_rs=$?
    if (( __nlsh_rs != 0 )); then
        (( __nlsh_rs == 1 )) && printf '\n'   # Ctrl-D; Ctrl-C prints its own newline
        return 0
    fi
    [[ $__nlsh_line == *[![:space:]]* ]] || return 0
    history -s -- "$__nlsh_line"
    __nlsh_run "$__nlsh_line"
}

# --- readline path: the terminal's ESC[0n answer puts the command in the buffer ---
# ESC[0n is bound in every keymap: to the injector while a suggestion waits for it,
# otherwise to an empty macro, so a late or repeated answer is swallowed silently
# (also inside `read -e`). A bind -x always redraws the prompt, and this prompt
# still carries ESC[5n, so the injector must switch back to the macro first or
# each answer would ask for the next one.
__nlsh_bind_reply() {
    local m
    for m in emacs vi-insert vi-command; do
        if [[ $1 == inject ]]; then
            # `trap -p` must run here: inside a function the DEBUG trap is hidden.
            bind -m "$m" -x '"\e[0n": trap -p DEBUG 2>/dev/null >| "$__nlsh_trapfile"; __nlsh_inject_key'
        else
            bind -m "$m" '"\e[0n": ""'
        fi
    done 2>/dev/null
}

# Does the terminal answer a status report now? read -p writes the query after
# switching echo off, so the answer never shows; keys typed since the helper
# flushed the input are dropped with it (as keys typed while the model thought).
__nlsh_dsr_probe() {
    local r i re=$'\e\\[[0-9]*$'
    IFS= read -r -s -d n -t "$__nlsh_dsr_timeout" -p $'\e[5n' r || return 1
    for (( i = 0; i < 32; i++ )); do
        [[ $r =~ $re ]] && return 0
        IFS= read -r -s -d n -t "$__nlsh_dsr_timeout" r || return 1
    done
    return 1
}

__nlsh_use_dsr() {
    [[ ${NLSH_PREFILL:-$__nlsh_cfg_prefill} == read ]] && return 1
    (( __nlsh_dsr_ok != 0 )) || return 1
    [[ -t 0 && -t 2 && ${TERM-} != dumb && ${PS1@a} != *r* ]] || return 1
    [[ :$SHELLOPTS: == *:emacs:* || :$SHELLOPTS: == *:vi:* ]] || return 1
    if __nlsh_dsr_probe; then
        __nlsh_dsr_ok=1
        return 0
    fi
    __nlsh_dsr_ok=0
    return 1
}

__nlsh_arm_inject() {
    __nlsh_inject=$1
    __nlsh_bind_reply inject
    __nlsh_ps1_orig=${PS1-}
    PS1='\[\e[5n\]'${PS1-}
    __nlsh_ps1_armed=$PS1
}

__nlsh_ps1_restore() {
    [[ -n $__nlsh_ps1_armed ]] || return 0
    if [[ ${PS1-} == "$__nlsh_ps1_armed" ]]; then
        PS1=$__nlsh_ps1_orig
    else
        __nlsh_ps1_lost=1   # a later hook replaced PS1: the query was never sent
    fi
    __nlsh_ps1_armed= __nlsh_ps1_orig=
}

# bind -x on ESC[0n
__nlsh_inject_key() {
    __nlsh_bind_reply swallow
    __nlsh_ps1_restore
    [[ -n $__nlsh_inject ]] || return 0
    READLINE_LINE=$__nlsh_inject
    READLINE_POINT=${#READLINE_LINE}
    __nlsh_inject= __nlsh_inject_tries=0
    __nlsh_cap_arm "$READLINE_LINE"   # last: it sets a DEBUG trap
}

# stderr capture for the line the user runs from this prompt. A one-shot DEBUG
# trap fires before its first simple command (PS0 has already counted the line),
# points the shell's stderr at a tee and removes itself; __nlsh_status_save
# undoes the redirect. The tee is started here, not in the trap: the trap may run
# while bash holds a pipeline's pipe open, and a process forked then would keep
# that pipe alive (`ls | head` would never end). An existing DEBUG trap keeps
# running (chained after ours) and is put back exactly. States: armed -> ran
# (trap fired for the line) or missed (the prompt came back first: cancelled, or
# nothing in the line ran in this shell, e.g. `( ... )`).
__nlsh_cap_arm() {
    shopt -q promptvars && [[ ${PS0-} == *__nlsh_seq* ]] || return 0
    local saved= body=
    local -a w=()
    [[ -s $__nlsh_trapfile ]] && IFS= read -r -d '' saved < "$__nlsh_trapfile"
    saved=${saved%$'\n'}
    [[ $saved == *__nlsh_debug* ]] && saved=$__nlsh_dbg_saved   # ours, still armed
    if [[ -n $saved ]]; then
        eval "w=(${saved#trap })" 2>/dev/null   # trap -- 'body' DEBUG
        body=${w[1]-}
    fi
    __nlsh_dbg_saved=$saved
    __nlsh_cap_line=$1 __nlsh_cap_seq=$(( __nlsh_seq + 1 )) __nlsh_cap_state=armed
    : >| "$__nlsh_errfile" 2>/dev/null
    if [[ -z $__nlsh_cap_fd ]] && exec {__nlsh_cap_fd}> >(exec tee -i -- "$__nlsh_errfile" >&2); then
        __nlsh_cap_pid=$!
    fi
    if [[ -n $body ]]; then
        trap -- '__nlsh_debug "$?" "$_"'$'\n'"$body" DEBUG   # $? and $_ reach their trap unchanged
    else
        trap -- '__nlsh_debug 0 "$_"' DEBUG
    fi
}

# Traced (declare -ft) so that it sees and changes the real DEBUG trap: a normal
# function would get it hidden on entry and put back on return.
__nlsh_debug() {
    if [[ $BASH_COMMAND == __nlsh_status_save* ]] || (( __nlsh_seq > __nlsh_cap_seq )); then
        [[ $__nlsh_cap_state == armed ]] && __nlsh_cap_state=missed
    elif (( __nlsh_seq == __nlsh_cap_seq && BASH_SUBSHELL == 0 )) && [[ $BASH_COMMAND != __nlsh_* ]]; then
        __nlsh_cap_begin
    else
        return "$1"
    fi
    if [[ -n $__nlsh_dbg_saved ]]; then
        eval -- "$__nlsh_dbg_saved"
    else
        trap - DEBUG
    fi
    __nlsh_dbg_saved=
    return "$1"
}
declare -ft __nlsh_debug

__nlsh_cap_begin() {
    local line=$__nlsh_cap_line h
    # The line as run (the user may have edited it), if it went into history.
    if (( HISTCMD > 0 && HISTCMD == ${__nlsh_histcmd:--1} )); then
        h=$(HISTTIMEFORMAT= history 1 2>/dev/null)
        [[ $h =~ ^[[:space:]]*[0-9]+\*?[[:space:]]+(.*)$ ]] && line=${BASH_REMATCH[1]}
    fi
    __nlsh_cap_line=$line __nlsh_cap_state=ran
    [[ -n $__nlsh_cap_fd ]] || return 0
    if __nlsh_should_tee "$line"; then
        exec {__nlsh_cap_saved}>&2 2>&"$__nlsh_cap_fd" {__nlsh_cap_fd}>&-
    else
        exec {__nlsh_cap_fd}>&-
    fi
    __nlsh_cap_fd=
}

__nlsh_cap_end() {
    if [[ -n $__nlsh_cap_saved ]]; then
        exec 2>&"$__nlsh_cap_saved" {__nlsh_cap_saved}>&-
        __nlsh_cap_saved=
    fi
    if [[ -n $__nlsh_cap_fd ]]; then   # the line never started
        exec {__nlsh_cap_fd}>&-
        __nlsh_cap_fd=
    fi
    # A stopped job (Ctrl-Z) still holds the pipe; tee ends together with it.
    (( __nlsh_status == 148 )) || __nlsh_wait_gone ${__nlsh_cap_pid:+"$__nlsh_cap_pid"}
    __nlsh_cap_pid=
}

__nlsh_precmd() {
    __nlsh_precmd_body
    __nlsh_histcmd=$HISTCMD   # see __nlsh_raw_line
    return 0
}

__nlsh_precmd_body() {
    local st=$__nlsh_status new=0 cmd= h
    (( ${#__nlsh_tee_fds[@]} )) && __nlsh_cleanup_tee   # after Ctrl-C inside __nlsh_run
    if (( __nlsh_seq != __nlsh_seen )); then
        new=1
        __nlsh_seen=$__nlsh_seq
    fi
    # The line from an injected prompt has finished (or was cancelled).
    if [[ -n $__nlsh_cap_state ]]; then
        if (( new && __nlsh_seq == __nlsh_cap_seq )); then
            cmd=$__nlsh_cap_line
            if [[ $__nlsh_cap_state != ran ]] && (( HISTCMD > ${__nlsh_histcmd:-0} )); then
                h=$(HISTTIMEFORMAT= history 1 2>/dev/null)
                [[ $h =~ ^[[:space:]]*[0-9]+\*?[[:space:]]+(.*)$ ]] && cmd=${BASH_REMATCH[1]}
            fi
            __nlsh_finish "$cmd" "$st"
            new=0
        fi
        __nlsh_cap_state=   # (if nothing ran: Ctrl-C or an empty line)
    fi
    # A suggestion whose ESC[0n never arrived: an Enter that beat the answer
    # (try once more), a hook that replaced PS1, or a terminal that stopped
    # answering (use the read -e offer from now on).
    if [[ -n $__nlsh_inject ]]; then
        cmd=$__nlsh_inject
        __nlsh_inject=
        __nlsh_bind_reply swallow
        if (( ! new && ! __nlsh_ps1_lost && __nlsh_inject_tries == 0 )); then
            __nlsh_inject_tries=1
            __nlsh_arm_inject "$cmd"
            return 0
        fi
        __nlsh_inject_tries=0 __nlsh_ps1_lost=0 __nlsh_dsr_ok=0
        if (( ! new )); then
            __nlsh_offer "$cmd"
            return 0
        fi
        __nlsh_say "$__nlsh_m_not_placed" "$cmd"
        cmd=
    fi
    if [[ -f $__nlsh_pending ]]; then
        IFS= read -r -d '' cmd < "$__nlsh_pending"
        command rm -f -- "$__nlsh_pending"
        cmd=${cmd%$'\n'}
        if [[ -n $cmd ]]; then
            if __nlsh_use_dsr; then
                __nlsh_arm_inject "$cmd"
            else
                __nlsh_offer "$cmd"
            fi
        fi
        return 0
    fi
    (( new && st != 0 )) || return 0
    case $st in
        127|130|141|148) return 0 ;;   # not found / Ctrl-C / SIGPIPE / Ctrl-Z
    esac
    # The failed line is the newest history entry only if it was added to history.
    if (( HISTCMD > ${__nlsh_histcmd:-0} )); then
        h=$(HISTTIMEFORMAT= history 1 2>/dev/null)
        [[ $h =~ ^[[:space:]]*[0-9]+\*?[[:space:]]+(.*)$ ]] && cmd=${BASH_REMATCH[1]}
    fi
    # Not for `why` itself, nor for nlsh's own commands: they report their outcome
    # themselves (e.g. `ai do ...` returns 3 when it cannot do something).
    case $cmd in
        why|"why "*|neden|"neden "*|nlsh|"nlsh "*) return 0 ;;
        ai|"ai "*) [[ -n $__nlsh_ai ]] && return 0 ;;
    esac
    __nlsh_fail_cmd=$cmd
    __nlsh_fail_status=$st
    __nlsh_fail_errfile=
    NLSH_STATUS=$st
    if (( __nlsh_cfg_failure_hint )); then
        if [[ -n $cmd ]]; then
            __nlsh_say "$__nlsh_m_hint" "$st" "$__nlsh_why_cmd"
        else
            __nlsh_say "$__nlsh_m_hint_nocmd" "$st"
        fi
    fi
    return 0
}

# --- why / neden: explain the last command that returned a non-zero status ------
__nlsh_why() {
    if [[ -z ${__nlsh_fail_cmd-} ]]; then
        __nlsh_say "$__nlsh_m_nothing"
        return 0
    fi
    local cmd=$__nlsh_fail_cmd st=$__nlsh_fail_status
    if [[ -n $__nlsh_fail_errfile && -f $__nlsh_fail_errfile ]]; then
        "$__nlsh_helper" explain --cmd "$cmd" --status "$st" --stderr-file "$__nlsh_fail_errfile"
        return 0
    fi
    if [[ -n ${TMUX-} ]] && command -v tmux >/dev/null 2>&1; then
        local pane=$__nlsh_rundir/pane.$$
        if command tmux capture-pane -p -J -S -300 ${TMUX_PANE:+-t "$TMUX_PANE"} >| "$pane" 2>/dev/null; then
            "$__nlsh_helper" explain --cmd "$cmd" --status "$st" --pane-file "$pane"
            command rm -f -- "$pane"
            return 0
        fi
    fi
    __nlsh_say "$__nlsh_m_last" "$st"
    printf '    %s\n' "$cmd" >&2
    "$__nlsh_helper" check -- "$cmd"
    local ans=
    read -r -p "nlsh: $__nlsh_m_rerun" ans
    case $ans in
        [eEyY]*)
            local out=$__nlsh_rundir/output.$$ fo fe rc
            : >| "$out"
            exec {fo}> >(exec tee -i -a -- "$out")
            __nlsh_tee_fds+=("$fo"); __nlsh_tee_pids+=("$!")
            exec {fe}> >(exec tee -i -a -- "$out" >&2)
            __nlsh_tee_fds+=("$fe"); __nlsh_tee_pids+=("$!")
            eval -- "$cmd" >&"$fo" 2>&"$fe"
            rc=$?
            __nlsh_cleanup_tee
            "$__nlsh_helper" explain --cmd "$cmd" --status "$rc" --output-file "$out"
            command rm -f -- "$out"
            ;;
        *)
            "$__nlsh_helper" explain --cmd "$cmd" --status "$st" --no-output
            ;;
    esac
    return 0
}

neden() { __nlsh_why "$@"; }

# --- hotkey: rewrite the current line in place ----------------------------------
__nlsh_hotkey() {
    local __nlsh_in=$READLINE_LINE __nlsh_out
    [[ $__nlsh_in == *[![:space:]]* ]] || return 0
    __nlsh_out=$("$__nlsh_helper" suggest --print --hotkey -- "$__nlsh_in")
    if [[ -n $__nlsh_out ]]; then
        READLINE_LINE=$__nlsh_out
        READLINE_POINT=${#__nlsh_out}
    fi
}

# `nlsh <request>` / `ai <request>` typed explicitly: a desktop action if the request
# is one (auto_action), otherwise the same as the not-found path, also when the first
# word of the sentence is a real command. Subcommands go to the helper. Which first
# words start a subcommand must match nlsh/cli.py (ALWAYS_SUBCOMMAND and
# conditional_words(): those only when nothing or an option follows, so that
# `ai help me find big files` is a sentence; tests/test_cli.py checks the lists).
__nlsh_entry() {
    local __nlsh_name=$1
    shift
    if [[ $# == 1 && ( $1 == why || $1 == neden ) ]]; then
        __nlsh_why
        return 0
    fi
    case ${1-} in
        ''|-*|suggest|do|yap)
            "$__nlsh_helper" "$@"
            return $?
            ;;
        explain|check|doctor|config|cache-clear|shell-env|actions|window|pencere|shortcut|daemon|setup|undo|history|reminder-fire|voice|listen|dinle|help|yardım|version|sürüm)
            if [[ $# == 1 || ${2-} == -* ]]; then
                if [[ $1 == voice || $1 == listen || $1 == dinle ]]; then
                    # What was heard goes the way of `ai <sentence>`: a shell command lands on the prompt.
                    "$__nlsh_helper" "$1" --pending "$__nlsh_pending" "${@:2}"
                    return $?
                fi
                "$__nlsh_helper" "$@"
                return $?
            fi
            if [[ $1 == shortcut ]]; then
                case ${2-} in
                    install|remove|status|kur|kaldır|kaldir|durum)
                        "$__nlsh_helper" "$@"
                        return $?
                        ;;
                esac
            fi
            if [[ $1 == voice || $1 == listen || $1 == dinle ]]; then
                case ${2-} in
                    setup|kur)
                        "$__nlsh_helper" "$@"
                        return $?
                        ;;
                esac
            fi
            ;;
    esac
    local text=
    # The line as typed keeps *, ? and ~ unexpanded; with quotes in it, bash's own
    # word splitting ($*) is the right text.
    if __nlsh_raw_line "$__nlsh_name" && [[ $text == "$__nlsh_name "* && $text != *[\"\'\\]* ]]; then
        text=${text#"$__nlsh_name "}
    else
        text=$*
    fi
    "$__nlsh_helper" suggest --auto --pending "$__nlsh_pending" -- "$text"
    (( $? == 130 )) && return 130
    return 0
}

nlsh() { __nlsh_entry nlsh "$@"; }

# --- short names: ai = nlsh, why = neden ---------------------------------------
# Defined only if the name is free here (checked now, when this file is sourced):
# an alias, a function, a builtin or another program with that name is left alone.
# nlsh's own /usr/bin/ai or ~/.local/bin/ai is not "another program".
__nlsh_is_launcher() {
    local l1= l2=
    [[ -n $1 && -f $1 ]] || return 1
    { IFS= read -r l1 && IFS= read -r l2; } < "$1" 2>/dev/null
    [[ $l2 == "# nlsh launcher"* ]]
}

__nlsh_name_free() {
    local kind
    kind=$(type -t -- "$1" 2>/dev/null)
    case $kind in
        '') return 0 ;;
        function) [[ $(declare -f -- "$1") == *__nlsh_* ]] ;;
        file) __nlsh_is_launcher "$(type -P -- "$1")" ;;
        *) return 1 ;;
    esac
}

# (`function NAME` form: the name is not alias-expanded while this file is read.)
__nlsh_ai=
if __nlsh_name_free ai; then
    function ai { __nlsh_entry ai "$@"; }
    __nlsh_ai=1
fi
__nlsh_why_cmd=neden
if __nlsh_name_free why; then
    function why { __nlsh_why "$@"; }
    __nlsh_why_cmd=$__nlsh_m_why     # the hint names `why` in English, `neden` in Turkish
fi

# --- install hooks (idempotent; existing PROMPT_COMMAND/PS0 are kept) -----------
__nlsh_install_hooks() {
    local x found=0
    if [[ ${PROMPT_COMMAND@a} == *a* ]]; then
        for x in "${PROMPT_COMMAND[@]}"; do
            [[ $x == __nlsh_precmd ]] && found=1
        done
        (( found )) || PROMPT_COMMAND=(__nlsh_status_save "${PROMPT_COMMAND[@]}" __nlsh_precmd)
    elif [[ ${PROMPT_COMMAND-} != *__nlsh_precmd* ]]; then
        PROMPT_COMMAND="__nlsh_status_save${PROMPT_COMMAND:+$'\n'$PROMPT_COMMAND}"$'\n'"__nlsh_precmd"
    fi
    if shopt -q promptvars && [[ ${PS0-} != *__nlsh_seq* ]]; then
        PS0=${PS0-}'${__nlsh_ps0[__nlsh_seq+=1]-}'
    fi
    if [[ -n $__nlsh_cfg_hotkey ]]; then
        bind -m emacs -x "\"$__nlsh_cfg_hotkey\": __nlsh_hotkey" 2>/dev/null
        bind -m vi-insert -x "\"$__nlsh_cfg_hotkey\": __nlsh_hotkey" 2>/dev/null
    fi
    [[ -n $__nlsh_inject ]] || __nlsh_bind_reply swallow
}
__nlsh_install_hooks
