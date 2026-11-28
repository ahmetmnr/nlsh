"""nlsh/sysinfo.py: every system_info topic against the fixture's /proc, /sys and /etc
(tests/fixture_desktop.py), with canned answers for the three commands it may run
(`ip -j addr show`, `nmcli -t ...`, `gnome-shell --version`). Read-only: nothing real
is run or changed. A few answers are checked in both English and Turkish.
"""

import json
import os
import re
import shutil
import tempfile
import time
import unittest
from unittest import mock

from nlsh import i18n, sysinfo
from nlsh.actions import INFO, ActionError, RecordingRunner
from nlsh.desktop import SystemContext, build_registry
from tests.fixture_desktop import build

IP = ("ip", "-j", "addr", "show")
RADIO = ("nmcli", "radio", "wifi")
WIFI_LIST = ("nmcli", "-t", "-f", "IN-USE,SSID,SIGNAL", "device", "wifi", "list", "--rescan", "no")
DEVICES = ("nmcli", "-t", "-f", "TYPE,STATE,CONNECTION", "device")
SHELL = ("gnome-shell", "--version")

ADDRESSES = [
    {"ifindex": 1, "ifname": "lo", "flags": ["LOOPBACK", "UP", "LOWER_UP"],
     "addr_info": [{"family": "inet", "local": "127.0.0.1", "prefixlen": 8, "scope": "host"},
                   {"family": "inet", "local": "10.255.255.1", "prefixlen": 32, "scope": "global"},
                   {"family": "inet6", "local": "::1", "prefixlen": 128, "scope": "host"}]},
    {"ifindex": 2, "ifname": "wlp2s0", "flags": ["BROADCAST", "MULTICAST", "UP", "LOWER_UP"],
     "addr_info": [{"family": "inet", "local": "192.168.1.23", "prefixlen": 24, "scope": "global"},
                   {"family": "inet6", "local": "2001:db8::23", "prefixlen": 64, "scope": "global"},
                   {"family": "inet6", "local": "fe80::23", "prefixlen": 64, "scope": "link"}]},
    {"ifindex": 3, "ifname": "docker0", "flags": ["NO-CARRIER", "BROADCAST", "UP"], "addr_info": []},
]


def make_ctx(test):
    root = tempfile.mkdtemp(prefix="nlsh-sysinfo-")
    test.addCleanup(shutil.rmtree, root, True)
    env = build(root)
    return SystemContext(environ=env, root=env["NLSH_FIXTURE_ROOT"]), env


