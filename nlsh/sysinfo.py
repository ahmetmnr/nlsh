"""System information answers (0.5.0): read-only INFO actions for Linux.

`ai how much disk space is left` answers here instead of suggesting `df -h`. Each
topic reads a fixed set of sources and never changes anything: os.statvfs,
/proc (meminfo, uptime, loadavg, stat, cpuinfo), /sys/class/power_supply,
/etc/os-release, and three fixed commands - `ip -j addr show`, `nmcli -t ...` and
`gnome-shell --version` - run through the runner (read-only queries).
Files are read under ctx.root, so tests use a fixture directory.
"""

import json
import os
import re
import shutil
import time

from .actions import INFO, SAFE, Action, ActionError, Choice
from .i18n import N_, _, _n

TOPICS = [
    ("disk", N_("free disk space"), "boş disk alanı"),
    ("memory", N_("memory use"), "bellek (RAM) kullanımı"),
    ("battery", N_("battery"), "pil durumu"),
    ("ip", N_("IP address"), "IP adresi"),
    ("uptime", N_("uptime"), "ne zamandır açık"),
    ("os", N_("system version"), "Ubuntu / çekirdek sürümü"),
    ("wifi", N_("connected Wi-Fi network"), "bağlı Wi-Fi ağının adı"),
    ("cpu", N_("CPU load"), "işlemci yükü"),
]


