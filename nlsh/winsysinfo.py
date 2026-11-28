"""System information answers on Windows (0.7.0): the read-only system_info action.

The same topics as Linux (nlsh/sysinfo.py), from documented Windows APIs through
nlsh/winapi.py - never from parsing the (localized) output of a tool:

    disk     shutil.disk_usage of the system drive and of the profile folder
    memory   GlobalMemoryStatusEx
    battery  GetSystemPowerStatus
    ip       GetAdaptersAddresses (adapters with a default gateway first)
    uptime   GetTickCount64
    os       HKLM\\SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion (build 22000 and later is Windows 11,
             although ProductName still says "Windows 10")
    wifi     the WLAN API (WlanQueryInterface current connection); Windows 11 24H2 and later may
             withhold the network name from apps without location access
    cpu      GetSystemTimes over 0.5 s, the processor name from the registry
"""

import os
import shutil
import time

from . import sysinfo
from .actions import INFO, SAFE, Action, ActionError, Choice
from .i18n import N_, _, _n

TOPICS = [
    ("disk", N_("free disk space"), "boş disk alanı"),
    ("memory", N_("memory use"), "bellek (RAM) kullanımı"),
    ("battery", N_("battery"), "pil durumu"),
    ("ip", N_("IP address"), "IP adresi"),
    ("uptime", N_("uptime"), "ne zamandır açık"),
    ("os", N_("system version"), "Windows sürümü"),
    ("wifi", N_("connected Wi-Fi network"), "bağlı Wi-Fi ağının adı"),
    ("cpu", N_("CPU load"), "işlemci yükü"),
]

_CURRENT_VERSION = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion"
_CPU_KEY = r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"


def _api_failure(exc):
    return ActionError(_("Windows refused: {error}", error=getattr(exc, "strerror", None) or str(exc)))


def disk(ctx, runner):
    drive = (ctx.environ.get("SystemDrive") or "C:").rstrip("\\")
    places = [("system", drive + "\\"), ("home", ctx.home)]
    lines, seen = [], set()
    for kind, path in places:
        try:
            st = os.stat(path)
            usage = shutil.disk_usage(path)
        except OSError:
            continue
        if st.st_dev in seen:
            continue
        seen.add(st.st_dev)
        used = 100 * (usage.total - usage.free) / usage.total if usage.total else 0
        where = _("the system drive ({drive})", drive=drive) if kind == "system" else _("your home folder")
        lines.append(_("{free} free of {total} on {where} ({used}% used).", free=sysinfo._gb(usage.free),
                       total=sysinfo._gb(usage.total), where=where, used=f"{used:.0f}"))
    if not lines:
        raise ActionError(_("Cannot read the disk usage."))
    return " ".join(lines)


def memory(ctx, runner):
    try:
        m = ctx.api.memory_status()
    except OSError as exc:
        raise _api_failure(exc) from None
    total, avail = m["total"], m["avail"]
    if not total:
        raise ActionError(_("Cannot read the memory use."))
    used = total - avail
    return _("Memory: {used} of {total} in use ({pct}%), {avail} available.", used=sysinfo._gib(used),
             total=sysinfo._gib(total), pct=f"{100 * used / total:.0f}", avail=sysinfo._gib(avail))


def battery(ctx, runner):
    try:
        s = ctx.api.power_status()
    except OSError as exc:
        raise _api_failure(exc) from None
    if s["flag"] & 128 or s["flag"] == 255 and s["percent"] == 255:
        return _("No battery found (this computer runs on mains power).")
    if s["percent"] == 255:
        return _("The battery level is unknown.")
    if s["flag"] & 8:
        raw = "Charging"
    elif s["ac"] == 1:
        raw = "Full" if s["percent"] >= 100 else "Not charging"
    else:
        raw = "Discharging"
    text = _("{pct}%, {state}", pct=s["percent"], state=sysinfo._battery_status(raw))
    if raw == "Discharging" and s["seconds"] > 0:
        text += _(", about {time} left", time=sysinfo._duration(s["seconds"]))
    out = _n("Battery: {list}.", "Batteries: {list}.", 1, list=text)
    if s.get("saver"):
        out += " " + _("Battery saver is on.")
    return out


def ip_address(ctx, runner):
    try:
        adapters = ctx.api.adapters()
    except OSError as exc:
        raise _api_failure(exc) from None
    up = [a for a in adapters if a.get("up") and a.get("type") != 24]          # IF_TYPE_SOFTWARE_LOOPBACK
    routed = [a for a in up if a.get("gateway")]
    v4, v6 = [], []
    for a in routed or up:
        for addr in a.get("addresses") or []:
            if addr.is_loopback or addr.is_link_local or addr.is_unspecified:
                continue
            entry = f"{addr} ({a.get('name') or '?'})"
            (v4 if addr.version == 4 else v6).append(entry)
    if not v4 and not v6:
        return _("No network address: this computer does not seem to be connected.")
    text = _("IP address: {list}.", list=", ".join(v4 or v6))
    if v4 and v6:
        text += " " + _("IPv6: {list}.", list=", ".join(v6[:2]))
    return text