class TopicTest(unittest.TestCase):
    def setUp(self):
        self.ctx, self.env = make_ctx(self)
        self.sysroot = self.env["NLSH_FIXTURE_ROOT"]

    def put(self, path, text):
        full = os.path.join(self.sysroot, path.lstrip("/"))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as fh:
            fh.write(text)

    def drop(self, path):
        full = os.path.join(self.sysroot, path.lstrip("/"))
        (shutil.rmtree if os.path.isdir(full) else os.remove)(full)

    def error(self, call, *args, **kw):
        with self.assertRaises(ActionError) as cm:
            call(*args, **kw)
        return str(cm.exception)

    def test_topics_are_complete(self):
        self.assertEqual(set(sysinfo.ANSWERS), {k for k, _lb, _p in sysinfo.TOPICS})

    def test_memory(self):
        with i18n.use("en"):
            self.assertEqual(sysinfo.memory(self.ctx, RecordingRunner()),
                             "Memory: 4.8 GiB of 7.6 GiB in use (62%), 2.9 GiB available. "
                             "Swap: 0.5 GiB of 1.9 GiB in use.")
        with i18n.use("tr"):
            self.assertEqual(sysinfo.memory(self.ctx, RecordingRunner()),
                             "Bellek: 7.6 GiB belleğin 4.8 GiB kadarı kullanımda (%62), 2.9 GiB boş. "
                             "Takas alanı: 1.9 GiB alanın 0.5 GiB kadarı kullanımda.")
        self.put("/proc/meminfo", "MemTotal: 4194304 kB\nMemAvailable: 1048576 kB\nSwapTotal: 0 kB\n")
        with i18n.use("en"):
            self.assertEqual(sysinfo.memory(self.ctx, RecordingRunner()),
                             "Memory: 3.0 GiB of 4.0 GiB in use (75%), 1.0 GiB available.")
        self.put("/proc/meminfo", "MemTotal: 4194304 kB\n")          # no MemAvailable
        with i18n.use("en"):
            self.assertEqual(self.error(sysinfo.memory, self.ctx, RecordingRunner()), "Cannot read /proc/meminfo.")
        self.drop("/proc/meminfo")
        with i18n.use("en"):
            self.assertEqual(self.error(sysinfo.memory, self.ctx, RecordingRunner()), "Cannot read /proc/meminfo.")

    def test_battery(self):
        with i18n.use("en"):
            self.assertEqual(sysinfo.battery(self.ctx, RecordingRunner()),
                             "Battery: 76%, on battery, about 3 hours 10 minutes left.")
        with i18n.use("tr"):
            self.assertEqual(sysinfo.battery(self.ctx, RecordingRunner()),
                             "Pil: %76, pille çalışıyor, yaklaşık 3 saat 10 dakika kaldı.")
        bat = "/sys/class/power_supply/BAT0"
        # Batteries that report charge/current instead of energy/power.
        self.drop(bat + "/energy_now")
        self.drop(bat + "/power_now")
        self.put(bat + "/charge_now", "3000000\n")
        self.put(bat + "/current_now", "-1500000\n")
        self.put("/sys/class/power_supply/BAT1/type", "Battery\n")
        self.put("/sys/class/power_supply/BAT1/capacity", "50\n")
        self.put("/sys/class/power_supply/BAT1/status", "Full\n")
        with i18n.use("en"):
            self.assertEqual(sysinfo.battery(self.ctx, RecordingRunner()),
                             "Batteries: 76%, on battery, about 2 hours left; 50%, full.")
        self.put(bat + "/status", "Charging\n")
        self.drop("/sys/class/power_supply/BAT1")
        with i18n.use("en"):
            self.assertEqual(sysinfo.battery(self.ctx, RecordingRunner()), "Battery: 76%, charging.")
        self.drop(bat)
        with i18n.use("en"):
            self.assertEqual(sysinfo.battery(self.ctx, RecordingRunner()),
                             "No battery found (this computer runs on mains power).")

    def test_uptime(self):
        now = 1_800_000_000.0
        with mock.patch.object(sysinfo.time, "time", return_value=now):
            with i18n.use("en"):
                english = sysinfo.uptime(self.ctx, RecordingRunner())
            with i18n.use("tr"):
                turkish = sysinfo.uptime(self.ctx, RecordingRunner())
        since = time.strftime("%H:%M", time.localtime(now - 11000.5))
        self.assertEqual(english, f"Up for 3 hours 3 minutes (since {since}).")
        self.assertEqual(turkish, f"Açık kalma süresi: 3 saat 3 dakika (açılış: {since}).")
        self.put("/proc/uptime", "200000.0 1.0\n")          # more than a day: the date too, two units at most
        with mock.patch.object(sysinfo.time, "time", return_value=now):
            with i18n.use("en"):
                text = sysinfo.uptime(self.ctx, RecordingRunner())
        since = time.strftime("%Y-%m-%d %H:%M", time.localtime(now - 200000.0))
        self.assertEqual(text, f"Up for 2 days 7 hours (since {since}).")
        self.put("/proc/uptime", "garbage\n")
        with i18n.use("en"):
            self.assertEqual(self.error(sysinfo.uptime, self.ctx, RecordingRunner()), "Cannot read /proc/uptime.")

    def test_os_version(self):
        no_shell = RecordingRunner(missing={"gnome-shell"})
        with i18n.use("en"):
            self.assertEqual(sysinfo.os_version(self.ctx, no_shell),
                             "Ubuntu 24.04.1 LTS, Linux kernel 6.8.0-48-generic.")
            self.assertEqual(sysinfo.os_version(self.ctx, RecordingRunner({SHELL: (0, "GNOME Shell 46.0\n", "")})),
                             "Ubuntu 24.04.1 LTS, Linux kernel 6.8.0-48-generic. Desktop: GNOME 46.0.")
            self.assertEqual(sysinfo.os_version(self.ctx, RecordingRunner({SHELL: (1, "", "no display")})),
                             "Ubuntu 24.04.1 LTS, Linux kernel 6.8.0-48-generic.")
        self.assertEqual(no_shell.calls, [])
        with i18n.use("tr"):
            self.assertEqual(sysinfo.os_version(self.ctx, RecordingRunner({SHELL: (0, "GNOME Shell 46.0\n", "")})),
                             "Ubuntu 24.04.1 LTS, Linux çekirdeği 6.8.0-48-generic. Masaüstü: GNOME 46.0.")
        self.drop("/etc/os-release")
        with i18n.use("en"):
            self.assertTrue(sysinfo.os_version(self.ctx, no_shell).startswith("unknown system, Linux kernel 6.8.0-48"))

    def test_cpu(self):
        with i18n.use("en"):
            self.assertEqual(sysinfo.cpu(self.ctx, RecordingRunner(), sample=0),
                             "CPU: 0% busy (2 cores, Test CPU 3000); load average 0.52 / 0.61 / 0.70.")
            with mock.patch.object(sysinfo, "_cpu_times", side_effect=[(1000, 800), (1100, 850)]):
                self.assertEqual(sysinfo.cpu(self.ctx, RecordingRunner(), sample=0),
                                 "CPU: 50% busy (2 cores, Test CPU 3000); load average 0.52 / 0.61 / 0.70.")
        with i18n.use("tr"):
            self.assertEqual(sysinfo.cpu(self.ctx, RecordingRunner(), sample=0),
                             "İşlemci: %0 meşgul (2 çekirdek, Test CPU 3000); yük ortalaması 0.52 / 0.61 / 0.70.")
        self.drop("/proc/loadavg")
        with i18n.use("en"):
            self.assertEqual(self.error(sysinfo.cpu, self.ctx, RecordingRunner(), sample=0),
                             "Cannot read /proc/loadavg.")
        self.drop("/proc/stat")
        with i18n.use("en"):
            self.assertEqual(self.error(sysinfo.cpu, self.ctx, RecordingRunner(), sample=0), "Cannot read /proc/stat.")

    def test_disk(self):
        # The fixture's root and HOME are on the same (real) file system: one line.
        with i18n.use("en"):
            text = sysinfo.disk(self.ctx, RecordingRunner())
        self.assertRegex(text, r"^\d+\.\d GB free of \d+\.\d GB on the system disk \(/\) \(\d+% used\)\.$")
        with i18n.use("tr"):
            text = sysinfo.disk(self.ctx, RecordingRunner())
        self.assertRegex(text, r"^Sistem diski \(/\): \d+\.\d GB alanın \d+\.\d GB kadarı boş \(%\d+ dolu\)\.$")
        nowhere = SystemContext(environ={"HOME": "/nonexistent/nlsh-home"}, root="/nonexistent/nlsh-root")
        with i18n.use("en"):
            self.assertEqual(self.error(sysinfo.disk, nowhere, RecordingRunner()), "Cannot read the disk usage.")

    def test_ip(self):
        runner = RecordingRunner({IP: (0, json.dumps(ADDRESSES), "")})
        with i18n.use("en"):
            self.assertEqual(sysinfo.ip_address(self.ctx, runner),
                             "IP address: 192.168.1.23 (wlp2s0). IPv6: 2001:db8::23 (wlp2s0).")
        self.assertEqual(runner.calls, [("query", list(IP))])
        only_v6 = [ADDRESSES[0], dict(ADDRESSES[1], addr_info=ADDRESSES[1]["addr_info"][1:])]
        with i18n.use("tr"):
            self.assertEqual(sysinfo.ip_address(self.ctx, RecordingRunner({IP: (0, json.dumps(only_v6), "")})),
                             "IP adresi: 2001:db8::23 (wlp2s0).")
        with i18n.use("en"):
            self.assertEqual(sysinfo.ip_address(self.ctx, RecordingRunner({IP: (0, json.dumps(ADDRESSES[:1]), "")})),
                             "No network address: this computer does not seem to be connected.")
            for answer in ((0, "not json", ""), (0, '{"a": 1}', ""), (1, "", "error")):
                self.assertEqual(self.error(sysinfo.ip_address, self.ctx, RecordingRunner({IP: answer})),
                                 "Cannot read the network addresses (ip -j addr show).")
            self.assertEqual(self.error(sysinfo.ip_address, self.ctx, RecordingRunner(missing={"ip"})),
                             "This needs ip, which is not installed (package iproute2).")

    def wifi(self, answers, lang="en", **kw):
        with i18n.use(lang):
            return sysinfo.wifi(self.ctx, RecordingRunner(answers, **kw))

    def test_wifi(self):
        def on(**more):         # radio enabled, plus answers for the scan list and the device list
            answers = {RADIO: (0, "enabled\n", "")}
            if "scan" in more:
                answers[WIFI_LIST] = more["scan"]
            if "devices" in more:
                answers[DEVICES] = more["devices"]
            return answers
        self.assertEqual(self.wifi({RADIO: (0, "disabled\n", "")}), "Wi-Fi is turned off.")
        self.assertEqual(self.wifi({RADIO: (0, "disabled\n", "")}, "tr"), "Wi-Fi kapalı.")
        listing = " :Neighbour:40\n*:Home\\:Net:72\n :Other\\\\Net:30\n"
        self.assertEqual(self.wifi(on(scan=(0, listing, ""))), "Wi-Fi: connected to 'Home:Net' (signal 72%).")
        self.assertEqual(self.wifi(on(scan=(0, listing, "")), "tr"), "Wi-Fi: 'Home:Net' ağına bağlı (sinyal %72).")
        # nmcli -t escapes a backslash too, also when it ends the value: SSID "Back\" -> "Back\\:55".
        self.assertEqual(self.wifi(on(scan=(0, "*:Back\\\\:55\n", ""))), "Wi-Fi: connected to 'Back\\' (signal 55%).")
        self.assertEqual(self.wifi(on(scan=(0, "*:Café:\n", ""))), "Wi-Fi: connected to 'Café'.")
        # No scan list (or no line in use): the device list says which connection is up.
        devices = "ethernet:connected:Wired connection 1\nwifi:connected:Office\\:5G\nloopback:connected (externally):lo\n"
        for scan in ((0, " :Neighbour:40\n", ""), (10, "", "Error: NetworkManager is not running.")):
            self.assertEqual(self.wifi(on(scan=scan, devices=(0, devices, ""))), "Wi-Fi: connected to 'Office:5G'.")
        self.assertEqual(self.wifi(on(devices=(0, "wifi:disconnected:\nethernet:unavailable:\n", ""))),
                         "Wi-Fi is on but not connected to a network.")
        with i18n.use("en"):
            with self.assertRaises(ActionError) as cm:
                sysinfo.wifi(self.ctx, RecordingRunner(on(devices=(8, "", "not running"))))
            self.assertEqual(str(cm.exception), "Cannot ask NetworkManager (nmcli).")
            with self.assertRaises(ActionError) as cm:
                sysinfo.wifi(self.ctx, RecordingRunner(missing={"nmcli"}))
            self.assertEqual(str(cm.exception), "This needs nmcli, which is not installed (package network-manager).")


