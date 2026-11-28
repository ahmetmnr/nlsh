"""A small bash-like lexer, just enough to find which programs a command line runs.

It is used to validate model suggestions ("does every command word exist on
this machine?"). It is deliberately forgiving: anything it does not understand
is skipped rather than reported, because a false "missing command" makes the
model rewrite a correct answer.
"""

import os
import re
import shutil
import subprocess

BASH_BUILTINS = frozenset("""
    . : [ alias bg bind break builtin caller cd command compgen complete compopt
    continue declare dirs disown echo enable eval exec exit export false fc fg
    getopts hash help history jobs kill let local logout mapfile popd printf pushd
    pwd read readarray readonly return set shift shopt source suspend test times
    trap true type typeset ulimit umask unalias unset wait
""".split())

BASH_KEYWORDS = frozenset("""
    if then else elif fi case esac for select while until do done in function
    time { } ! [[ ]] coproc
""".split())

# Keywords after which the next word is again a command.
_PREFIX_KEYWORDS = {"if", "then", "else", "elif", "while", "until", "do", "!", "{", "time", "coproc"}
_END_KEYWORDS = {"fi", "done", "esac", "}"}
# Keywords whose simple command we do not try to understand.
_SKIP_KEYWORDS = {"for", "select", "case", "function", "[[", "]]", "in"}

_CONTROL_OPS = ("&&", "||", ";;", "|&", ";", "|", "&", "(", ")", "\n")
_REDIR_RE = re.compile(r"(\d*)(<<<|<<-|<<|>>|>\||&>>|&>|>&|<&|<>|<|>)")
_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\[[^\]]*\])?\+?=")
_WORD_STOP = set(" \t\n;&|()<>")


class Word:
    __slots__ = ("value", "raw", "dynamic")

    def __init__(self, value, raw, dynamic):
        self.value = value      # quotes removed
        self.raw = raw          # as written
        self.dynamic = dynamic  # begins with an expansion ($x, $(..), `..`)

    def __repr__(self):
        return f"Word({self.value!r})"


def _read_balanced(s, i, open_ch="(", close_ch=")"):
    """s[i:] is just after an opening paren. Return (inner, index after the close)."""
    depth = 1
    start = i
    n = len(s)
    while i < n:
        c = s[i]
        if c == "\\":
            i += 2
            continue
        if c == "'":
            j = s.find("'", i + 1)
            i = n if j == -1 else j + 1
            continue
        if c == '"':
            i += 1
            while i < n and s[i] != '"':
                i += 2 if s[i] == "\\" else 1
            i += 1
            continue
        if c == open_ch:
            depth += 1
        elif c == close_ch:
            depth -= 1
            if depth == 0:
                return s[start:i], i + 1
        i += 1
    return s[start:], n


def _read_word(s, i, nested):
    n = len(s)
    value = []
    start = i
    dynamic = s[i] in "$`"
    while i < n and s[i] not in _WORD_STOP:
        c = s[i]
        if c == "\\":
            if i + 1 < n:
                value.append(s[i + 1])
            i += 2
        elif c == "'":
            j = s.find("'", i + 1)
            j = n if j == -1 else j
            value.append(s[i + 1:j])
            i = j + 1
        elif c == '"':
            i += 1
            while i < n and s[i] != '"':
                if s[i] == "\\" and i + 1 < n:
                    value.append(s[i + 1])
                    i += 2
                elif s.startswith("$(", i) and not s.startswith("$((", i):
                    inner, i = _read_balanced(s, i + 2)
                    nested.append(inner)
                    value.append("$(...)")
                elif s[i] == "`":
                    j = s.find("`", i + 1)
                    j = n if j == -1 else j
                    nested.append(s[i + 1:j])
                    value.append("`...`")
                    i = j + 1
                else:
                    value.append(s[i])
                    i += 1
            i += 1
        elif s.startswith("$((", i):
            _inner, i = _read_balanced(s, i + 3)
            if i < n and s[i] == ")":
                i += 1
            value.append("$((...))")
        elif s.startswith("$(", i):
            inner, i = _read_balanced(s, i + 2)
            nested.append(inner)
            value.append("$(...)")
        elif s.startswith("${", i):
            _inner, i = _read_balanced(s, i + 2, "{", "}")
            value.append("${...}")
        elif c == "`":
            j = s.find("`", i + 1)
            j = n if j == -1 else j
            nested.append(s[i + 1:j])
            value.append("`...`")
            i = j + 1
        else:
            value.append(c)
            i += 1
    return Word("".join(value), s[start:i], dynamic), i