def uptime(ctx, runner):
    try:
        seconds = ctx.api.tick_count() / 1000.0
    except OSError as exc:
        raise _api_failure(exc) from None
    since = time.strftime("%H:%M", time.localtime(time.time() - seconds))
    if seconds >= 86400:
        since = time.strftime("%Y-%m-%d %H:%M", time.localtime(time.time() - seconds))
    text = _("Up for {time} (since {since}).", time=sysinfo._duration(seconds), since=since)
    power = r"SYSTEM\CurrentControlSet\Control\Power"
    if ctx.api.reg_get(r"SYSTEM\CurrentControlSet\Control\Session Manager\Power", "HiberbootEnabled") == 1 \
            and ctx.api.reg_get(power, "HibernateEnabled") == 1:
        text += " " + _("Fast Startup is on: shutting down does not reset this, restarting does.")
    return text


def os_version(ctx, runner):
    get = lambda name: ctx.api.reg_get(_CURRENT_VERSION, name)
    name, build = get("ProductName") or "Windows", str(get("CurrentBuild") or "")
    if build.isdigit() and int(build) >= 22000 and name.startswith("Windows 10"):
        name = "Windows 11" + name[len("Windows 10"):]
    version, ubr = get("DisplayVersion") or "", get("UBR")
    full = f"{build}.{ubr}" if build and isinstance(ubr, int) else build or "?"
    return _("{system} {version} (build {build}).", system=name, version=version, build=full).replace("  ", " ")


def wifi(ctx, runner):
    try:
        interfaces = ctx.api.wifi()
    except OSError as exc:
        raise _api_failure(exc) from None
    if not interfaces:
        return _("This computer has no Wi-Fi adapter.")
    for w in interfaces:
        if w.get("connected") and w.get("ssid"):
            if isinstance(w.get("signal"), int):
                return _("Wi-Fi: connected to '{name}' (signal {signal}%).", name=w["ssid"], signal=w["signal"])
            return _("Wi-Fi: connected to '{name}'.", name=w["ssid"])
    if any(w.get("connected") and w.get("denied") for w in interfaces):
        return _("Wi-Fi is connected, but Windows does not tell nlsh the network's name: allow location access "
                 "for desktop apps (Settings > Privacy & security > Location) to see it.")
    if all(not w.get("radio_on", True) for w in interfaces):
        return _("Wi-Fi is turned off.")
    return _("Wi-Fi is on but not connected to a network.")


def cpu(ctx, runner, sample=0.5):
    try:
        idle1, kernel1, user1 = ctx.api.system_times()
        time.sleep(sample)
        idle2, kernel2, user2 = ctx.api.system_times()
    except OSError as exc:
        raise _api_failure(exc) from None
    total = (kernel2 - kernel1) + (user2 - user1)            # kernel time includes idle time
    busy = 100.0 * (total - (idle2 - idle1)) / total if total > 0 else 0.0
    name = ctx.api.reg_get(_CPU_KEY, "ProcessorNameString")
    model = f", {name.strip()}" if isinstance(name, str) and name.strip() else ""
    return _("CPU: {busy}% busy ({cores} logical processors{model}).", busy=f"{max(0.0, busy):.0f}",
             cores=os.cpu_count() or 1, model=model)


ANSWERS = {"disk": disk, "memory": memory, "battery": battery, "ip": ip_address, "uptime": uptime,
           "os": os_version, "wifi": wifi, "cpu": cpu}


def _answer(p, ctx, runner):
    return ANSWERS[p["topic"]](ctx, runner)


def build_actions():
    return [Action(
        "system_info", N_("System information"),
        N_("Answers a question about this computer: free disk space, memory use, battery, IP address, uptime, "
           "system version, the connected Wi-Fi network or the CPU load. Changes nothing."),
        [Choice("topic", N_("what to look up"), [(k, lb) for k, lb, _p in TOPICS], prompt="ne sorulduğu",
                prompt_labels={k: p for k, _lb, p in TOPICS})],
        SAFE, N_("Looking up: {topic}."), "",
        answer=_answer, veto=sysinfo._veto,
        mechanism=N_("read-only Windows APIs: disk usage, GlobalMemoryStatusEx, GetSystemPowerStatus, "
                     "GetAdaptersAddresses, GetTickCount64, the CurrentVersion registry key, the WLAN API, "
                     "GetSystemTimes"),
        verified=N_("run here on Windows 11 25H2 for every topic, and with a fake system in the tests"),
        prompt="Bu bilgisayarla ilgili bir soruyu yanıtlar (hiçbir şeyi değiştirmez): disklerde kalan boş alan "
               "(bir klasörün boyutu değil), bellek, pil, IP adresi, ne zamandır açık, Windows sürümü, bağlı Wi-Fi, "
               "işlemci yükü.")]


__all__ = ["build_actions", "ANSWERS", "INFO"]
