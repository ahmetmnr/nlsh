"""Grounding in the machine's own documentation, without embeddings.

For a command name we extract NAME, SYNOPSIS and the option/subcommand list
from its man page (falling back to `help` for bash builtins and to `--help`
for system binaries without a man page), cache the parsed result on disk and
trim it to a character budget, putting entries that match the English
keywords first. `apropos` is used to find a few more relevant commands.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess

from .shparse import BASH_BUILTINS

CACHE_VERSION = 2

# --help is only run for binaries in these directories (never for user scripts),
# with no terminal, no stdin, no display, and a short timeout.
SYSTEM_BIN_DIRS = ("/usr/bin", "/bin", "/usr/sbin", "/sbin", "/usr/local/bin",
                   "/usr/local/sbin", "/snap/bin", "/usr/games")
NO_HELP_RUN = frozenset({
    "reboot", "shutdown", "poweroff", "halt", "init", "telinit", "kexec", "systemd",
    "login", "su", "sudo", "doas", "passwd", "sh", "bash", "dash", "zsh", "fish",
    "python", "python3", "perl", "ruby", "node", "yes", "cat", "tee", "sleep",
    "sl", "cmatrix", "xdg-open", "open", "gnome-session", "startx", "xinit",
})

_SKIP_SECTIONS = {
    "NAME", "SYNOPSIS", "SEE ALSO", "AUTHOR", "AUTHORS", "COPYRIGHT", "REPORTING BUGS",
    "BUGS", "HISTORY", "STANDARDS", "COLOPHON", "CONFORMING TO", "LICENSE",
    "TRANSLATION", "TRANSLATIONS", "AVAILABILITY", "VERSIONS",
}
_EXAMPLE_SECTIONS = {"EXAMPLES", "EXAMPLE", "USAGE EXAMPLES"}
_HEADER_RE = re.compile(r"^[A-Z][A-Z0-9 ,/&()_'.-]*$")
_OVERSTRIKE_RE = re.compile(r".\x08")
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_STOPWORDS = frozenset("""
    the and for with from into that this are use using command commands linux ubuntu
    terminal shell bash file files show all