def tokenize(s):
    """Return (tokens, nested_sources). Tokens are Word, ('op', x) or ('redir', x)."""
    tokens = []
    nested = []
    i = 0
    n = len(s)
    while i < n:
        c = s[i]
        if c in " \t":
            i += 1
            continue
        if c == "#" and (not tokens or isinstance(tokens[-1], tuple)):
            j = s.find("\n", i)
            i = n if j == -1 else j
            continue
        if c == "\\" and s.startswith("\\\n", i):
            i += 2
            continue
        if c in "<>" and s.startswith("(", i + 1):
            inner, i = _read_balanced(s, i + 2)
            nested.append(inner)
            tokens.append(Word("<(...)>", "<(...)>", True))
            continue
        if s.startswith("((", i):
            _inner, i = _read_balanced(s, i + 2)
            if i < n and s[i] == ")":
                i += 1
            tokens.append(Word("((...))", "((...))", True))
            continue
        m = _REDIR_RE.match(s, i)
        if m and (m.group(1) or c in "<>&"):
            if not (c == "&" and not m.group(2).startswith("&")):
                tokens.append(("redir", m.group(0)))
                i = m.end()
                continue
        for op in _CONTROL_OPS:
            if s.startswith(op, i):
                tokens.append(("op", op))
                i += len(op)
                break
        else:
            word, i = _read_word(s, i, nested)
            tokens.append(word)
    return tokens, nested


def _split_simple(tokens):
    """Split tokens into simple commands (lists of Word/redir) at control operators."""
    commands = []
    current = []
    for idx, tok in enumerate(tokens):
        if isinstance(tok, tuple) and tok[0] == "op":
            if tok[1] == "(" and len(current) == 1 and isinstance(current[0], Word) \
                    and idx + 1 < len(tokens) and tokens[idx + 1] == ("op", ")"):
                current = ["FUNCDEF"]  # name() { ... } - not a command
            if current:
                commands.append(current)
            current = []
        else:
            current.append(tok)
    if current:
        commands.append(current)
    return commands


_OPTS_WITH_ARG = {
    "sudo": {"-u", "-g", "-h", "-p", "-C", "-D", "-r", "-t", "-U", "-T"},
    "doas": {"-u", "-C"},
    "env": {"-u", "-C", "-S", "--unset", "--chdir", "--split-string"},
    "nice": {"-n", "--adjustment"},
    "ionice": {"-c", "-n", "-p", "-P", "-u", "--class", "--classdata"},
    "timeout": {"-s", "-k", "--signal", "--kill-after"},
    "stdbuf": {"-i", "-o", "-e", "--input", "--output", "--error"},
    "xargs": {"-a", "-d", "-E", "-I", "-L", "-n", "-P", "-s", "--arg-file", "--delimiter",
              "--max-args", "--max-procs", "--max-chars", "--max-lines", "--eof"},
    "watch": {"-n", "--interval", "-q", "--equexit"},
    "exec": {"-a"},
    "nohup": set(), "time": set(), "builtin": set(), "command": set(), "chrt": set(),
}
_POSITIONAL_BEFORE_CMD = {"timeout": 1, "chrt": 1}


