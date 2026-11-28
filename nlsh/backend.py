"""Which action backend this machine uses (0.5.0).

A backend is a module with:
    SystemContext(environ=None, ..., search_url=...)   what actions read from the system
                                                        (user folders, applications, processes,
                                                        state_dir(), trash, ...)
    build_registry(plugin_dirs=None) -> Registry        its actions (+ user-defined ones)

Everything above it - the selector prompt and schema (nlsh/act.py), validation,
tokens, confirmation, chains, the undo journal (nlsh/broker.py, nlsh/journal.py)
and every frontend - only talks to the Registry and the context, so a backend for
another desktop (e.g. Windows) can bring its own executors under the same action
ids without touching them. GNOME on Ubuntu (nlsh/desktop.py, with nlsh/sysinfo.py
and nlsh/reminders.py for the Linux parts) and Windows 11 (nlsh/windows.py, 0.7.0: real
actions through nlsh/winapi.py, with nlsh/winsysinfo.py, nlsh/winreminders.py and
nlsh/winawake.py; a preview-only core in 0.6.0).
"""

import sys


def default_name(platform=None):
    return "windows" if (platform or sys.platform).startswith("win") else "gnome"


def load(name=None):
    """The backend module (`name` is for tests and a future selection setting)."""
    name = name or default_name()
    if name == "gnome":
        from . import desktop
        return desktop
    if name == "windows":
        from . import windows
        return windows
    raise ValueError(f"no action backend {name!r} in this version")