class SystemInfoActionTest(unittest.TestCase):
    def setUp(self):
        self.reg = build_registry()
        self.ctx, self.env = make_ctx(self)

    def answer(self, topic, runner=None):
        action, clean = self.reg.validate("system_info", {"topic": topic}, self.ctx)
        return action.answer(clean, self.ctx, runner or RecordingRunner())

    def test_through_the_registry(self):
        action = self.reg.get("system_info")
        self.assertEqual(action.kind, INFO)
        self.assertEqual(action.plan({"topic": "memory"}, self.ctx, RecordingRunner()), [])
        with i18n.use("en"):
            self.assertTrue(self.answer("memory").startswith("Memory: 4.8 GiB of 7.6 GiB in use"))
            self.assertEqual(self.answer("os", RecordingRunner({SHELL: (0, "GNOME Shell 46.0\n", "")})),
                             "Ubuntu 24.04.1 LTS, Linux kernel 6.8.0-48-generic. Desktop: GNOME 46.0.")
            self.assertEqual(self.answer("wifi", RecordingRunner({RADIO: (0, "disabled\n", "")})),
                             "Wi-Fi is turned off.")
            self.assertTrue(re.match(r"^Battery: 76%", self.answer("battery")))
            action, clean = self.reg.validate("system_info", {"topic": "memory"}, self.ctx)
            self.assertEqual(action.preview(clean, self.ctx), "Looking up: memory use.")
        with i18n.use("tr"):
            self.assertEqual(action.preview(clean, self.ctx), "Bakılıyor: bellek kullanımı.")
            self.assertTrue(self.answer("battery").startswith("Pil: %76"))
        for bad in ({"topic": "processes"}, {"topic": "disk; df"}, {}, {"topic": "disk", "path": "/"}):
            with self.assertRaises(ActionError, msg=bad):
                self.reg.validate("system_info", bad, self.ctx)


if __name__ == "__main__":
    unittest.main()