""".split())
_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$")
_WORD_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


def _is_wsl():
    try:
        with open("/proc/version", encoding="utf-8", errors="replace") as fh:
            return "microsoft" in fh.read().lower()
    except OSError:
        return False


_WSL = _is_wsl()


def _tool_env(search_path=None):
    env = dict(os.environ)
    if search_path:
        env["PATH"] = search_path
    if _WSL:
        # WSL appends dozens of Windows directories (/mnt/c/...) to PATH; man-db derives
        # its search path from PATH, which makes every man/apropos call ~50x slower.
        env["PATH"] = os.pathsep.join(p for p in env.get("PATH", "").split(os.pathsep)
                                      if p and not p.startswith("/mnt/"))
    for key in ("MANPAGER", "PAGER", "MAN_KEEP_FORMATTING", "MANOPT", "DISPLAY",
                "WAYLAND_DISPLAY", "LANGUAGE", "BROWSER"):
        env.pop(key, None)
    env.update({"LC_ALL": "C.UTF-8", "MANPAGER": "cat", "PAGER": "cat", "MANWIDTH": "90",
                "GROFF_NO_SGR": "1"})
    return env


def _run(argv, timeout, search_path=None):
    try:
        proc = subprocess.run(
            argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=timeout, env=_tool_env(search_path), start_new_session=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None, ""
    out = proc.stdout.decode("utf-8", "replace")
    err = proc.stderr.decode("utf-8", "replace")
    return proc.returncode, out if out.strip() else err


def clean(text):
    text = _OVERSTRIKE_RE.sub("", text)
    text = _ANSI_RE.sub("", text)
    return text.replace("‐", "-").replace("−", "-").replace("­", "")


def _indent(line):
    return len(line) - len(line.lstrip(" "))


def _first_sentence(text, limit=110):
    text = re.sub(r"\s+", " ", text).strip()
    m = re.search(r"(?<=[a-z0-9)\]'\"])\.\s", text)
    if m and m.start() < limit:
        text = text[:m.start() + 1]
    if len(text) > limit:
        text = text[:limit - 1].rstrip() + "…"
    return text


def _entries(lines):
    """(tag, description) pairs for options/subcommands in man-formatted lines."""
    entries = []
    n = len(lines)
    idx = 0
    while idx < n:
        line = lines[idx]
        text = line.strip()
        if not text:
            idx += 1
            continue
        ind = _indent(line)
        prev = lines[idx - 1] if idx > 0 else ""
        # A tag follows a blank line, a subsection title (less indented) or the
        # body of the previous entry (more indented) - never a paragraph line.
        prev_ok = not prev.strip() or _indent(prev) != ind
        nxt_idx = idx + 1
        while nxt_idx < n and not lines[nxt_idx].strip():
            nxt_idx += 1
        nxt = lines[nxt_idx] if nxt_idx < n else ""
        inline = re.match(r"^(-{1,2}[^\s].*?)(?:\s{2,}|\t+)(\S.*)$", text)
        # Tags (.TP/.IP) sit at indent ~7; .SS subsection titles at 3; nested lists deeper.
        tag_indent = 5 <= ind <= 11
        if tag_indent and prev_ok and inline and len(inline.group(1)) <= 40:
            desc = [inline.group(2)]
            j = idx + 1
            while j < n and lines[j].strip() and _indent(lines[j]) > ind:
                desc.append(lines[j])
                j += 1
            entries.append((inline.group(1).strip(), _first_sentence(" ".join(desc))))
            idx = j
            continue
        if (tag_indent and prev_ok and len(text) <= 70 and nxt and nxt.strip()
                and _indent(nxt) >= ind + 3 and not text.endswith((".", ":"))):
            desc = []
            j = nxt_idx
            while j < n and (not lines[j].strip() or _indent(lines[j]) > ind):
                if not lines[j].strip():
                    if desc:
                        break
                else:
                    desc.append(lines[j])
                j += 1
            entries.append((text, _first_sentence(" ".join(desc))))
            idx = j
            continue
        idx += 1
    return entries


def parse_man(name, text):
    sections = []
    for line in clean(text).splitlines():
        if line and not line[0].isspace():
            title = line.strip()
            if _HEADER_RE.match(title) and len(title) < 40:
                sections.append([title, []])
            continue
        if sections:
            sections[-1][1].append(line.rstrip())
    name_line = ""
    synopsis = ""
    entries = []
    examples = ""
    for title, body in sections:
        if title == "NAME":
            name_line = re.sub(r"\s+", " ", " ".join(body)).strip()
        elif title == "SYNOPSIS":
            synopsis = "\n".join(re.sub(r"\s+", " ", ln).strip() for ln in body if ln.strip())
        elif title in _EXAMPLE_SECTIONS:
            examples = "\n".join(ln.strip() for ln in body if ln.strip())
        elif title not in _SKIP_SECTIONS:
            entries.extend(_entries(body))
    return {"name": name, "source": "man", "name_line": name_line or name,
            "synopsis": synopsis, "entries": entries, "examples": examples}


def parse_help(name, text, source):
    lines = clean(text).splitlines()
    usage = [ln.strip() for ln in lines if re.match(r"^\s*(usage|kullanım)\s*:", ln, re.I)]
    if source == "builtin" and lines:
        usage = [lines[0].strip()]
    entries = []
    for i, line in enumerate(lines):
        m = re.match(r"^\s{1,12}(-{1,2}[^\s].*?)(?:\s{2,}|\t+)(\S.*)$", line)
        if m and len(m.group(1)) <= 40:
            entries.append((m.group(1).strip(), _first_sentence(m.group(2))))
            continue
        m = re.match(r"^\s{1,12}(-{1,2}[^\s][^\t]*?)\s*$", line)
        if m and i + 1 < len(lines) and _indent(lines[i + 1]) > _indent(line) and lines[i + 1].strip():
            entries.append((m.group(1).strip(), _first_sentence(lines[i + 1])))
    desc = ""
    for ln in lines[1:6]:
        if ln.strip() and not ln.strip().startswith("-"):
            desc = _first_sentence(ln, 100)
            break
    return {"name": name, "source": source,
            "name_line": f"{name} - {desc}" if desc else name,
            "synopsis": "\n".join(usage[:3]), "entries": entries, "examples": ""}


class ManIndex:
    """Looks up, parses and caches documentation for command names."""

    def __init__(self, cache_dir=None, timeout=5.0, search_path=None):
        self.cache_dir = os.path.join(cache_dir, "man") if cache_dir else None
        self.timeout = timeout
        # PATH of the requesting shell when running inside nlshd (None: this process's PATH)
        self.search_path = search_path or None
        self.have_man = shutil.which("man") is not None
        self.have_apropos = shutil.which("apropos") is not None

    def _which(self, name):
        return shutil.which(name, path=self.search_path)

    def _run(self, argv, timeout):
        if self.search_path is None:
            return _run(argv, timeout)
        return _run(argv, timeout, self.search_path)

    # -- cache ---------------------------------------------------------------
    def _cache_path(self, name):
        digest = hashlib.sha1(name.encode("utf-8")).hexdigest()[:16]
        return os.path.join(self.cache_dir, f"{digest}.json")

    def _cache_get(self, name, key):
        if not self.cache_dir:
            return None
        try:
            with open(self._cache_path(name), encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            return None
        if data.get("v") == CACHE_VERSION and data.get("key") == key:
            page = data.get("page")
            if page:
                page["entries"] = [tuple(e) for e in page.get("entries", [])]
            return page or {"missing": True}
        return None

    def _cache_put(self, name, key, page):
        if not self.cache_dir:
            return
        try:
            os.makedirs(self.cache_dir, mode=0o700, exist_ok=True)
            tmp = self._cache_path(name) + f".{os.getpid()}.tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump({"v": CACHE_VERSION, "key": key, "page": page}, fh)
            os.replace(tmp, self._cache_path(name))
        except OSError:
            pass

    # -- lookup --------------------------------------------------------------
    def _identity(self, name):
        """Return (kind, key, locator) describing where documentation comes from."""
        if name in BASH_BUILTINS:
            return "builtin", "builtin:" + name, None
        if self.have_man:
            rc, out = self._run(["man", "-w", "-S", "1:8:6", name], self.timeout)
            path = out.strip().splitlines()[0] if rc == 0 and out.strip() else ""
            if path and os.path.exists(path):
                st = os.stat(path)
                return "man", f"man:{path}:{st.st_mtime_ns}:{st.st_size}", path
        exe = self._which(name)
        if exe:
            real = os.path.realpath(exe)
            if os.path.dirname(exe) in SYSTEM_BIN_DIRS and name not in NO_HELP_RUN:
                st = os.stat(real)
                return "help", f"help:{real}:{st.st_mtime_ns}", exe
        return None, None, None

    def page(self, name):
        """Parsed documentation dict for a command, or None."""
        if not _SAFE_NAME_RE.match(name or ""):
            return None
        kind, key, loc = self._identity(name)
        if kind is None:
            return None
        cached = self._cache_get(name, key)
        if cached is not None:
            return None if cached.get("missing") else cached
        page = None
        if kind == "man":
            rc, out = self._run(["man", "-S", "1:8:6", name], self.timeout)
            if rc == 0 and out.strip():
                page = parse_man(name, out)
        elif kind == "builtin":
            bash = shutil.which("bash")
            if bash:
                rc, out = self._run([bash, "-c", 'help -- "$1"', "bash", name], self.timeout)
                if rc == 0 and out.strip():
                    page = parse_help(name, out, "builtin")
        elif kind == "help":
            rc, out = self._run([loc, "--help"], min(self.timeout, 3.0))
            if out.strip() and len(out) > 40:
                page = parse_help(name, out, "help")
        self._cache_put(name, key, page)
        return page

    def excerpt(self, name, keywords=(), max_chars=1200):
        page = self.page(name)
        if not page:
            return ""
        return format_excerpt(page, keywords, max_chars)

    def apropos(self, keywords, exclude=(), limit=3):
        """A few installed commands whose one-line description matches the keywords."""
        if not self.have_apropos:
            return []
        words = []
        for kw in keywords:
            for w in re.findall(r"[a-z0-9][a-z0-9-]*", str(kw).lower()):
                if len(w) >= 3 and w not in _STOPWORDS and w not in words:
                    words.append(w)
        words = words[:8]
        if not words:
            return []
        rc, out = self._run(["apropos", "-l", "-s", "1,8", "--"] + words, self.timeout)
        if not out:
            return []
        stems = [_stem(w) for w in words]
        hits = {}
        for line in out.splitlines():
            m = re.match(r"^(.+?) \(([0-9a-z]+)\)\s+- (.*)$", line.strip())
            if not m:
                continue
            desc = m.group(3).strip()
            desc_stems = {_stem(w) for w in _WORD_RE.findall(desc.lower())}
            for pos, name in enumerate(x.strip() for x in m.group(1).split(",")):
                if not _SAFE_NAME_RE.match(name) or name in exclude or name in hits:
                    continue
                score = sum(1 for s in stems if _stem_hit(s, desc_stems))
                score += 2 if name.lower() in words else 0
                if score:
                    # primary name of an entry (first in "a, b (1)") wins ties
                    hits[name] = (score, m.group(2) != "1", pos, len(name), desc)
        min_score = 2 if len(words) >= 2 else 1
        ranked = sorted(((-v[0], v[1], v[2], v[3]), n, v[4]) for n, v in hits.items() if v[0] >= min_score)
        result = []
        for _key, name, desc in ranked:
            if self._which(name) and all(desc != d for _name, d in result):
                result.append((name, desc))
            if len(result) >= limit:
                break
        return result


def _stem(word):
    for suffix in ("ing", "ies", "es", "ed", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[: -len(suffix)] + ("y" if suffix == "ies" else "")
    return word


def _stem_hit(stem, desc_stems):
    if stem in desc_stems:
        return True
    if len(stem) >= 5:
        return any(d.startswith(stem) or (len(d) >= 5 and stem.startswith(d)) for d in desc_stems)
    return False


def _score_entry(entry, stems):
    if not stems:
        return 0
    tag, desc = entry
    words = set()
    for w in _WORD_RE.findall(f"{tag} {desc}".lower()):
        words.add(_stem(w))
        if "-" in w:
            words.update(_stem(p) for p in w.split("-") if p)
    return sum(1 for s in stems if _stem_hit(s, words))


def format_excerpt(page, keywords=(), max_chars=1200):
    stems = []
    for kw in keywords:
        for w in re.findall(r"[a-z0-9][a-z0-9-]*", str(kw).lower()):
            if len(w) >= 3 and w not in _STOPWORDS:
                stems.append(_stem(w))
    stems = list(dict.fromkeys(stems))
    lines = [f"## {page['name_line']}"]
    synopsis = page.get("synopsis") or ""
    if synopsis:
        syn_lines = synopsis.splitlines()[:4]
        syn = " | ".join(syn_lines)
        lines.append("Usage: " + (syn[:300] + "…" if len(syn) > 300 else syn))
    used = sum(len(x) + 1 for x in lines)
    entries = list(page.get("entries") or [])
    scored = [(_score_entry(e, stems), i, e) for i, e in enumerate(entries)]
    def is_option(entry):
        return entry[0].startswith("-")

    relevant = [x for x in scored if x[0] > 0]
    relevant.sort(key=lambda x: (-x[0], not is_option(x[2]), x[1]))
    chosen_ids = {x[1] for x in relevant}
    rest = [(i, e) for i, e in enumerate(entries) if i not in chosen_ids]
    rest.sort(key=lambda x: (not is_option(x[1]), x[0]))
    ordered = [x[2] for x in relevant] + [e for _idx, e in rest]
    budget = max_chars
    examples = page.get("examples") or ""
    reserve = min(250, budget // 5) if examples else 0
    for tag, desc in ordered:
        line = f"{tag}: {desc}" if desc else tag
        if len(line) > 170:
            line = line[:169] + "…"
        if used + len(line) + 1 > budget - reserve:
            if used + len(line) + 1 > budget:
                break
            continue
        lines.append(line)
        used += len(line) + 1
    if examples and budget - used > 80:
        room = budget - used - len("Examples:") - 2
        ex = examples[:room]
        if len(examples) > room:
            ex = ex[: ex.rfind("\n")] if "\n" in ex else ex
        if ex.strip():
            lines.append("Examples:")
            lines.append(ex)
    return "\n".join(lines)