def _read(ctx, path):
    try:
        with open(ctx.sys_path(path), encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return None


def _gb(n):
    return _("{n} GB", n=f"{n / 1e9:.1f}")


def _gib(n):
    return _("{n} GiB", n=f"{n / 2**30:.1f}")


def _duration(seconds):
    minutes = int(seconds // 60)
    days, minutes = divmod(minutes, 1440)
    hours, minutes = divmod(minutes, 60)
    parts = []
    if days:
        parts.append(_n("{n} day", "{n} days", days))
    if hours:
        parts.append(_n("{n} hour", "{n} hours", hours))
    if minutes or not parts:
        parts.append(_n("{n} minute", "{n} minutes", minutes))
    return " ".join(parts[:2])


# --- topics ------------------------------------------------------------------------------

def disk(ctx, runner):
    places = [("/", ctx.sys_path("/")), (ctx.home, ctx.home)]
    lines, seen = [], set()
    for label, path in places:
        try:
            st = os.stat(path)
            usage = shutil.disk_usage(path)
        except OSError:
            continue
        if st.st_dev in seen:
            continue
        seen.add(st.st_dev)
        used = 100 * (usage.total - usage.free) / usage.total if usage.total else 0
        where = _("the system disk (/)") if label == "/" else _("your home folder")
        lines.append(_("{free} free of {total} on {where} ({used}% used).", free=_gb(usage.free),
                       total=_gb(usage.total), where=where, used=f"{used:.0f}"))
    if not lines:
        raise ActionError(_("Cannot read the disk usage."))
    return " ".join(lines)


def _meminfo(ctx):
    text = _read(ctx, "/proc/meminfo")
    if not text:
        raise ActionError(_("Cannot read {path}.", path="/proc/meminfo"))
    out = {}
    for line in text.splitlines():
        m = re.match(r"(\w+):\s+(\d+)\s*kB", line)
        if m:
            out[m.group(1)] = int(m.group(2)) * 1024
    return out


def memory(ctx, runner):
    info = _meminfo(ctx)
    total, avail = info.get("MemTotal"), info.get("MemAvailable")
    if not total or avail is None:
        raise ActionError(_("Cannot read {path}.", path="/proc/meminfo"))
    used = total - avail
    text = _("Memory: {used} of {total} in use ({pct}%), {avail} available.", used=_gib(used), total=_gib(total),
             pct=f"{100 * used / total:.0f}", avail=_gib(avail))
    swap, swap_free = info.get("SwapTotal", 0), info.get("SwapFree", 0)
    if swap:
        text += " " + _("Swap: {used} of {total} in use.", used=_gib(swap - swap_free), total=_gib(swap))
    return text


def _battery_status(raw):
    return {"Charging": _("charging"), "Discharging": _("on battery"), "Full": _("full"),
            "Not charging": _("plugged in, not charging")}.get(raw, raw.lower() or _("state unknown"))


def battery(ctx, runner):
    root = ctx.sys_path("/sys/class/power_supply")
    try:
        names = sorted(os.listdir(root))
    except OSError:
        names = []
    parts = []
    for name in names:
        base = f"/sys/class/power_supply/{name}"
        if (_read(ctx, base + "/type") or "").strip() != "Battery":
            continue
        cap = (_read(ctx, base + "/capacity") or "").strip()
        status = (_read(ctx, base + "/status") or "").strip()
        if not cap.isdigit():
            continue
        text = _("{pct}%, {state}", pct=cap, state=_battery_status(status))
        left = _time_left(ctx, base, status)
        if left:
            text += _(", about {time} left", time=_duration(left))
        parts.append(text)
    if not parts:
        return _("No battery found (this computer runs on mains power).")
    return _n("Battery: {list}.", "Batteries: {list}.", len(parts), list="; ".join(parts))


def _time_left(ctx, base, status):
    def num(name):
        raw = (_read(ctx, f"{base}/{name}") or "").strip()
        return int(raw) if raw.lstrip("-").isdigit() else None
    if status != "Discharging":
        return None
    now, rate = num("energy_now"), num("power_now")
    if now is None or not rate:
        now, rate = num("charge_now"), num("current_now")
    if now is None or not rate:
        return None
    return 3600.0 * now / abs(rate)


def ip_address(ctx, runner):
    if not runner.which("ip"):
        raise ActionError(_("This needs {program}, which is not installed (package {package}).",
                            program="ip", package="iproute2"))
    rc, out, _err = runner.query(["ip", "-j", "addr", "show"])
    try:
        links = json.loads(out) if rc == 0 else None
    except ValueError:
        links = None
    if not isinstance(links, list):
        raise ActionError(_("Cannot read the network addresses (ip -j addr show)."))
    v4, v6 = [], []
    for link in links:
        if not isinstance(link, dict) or "LOOPBACK" in (link.get("flags") or []):
            continue
        for a in link.get("addr_info") or []:
            if not isinstance(a, dict) or a.get("scope") != "global" or not a.get("local"):
                continue
            entry = f"{a['local']} ({link.get('ifname', '?')})"
            (v4 if a.get("family") == "inet" else v6).append(entry)
    if not v4 and not v6:
        return _("No network address: this computer does not seem to be connected.")
    text = _("IP address: {list}.", list=", ".join(v4 or v6))
    if v4 and v6:
        text += " " + _("IPv6: {list}.", list=", ".join(v6[:2]))
    return text


def uptime(ctx, runner):
    raw = (_read(ctx, "/proc/uptime") or "").split()
    try:
        seconds = float(raw[0])
    except (IndexError, ValueError):
        raise ActionError(_("Cannot read {path}.", path="/proc/uptime")) from None
    since = time.strftime("%H:%M", time.localtime(time.time() - seconds))
    if seconds >= 86400:
        since = time.strftime("%Y-%m-%d %H:%M", time.localtime(time.time() - seconds))
    return _("Up for {time} (since {since}).", time=_duration(seconds), since=since)


def os_version(ctx, runner):
    release = _read(ctx, "/etc/os-release") or ""
    m = re.search(r'^PRETTY_NAME="?([^"\n]*)"?', release, re.M)
    name = m.group(1) if m else _("unknown system")
    kernel = (_read(ctx, "/proc/sys/kernel/osrelease") or "").strip() or os.uname().release
    text = _("{system}, Linux kernel {kernel}.", system=name, kernel=kernel)
    if runner.which("gnome-shell"):
        rc, out, _err = runner.query(["gnome-shell", "--version"])
        m = re.search(r"GNOME Shell ([0-9][0-9.a-z]*)", out or "")
        if rc == 0 and m:
            text += " " + _("Desktop: GNOME {version}.", version=m.group(1))
    return text


def _nmcli_fields(line):
    """nmcli -t escapes ':' and '\\' inside values with a backslash. Read one character
    at a time: a value that ends in a backslash ("Back\\\\:55") still ends at the ':'."""
    fields, field, escaped = [], [], False
    for c in line:
        if escaped:
            field.append(c)
            escaped = False
        elif c == "\\":
            escaped = True
        elif c == ":":
            fields.append("".join(field))
            field = []
        else:
            field.append(c)
    fields.append("".join(field))
    return fields


def wifi(ctx, runner):
    if not runner.which("nmcli"):
        raise ActionError(_("This needs {program}, which is not installed (package {package}).",
                            program="nmcli", package="network-manager"))
    rc, out, _err = runner.query(["nmcli", "radio", "wifi"])
    if rc == 0 and out.strip() == "disabled":
        return _("Wi-Fi is turned off.")
    rc, out, _err = runner.query(["nmcli", "-t", "-f", "IN-USE,SSID,SIGNAL", "device", "wifi", "list",
                                  "--rescan", "no"])
    if rc == 0:
        for line in out.splitlines():
            fields = _nmcli_fields(line)
            if len(fields) >= 3 and fields[0].strip() == "*":
                if fields[2].strip().isdigit():
                    return _("Wi-Fi: connected to '{name}' (signal {signal}%).", name=fields[1], signal=fields[2].strip())
                return _("Wi-Fi: connected to '{name}'.", name=fields[1])
    rc, out, _err = runner.query(["nmcli", "-t", "-f", "TYPE,STATE,CONNECTION", "device"])
    if rc != 0:
        raise ActionError(_("Cannot ask NetworkManager (nmcli)."))
    for line in out.splitlines():
        fields = _nmcli_fields(line)
        if len(fields) >= 3 and fields[0] == "wifi" and fields[1] == "connected":
            return _("Wi-Fi: connected to '{name}'.", name=fields[2])
    return _("Wi-Fi is on but not connected to a network.")


def _cpu_times(ctx):
    line = (_read(ctx, "/proc/stat") or "").split("\n", 1)[0].split()
    if not line or line[0] != "cpu":
        return None
    values = [int(x) for x in line[1:] if x.isdigit()]
    idle = values[3] + (values[4] if len(values) > 4 else 0)
    return sum(values), idle


def cpu(ctx, runner, sample=0.5):
    first = _cpu_times(ctx)
    load = (_read(ctx, "/proc/loadavg") or "").split()
    cpuinfo = _read(ctx, "/proc/cpuinfo") or ""
    cores = len(re.findall(r"^processor\s*:", cpuinfo, re.M)) or os.cpu_count() or 1
    if first is None or len(load) < 3:
        raise ActionError(_("Cannot read {path}.", path="/proc/stat" if first is None else "/proc/loadavg"))
    time.sleep(sample)
    second = _cpu_times(ctx) or first
    total, idle = second[0] - first[0], second[1] - first[1]
    busy = 100.0 * (total - idle) / total if total > 0 else 0.0
    m = re.search(r"^model name\s*:\s*(.+)$", cpuinfo, re.M)
    model = f", {m.group(1).strip()}" if m else ""
    return _("CPU: {busy}% busy ({cores} cores{model}); load average {l1} / {l5} / {l15}.",
             busy=f"{busy:.0f}", cores=cores, model=model, l1=load[0], l5=load[1], l15=load[2])


ANSWERS = {"disk": disk, "memory": memory, "battery": battery, "ip": ip_address, "uptime": uptime,
           "os": os_version, "wifi": wifi, "cpu": cpu}


def _answer(p, ctx, runner):
    return ANSWERS[p["topic"]](ctx, runner)


_FOLDER_WORDS = re.compile(r"\b(klasor\w*|folder\w*|director\w*|dizin\w*)\b")
_FREE_WORDS = re.compile(r"\b(free|left|remaining|available|bos|kalan|kaldi|kalmis)\b")
_LIST_WORDS = re.compile(r"\b(list\w*|partition\w*|bolum\w*|mount\w*|bagli disk\w*)\b")


def _veto(p, text):
    """The disk topic reports the free space of the file systems: not a folder's size,
    not a list of disks and partitions."""
    from .actions import fold
    folded = fold(text)
    if p["topic"] == "disk" and _FOLDER_WORDS.search(folded) and not _FREE_WORDS.search(folded):
        return _("this tells how much space is free on the disks, not how big a folder is.")
    if p["topic"] == "disk" and _LIST_WORDS.search(folded) and not _FREE_WORDS.search(folded):
        return _("this tells how much space is free, not which disks and partitions there are.")
    return None


def build_actions():
    return [Action(
        "system_info", N_("System information"),
        N_("Answers a question about this computer: free disk space, memory use, battery, IP address, uptime, "
           "system version, the connected Wi-Fi network or the CPU load. Changes nothing."),
        [Choice("topic", N_("what to look up"), [(k, lb) for k, lb, _p in TOPICS], prompt="ne sorulduğu",
                prompt_labels={k: p for k, _lb, p in TOPICS})],
        SAFE, N_("Looking up: {topic}."), "",
        answer=_answer, veto=_veto,
        mechanism=N_("read-only: os.statvfs, /proc, /sys/class/power_supply, /etc/os-release; ip -j addr show; "
                     "nmcli -t; gnome-shell --version"),
        verified=N_("run here (WSL2) against the real /proc and a fixture; battery and Wi-Fi only with fixtures"),
        prompt="Bu bilgisayarla ilgili bir soruyu yanıtlar (hiçbir şeyi değiştirmez): disklerde kalan boş alan "
               "(bir klasörün boyutu değil), bellek, pil, IP adresi, ne zamandır açık, sistem sürümü, bağlı Wi-Fi, "
               "işlemci yükü.")]


__all__ = ["build_actions", "ANSWERS", "INFO"]
