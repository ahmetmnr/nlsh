"""Risk classification of suggested commands.

Nothing is ever executed without the user's Enter; this module only decides
which warning lines are printed above a risky suggestion.
"""

import re

from .i18n import N_, _

DANGER = "danger"   # destructive / hard to undo
CAUTION = "caution"  # elevated privileges, system state changes

_SEP = r"(?:^|[;&|(]\s*|\$\(\s*|`\s*|\b(?:sudo|doas|xargs|exec|nohup|time|env)\s+(?:-\S+\s+)*)"

_RULES = [
    (DANGER, rf"{_SEP}rm\s+(?:[^\s;&|]+\s+)*?(?:-[a-zA-Z]*[rR][a-zA-Z]*|--recursive)\b",
     N_("rm -r: permanently deletes folders with everything in them (no trash).")),
    (DANGER, rf"{_SEP}rm\s+(?:-\S+\s+)*(?:/|/\*|~/?|\$HOME/?|\.\.?/?|\*)(?:\s|$)",
     N_("rm: targets the whole root, home or current directory!")),
    (CAUTION, rf"{_SEP}rm\s+(?:[^\s;&|]+\s+)*?-[a-zA-Z]*f",
     N_("rm -f: deletes without asking.")),
    (DANGER, rf"{_SEP}(?:shred|wipefs)\b", N_("Destroys data beyond recovery.")),
    (DANGER, rf"{_SEP}mkfs(?:\.\w+)?\b|{_SEP}mke2fs\b|{_SEP}mkswap\b",
     N_("Formats a disk/partition: all data on it is erased.")),
    (DANGER, rf"{_SEP}(?:fdisk|sfdisk|cfdisk|gdisk|sgdisk|parted)\b(?!\s+-l\b)",
     N_("Changes disk partitions: data may be lost.")),
    (DANGER, rf"{_SEP}dd\b", N_("dd: writes raw data to the target; a wrong 'of=' can wipe a whole disk.")),
    (DANGER, r">{1,2}\s*/dev/(?!null\b|zero\b|stdout\b|stderr\b|tty\b|fd/|pts/)\w+|"
             r"\bof=/dev/(?!null\b)\w+|\btee\s+(?:-a\s+)?/dev/(?!null\b|stdout\b|stderr\b|tty\b)\w+",
     N_("Writes directly to a device file (/dev/...).")),
    (DANGER, r"\b(?:curl|wget|fetch)\b[^|]*\|\s*(?:sudo\s+)?(?:ba|z|da|k|fi)?sh\b|"
             r"\b(?:ba|z|da)?sh\s+(?:-c\s+)?[\"']?\$\(\s*(?:curl|wget)\b|"
             r"\b(?:ba|z|da)?sh\s+<\(\s*(?:curl|wget)\b",
     N_("Runs a script downloaded from the internet directly.")),
    (DANGER, r"\bch(?:mod|own|grp)\s+(?:\S+\s+)*?-[a-zA-Z]*R[a-zA-Z]*\s+(?:\S+\s+)*?"
             r"(?:/|/(?:etc|usr|bin|sbin|lib|lib64|boot|var|home|root|opt|srv)/?)(?:\s|$)",
     N_("Changes permissions/ownership of system directories recursively; the system may break.")),
    (CAUTION, r"\bchmod\s+(?:-\S+\s+)*0?777\b",
     N_("chmod 777: makes the file writable by everyone.")),
    (DANGER, r":\s*\(\s*\)\s*\{[^}]*:\s*\|\s*:\s*&[^}]*\}\s*;\s*:",
     N_("Fork bomb: locks up the system.")),
    (DANGER, rf"{_SEP}find\b.*\s-delete\b|{_SEP}find\b.*-exec(?:dir)?\s+(?:sudo\s+)?rm\b",
     N_("find deletes the files it finds.")),
    (DANGER, r"\bmv\s+.*\s/dev/null\s*$", N_("Destroys the file by moving it to /dev/null.")),
    (DANGER, r"\bgit\s+(?:reset\s+--hard|clean\s+-[a-zA-Z]*f|push\s+.*(?:--force|-f\b))",
     N_("Irreversible git operation: uncommitted or remote changes may be lost.")),
    (DANGER, r"\bcrontab\s+(?:-\S+\s+)*-r\b", N_("Deletes all scheduled (cron) jobs.")),
    (DANGER, r"\b(?:iptables|ip6tables|nft)\b.*(?:\s-F\b|\s--flush\b|\sflush\b)|\bufw\s+(?:disable|reset)\b",
     N_("Deletes or disables the firewall rules.")),
    (DANGER, r"(?:^|[^<>&0-9])>\s*(?:~|\$HOME)?/?(?:\S*/)?\.(?:bashrc|profile|bash_profile|zshrc|ssh/\S+)\b|"
             r"(?:^|[^<>&0-9])>\s*/etc/\S+",
     N_("Overwrites an important configuration file (its content is lost).")),
    (CAUTION, rf"{_SEP}truncate\b", N_("Truncates file contents.")),
    (CAUTION, r"\b(?:shutdown|reboot|poweroff|halt)\b|\binit\s+[06]\b|"
              r"\bsystemctl\s+(?:poweroff|reboot|halt|suspend|hibernate|kexec)\b",
     N_("Shuts down, restarts or suspends the system.")),
    (CAUTION, r"\bkill\s+(?:-\S+\s+)*-1\b|\bkill(?:all)?\s+-(?:9|KILL|SIGKILL)\b|\bpkill\b|\bkillall\b",
     N_("Kills processes (unsaved data may be lost).")),
    (CAUTION, r"\b(?:apt|apt-get|aptitude|dpkg|snap)\s+(?:-\S+\s+)*(?:remove|purge|autoremove|-r|-P)\b",
     N_("Removes packages.")),
    (CAUTION, r"\bsystemctl\s+(?:stop|disable|mask|kill)\b", N_("Stops or disables a system service.")),
    (CAUTION, r"\b(?:userdel|deluser|groupdel)\b", N_("Deletes a user or group.")),
    (CAUTION, r"\bhistory\s+-c\b", N_("Deletes the command history.")),
    (CAUTION, r"(?:^|[;&|(`]\s*|\$\(\s*)(?:sudo|doas|pkexec)\b|^\s*su\s+(?:-|root)",
     N_("Runs with administrator (root) privileges.")),
]

_COMPILED = [(level, re.compile(pattern), message) for level, pattern, message in _RULES]


def classify(command, shell="bash"):
    """List of (level, message in the UI language) for a command line, most severe first.
    shell="powershell" (0.7.0): the PowerShell rules (nlsh/pssafety.py)."""
    if shell == "powershell":
        from .pssafety import classify_powershell
        return classify_powershell(command)
    if not command:
        return []
    found = []
    seen = set()
    for level, regex, message in _COMPILED:
        if regex.search(command) and message not in seen:
            seen.add(message)
            found.append((level, _(message)))
    found.sort(key=lambda x: 0 if x[0] == DANGER else 1)
    return found


def is_risky(command, shell="bash"):
    return bool(classify(command, shell))