def _words_of_simple(items, out, nested_out):
    words = [w for w in _drop_redirs(items)]
    if not words or words[0] == "FUNCDEF":
        return
    i = 0
    # Leading variable assignments.
    while i < len(words) and _ASSIGN_RE.match(words[i].raw):
        i += 1
    while i < len(words):
        w = words[i]
        name = w.value
        if w.dynamic or not name:
            return
        if name in _PREFIX_KEYWORDS:
            i += 1
            continue
        if name in _END_KEYWORDS:
            i += 1
            continue
        if name in _SKIP_KEYWORDS:
            return
        if any(ch.isspace() for ch in name):
            # e.g. watch 'df -h': the argument is itself a command line.
            nested_out.append(name)
            return
        out.append(name)
        base = os.path.basename(name)
        rest = words[i + 1:]
        if base in _OPTS_WITH_ARG:
            if base == "command" and any(x.value in ("-v", "-V") for x in rest[:1]):
                return
            j = _skip_options(rest, _OPTS_WITH_ARG[base], allow_assign=(base == "env"))
            j += _POSITIONAL_BEFORE_CMD.get(base, 0)
            if base == "sudo" and any(x.value in ("-l", "-v", "-k", "-e", "-s", "-i") for x in rest[:j]):
                return
            words = rest[j:]
            i = 0
            continue
        if base == "find":
            for k, x in enumerate(rest):
                if x.value in ("-exec", "-execdir", "-ok", "-okdir") and k + 1 < len(rest):
                    sub = rest[k + 1]
                    if not sub.dynamic and sub.value and sub.value != "{}":
                        out.append(sub.value)
            return
        if base in ("sh", "bash", "dash", "zsh"):
            for k, x in enumerate(rest):
                if x.value == "-c" and k + 1 < len(rest):
                    nested_out.append(rest[k + 1].value)
                    break
            return
        return


def _drop_redirs(items):
    skip_next = False
    for tok in items:
        if skip_next:
            skip_next = False
            continue
        if isinstance(tok, tuple) and tok[0] == "redir":
            skip_next = True
            continue
        yield tok


def _skip_options(words, with_arg, allow_assign=False):
    j = 0
    while j < len(words):
        v = words[j].value
        if allow_assign and _ASSIGN_RE.match(words[j].raw):
            j += 1
            continue
        if v == "--":
            return j + 1
        if not v.startswith("-") or v == "-":
            return j
        if v in with_arg:
            j += 2
            continue
        j += 1
    return j


def command_words(cmdline, _depth=0):
    """Every program/builtin name the command line would run, in order."""
    tokens, nested = tokenize(cmdline)
    out = []
    more = list(nested)
    for simple in _split_simple(tokens):
        _words_of_simple(simple, out, more)
    if _depth < 3:
        for src in more:
            out.extend(command_words(src, _depth + 1))
    return out


def command_exists(name, cwd=None, search_path=None):
    """search_path: a PATH string to search instead of this process's PATH (nlshd
    validates with the PATH of the shell that sent the request)."""
    if name in BASH_BUILTINS or name in BASH_KEYWORDS:
        return True
    if "/" in name:
        path = os.path.expanduser(name)
        if not os.path.isabs(path):
            path = os.path.join(cwd or os.getcwd(), path)
        return os.path.isfile(path) and os.access(path, os.X_OK)
    return shutil.which(name, path=search_path) is not None


def missing_commands(cmdline, cwd=None, exists=command_exists, search_path=None):
    seen = []
    for name in command_words(cmdline):
        if name in seen:
            continue
        ok = exists(name, cwd) if search_path is None else exists(name, cwd, search_path)
        if not ok:
            seen.append(name)
    return seen


def syntax_error(cmdline, timeout=3.0):
    """bash -n check. Returns a short error string or None. Never executes the command.
    The string is bash's own (C locale, English): it goes to the model as it is."""
    bash = shutil.which("bash")
    if not bash:
        return None
    try:
        proc = subprocess.run(
            [bash, "-O", "extglob", "-n", "-c", cmdline],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            timeout=timeout, text=True, errors="replace",
            env=dict(os.environ, LC_ALL="C"),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode == 0:
        return None
    msg = proc.stderr.strip().splitlines()
    text = msg[0] if msg else "syntax error"
    return re.sub(r"^.*?-c: (line|satır) \d+: ", "", text)
