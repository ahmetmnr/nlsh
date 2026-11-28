"""The per-user action journal behind `ai history` and `ai undo` (0.5.0).

$XDG_STATE_HOME/nlsh/journal.json (mode 0600): the last MAX_ENTRIES requests that
ran actions. An entry holds, for each action of the request (a chain has up to
three), its id, validated parameters, the message shown when it was done and the
state it changed (read with the action's `before` hook, refined by `after`);
`revert` (nlsh/actions.py) turns that state back into steps and checks every
value it reads from here. The file is plain data: undo never runs anything that
is written in it, only steps the action builds again from it.

Writes take an exclusive lock on journal.lock (flock; on Windows msvcrt.locking),
so nlshd and an in-process fallback (no nlshd) never interleave.
"""

import json
import os
import secrets
import time

if os.name == "posix":
    import fcntl
else:  # Windows
    import msvcrt

MAX_ENTRIES = 50
VERSION = 1


class _Lock:
    """An exclusive lock on a lock file for the duration of a `with` block."""

    def __init__(self, path):
        self.fh = open(path, "a+")

    def __enter__(self):
        if os.name == "posix":
            fcntl.flock(self.fh, fcntl.LOCK_EX)
        else:
            self.fh.seek(0)
            msvcrt.locking(self.fh.fileno(), msvcrt.LK_LOCK, 1)     # retries for ~10 s, then OSError
        return self.fh

    def __exit__(self, *exc):
        try:
            if os.name != "posix":
                self.fh.seek(0)
                msvcrt.locking(self.fh.fileno(), msvcrt.LK_UNLCK, 1)
        finally:
            self.fh.close()          # (flock is released when the file is closed)
        return False


class Journal:
    def __init__(self, path):
        self.path = path

    # -- storage -------------------------------------------------------------------------
    def _lock(self):
        os.makedirs(os.path.dirname(self.path), mode=0o700, exist_ok=True)
        return _Lock(self.path + ".lock")

    def _read(self):
        try:
            with open(self.path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            return []
        entries = data.get("entries") if isinstance(data, dict) else None
        return [e for e in entries if isinstance(e, dict) and isinstance(e.get("steps"), list)] \
            if isinstance(entries, list) else []

    def _write(self, entries):
        tmp = f"{self.path}.{os.getpid()}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"version": VERSION, "entries": entries[-MAX_ENTRIES:]}, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    # -- API ---------------------------------------------------------------------------------
    def entries(self):
        """Oldest first."""
        return self._read()

    def append(self, steps, text=""):
        """steps: [{"action", "params", "message", "state"}]. Returns the entry id."""
        entry = {"id": secrets.token_hex(4), "time": time.time(), "text": text[:200], "steps": steps,
                 "undone": None}
        with self._lock():
            entries = self._read()
            entries.append(entry)
            self._write(entries)
        return entry["id"]

    def get(self, entry_id):
        return next((e for e in self._read() if e.get("id") == entry_id), None)

    def mark_undone(self, entry_id):
        with self._lock():
            entries = self._read()
            for e in entries:
                if e.get("id") == entry_id:
                    e["undone"] = time.time()
            self._write(entries)

    def candidates(self, limit=10):
        """Entries with something to put back that were not undone yet, newest first."""
        out = []
        for e in reversed(self._read()):
            if not e.get("undone") and any(isinstance(s, dict) and s.get("state") for s in e["steps"]):
                out.append(e)
                if len(out) >= limit:
                    break
        return out

    def latest_undoable(self):
        """The most recent entry with something to put back that was not undone yet."""
        found = self.candidates(limit=1)
        return found[0] if found else None
